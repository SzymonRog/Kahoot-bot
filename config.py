"""Loads and validates configuration from environment / .env.

Required secrets are checked at startup so a missing key produces a clear exit
message instead of failing mid-game.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

_ENV_PATH = Path(__file__).with_name(".env")


def update_env(key: str, value: str, path: Path = _ENV_PATH) -> None:
    """Upsert ``KEY=value`` in the .env file, preserving other lines/comments.

    Lets the Telegram settings commands persist changes across restarts. A
    no-op if .env doesn't exist (the running process still uses the in-memory
    value); never raises — a failed write must not break the bot.
    """
    try:
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        prefix = f"{key}="
        for i, line in enumerate(lines):
            if line.lstrip().startswith(prefix):  # skip "# KEY=" comments
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        print(f"[update_env error] {e}")


@dataclass(frozen=True)
class Config:
    telegram_token: str
    telegram_chat_id: str | None  # None = accept any chat
    # Telegram Bot API base URL. Point at a relay (e.g. a Cloudflare Worker)
    # on hosts that block api.telegram.org, such as Hugging Face Spaces.
    telegram_api_base: str
    openrouter_api_key: str
    bot_name: str
    model: str
    fallback_model: str | None
    model_timeout: float
    auto_submit: bool
    ws_max_reconnects: int
    on_busy: str  # "reject" | "replace"
    player_mode: str  # "browser" (play in Chromium, screenshot result) | "websocket"
    browser_viewport: str  # "mobile" (phone-shaped page + screenshot) | "desktop"
    screenshot_delay: float   # seconds to wait at game over before the auto-screenshot
    screenshot_linger: float  # seconds to keep the browser open after game over (/screenshot)
    dashboard_enabled: bool
    dashboard_host: str
    dashboard_port: int
    dashboard_open: bool  # auto-open the dashboard in a browser on startup


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _str_or_none(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def load_config() -> Config:
    missing = [
        key
        for key in ("TELEGRAM_TOKEN", "OPENROUTER_API_KEY")
        if not (os.getenv(key) or "").strip()
    ]
    if missing:
        sys.stderr.write(
            "Missing required env var(s): "
            + ", ".join(missing)
            + "\nCopy .env.example to .env and fill them in.\n"
        )
        sys.exit(1)

    on_busy = (os.getenv("ON_BUSY") or "reject").strip().lower()
    if on_busy not in ("reject", "replace"):
        on_busy = "reject"

    player_mode = (os.getenv("PLAYER_MODE") or "browser").strip().lower()
    if player_mode not in ("browser", "websocket"):
        player_mode = "browser"

    browser_viewport = (os.getenv("BROWSER_VIEWPORT") or "mobile").strip().lower()
    if browser_viewport not in ("mobile", "desktop"):
        browser_viewport = "mobile"

    try:
        screenshot_delay = float(os.getenv("SCREENSHOT_DELAY_SECONDS") or "7")
    except ValueError:
        screenshot_delay = 7.0

    try:
        screenshot_linger = float(os.getenv("SCREENSHOT_LINGER_SECONDS") or "60")
    except ValueError:
        screenshot_linger = 60.0

    try:
        model_timeout = float(os.getenv("MODEL_TIMEOUT_SECONDS") or "4")
    except ValueError:
        model_timeout = 4.0

    try:
        ws_max_reconnects = int(os.getenv("WS_MAX_RECONNECTS") or "5")
    except ValueError:
        ws_max_reconnects = 5

    try:
        # PORT is the conventional variable injected by hosting platforms
        # (Render, Hugging Face Spaces, ...) — bind it when set.
        dashboard_port = int(os.getenv("DASHBOARD_PORT") or os.getenv("PORT") or "8080")
    except ValueError:
        dashboard_port = 8080

    return Config(
        telegram_token=os.environ["TELEGRAM_TOKEN"].strip(),
        telegram_chat_id=_str_or_none(os.getenv("TELEGRAM_CHAT_ID")),
        telegram_api_base=(os.getenv("TELEGRAM_API_BASE") or "https://api.telegram.org").strip().rstrip("/"),
        openrouter_api_key=os.environ["OPENROUTER_API_KEY"].strip(),
        bot_name=(os.getenv("BOT_NAME") or "SzymonR").strip(),
        model=(os.getenv("OPENROUTER_MODEL") or "google/gemini-2.5-flash-lite").strip(),
        fallback_model=_str_or_none(os.getenv("OPENROUTER_FALLBACK_MODEL")),
        model_timeout=model_timeout,
        auto_submit=_bool(os.getenv("AUTO_SUBMIT"), False),
        ws_max_reconnects=ws_max_reconnects,
        on_busy=on_busy,
        player_mode=player_mode,
        browser_viewport=browser_viewport,
        screenshot_delay=screenshot_delay,
        screenshot_linger=screenshot_linger,
        dashboard_enabled=_bool(os.getenv("DASHBOARD_ENABLED"), True),
        dashboard_host=(os.getenv("DASHBOARD_HOST") or "127.0.0.1").strip(),
        dashboard_port=dashboard_port,
        dashboard_open=_bool(os.getenv("DASHBOARD_OPEN"), False),
    )
