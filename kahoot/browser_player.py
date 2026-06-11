"""Browser player: play a private quiz inside headless Chromium (Playwright).

The bot joins kahoot.it like a human player, so the REAL Kahoot UI exists in
the page — at game over we screenshot the genuine result/podium screen and
send it to Telegram as a photo. Questions are read by sniffing the page's own
CometD WebSocket frames (read-only — we never inject frames), so the solver
and frame parsing are shared with the raw-WebSocket player; answers are
submitted by clicking the real answer tiles.

kahoot.it DOM selectors are centralised in SELECTORS so a Kahoot UI change is
a one-place fix. `play()` raises BrowserUnavailableError only BEFORE the game
is underway (so bot.py can fall back to the WebSocket player); after that,
every per-question/screenshot failure is reported and swallowed — the game
loop must survive anything.
"""

import asyncio
import json

import aiohttp

from config import Config
from errors import BrowserUnavailableError
from solver import solve, solve_open
from dashboard import GAME
from kahoot.frames import (
    QUESTION_LIVE_ID,
    GAME_OVER_ID,
    CHOICE_TYPES,
    TEXT_TYPES,
    extract_content,
    format_results,
    record_question,
)

# kahoot.it DOM, current as of 2026-06. data-functional-selector attributes
# are Kahoot's own test hooks and the most stable thing on the page.
SELECTORS = {
    # Input ids are dynamic (e.g. "_r_2_") — match the functional selector.
    "pin_input": 'input[data-functional-selector="game-pin-input"]',
    "pin_submit": 'button[data-functional-selector="join-game-pin"]',
    # Comma fallbacks: first match wins, hedging against minor DOM changes.
    "nickname_input": 'input[data-functional-selector="username-input"], #nickname',
    "nickname_submit": 'button[data-functional-selector="join-button-username"]',
    "cookie_dismiss": "#onetrust-reject-all-handler, #onetrust-accept-btn-handler",
    "answer": 'button[data-functional-selector="answer-{i}"]',
    "multi_submit": 'button[data-functional-selector="multi-select-submit-button"]',
    "text_input": 'input[data-functional-selector="text-answer-input"]',
    "text_submit": 'button[data-functional-selector="text-answer-submit-button"]',
}

_CLICK_TIMEOUT_MS = 4000
_JOIN_TIMEOUT_MS = 20000

# Page emulation. Mobile makes kahoot.it render its phone layout, so both the
# play view and the result screenshot come out phone-shaped (portrait).
_DESKTOP_PAGE = {"viewport": {"width": 1280, "height": 800}}
_MOBILE_PAGE = {
    "viewport": {"width": 390, "height": 844},
    "screen": {"width": 390, "height": 844},
    "device_scale_factor": 3,
    "is_mobile": True,
    "has_touch": True,
    "user_agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
        "Mobile/15E148 Safari/604.1"
    ),
}


def _page_args(cfg) -> dict:
    return _MOBILE_PAGE if cfg.browser_viewport == "mobile" else _DESKTOP_PAGE

# Live page registry: while a browser game is running (and for the linger
# window after game over), bot.py's /screenshot command can capture the
# bot's current view on demand.
_current: dict = {"page": None, "name": ""}


async def take_screenshot() -> tuple[bytes, str] | None:
    """Screenshot the bot's current browser view, if a page is open.

    Returns (png_bytes, player_name) or None when no browser game is active.
    Never raises."""
    page = _current["page"]
    if page is None:
        return None
    try:
        return await page.screenshot(type="png"), _current["name"]
    except Exception as e:  # noqa: BLE001
        print(f"[Screenshot error] {e}")
        return None


async def play(
    session: aiohttp.ClientSession,
    cfg: Config,
    telegram,
    pin: str,
    chat_id: str,
    stop_event: asyncio.Event,
) -> None:
    """Play one private quiz in a headless browser, end to end."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as e:
        raise BrowserUnavailableError(
            "playwright not installed — run: pip install playwright "
            "&& playwright install chromium"
        ) from e

    GAME.set_status("connecting", f"Launching browser as {cfg.bot_name}…")
    await telegram.send(
        f"🔒 Private quiz — joining in a browser as <b>{cfg.bot_name}</b>...", chat_id
    )

    pw = None
    browser = None
    try:
        try:
            pw = await async_playwright().start()
            browser = await pw.chromium.launch(headless=True)
        except Exception as e:  # noqa: BLE001
            raise BrowserUnavailableError(
                f"could not launch Chromium ({e}) — run: playwright install chromium"
            ) from e

        page = await browser.new_page(**_page_args(cfg))
        frames: asyncio.Queue = asyncio.Queue()
        page.on("websocket", lambda ws: _tap_socket(ws, frames))
        _current["page"] = page
        _current["name"] = cfg.bot_name

        await _join(page, pin, cfg.bot_name)
        await _game_loop(page, frames, session, cfg, telegram, chat_id, stop_event)
    finally:
        _current["page"] = None
        # Closing must never mask the real error.
        if browser is not None:
            try:
                await browser.close()
            except Exception:  # noqa: BLE001
                pass
        if pw is not None:
            try:
                await pw.stop()
            except Exception:  # noqa: BLE001
                pass


# ── joining ───────────────────────────────────────────────


async def _join(page, pin: str, name: str) -> None:
    """Drive the kahoot.it join form. Raises BrowserUnavailableError so the
    caller can fall back to the WebSocket player."""
    try:
        await page.goto(
            "https://kahoot.it/", wait_until="domcontentloaded", timeout=_JOIN_TIMEOUT_MS
        )
        # The OneTrust cookie banner overlays the page and intercepts clicks.
        try:
            await page.click(SELECTORS["cookie_dismiss"], timeout=5000)
        except Exception:  # noqa: BLE001 — banner absent is fine
            pass
        await page.fill(SELECTORS["pin_input"], pin, timeout=_JOIN_TIMEOUT_MS)
        await page.click(SELECTORS["pin_submit"], timeout=_CLICK_TIMEOUT_MS)
        await page.fill(SELECTORS["nickname_input"], name, timeout=_JOIN_TIMEOUT_MS)
        await page.click(SELECTORS["nickname_submit"], timeout=_CLICK_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        raise BrowserUnavailableError(f"could not join via kahoot.it page: {e}") from e


# ── WebSocket sniffing ────────────────────────────────────


def _tap_socket(ws, frames: asyncio.Queue) -> None:
    """Attach read-only listeners to the page's CometD socket."""
    if "cometd" not in ws.url:
        return
    ws.on("framereceived", lambda payload: frames.put_nowait(payload))
    # None is the in-band "socket closed" marker for the game loop.
    ws.on("close", lambda _ws: frames.put_nowait(None))


def _parse_frames(payload) -> list[dict]:
    """Normalize a framereceived payload (str/bytes/event-dict) into a list of
    CometD message dicts. Garbage in, empty list out — never raises."""
    if isinstance(payload, dict):
        payload = payload.get("payload", "")
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "replace")
    if not isinstance(payload, str) or not payload:
        return []
    try:
        msgs = json.loads(payload)
    except (ValueError, TypeError):
        return []
    if not isinstance(msgs, list):
        return []
    return [m for m in msgs if isinstance(m, dict)]


# ── game loop ─────────────────────────────────────────────


async def _game_loop(page, frames, session, cfg, telegram, chat_id, stop_event) -> None:
    state = {
        "q_num": 0,
        "joined": False,
        "name": cfg.bot_name,
        "login_attempts": 0,
        "over": False,
        "seen": set(),
    }
    while not stop_event.is_set() and not state["over"]:
        try:
            payload = await asyncio.wait_for(frames.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue  # re-check stop_event
        if payload is None:  # socket closed
            if state["joined"] and not state["over"]:
                # Host closed the game without a podium frame we saw — still
                # capture whatever final screen the page is showing.
                state["over"] = True
                await _finish(page, cfg, telegram, chat_id, {}, state)
            break
        for msg in _parse_frames(payload):
            await _process(page, session, cfg, telegram, chat_id, msg, state)

    # Keep the browser open after game over so /screenshot can re-capture the
    # result page (e.g. if the auto-shot caught a transition screen).
    if state["over"] and state["joined"] and not stop_event.is_set() and cfg.screenshot_linger > 0:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=cfg.screenshot_linger)
        except asyncio.TimeoutError:
            pass


async def _process(page, session, cfg, telegram, chat_id, msg, state) -> None:
    channel = msg.get("channel", "")
    data = msg.get("data", {}) if isinstance(msg.get("data"), dict) else {}

    # Login result (same frame contract as kahoot/live.py).
    if channel == "/service/controller" and data.get("type") == "loginResponse":
        err = data.get("error")
        if not err:
            if not state["joined"]:
                state["joined"] = True
                _current["name"] = state["name"]
                GAME.set_joined(state["name"])
                await telegram.send(
                    f"✅ Bot <b>{state['name']}</b> joined the game (browser)!", chat_id
                )
            return
        desc = str(data.get("description", err))
        if "Duplicate" in desc and state["login_attempts"] < 8:
            state["login_attempts"] += 1
            state["name"] = f"{cfg.bot_name}{state['login_attempts'] + 1}"
            await telegram.send(
                f"⚠️ Name taken — retrying as <b>{state['name']}</b>...", chat_id
            )
            try:
                # The page stays on the nickname screen after the error.
                await page.fill(SELECTORS["nickname_input"], state["name"],
                                timeout=_CLICK_TIMEOUT_MS)
                await page.click(SELECTORS["nickname_submit"], timeout=_CLICK_TIMEOUT_MS)
            except Exception as e:  # noqa: BLE001
                GAME.set_status("error", f"Could not retry nickname: {e}")
                await telegram.send(f"❌ Could not retry nickname: {e}", chat_id)
                state["over"] = True
            return
        GAME.set_status("error", f"Could not join: {desc}")
        await telegram.send(f"❌ Could not join: {desc}", chat_id)
        state["over"] = True
        return

    msg_id = data.get("id")

    # Game over (podium) → the whole point: screenshot the real result page.
    if msg_id == GAME_OVER_ID:
        if not state["over"]:
            state["over"] = True
            await _finish(page, cfg, telegram, chat_id, extract_content(data) or {}, state)
        return

    # Answerable question.
    if msg_id == QUESTION_LIVE_ID:
        content = extract_content(data)
        if content is None or content.get("type") == "content":
            return  # slides carry no answer
        gbi = content.get("gameBlockIndex")
        if gbi in state["seen"]:
            return
        state["seen"].add(gbi)
        state["q_num"] += 1
        # Solve in the background so frame processing keeps running.
        asyncio.create_task(
            _handle_question(page, session, cfg, telegram, chat_id, content, state["q_num"])
        )


# ── questions ─────────────────────────────────────────────


async def _handle_question(page, session, cfg, telegram, chat_id, content, q_num) -> None:
    """Crash-proof wrapper: any error is reported, never raised."""
    try:
        await _do_question(page, session, cfg, telegram, chat_id, content, q_num)
    except Exception as e:  # noqa: BLE001
        print(f"[Browser question error] {e}")
        await telegram.send(f"❓ <b>Q{q_num}:</b> ⚠️ internal error ({e}).", chat_id)


async def _do_question(page, session, cfg, telegram, chat_id, content, q_num) -> None:
    qtxt = content.get("title") or content.get("question") or ""
    choices = [c.get("answer", "") for c in content.get("choices", [])]
    qtype = content.get("type", "")
    multi = qtype == "multiple_select_quiz"

    # Open-ended / word-cloud questions have no choices.
    if not choices:
        if qtype in TEXT_TYPES:
            ans, _raw = await solve_open(session, cfg, qtxt)
            if not ans:
                record_question(q_num, qtxt, qtype, [], [], "", False, "No answer in time.")
                await telegram.send(
                    f"❓ <b>Q{q_num}:</b> {qtxt}\n\n⚠️ No answer in time.", chat_id
                )
                return
            submitted = cfg.auto_submit and await _click_text(page, ans)
            note = " (clicked in browser)" if submitted else ""
            record_question(q_num, qtxt, qtype, [], [], ans, submitted, "")
            await telegram.send(
                f"❓ <b>Q{q_num}:</b> {qtxt}\n\n🤖 Answer: <b>{ans}</b>{note}", chat_id
            )
            return
        record_question(q_num, qtxt, qtype, [], [], "", False,
                        f"{qtype or 'open'} question — no fixed options to pick.")
        await telegram.send(
            f"❓ <b>Q{q_num}:</b> {qtxt or '(no text)'}\n\n"
            f"⚠️ {qtype or 'open'} question — no fixed options to pick.",
            chat_id,
        )
        return

    idxs, _raw = await solve(session, cfg, qtxt, choices, multi=multi)

    if not idxs:
        record_question(q_num, qtxt, qtype, choices, [], "", False, "No answer in time.")
        await telegram.send(f"❓ <b>Q{q_num}:</b> {qtxt}\n\n⚠️ No answer in time.", chat_id)
        return

    # Click FIRST (Kahoot scores by speed), then report.
    submitted = (
        cfg.auto_submit and qtype in CHOICE_TYPES and await _click_choices(page, idxs, multi)
    )

    picked = set(idxs)
    opts_fmt = "\n".join(
        f"{'✅' if i in picked else '⬜'} {chr(65 + i)}. {c}" for i, c in enumerate(choices)
    )
    letters = ", ".join(chr(65 + i) for i in idxs)
    multi_tag = " (multi-select)" if multi else ""
    note = " (clicked in browser)" if submitted else ""
    warn = ""
    if cfg.auto_submit and qtype in CHOICE_TYPES and not submitted:
        warn = "\n⚠️ Could not click the answer tile (Kahoot UI changed?)."

    record_question(q_num, qtxt, qtype, choices, idxs, "", submitted, warn.strip())
    await telegram.send(
        f"❓ <b>Q{q_num}:</b> {qtxt}{multi_tag}\n\n{opts_fmt}\n\n"
        f"🤖 Answer: <b>{letters}</b>{note}{warn}",
        chat_id,
    )


async def _click_choices(page, idxs: list[int], multi: bool) -> bool:
    """Click the real answer tile(s). True only if every click landed."""
    try:
        for i in idxs:
            await page.click(SELECTORS["answer"].format(i=i), timeout=_CLICK_TIMEOUT_MS)
        if multi:
            await page.click(SELECTORS["multi_submit"], timeout=_CLICK_TIMEOUT_MS)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[Browser click error] {e}")
        return False


async def _click_text(page, text: str) -> bool:
    """Type a free-text answer into the real input and submit it."""
    try:
        await page.fill(SELECTORS["text_input"], text, timeout=_CLICK_TIMEOUT_MS)
        try:
            await page.click(SELECTORS["text_submit"], timeout=1500)
        except Exception:  # noqa: BLE001
            await page.press(SELECTORS["text_input"], "Enter")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[Browser type error] {e}")
        return False


# ── game over ─────────────────────────────────────────────


async def _finish(page, cfg, telegram, chat_id, results: dict, state) -> None:
    """Send the text summary, then the screenshot of the REAL result page."""
    GAME.set_results(results)
    await telegram.send(format_results(results), chat_id)
    try:
        await asyncio.sleep(cfg.screenshot_delay)
        shot = await page.screenshot(type="png")
        hint = ""
        if cfg.screenshot_linger > 0:
            hint = (
                f"\nBrowser stays open ~{int(cfg.screenshot_linger)}s — "
                f"send /screenshot to capture again."
            )
        await telegram.send_photo(
            shot, caption=f"📸 Result page — <b>{state['name']}</b>{hint}", chat_id=chat_id
        )
    except Exception as e:  # noqa: BLE001
        await telegram.send(f"⚠️ Could not capture the result page: {e}", chat_id)
