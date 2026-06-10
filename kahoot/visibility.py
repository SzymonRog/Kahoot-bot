"""Check whether a quiz is public and, if so, fetch and format its answers."""

import aiohttp


async def check(session: aiohttp.ClientSession, uuid: str) -> tuple[bool, list]:
    """Return (is_public, questions).

    On any failure returns (False, []) so the caller falls through to the live
    path instead of crashing.
    """
    if not uuid:
        return False, []
    url = f"https://create.kahoot.it/rest/kahoots/{uuid}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status != 200:
                return False, []
            data = await r.json(content_type=None)
    except Exception as e:  # noqa: BLE001
        print(f"[Visibility check error] {e}")
        return False, []

    is_public = data.get("visibility", 0) == 1
    questions = data.get("questions", []) if is_public else []
    return is_public, questions


def format_answers(questions: list) -> str:
    lines = ["📋 <b>PUBLIC — ready answers:</b>\n"]
    for i, q in enumerate(questions, 1):
        qtxt = q.get("question", "?")
        choices = q.get("choices", [])
        correct = [c.get("answer", "") for c in choices if c.get("correct")]
        lines.append(f"<b>Q{i}:</b> {qtxt}")
        lines.append(f"✅ {' / '.join(correct) if correct else '???'}\n")
    return "\n".join(lines)
