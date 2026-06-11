# Browser Player Mode — Real Kahoot Result-Page Screenshot

**Date:** 2026-06-11
**Status:** Approved by user (Option C — real kahoot.it page required)

## Goal

After a live (private) game ends, the user receives a **photo of the real
kahoot.it result/podium page, as the bot saw it**, in the Telegram chat.

A raw-WebSocket player has no browser page to screenshot, and Kahoot sessions
cannot be opened in a browser after the fact (the session is bound to the
joining client; a browser visit would join as a second player, and after game
over there is nothing to reconnect to). Therefore the bot itself must play
through a real browser.

## Decision

Add a **browser player mode**: the bot plays private quizzes inside headless
Chromium driven by Playwright. The existing WebSocket player stays as a
fallback. Public quizzes are unaffected (no game is ever joined).

## Architecture

```
bot.py ──(private quiz)──> kahoot/browser_player.py   PLAYER_MODE=browser (default)
                       └──> kahoot/live.py             PLAYER_MODE=websocket, or
                                                       fallback if browser join fails
```

New/changed components:

| Component | Change |
|---|---|
| `kahoot/browser_player.py` | NEW — Playwright player: join, sniff, click, screenshot |
| `telegram_client.py` | NEW method `send_photo(bytes, caption, chat_id)` via `sendPhoto` multipart |
| `config.py` | NEW `player_mode: str` (`browser`/`websocket`, default `browser`) |
| `bot.py` | `_solve()` dispatches on `cfg.player_mode`; falls back to `listen()` on browser join failure |
| `.env.example`, `README.md` | document `PLAYER_MODE` and Playwright setup |
| `requirements.txt` | add `playwright` |

`kahoot/live.py` is not modified (except any shared helpers it exports).

## Browser player flow

1. **Launch** — `async_playwright`, Chromium, `headless=True`. Launched per
   game, closed in a `finally` (no browser left running between games).
2. **Join** — open `https://kahoot.it`, fill the PIN input
   (`#game-input` / `data-functional-selector="game-pin-input"`), submit, fill
   the nickname input, submit. The page performs Kahoot's own
   reserve/challenge handshake natively. Duplicate-name errors are detected
   from the page and retried with `Name2`, `Name3`, … (max 8, mirroring
   live.py).
3. **Read questions via WebSocket sniffing** — `page.on("websocket")` +
   `ws.on("framereceived")` gives the same CometD frames `live.py` parses.
   Reuse the existing frame logic (extract `data.id == 2` question frames,
   `data.id == 13` game-over frame, parse `content` JSON). No DOM scraping
   for question data. The sniffer only **reads**; it never injects frames.
4. **Solve** — unchanged: `solver.solve()` / `solver.solve_open()` with the
   configured OpenRouter model. Telegram per-question messages and dashboard
   `GAME.add_question()` updates stay identical to live.py behaviour.
5. **Answer by clicking** — `AUTO_SUBMIT=true` clicks the real UI:
   - choice questions: click `[data-functional-selector="answer-N"]`
   - multi-select: click each chosen answer, then the submit button
   - open/word-cloud: fill `[data-functional-selector="text-answer-input"]`
     and submit
   Clicks are best-effort: a missed selector reports a warning to Telegram
   and never crashes the game loop. With `AUTO_SUBMIT=false` the bot only
   reports answers (it will appear idle in-game, same as today).
6. **Game over → screenshot** — on the game-over frame (or when the podium
   appears in the DOM, whichever first), wait ~3 s for the rank animation to
   settle, then `page.screenshot()` and `telegram.send_photo()` with a
   caption containing the same rank/score summary text as today. Dashboard
   `GAME.set_results()` still fires.
7. **Cleanup** — close the browser. `/stop` (stop_event) closes it too.

## Error handling

- **Playwright not installed / browser missing** — caught at launch; the bot
  tells the user the one-time setup commands and **falls back to the
  WebSocket player** for that game.
- **Join failure** (selector not found, page error) — reported to Telegram,
  fall back to WebSocket player.
- **Mid-game browser crash** — reported to Telegram; no browser reconnect
  (Kahoot's own page reconnect is unreliable to automate). The game is lost,
  matching the WS player's behaviour after max reconnects.
- **Screenshot failure** — caught; the text summary still goes out, so the
  user never loses the result entirely.
- All click/screenshot helpers are wrapped so no exception escapes the
  listen loop (same crash-proofing discipline as live.py).

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `PLAYER_MODE` | `browser` | `browser` = play in headless Chromium and screenshot the real result page; `websocket` = old lightweight mode (no screenshot) |

Setup (one-time, PC/VPS):

```bash
pip install playwright
playwright install chromium
```

## Testing

- Unit-test the frame-parsing reuse (question/game-over extraction) with
  recorded CometD frames — no browser needed.
- Unit-test `send_photo` request shape against a stubbed Telegram API.
- Manual end-to-end: host a test kahoot, send PIN, verify join, clicked
  answers register on the host screen, and the podium photo arrives in
  Telegram. (Kahoot's DOM cannot be meaningfully tested offline; selectors
  are centralised in one module-level table in `browser_player.py` so a UI
  change is a one-place fix.)

## Known risks (accepted)

- Kahoot UI selectors change over time → clicking breaks until the selector
  table is updated. Mitigated by centralised selectors + WS fallback.
- Headless detection: kahoot.it currently works headless; if that changes,
  run headed under a virtual display (`xvfb-run`) on the VPS.
- Chromium adds ~300 MB disk and ~150 MB RAM per game on the VPS.

## Out of scope

- Screenshots of between-question scoreboards (only the final result page).
- Browser reconnect mid-game.
- Termux/phone support for browser mode (WS mode still works there).
