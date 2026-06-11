"""Check whether a quiz is public and, if so, fetch and format its answers."""

import aiohttp


async def check(
    session: aiohttp.ClientSession,
    uuid: str,
    base_url: str = "https://create.kahoot.it",
) -> tuple[bool, list]:
    """Return (have_answers, questions).

    Fetches the quiz document by UUID and returns its questions whenever the
    API hands them over — public *or* any unlisted quiz the endpoint will
    still serve. (A truly private quiz returns 403, and then there is no
    player-side source for the text, so we fall through to the live path.)

    On any failure returns (False, []) so the caller falls through to the live
    path instead of crashing.
    """
    if not uuid:
        return False, []
    url = f"{base_url}/rest/kahoots/{uuid}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status != 200:
                return False, []
            data = await r.json(content_type=None)
    except Exception as e:  # noqa: BLE001
        print(f"[Visibility check error] {e}")
        return False, []

    questions = data.get("questions", []) or []
    return bool(questions), questions


def format_answers(questions: list) -> str:
    lines = ["📋 <b>PUBLIC — ready answers:</b>\n"]
    for i, q in enumerate(questions, 1):
        qtxt = q.get("question", "?")
        choices = q.get("choices", [])
        correct = [c.get("answer", "") for c in choices if c.get("correct")]
        lines.append(f"<b>Q{i}:</b> {qtxt}")
        lines.append(f"✅ {' / '.join(correct) if correct else '???'}\n")
    return "\n".join(lines)
