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
