# Kahoot Answer Bot — Design Spec

**Date:** 2026-06-10
**Status:** Approved, implementing

## Goal

A Telegram-driven Kahoot answer bot. You DM a game PIN to a Telegram bot; it
reserves the Kahoot session and either:

- **Public quiz** → fetches all correct answers in one request and replies instantly.
- **Private quiz** → joins the live game over WebSocket, and per question asks a
  lightweight model via OpenRouter, reporting the suggested answer to Telegram
  (optionally auto-submitting).

Priorities: **low latency** and **robust error handling** — the process should
survive an entire event without a manual restart.

## Trigger / Output

- **Telegram long-polling** — the bot pulls updates from Telegram. No public URL,
  no open ports, works behind NAT. Identical behavior on a phone (Termux) or a
  free always-on VPS.
- Recommended host: **Oracle Cloud Always Free** (always-on ARM VM). Fallback:
  **Termux** on the Android phone.

## Architecture

Single long-lived `asyncio` process:

```
kahoot-bot/
├── bot.py              # entry point: Telegram long-poll loop, dispatch PINs
├── config.py           # loads .env (secrets + model IDs + flags), validates
├── telegram_client.py  # send messages, long-poll updates (shared aiohttp session)
├── kahoot/
│   ├── session.py      # reserve session, decode token
│   ├── visibility.py   # public-quiz check + fetch/format answers
│   └── live.py         # WebSocket join, listen, optional auto-submit
├── solver.py           # OpenRouter call: question+choices -> answer letter
└── errors.py           # shared error types + safe-wrap helpers
```

### Data flow

1. Telegram message arrives → validate it's a digit PIN.
2. `session.get_session(pin)` → `(token, quiz_uuid)`.
3. `visibility.check(uuid)`:
   - **Public** → `format_answers()` → one Telegram message → done.
   - **Private** → `live.listen(pin, token)` → per question → `solver.solve()`
     → report to Telegram (auto-submit if enabled).

### Concurrency

One active live game at a time. A new PIN arriving while a game is live is
handled by `ON_BUSY`: `reject` (default, reply "game already running") or
`replace` (cancel current, start new). Public lookups are instant and never
conflict.

## Latency tactics

- One **shared pooled `aiohttp.ClientSession`** for the whole process (no
  per-request TLS handshake).
- **Pre-warm** the session on startup.
- Public path needs zero AI and zero WebSocket — fastest possible.
- Live path fires the OpenRouter call the instant a question arrives; Telegram
  sends are fire-and-forget and never block the WS loop.
- **Per-question model timeout** (`MODEL_TIMEOUT_SECONDS`, default 4s). On
  timeout, report "no answer in time" rather than hang.
- Optional **fallback model** only on error/timeout; happy path stays single-call.

## Error handling

Principle: one question failing never kills the game, and the bot always reports
on Telegram what happened.

| Failure | Behavior |
|---|---|
| Invalid PIN (non-digit) | Reject instantly, reply "PIN must be digits" |
| Game not found (reserve HTTP ≠ 200) | Reply "No game with PIN X", stop cleanly |
| Token decode fails | Reply warning; if private + no token, cannot join → report |
| Visibility check fails | Treat as private (fall through to live), don't crash |
| WebSocket drops mid-game | Auto-reconnect with backoff (`WS_MAX_RECONNECTS`), notify |
| OpenRouter error/timeout | Try fallback model → else report "no answer", continue |
| Telegram send fails | Retry briefly, log; never crashes the solve loop |
| Unexpected exception | Caught per task, reported to Telegram, process stays alive |

## Config & secrets

`.env` (git-ignored), with a committed `.env.example`:

```
TELEGRAM_TOKEN=
TELEGRAM_CHAT_ID=            # optional: lock bot to only this chat
OPENROUTER_API_KEY=
BOT_NAME=SzymonR
OPENROUTER_MODEL=google/gemini-2.5-flash-lite
OPENROUTER_FALLBACK_MODEL=
MODEL_TIMEOUT_SECONDS=4
AUTO_SUBMIT=false
WS_MAX_RECONNECTS=5
ON_BUSY=reject              # reject | replace
```

- Required secrets validated at startup; missing → clear exit, not a mid-game crash.
- Optional **chat lock**: if `TELEGRAM_CHAT_ID` set, ignore messages from anyone else.
- **Security note:** the original PoC had a real Telegram token hardcoded. Rotate
  it in BotFather before the event.

## Testing

- **Unit tests**: PIN validation, token decoding, public-answer formatting,
  model-response parsing (extract letter from messy output), config loading.
- **Mocked integration**: Kahoot session/visibility and OpenRouter calls with
  recorded fixtures.
- **Live WebSocket path**: kept thin; parsing/decision logic tested in isolation.
  Final check is a manual smoke test against a real public and private quiz.
