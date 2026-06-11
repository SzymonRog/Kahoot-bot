"""Settings-command argument parsers and the .env upsert helper."""

import pytest

from bot import Bot
from config import update_env


# ── argument parsers ──────────────────────────────────────


def test_p_bool_accepts_on_off_variants():
    assert Bot._p_bool("on") == (True, "true")
    assert Bot._p_bool("OFF") == (False, "false")
    assert Bot._p_bool("true") == (True, "true")
    with pytest.raises(ValueError):
        Bot._p_bool("maybe")


def test_p_mode_and_viewport_validate():
    assert Bot._p_mode("browser") == ("browser", "browser")
    assert Bot._p_viewport("MOBILE") == ("mobile", "mobile")
    with pytest.raises(ValueError):
        Bot._p_mode("chrome")
    with pytest.raises(ValueError):
        Bot._p_viewport("tablet")


def test_p_seconds_formats_whole_and_fractional():
    assert Bot._p_seconds("7") == (7.0, "7")
    assert Bot._p_seconds("10.5") == (10.5, "10.5")
    with pytest.raises(ValueError):
        Bot._p_seconds("soon")
    with pytest.raises(ValueError):
        Bot._p_seconds("-3")


def test_p_name_passes_through():
    assert Bot._p_name("SzymonR") == ("SzymonR", "SzymonR")


# ── .env upsert ───────────────────────────────────────────


def test_update_env_replaces_existing_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\nBOT_NAME=Old\n# PLAYER_MODE=websocket\nAUTO_SUBMIT=false\n",
        encoding="utf-8",
    )
    update_env("BOT_NAME", "New", path=env)
    text = env.read_text(encoding="utf-8")
    assert "BOT_NAME=New" in text
    assert "BOT_NAME=Old" not in text
    # The commented line must be left untouched (not treated as the key).
    assert "# PLAYER_MODE=websocket" in text
    assert "AUTO_SUBMIT=false" in text


def test_update_env_appends_missing_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("BOT_NAME=Old\n", encoding="utf-8")
    update_env("BROWSER_VIEWPORT", "mobile", path=env)
    assert "BROWSER_VIEWPORT=mobile" in env.read_text(encoding="utf-8")


def test_update_env_missing_file_is_noop(tmp_path):
    env = tmp_path / ".env"  # never created
    update_env("BOT_NAME", "New", path=env)  # must not raise
    assert not env.exists()
