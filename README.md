---
title: Kahoot Bot
emoji: 🎮
colorFrom: purple
colorTo: indigo
sdk: docker
app_port: 8080
pinned: false
---

# Kahoot Answer Bot

Telegram-driven Kahoot bot. DM a game PIN to your bot:

- **Public quiz** → replies with all correct answers instantly.
- **Private quiz** → joins the live game over WebSocket and reports a
  lightweight OpenRouter model's suggested answer per question (optionally
  auto-submits).

Commands: send a PIN to play, `/stop`, `/status`, `/screenshot` (photo of the
bot's current browser view, also available after game over), `/help`.

Change settings from Telegram (saved to `.env`, applied on the next game):
`/username <name>`, `/autosubmit on|off`, `/mode browser|websocket`,
`/viewport mobile|desktop`, `/delay <seconds>` (wait before the result
screenshot), `/linger <seconds>`, `/onbusy reject|replace`, `/model <id>`.
`/settings` shows the current values.

Built for **low latency** and **resilience** — one long-lived process that
survives an entire event without a restart. Uses Telegram long-polling, so it
needs no public URL or open ports: runs identically on a phone (Termux) or a
free always-on VPS.

## Setup

```bash
pip install -r requirements.txt
playwright install chromium   # one-time, for the default browser player mode
cp .env.example .env      # then fill it in
python bot.py
```

### Configuration (`.env`)

| Key | Meaning |
|---|---|
| `TELEGRAM_TOKEN` | Bot token from BotFather. **Rotate the leaked PoC token first.** |
| `TELEGRAM_CHAT_ID` | Optional. If set, only this chat may drive the bot, and startup/online pings go here. |
| `OPENROUTER_API_KEY` | From openrouter.ai. |
| `BOT_NAME` | Player name shown if joining a live game. |
| `OPENROUTER_MODEL` | Primary model id, e.g. `google/gemini-2.5-flash-lite`. |
| `OPENROUTER_FALLBACK_MODEL` | Optional. Tried only on timeout/error. |
| `MODEL_TIMEOUT_SECONDS` | Per-question model timeout (default 4). |
| `AUTO_SUBMIT` | `true` to submit answers automatically. Default `false` (report only). |
| `PLAYER_MODE` | `browser` (default) plays private quizzes in headless Chromium and sends a **screenshot of the real kahoot.it result page** to Telegram; `websocket` is the old lightweight mode (no screenshot, works on Termux). |
| `BROWSER_VIEWPORT` | `mobile` (default) renders kahoot.it's phone layout so the result screenshot is portrait/phone-shaped; `desktop` for a wide 1280×800 page. |
| `SCREENSHOT_DELAY_SECONDS` | Wait before the automatic game-over screenshot (default 7). Raise it if the photo catches a loading screen. |
| `SCREENSHOT_LINGER_SECONDS` | How long the browser stays open after game over (default 60) so `/screenshot` can re-capture the result page. |
| `WS_MAX_RECONNECTS` | Live socket reconnect attempts (default 5). |
| `ON_BUSY` | `reject` (default) or `replace` when a PIN arrives mid-game. |
| `DASHBOARD_ENABLED` | `true` (default) to serve the live web view. |
| `DASHBOARD_HOST` | Bind address (default `127.0.0.1`; use `0.0.0.0` for LAN/VPS). |
| `DASHBOARD_PORT` | Dashboard port (default `8080`). |
| `DASHBOARD_OPEN` | `true` to auto-open the dashboard in a browser on startup. |

## Watching the bot's session in a browser

Two ways to see what the bot sees:

1. **Result-page photo (default):** with `PLAYER_MODE=browser` the bot plays
   inside headless Chromium and, when the game ends, sends a screenshot of the
   **real kahoot.it podium/result page** to your Telegram chat.
2. **Live dashboard:** the bot also serves a local web page showing join
   status, every question with the bot's pick, and the final result — updating
   live. On startup it prints:

```
Dashboard: open http://localhost:8080 in your browser to watch the bot's session.
```

Open that URL while a game runs. To watch from another device on your network,
set `DASHBOARD_HOST=0.0.0.0` and browse to the host machine's IP.

## Hosting (free, always-on)

- **Recommended:** Oracle Cloud Always Free ARM VM. Won't sleep, keeps the live
  WebSocket alive.
- **Phone:** Termux — `pkg install python`, then the setup steps above. Keep the
  phone awake/charging during a game.
- Browser mode needs a real OS (PC/VPS). On Termux set `PLAYER_MODE=websocket`.

## Layout

```
bot.py              entry point: Telegram long-poll loop, PIN dispatch
config.py           .env loading + validation
telegram_client.py  send / long-poll (shared aiohttp session)
solver.py           OpenRouter call -> answer letter
kahoot/session.py   reserve session + decode token
kahoot/visibility.py public-quiz check + answer formatting
kahoot/live.py      live WebSocket join/listen + optional auto-submit
kahoot/frames.py    shared CometD frame parsing/formatting (both players)
kahoot/browser_player.py  browser player: Playwright join/click/screenshot
dashboard.py        local live web view of the bot's session
errors.py           shared error types
```

See `docs/superpowers/specs/2026-06-10-kahoot-bot-api-design.md` for the design.

## Notes

- Auto-submit uses Kahoot's CometD answer message format, which changes over
  time; it's best-effort and wrapped so it never breaks the listen loop. Default
  is report-only.
- The original single-file PoC is kept as `kahoot_bot.py` for reference.
