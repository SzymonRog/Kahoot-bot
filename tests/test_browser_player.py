"""Unit tests for the pure parsing helpers of the browser player.

Playwright/DOM interaction is exercised manually (see plan Task 8) — Kahoot's
real page can't run in CI.
"""

import json

from kahoot.browser_player import _parse_frames, take_screenshot


async def test_take_screenshot_returns_none_without_active_page():
    assert await take_screenshot() is None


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
