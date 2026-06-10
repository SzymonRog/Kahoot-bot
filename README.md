# Kahoot Answer Bot

Telegram-driven Kahoot bot. DM a game PIN to your bot:

- **Public quiz** → replies with all correct answers instantly.
- **Private quiz** → joins the live game over WebSocket and reports a
  lightweight OpenRouter model's suggested answer per question (optionally
  auto-submits).

Built for **low latency** and **resilience** — one long-lived process that
survives an entire event without a restart. Uses Telegram long-polling, so it
needs no public URL or open ports: runs identically on a phone (Termux) or a
free always-on VPS.

## Setup

```bash
pip install -r requirements.txt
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
| `WS_MAX_RECONNECTS` | Live socket reconnect attempts (default 5). |
| `ON_BUSY` | `reject` (default) or `replace` when a PIN arrives mid-game. |

## Hosting (free, always-on)

- **Recommended:** Oracle Cloud Always Free ARM VM. Won't sleep, keeps the live
  WebSocket alive.
- **Phone:** Termux — `pkg install python`, then the setup steps above. Keep the
  phone awake/charging during a game.

## Layout

```
bot.py              entry point: Telegram long-poll loop, PIN dispatch
config.py           .env loading + validation
telegram_client.py  send / long-poll (shared aiohttp session)
solver.py           OpenRouter call -> answer letter
kahoot/session.py   reserve session + decode token
kahoot/visibility.py public-quiz check + answer formatting
kahoot/live.py      live WebSocket join/listen + optional auto-submit
errors.py           shared error types
```

See `docs/superpowers/specs/2026-06-10-kahoot-bot-api-design.md` for the design.

## Notes

- Auto-submit uses Kahoot's CometD answer message format, which changes over
  time; it's best-effort and wrapped so it never breaks the listen loop. Default
  is report-only.
- The original single-file PoC is kept as `kahoot_bot.py` for reference.
