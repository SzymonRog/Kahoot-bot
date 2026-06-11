#!/usr/bin/env python3
"""Kahoot Answer Bot — Telegram-driven entry point.

DM a game PIN to the bot. If the quiz is public it replies with all answers
instantly; if private it joins the live game and reports the model's suggested
answer per question (optionally auto-submitting).

Run:  python bot.py
Config: copy .env.example to .env and fill it in.
"""

import asyncio
import html
import socket
import webbrowser
from dataclasses import replace

import aiohttp

from config import load_config, update_env, Config
from telegram_client import TelegramClient
from kahoot.session import get_session
from kahoot.visibility import check, format_answers
from kahoot.live import listen
from kahoot.browser_player import play as play_in_browser, take_screenshot
from errors import GameNotFoundError, BrowserUnavailableError
from dashboard import GAME, start_dashboard


class Bot:
    def __init__(self, cfg: Config, session: aiohttp.ClientSession, telegram: TelegramClient):
        self._cfg = cfg
        self._session = session
        self._telegram = telegram
        self._active: tuple[asyncio.Task, asyncio.Event] | None = None

    # ── PIN dispatch ──────────────────────────────────────
    async def handle_message(self, chat_id: str, text: str) -> None:
        if not self._telegram.is_allowed(chat_id):
            return

        text = text.strip()
        if text.startswith("/"):
            await self._handle_command(chat_id, text)
            return

        pin = text
        if not pin.isdigit():
            await self._telegram.send(
                "⚠️ Send a numeric PIN, or /help for commands.", chat_id
            )
            return

        if self._active and not self._active[0].done():
            if self._cfg.on_busy == "replace":
                await self._telegram.send("♻️ Replacing the running game...", chat_id)
                await self._cancel_active()
            else:
                await self._telegram.send(
                    "⏳ A game is already running. Wait for it to finish.", chat_id
                )
                return

        stop_event = asyncio.Event()
        task = asyncio.create_task(self._solve(chat_id, pin, stop_event))
        self._active = (task, stop_event)

    # ── Commands ──────────────────────────────────────────
    async def _handle_command(self, chat_id: str, text: str) -> None:
        parts = text.split()
        cmd = parts[0].lower()
        arg = text[len(parts[0]):].strip()  # everything after the command verb

        if cmd == "/stop":
            if self._active and not self._active[0].done():
                await self._cancel_active()
                await self._telegram.send("🛑 Stopped the running game.", chat_id)
            else:
                await self._telegram.send("Nothing is running.", chat_id)
        elif cmd == "/screenshot":
            shot = await take_screenshot()
            if shot:
                png, name = shot
                await self._telegram.send_photo(
                    png, caption=f"📸 Live view — <b>{name}</b>", chat_id=chat_id
                )
            else:
                await self._telegram.send(
                    "⚠️ No browser game view to capture right now.", chat_id
                )
        elif cmd == "/status":
            running = self._active is not None and not self._active[0].done()
            await self._telegram.send(
                "🟢 A game is running." if running else "⚪ Idle — send a PIN.", chat_id
            )
        elif cmd in self._SETTINGS:
            await self._handle_setting(chat_id, cmd, arg)
        elif cmd == "/settings":
            await self._telegram.send(self._settings_summary(), chat_id)
        elif cmd in ("/help", "/start"):
            await self._telegram.send(self._help_text(), chat_id)
        else:
            await self._telegram.send("Unknown command. /help for options.", chat_id)

    # Command → (Config field, .env key, parser). The parser turns the raw
    # argument string into a (value, display) pair, or raises ValueError with
    # a usage hint. New game settings take effect on the next game.
    _SETTINGS = {
        "/username": ("bot_name", "BOT_NAME", "_p_name"),
        "/autosubmit": ("auto_submit", "AUTO_SUBMIT", "_p_bool"),
        "/mode": ("player_mode", "PLAYER_MODE", "_p_mode"),
        "/viewport": ("browser_viewport", "BROWSER_VIEWPORT", "_p_viewport"),
        "/delay": ("screenshot_delay", "SCREENSHOT_DELAY_SECONDS", "_p_seconds"),
        "/linger": ("screenshot_linger", "SCREENSHOT_LINGER_SECONDS", "_p_seconds"),
        "/onbusy": ("on_busy", "ON_BUSY", "_p_onbusy"),
        "/model": ("model", "OPENROUTER_MODEL", "_p_name"),
    }

    async def _handle_setting(self, chat_id: str, cmd: str, arg: str) -> None:
        field, env_key, parser_name = self._SETTINGS[cmd]
        if not arg:
            await self._telegram.send(
                f"Usage: {cmd} &lt;value&gt;\nCurrent {env_key} = "
                f"<b>{html.escape(self._display(field))}</b>",
                chat_id,
            )
            return
        try:
            value, display = getattr(self, parser_name)(arg)
        except ValueError as e:
            await self._telegram.send(f"⚠️ {e}", chat_id)
            return
        self._cfg = replace(self._cfg, **{field: value})
        update_env(env_key, display)
        await self._telegram.send(
            f"✅ {env_key} = <b>{html.escape(display)}</b> (applies to the next game)",
            chat_id,
        )

    # ── argument parsers: return (typed_value, env_display) ──
    @staticmethod
    def _p_name(arg: str):
        return arg, arg

    @staticmethod
    def _p_bool(arg: str):
        v = arg.lower()
        if v in ("on", "true", "yes", "1"):
            return True, "true"
        if v in ("off", "false", "no", "0"):
            return False, "false"
        raise ValueError("Use on or off.")

    @staticmethod
    def _p_mode(arg: str):
        v = arg.lower()
        if v not in ("browser", "websocket"):
            raise ValueError("Use browser or websocket.")
        return v, v

    @staticmethod
    def _p_viewport(arg: str):
        v = arg.lower()
        if v not in ("mobile", "desktop"):
            raise ValueError("Use mobile or desktop.")
        return v, v

    @staticmethod
    def _p_onbusy(arg: str):
        v = arg.lower()
        if v not in ("reject", "replace"):
            raise ValueError("Use reject or replace.")
        return v, v

    @staticmethod
    def _p_seconds(arg: str):
        try:
            f = float(arg)
        except ValueError:
            raise ValueError("Give a number of seconds, e.g. 7 or 10.5.")
        if f < 0:
            raise ValueError("Seconds can't be negative.")
        display = str(int(f)) if f.is_integer() else str(f)
        return f, display

    def _display(self, field: str) -> str:
        val = getattr(self._cfg, field)
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, float):
            return str(int(val)) if val.is_integer() else str(val)
        return str(val)

    def _settings_summary(self) -> str:
        lines = ["<b>Current settings</b>"]
        for cmd, (field, env_key, _parser) in self._SETTINGS.items():
            lines.append(f"• {cmd} — {html.escape(self._display(field))}")
        return "\n".join(lines)

    @staticmethod
    def _help_text() -> str:
        return (
            "<b>Kahoot bot</b>\n"
            "• Send a numeric <b>PIN</b> to solve a game.\n"
            "• /stop — stop the current game.\n"
            "• /screenshot — photo of the bot's current browser view.\n"
            "• /status — is a game running?\n"
            "• /settings — show current settings.\n"
            "\n<b>Change settings</b> (saved to .env, used next game):\n"
            "• /username &lt;name&gt; — player name.\n"
            "• /autosubmit on|off — submit answers automatically.\n"
            "• /mode browser|websocket — player mode.\n"
            "• /viewport mobile|desktop — browser/screenshot shape.\n"
            "• /delay &lt;seconds&gt; — wait before the result screenshot.\n"
            "• /linger &lt;seconds&gt; — keep browser open after game over.\n"
            "• /onbusy reject|replace — behavior when a PIN arrives mid-game.\n"
            "• /model &lt;id&gt; — OpenRouter model id.\n"
            "• /help — this message."
        )

    async def _cancel_active(self) -> None:
        if not self._active:
            return
        task, stop_event = self._active
        stop_event.set()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        self._active = None

    # ── Solve one PIN ─────────────────────────────────────
    async def _solve(self, chat_id: str, pin: str, stop_event: asyncio.Event) -> None:
        GAME.start_game(pin, self._cfg.bot_name)
        await self._telegram.send(f"🔍 Checking game PIN <b>{pin}</b>...", chat_id)
        try:
            token, uuid = await get_session(self._session, pin)
        except GameNotFoundError as e:
            GAME.set_status("error", str(e))
            await self._telegram.send(f"❌ {e}", chat_id)
            return
        except Exception as e:  # noqa: BLE001
            GAME.set_status("error", f"Could not reserve session: {e}")
            await self._telegram.send(f"❌ Could not reserve session: {e}", chat_id)
            return

        have_answers, questions = await check(self._session, uuid)

        if have_answers and questions:
            GAME.set_public_answers(questions)
            await self._telegram.send(format_answers(questions), chat_id)
            return

        if not token:
            GAME.set_status("error", "Private quiz but no session token — cannot join.")
            await self._telegram.send(
                "⚠️ Private quiz but no session token — cannot join.", chat_id
            )
            return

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

    # ── Main loop ─────────────────────────────────────────
    async def run(self) -> None:
        print("Bot running. Long-polling Telegram...")
        while True:
            updates = await self._telegram.get_updates()
            for chat_id, text in updates:
                await self.handle_message(chat_id, text)


async def _prewarm(session: aiohttp.ClientSession) -> None:
    """Open TLS/DNS to the hosts we'll hit, so the first real call is warm.

    Prints one line per host so a hosting platform's boot log shows immediately
    which upstream is unreachable.
    """
    async def _ping(url):
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)):
                print(f"[prewarm] {url} ok")
        except Exception as e:  # noqa: BLE001
            print(f"[prewarm] {url} FAILED: {type(e).__name__} {e}")

    await asyncio.gather(
        _ping("https://kahoot.it/"),
        _ping("https://openrouter.ai/"),
        _ping("https://api.telegram.org/"),
    )


async def main() -> None:
    cfg = load_config()
    # family=AF_INET: some container hosts advertise IPv6 but blackhole it,
    # which makes every request burn its whole timeout before IPv4 fallback.
    connector = aiohttp.TCPConnector(limit=20, ttl_dns_cache=300, family=socket.AF_INET)
    async with aiohttp.ClientSession(connector=connector) as session:
        telegram = TelegramClient(
            cfg.telegram_token, session, cfg.telegram_chat_id, api_base=cfg.telegram_api_base
        )
        await _prewarm(session)

        if cfg.dashboard_enabled:
            try:
                url = await start_dashboard(cfg.dashboard_host, cfg.dashboard_port)
                print(f"Dashboard: open {url} in your browser to watch the bot's session.")
                if cfg.dashboard_open:
                    webbrowser.open(url)
            except Exception as e:  # noqa: BLE001
                print(f"[Dashboard] could not start ({e}); continuing without it.")

        if cfg.telegram_chat_id:
            await telegram.send("🤖 Kahoot bot online. Send me a PIN.")
        bot = Bot(cfg, session, telegram)
        await bot.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopped.")
