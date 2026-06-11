# Browser Player Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Private quizzes are played inside headless Chromium so the bot can screenshot the **real kahoot.it result page** at game over and send it to Telegram as a photo.

**Architecture:** New `kahoot/browser_player.py` joins kahoot.it via Playwright like a human, reads questions by sniffing the page's own CometD WebSocket frames (read-only), answers by clicking the real answer tiles, and screenshots the podium. Shared frame parsing moves to a new `kahoot/frames.py` so `live.py` (kept as fallback / `PLAYER_MODE=websocket`) and the browser player use identical logic. `bot.py` dispatches on a new `PLAYER_MODE` config (default `browser`) and falls back to the WebSocket player if the browser can't start or join.

**Tech Stack:** Python 3.12, asyncio, aiohttp, Playwright (Chromium), pytest + pytest-asyncio for tests.

**Spec:** `docs/superpowers/specs/2026-06-11-browser-player-design.md`

**Environment notes for the implementer:**
- Windows machine; the project venv is `.venv`. Run commands with `.venv\Scripts\python -m ...` (or activate the venv first and use `python -m ...`).
- There is currently **no tests directory** — Task 1 creates it.
- The repo has unrelated uncommitted changes in the working tree (`bot.py`, `config.py`, `README.md`, `.env.example`, `kahoot/live.py`, plus untracked `dashboard.py`, `START.md`). Those uncommitted edits ARE the current working code — build on top of them, and `git add` only the files each task names (plus `dashboard.py` in Task 2, since `frames.py` imports it and it must finally get committed).

---

### Task 1: Dependencies and test scaffolding

**Files:**
- Modify: `requirements.txt`
- Create: `pytest.ini`
- Create: `tests/__init__.py` (empty file, makes imports predictable)

- [ ] **Step 1: Update requirements.txt**

Replace the whole file with:

```text
aiohttp>=3.9
websockets>=12.0
python-dotenv>=1.0
playwright>=1.40

# Dev / test
pytest>=8.0
pytest-asyncio>=0.23

# Note: private-quiz token decoding shells out to Node.js (must be on PATH).
# js2py is NOT used — it is broken on Python 3.12+.
```

- [ ] **Step 2: Create pytest.ini**

```ini
[pytest]
asyncio_mode = auto
testpaths = tests
```

- [ ] **Step 3: Create empty `tests/__init__.py`**

- [ ] **Step 4: Install dependencies and Chromium**

Run:
```
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
```
Expected: pip succeeds; playwright downloads Chromium (~150–300 MB, one-time).

- [ ] **Step 5: Verify pytest runs (collects nothing yet)**

Run: `.venv\Scripts\python -m pytest`
Expected: `no tests ran` (exit code 5 is fine at this point).

- [ ] **Step 6: Commit**

```bash
git add requirements.txt pytest.ini tests/__init__.py
git commit -m "chore: add playwright + pytest deps and test scaffolding"
```

---

### Task 2: Extract shared frame logic into `kahoot/frames.py`

`live.py` and the new browser player must parse CometD frames identically. Move (don't copy) `_extract_content`, `_format_results`, `_record`, and the frame-ID constants out of `kahoot/live.py` into a new `kahoot/frames.py`, then make `live.py` import them.

**Files:**
- Create: `kahoot/frames.py`
- Modify: `kahoot/live.py`
- Create: `tests/test_frames.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_frames.py`:

```python
"""Unit tests for the shared CometD frame helpers (kahoot/frames.py)."""

import json

from kahoot.frames import (
    QUESTION_LIVE_ID,
    GAME_OVER_ID,
    ANSWER_MESSAGE_ID,
    CHOICE_TYPES,
    TEXT_TYPES,
    extract_content,
    format_results,
)


def test_frame_ids_match_kahoot_protocol():
    assert QUESTION_LIVE_ID == 2
    assert GAME_OVER_ID == 13
    assert ANSWER_MESSAGE_ID == 45
    assert "quiz" in CHOICE_TYPES and "multiple_select_quiz" in CHOICE_TYPES
    assert "open_ended" in TEXT_TYPES and "word_cloud" in TEXT_TYPES


def test_extract_content_parses_json_string():
    data = {"content": json.dumps({"type": "quiz", "title": "Capital of France?"})}
    assert extract_content(data) == {"type": "quiz", "title": "Capital of France?"}


def test_extract_content_passes_dict_through():
    data = {"content": {"rank": 1}}
    assert extract_content(data) == {"rank": 1}


def test_extract_content_rejects_missing_bad_or_non_dict():
    assert extract_content({}) is None
    assert extract_content({"content": "{not json"}) is None
    assert extract_content({"content": "[1, 2]"}) is None


def test_format_results_full():
    out = format_results({
        "quizTitle": "Geo Quiz", "rank": 2, "totalScore": 900,
        "correctCount": 5, "incorrectCount": 1,
    })
    assert "Geo Quiz" in out
    assert "Rank: 2" in out
    assert "Score: 900" in out
    assert "✅ 5" in out and "❌ 1" in out


def test_format_results_empty_dict_is_just_game_over():
    assert format_results({}) == "🏁 <b>Game over</b>"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/test_frames.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'kahoot.frames'`

- [ ] **Step 3: Create `kahoot/frames.py`**

The function bodies are **moved verbatim** from `kahoot/live.py` (drop the leading underscores):

```python
"""Shared Kahoot CometD frame helpers.

Both players parse the same protocol: kahoot/live.py reads frames from its own
raw WebSocket; kahoot/browser_player.py sniffs the identical frames from the
page's socket. The parsing, result formatting, and dashboard recording live
here so the two can never drift apart.
"""

import json

from dashboard import GAME

ANSWER_MESSAGE_ID = 45   # controller message id for submitting an answer
QUESTION_LIVE_ID = 2     # data.id of the answerable question frame
GAME_OVER_ID = 13        # data.id of the podium/game-over frame
# Question types we can answer with a choice index (single or multi).
CHOICE_TYPES = {"quiz", "multiple_select_quiz"}
# Question types answered with free text.
TEXT_TYPES = {"open_ended", "word_cloud"}


def extract_content(data: dict) -> dict | None:
    content_raw = data.get("content", None)
    if content_raw is None:
        return None
    try:
        content = json.loads(content_raw) if isinstance(content_raw, str) else content_raw
    except (ValueError, TypeError):
        return None
    return content if isinstance(content, dict) else None


def format_results(c: dict) -> str:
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


def record_question(q_num, qtxt, qtype, choices, picked, answer_text, submitted, note) -> None:
    """Push one question's outcome to the web dashboard. Never raises."""
    try:
        GAME.add_question({
            "n": q_num,
            "text": qtxt,
            "type": qtype,
            "choices": list(choices),
            "picked": list(picked),
            "answer_text": answer_text,
            "submitted": bool(submitted),
            "note": note,
        })
    except Exception as e:  # noqa: BLE001
        print(f"[Dashboard record error] {e}")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/test_frames.py -v`
Expected: all 6 PASS

- [ ] **Step 5: Refactor `kahoot/live.py` to import the shared helpers**

In `kahoot/live.py`:

1. Replace the import block addition — after `from dashboard import GAME` add:

```python
from kahoot.frames import (
    ANSWER_MESSAGE_ID as _ANSWER_MESSAGE_ID,
    QUESTION_LIVE_ID as _QUESTION_LIVE_ID,
    GAME_OVER_ID as _GAME_OVER_ID,
    CHOICE_TYPES as _CHOICE_TYPES,
    TEXT_TYPES as _TEXT_TYPES,
    extract_content as _extract_content,
    format_results as _format_results,
    record_question as _record,
)
```

(Aliasing to the old private names means **no other line in live.py changes**.)

2. Delete from `live.py`: the constant definitions (`_ANSWER_MESSAGE_ID = 45` through `_TEXT_TYPES = {...}`), and the functions `_record(...)`, `_extract_content(...)`, `_format_results(...)` — their bodies now live in `frames.py`.

- [ ] **Step 6: Verify live.py still imports and tests still pass**

Run:
```
.venv\Scripts\python -c "import kahoot.live; print('ok')"
.venv\Scripts\python -m pytest -v
```
Expected: `ok`, all tests PASS

- [ ] **Step 7: Commit**

```bash
git add kahoot/frames.py kahoot/live.py tests/test_frames.py dashboard.py
git commit -m "refactor: extract shared CometD frame helpers into kahoot/frames.py"
```

(`dashboard.py` was untracked; `frames.py` imports it, so it gets committed here.)

---

### Task 3: `TelegramClient.send_photo`

**Files:**
- Modify: `telegram_client.py`
- Create: `tests/test_telegram_client.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_telegram_client.py`:

```python
"""send_photo must POST multipart/form-data to /sendPhoto with the PNG bytes."""

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from telegram_client import TelegramClient


async def test_send_photo_posts_multipart():
    received = {}

    async def handler(request: web.Request) -> web.Response:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "photo":
                received["photo"] = await part.read()
                received["filename"] = part.filename
            else:
                received[part.name] = (await part.read()).decode()
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_post("/botTOKEN/sendPhoto", handler)
    server = TestServer(app)
    await server.start_server()
    try:
        async with aiohttp.ClientSession() as session:
            tg = TelegramClient(
                "TOKEN", session, chat_id="42",
                api_base=f"http://{server.host}:{server.port}",
            )
            await tg.send_photo(b"\x89PNG-fake-bytes", caption="hello <b>world</b>")
    finally:
        await server.close()

    assert received["photo"] == b"\x89PNG-fake-bytes"
    assert received["filename"] == "result.png"
    assert received["chat_id"] == "42"
    assert received["caption"] == "hello <b>world</b>"
    assert received["parse_mode"] == "HTML"


async def test_send_photo_without_target_chat_is_a_noop():
    async with aiohttp.ClientSession() as session:
        tg = TelegramClient("TOKEN", session, chat_id=None)
        # Must simply return without raising (no chat to send to).
        await tg.send_photo(b"png")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv\Scripts\python -m pytest tests/test_telegram_client.py -v`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'api_base'`

- [ ] **Step 3: Implement `api_base` and `send_photo` in `telegram_client.py`**

Replace `__init__` with:

```python
    def __init__(
        self,
        token: str,
        session: aiohttp.ClientSession,
        chat_id: str | None = None,
        api_base: str = "https://api.telegram.org",
    ):
        self._base = f"{api_base}/bot{token}"
        self._session = session
        # Default chat for outgoing messages and (if set) the only allowed sender.
        self._chat_id = chat_id
        self._offset = 0
```

Add after the existing `send` method:

```python
    async def send_photo(
        self, photo: bytes, caption: str = "", chat_id: str | None = None
    ) -> None:
        """Send a PNG photo. Never raises — a failed send must not break a solve."""
        target = chat_id or self._chat_id
        if not target:
            return
        for attempt in range(2):
            # FormData is single-use; rebuild it for the retry.
            form = aiohttp.FormData()
            form.add_field("chat_id", target)
            if caption:
                form.add_field("caption", caption)
                form.add_field("parse_mode", "HTML")
            form.add_field("photo", photo, filename="result.png", content_type="image/png")
            try:
                async with self._session.post(
                    f"{self._base}/sendPhoto",
                    data=form,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as r:
                    if r.status == 200:
                        return
            except Exception as e:  # noqa: BLE001
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                print(f"[Telegram photo error] {e}")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/test_telegram_client.py -v`
Expected: 2 PASS

- [ ] **Step 5: Commit**

```bash
git add telegram_client.py tests/test_telegram_client.py
git commit -m "feat: TelegramClient.send_photo (multipart sendPhoto) + injectable api_base"
```

---

### Task 4: `PLAYER_MODE` config and `BrowserUnavailableError`

**Files:**
- Modify: `config.py`
- Modify: `errors.py`
- Modify: `.env.example`

- [ ] **Step 1: Add `player_mode` to the Config dataclass** (`config.py`, after `on_busy`)

```python
    player_mode: str  # "browser" (play in Chromium, screenshot result) | "websocket"
```

- [ ] **Step 2: Parse and validate it in `load_config()`** (next to the `on_busy` validation)

```python
    player_mode = (os.getenv("PLAYER_MODE") or "browser").strip().lower()
    if player_mode not in ("browser", "websocket"):
        player_mode = "browser"
```

and pass `player_mode=player_mode,` in the `Config(...)` constructor call (after `on_busy=on_busy,`).

- [ ] **Step 3: Add the error type to `errors.py`** (after `SessionError`)

```python
class BrowserUnavailableError(KahootBotError):
    """The Playwright browser could not start or join — caller may fall back
    to the raw-WebSocket player."""
```

- [ ] **Step 4: Document in `.env.example`** (add to the Behavior section, after `ON_BUSY`)

```text
# browser  = play private quizzes in headless Chromium and send a screenshot
#            of the REAL kahoot.it result page to Telegram (needs:
#            pip install playwright && playwright install chromium)
# websocket = old lightweight mode, no result screenshot
PLAYER_MODE=browser
```

- [ ] **Step 5: Verify config loads**

Run: `.venv\Scripts\python -c "import config; print('ok')"`
Expected: `ok` (note: `load_config()` itself needs real env vars; importing is enough here, full behaviour is exercised at runtime in Task 7).

- [ ] **Step 6: Commit**

```bash
git add config.py errors.py .env.example
git commit -m "feat: PLAYER_MODE config (browser|websocket) + BrowserUnavailableError"
```

---

### Task 5: The browser player — `kahoot/browser_player.py`

The core module. Pure-logic parts (`_parse_frames`) are unit-tested; Playwright interaction is covered by the manual E2E in Task 8 (Kahoot's DOM cannot be tested offline).

**Files:**
- Create: `kahoot/browser_player.py`
- Create: `tests/test_browser_player.py`

- [ ] **Step 1: Write the failing tests for the pure frame-payload parser**

Create `tests/test_browser_player.py`:

```python
"""Unit tests for the pure parsing helpers of the browser player.

Playwright/DOM interaction is exercised manually (see plan Task 8) — Kahoot's
real page can't run in CI.
"""

import json

from kahoot.browser_player import _parse_frames


def test_parse_frames_str_payload():
    payload = json.dumps([{"channel": "/service/player", "data": {"id": 2}}])
    assert _parse_frames(payload) == [{"channel": "/service/player", "data": {"id": 2}}]


def test_parse_frames_bytes_payload():
    payload = json.dumps([{"channel": "/meta/connect"}]).encode()
    assert _parse_frames(payload) == [{"channel": "/meta/connect"}]


def test_parse_frames_dict_event_with_payload_key():
    # Some Playwright versions deliver {"payload": <str|bytes>} event objects.
    inner = json.dumps([{"channel": "/service/controller"}])
    assert _parse_frames({"payload": inner}) == [{"channel": "/service/controller"}]


def test_parse_frames_garbage_is_empty():
    assert _parse_frames("not json") == []
    assert _parse_frames("") == []
    assert _parse_frames(None) == []
    assert _parse_frames(json.dumps({"single": "dict, not list"})) == []
    assert _parse_frames(json.dumps(["string-element", 42])) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/test_browser_player.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'kahoot.browser_player'`

- [ ] **Step 3: Create `kahoot/browser_player.py`**

Full module:

```python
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
    "pin_input": "#game-input",
    "pin_submit": 'button[data-functional-selector="join-game-pin"]',
    "nickname_input": "#nickname",
    "nickname_submit": 'button[data-functional-selector="join-button-username"]',
    "answer": 'button[data-functional-selector="answer-{i}"]',
    "multi_submit": 'button[data-functional-selector="multi-select-submit-button"]',
    "text_input": 'input[data-functional-selector="text-answer-input"]',
    "text_submit": 'button[data-functional-selector="text-answer-submit-button"]',
}

_CLICK_TIMEOUT_MS = 4000
_JOIN_TIMEOUT_MS = 20000
_PODIUM_SETTLE_SECONDS = 3.0  # let the rank animation finish before the shot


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

        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        frames: asyncio.Queue = asyncio.Queue()
        page.on("websocket", lambda ws: _tap_socket(ws, frames))

        await _join(page, pin, cfg.bot_name)
        await _game_loop(page, frames, session, cfg, telegram, chat_id, stop_event)
    finally:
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
                await _finish(page, telegram, chat_id, {}, state)
            break
        for msg in _parse_frames(payload):
            await _process(page, session, cfg, telegram, chat_id, msg, state)


async def _process(page, session, cfg, telegram, chat_id, msg, state) -> None:
    channel = msg.get("channel", "")
    data = msg.get("data", {}) if isinstance(msg.get("data"), dict) else {}

    # Login result (same frame contract as kahoot/live.py).
    if channel == "/service/controller" and data.get("type") == "loginResponse":
        err = data.get("error")
        if not err:
            if not state["joined"]:
                state["joined"] = True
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
            await _finish(page, telegram, chat_id, extract_content(data) or {}, state)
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


async def _finish(page, telegram, chat_id, results: dict, state) -> None:
    """Send the text summary, then the screenshot of the REAL result page."""
    GAME.set_results(results)
    await telegram.send(format_results(results), chat_id)
    try:
        await asyncio.sleep(_PODIUM_SETTLE_SECONDS)
        shot = await page.screenshot(type="png")
        await telegram.send_photo(
            shot, caption=f"📸 Result page — <b>{state['name']}</b>", chat_id=chat_id
        )
    except Exception as e:  # noqa: BLE001
        await telegram.send(f"⚠️ Could not capture the result page: {e}", chat_id)
```

- [ ] **Step 4: Run the tests**

Run: `.venv\Scripts\python -m pytest tests/test_browser_player.py -v`
Expected: 4 PASS

- [ ] **Step 5: Verify the module imports cleanly**

Run: `.venv\Scripts\python -c "import kahoot.browser_player; print('ok')"`
Expected: `ok`

- [ ] **Step 6: Commit**

```bash
git add kahoot/browser_player.py tests/test_browser_player.py
git commit -m "feat: browser player — Playwright joins kahoot.it, clicks answers, screenshots result page"
```

---

### Task 6: Dispatch in `bot.py` with WebSocket fallback

**Files:**
- Modify: `bot.py`

- [ ] **Step 1: Add imports** (top of `bot.py`, with the other project imports)

```python
from kahoot.browser_player import play as play_in_browser
from errors import GameNotFoundError, BrowserUnavailableError
```

(Replace the existing `from errors import GameNotFoundError` line.)

- [ ] **Step 2: Replace the tail of `Bot._solve`**

Current code (bot.py:130-137):

```python
        try:
            await listen(
                self._session, self._cfg, self._telegram, pin, token, chat_id, stop_event
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            await self._telegram.send(f"❌ Live game error: {e}", chat_id)
```

New code:

```python
        try:
            if self._cfg.player_mode == "browser":
                try:
                    # The browser does its own join — the reserved token is unused.
                    await play_in_browser(
                        self._session, self._cfg, self._telegram, pin, chat_id, stop_event
                    )
                    return
                except BrowserUnavailableError as e:
                    await self._telegram.send(
                        f"⚠️ Browser mode unavailable ({e}) — falling back to "
                        f"WebSocket mode (no screenshot).",
                        chat_id,
                    )
            await listen(
                self._session, self._cfg, self._telegram, pin, token, chat_id, stop_event
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            await self._telegram.send(f"❌ Live game error: {e}", chat_id)
```

- [ ] **Step 3: Verify everything imports and the suite passes**

Run:
```
.venv\Scripts\python -c "import bot; print('ok')"
.venv\Scripts\python -m pytest -v
```
Expected: `ok`, all tests PASS

- [ ] **Step 4: Commit**

```bash
git add bot.py
git commit -m "feat: dispatch private quizzes to browser player with WebSocket fallback"
```

---

### Task 7: README documentation

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add `PLAYER_MODE` to the configuration table** (after the `AUTO_SUBMIT` row)

```markdown
| `PLAYER_MODE` | `browser` (default) plays private quizzes in headless Chromium and sends a **screenshot of the real kahoot.it result page** to Telegram; `websocket` is the old lightweight mode (no screenshot, works on Termux). |
```

- [ ] **Step 2: Update the Setup section** — after the `pip install -r requirements.txt` line add:

```markdown
playwright install chromium   # one-time, for the default browser player mode
```

- [ ] **Step 3: Replace the "Watching the bot's session in a browser" section's first paragraph** with one that mentions both features:

```markdown
Two ways to see what the bot sees:

1. **Result-page photo (default):** with `PLAYER_MODE=browser` the bot plays
   inside headless Chromium and, when the game ends, sends a screenshot of the
   **real kahoot.it podium/result page** to your Telegram chat.
2. **Live dashboard:** the bot also serves a local web page showing join
   status, every question with the bot's pick, and the final result — updating
   live. On startup it prints:
```

(Keep the rest of the section — the URL example and `DASHBOARD_HOST` note — unchanged.)

- [ ] **Step 4: Update the Layout section** — add these lines to the file tree:

```text
kahoot/frames.py    shared CometD frame parsing/formatting (both players)
kahoot/browser_player.py  browser player: Playwright join/click/screenshot
dashboard.py        local live web view of the bot's session
```

- [ ] **Step 5: Note the Termux limitation in Hosting** — add to the Hosting section:

```markdown
- Browser mode needs a real OS (PC/VPS). On Termux set `PLAYER_MODE=websocket`.
```

- [ ] **Step 6: Commit**

```bash
git add README.md
git commit -m "docs: document browser player mode and result-page screenshot"
```

---

### Task 8: Manual end-to-end verification

No files — this validates against the real kahoot.it (the DOM can't be tested offline). Needs a `.env` with real tokens and `AUTO_SUBMIT=true` to see clicks land.

- [ ] **Step 1: Start the bot**

Run: `.venv\Scripts\python bot.py`
Expected: `Bot running. Long-polling Telegram...` and the dashboard URL line.

- [ ] **Step 2: Host a test kahoot**

On kahoot.com (free account), host any public kahoot in **classic mode**; note the PIN. Use a quiz with at least: one normal quiz question, and ideally one multi-select and one open-ended question.

- [ ] **Step 3: Send the PIN to the bot on Telegram and verify, in order:**

1. "🔒 Private quiz — joining in a browser as ..." message arrives.
2. The bot's name appears in the **host's lobby** (proves the real join worked).
3. Start the game. Per question: the Telegram message shows the picked answer, and the host screen shows the bot answered (proves the click landed).
4. Finish the game. Verify the "🏁 Game over" text summary arrives **and then the 📸 photo of the real Kahoot result page**, showing the bot's actual rank/score.
5. Check the dashboard (`http://localhost:8080`) also shows the questions and final results.

- [ ] **Step 4: Verify the fallback path**

Temporarily set `PLAYER_MODE=websocket` in `.env`, restart, play one quick game — confirm the old behaviour (text answers, no screenshot) still works. Restore `PLAYER_MODE=browser`.

- [ ] **Step 5: Verify /stop mid-game**

Start a game, send `/stop` mid-question — the bot must reply "🛑 Stopped the running game." and the Chromium process must exit (check Task Manager: no orphaned `chrome.exe` headless processes).

- [ ] **Step 6: Record any selector fixes**

If any click failed because Kahoot's DOM differs from the SELECTORS table, fix the selector in `kahoot/browser_player.py` (one place), re-test, and commit:

```bash
git add kahoot/browser_player.py
git commit -m "fix: update kahoot.it DOM selectors"
```
