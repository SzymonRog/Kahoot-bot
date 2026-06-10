"""Live private-quiz handling over Kahoot's CometD/Bayeux WebSocket.

CometD requires the client to keep sending `/meta/connect` to receive pushed
messages — that's what actually delivers the join confirmation and questions.
We join as a player, listen for questions, ask the solver, report the suggested
answer to Telegram, and optionally submit it. A single failing question never
stops the game; a dropped socket reconnects with backoff.

Every incoming frame is logged (channel + truncated data) to stdout so the live
protocol can be inspected.
"""

import asyncio
import json

import aiohttp
import websockets

from config import Config
from solver import solve, solve_open

_ANSWER_MESSAGE_ID = 45  # controller message id for submitting an answer
_QUESTION_LIVE_ID = 2    # data.id of the answerable question frame
_GAME_OVER_ID = 13       # data.id of the podium/game-over frame
# Question types we can answer with a choice index (single or multi).
_CHOICE_TYPES = {"quiz", "multiple_select_quiz"}
# Question types answered with free text.
_TEXT_TYPES = {"open_ended", "word_cloud"}


async def listen(
    session: aiohttp.ClientSession,
    cfg: Config,
    telegram,
    pin: str,
    token: str,
    chat_id: str,
    stop_event: asyncio.Event,
) -> None:
    ws_url = f"wss://play.kahoot.it/cometd/{pin}/{token}"
    await telegram.send(f"🔒 Private quiz — connecting as <b>{cfg.bot_name}</b>...", chat_id)

    attempts = 0
    state = {"q_num": 0, "joined": False, "name": cfg.bot_name,
             "login_attempts": 0, "fatal": False, "seen": set()}
    while not stop_event.is_set():
        try:
            await _run_session(session, cfg, telegram, ws_url, pin, chat_id, stop_event, state)
            return  # clean exit (game over or stop requested)
        except Exception as e:  # noqa: BLE001
            attempts += 1
            if attempts > cfg.ws_max_reconnects or stop_event.is_set():
                await telegram.send(f"❌ Live connection lost: {e}", chat_id)
                return
            delay = min(2 ** attempts, 30)
            await telegram.send(
                f"⚠️ Connection dropped ({e}). Reconnecting in {delay}s "
                f"({attempts}/{cfg.ws_max_reconnects})...",
                chat_id,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=delay)
                return
            except asyncio.TimeoutError:
                pass


async def _send(ws, obj) -> None:
    await ws.send(json.dumps([obj]))


async def _login(ws, client_id, pin, name) -> None:
    await _send(ws, {
        "channel": "/service/controller",
        "clientId": client_id,
        "data": {
            "gameid": pin,
            "host": "kahoot.it",
            "type": "login",
            "name": name,
            "content": json.dumps({
                "device": {
                    "userAgent": "Mozilla/5.0",
                    "screen": {"width": 1920, "height": 1080},
                }
            }),
        },
    })


async def _run_session(session, cfg, telegram, ws_url, pin, chat_id, stop_event, state) -> None:
    async with websockets.connect(ws_url, ping_interval=20, max_size=2**22) as ws:
        # 1. Handshake
        await _send(ws, {
            "channel": "/meta/handshake",
            "version": "1.0",
            "minimumVersion": "1.0",
            "supportedConnectionTypes": ["websocket", "long-polling"],
            "advice": {"timeout": 60000, "interval": 0},
        })
        resp = json.loads(await ws.recv())
        client_id = resp[0].get("clientId", "")
        if not client_id:
            raise RuntimeError("handshake returned no clientId")

        # 2. First connect (starts the CometD message pump)
        await _send(ws, {
            "channel": "/meta/connect",
            "clientId": client_id,
            "connectionType": "websocket",
        })

        # 3. Subscribe to the channels Kahoot pushes on
        for sub in ("/service/controller", "/service/player", "/service/status"):
            await _send(ws, {
                "channel": "/meta/subscribe",
                "clientId": client_id,
                "subscription": sub,
            })

        # 4. Login as a player
        await _login(ws, client_id, pin, state["name"])

        # 5. Pump: keep connecting and process pushed frames
        while not stop_event.is_set() and not state["fatal"]:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                # Keep the CometD pump alive even when idle.
                await _send(ws, {
                    "channel": "/meta/connect",
                    "clientId": client_id,
                    "connectionType": "websocket",
                })
                continue
            try:
                messages = json.loads(raw)
            except (ValueError, TypeError):
                continue

            for msg in messages:
                await _process(ws, session, cfg, telegram, client_id, pin, chat_id, msg, state)


async def _process(ws, session, cfg, telegram, client_id, pin, chat_id, msg, state) -> None:
    channel = msg.get("channel", "")
    data = msg.get("data", {}) if isinstance(msg.get("data"), dict) else {}

    # Re-arm the CometD pump on every connect response.
    if channel == "/meta/connect":
        await _send(ws, {
            "channel": "/meta/connect",
            "clientId": client_id,
            "connectionType": "websocket",
        })
        return

    # Full-frame logging so we can see the real protocol (capture mode).
    _log_frame(msg)

    if channel == "/meta/handshake" or channel == "/meta/subscribe":
        return

    # Login result. A loginResponse WITHOUT an error means we're in; with an
    # error we handle it (auto-retry on duplicate name).
    if channel == "/service/controller" and data.get("type") == "loginResponse":
        err = data.get("error")
        if not err:
            if not state["joined"]:
                state["joined"] = True
                # Finalize the join (usingNamerator follow-up).
                await _send(ws, {
                    "channel": "/service/controller",
                    "clientId": client_id,
                    "data": {
                        "id": 16,
                        "type": "message",
                        "gameid": pin,
                        "host": "kahoot.it",
                        "content": json.dumps({"usingNamerator": False}),
                    },
                })
                await telegram.send(
                    f"✅ Bot <b>{state['name']}</b> joined the game!", chat_id
                )
            return

        desc = str(data.get("description", err))
        if "Duplicate" in desc and state["login_attempts"] < 8:
            state["login_attempts"] += 1
            state["name"] = f"{cfg.bot_name}{state['login_attempts'] + 1}"
            await telegram.send(
                f"⚠️ Name taken — retrying as <b>{state['name']}</b>...", chat_id
            )
            await _login(ws, client_id, pin, state["name"])
            return

        await telegram.send(f"❌ Could not join: {desc}", chat_id)
        state["fatal"] = True
        return

    msg_id = data.get("id")

    # Game over (podium). May arrive twice — only act once, then stop cleanly.
    if msg_id == _GAME_OVER_ID:
        if not state["fatal"]:
            state["fatal"] = True
            await telegram.send(_format_results(_extract_content(data) or {}), chat_id)
        return

    # Answerable question.
    if msg_id == _QUESTION_LIVE_ID:
        content = _extract_content(data)
        if content is None or content.get("type") == "content":
            return  # slides carry no answer
        gbi = content.get("gameBlockIndex")
        if gbi in state["seen"]:
            return  # already handled this block
        state["seen"].add(gbi)
        state["q_num"] += 1
        # Solve in the background so the CometD pump keeps running.
        asyncio.create_task(
            _handle_question(
                session, cfg, telegram, ws, client_id, pin, chat_id,
                content, state["q_num"],
            )
        )


def _log_frame(msg: dict) -> None:
    """Dump the full raw frame (truncated) so the live protocol is visible."""
    try:
        raw = json.dumps(msg)
        if len(raw) > 1200:
            raw = raw[:1200] + "...<truncated>"
        print(f"[WS] {raw}")
    except Exception:  # noqa: BLE001
        pass


def _extract_content(data: dict) -> dict | None:
    content_raw = data.get("content", None)
    if content_raw is None:
        return None
    try:
        content = json.loads(content_raw) if isinstance(content_raw, str) else content_raw
    except (ValueError, TypeError):
        return None
    return content if isinstance(content, dict) else None


async def _handle_question(session, cfg, telegram, ws, client_id, pin, chat_id, content, q_num) -> None:
    """Solve and report one question. Crash-proof: any error is reported, never
    raised, so the listen loop survives every question in a real game."""
    try:
        await _do_question(session, cfg, telegram, ws, client_id, pin, chat_id, content, q_num)
    except Exception as e:  # noqa: BLE001
        print(f"[Question handler error] {e}")
        await telegram.send(f"❓ <b>Q{q_num}:</b> ⚠️ internal error ({e}).", chat_id)


async def _do_question(session, cfg, telegram, ws, client_id, pin, chat_id, content, q_num) -> None:
    # The answerable frame puts the question text in "title".
    qtxt = content.get("title") or content.get("question") or ""
    choices = [c.get("answer", "") for c in content.get("choices", [])]
    qtype = content.get("type", "")
    multi = qtype == "multiple_select_quiz"

    # Open-ended / word-cloud / type-the-answer questions have no choices.
    if not choices:
        if qtype in _TEXT_TYPES:
            ans, _raw = await solve_open(session, cfg, qtxt)
            if not ans:
                await telegram.send(f"❓ <b>Q{q_num}:</b> {qtxt}\n\n⚠️ No answer in time.", chat_id)
                return
            can_submit = cfg.auto_submit
            note = " (auto-submitted)" if can_submit else ""
            await telegram.send(
                f"❓ <b>Q{q_num}:</b> {qtxt}\n\n🤖 Answer: <b>{ans}</b>{note}", chat_id
            )
            if can_submit:
                await _submit_text(ws, client_id, pin, content, ans)
            return
        await telegram.send(
            f"❓ <b>Q{q_num}:</b> {qtxt or '(no text)'}\n\n"
            f"⚠️ {qtype or 'open'} question — no fixed options to pick.",
            chat_id,
        )
        return

    idxs, _raw = await solve(session, cfg, qtxt, choices, multi=multi)

    if not idxs:
        await telegram.send(f"❓ <b>Q{q_num}:</b> {qtxt}\n\n⚠️ No answer in time.", chat_id)
        return

    picked = set(idxs)
    opts_fmt = "\n".join(
        f"{'✅' if i in picked else '⬜'} {chr(65 + i)}. {c}" for i, c in enumerate(choices)
    )
    letters = ", ".join(chr(65 + i) for i in idxs)
    multi_tag = " (multi-select)" if multi else ""

    can_submit = cfg.auto_submit and qtype in _CHOICE_TYPES
    note = " (auto-submitted)" if can_submit else ""
    await telegram.send(
        f"❓ <b>Q{q_num}:</b> {qtxt}{multi_tag}\n\n{opts_fmt}\n\n"
        f"🤖 Answer: <b>{letters}</b>{note}",
        chat_id,
    )

    if can_submit:
        # multi-select submits the list of indices; single submits one int.
        choice = idxs if multi else idxs[0]
        await _submit_choice(ws, client_id, pin, content, choice, qtype)


async def _submit_choice(ws, client_id, pin, content, choice, qtype) -> None:
    """Submit a choice answer (int for single, list for multi-select).
    Best-effort: wrapped so it never breaks the listen loop."""
    try:
        await _send(ws, {
            "channel": "/service/controller",
            "clientId": client_id,
            "data": {
                "id": _ANSWER_MESSAGE_ID,
                "type": "message",
                "gameid": pin,
                "host": "kahoot.it",
                "content": json.dumps({
                    "type": qtype,
                    "choice": choice,
                    "questionIndex": content.get("gameBlockIndex", 0),
                }),
            },
        })
    except Exception as e:  # noqa: BLE001
        print(f"[Auto-submit error] {e}")


async def _submit_text(ws, client_id, pin, content, text) -> None:
    """Submit a free-text answer (open-ended / word cloud)."""
    try:
        await _send(ws, {
            "channel": "/service/controller",
            "clientId": client_id,
            "data": {
                "id": _ANSWER_MESSAGE_ID,
                "type": "message",
                "gameid": pin,
                "host": "kahoot.it",
                "content": json.dumps({
                    "type": content.get("type", "open_ended"),
                    "text": text,
                    "questionIndex": content.get("gameBlockIndex", 0),
                }),
            },
        })
    except Exception as e:  # noqa: BLE001
        print(f"[Auto-submit error] {e}")


def _format_results(c: dict) -> str:
    """Build the end-of-game summary from the podium frame."""
    summary = "🏁 <b>Game over</b>"
    title = c.get("quizTitle")
    if title:
        summary += f" — {title}"
    parts = []
    if c.get("rank") is not None:
        parts.append(f"🏅 Rank: {c['rank']}")
    if c.get("totalScore") is not None:
        parts.append(f"⭐ Score: {c['totalScore']}")
    if c.get("correctCount") is not None or c.get("incorrectCount") is not None:
        parts.append(f"✅ {c.get('correctCount', 0)}   ❌ {c.get('incorrectCount', 0)}")
    if parts:
        summary += "\n" + "\n".join(parts)
    return summary
