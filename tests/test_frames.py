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
