"""OpenRouter solver: turn a question + choices into answer(s).

Supports single-answer and multi-answer (multiple-select) questions. One fast
call per question on the primary model; on timeout/error/empty it retries (on
the fallback model if configured, otherwise once more on the primary). Returns
a list of 0-based choice indices (empty on total failure) plus the raw text.
"""

import asyncio
import re

import aiohttp

from config import Config

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

_SYSTEM_SINGLE = (
    "You are a fast, accurate quiz solver. Reply with ONLY the single correct "
    "option letter (e.g. 'B'). No words, no punctuation, just the letter."
)
_SYSTEM_MULTI = (
    "You are a fast, accurate quiz solver. This question can have MORE THAN ONE "
    "correct answer. Reply with ALL correct option letters separated by commas "
    "(e.g. 'A, C'). Letters only, no words."
)
_SYSTEM_OPEN = (
    "You are a fast, accurate quiz solver. Answer with ONLY the answer itself — "
    "as few words as possible, no punctuation, no explanation. If the question is "
    "an anagram or scrambled letters, output the single unscrambled word."
)


def _clean_open(text: str) -> str:
    first = text.strip().splitlines()[0] if text.strip() else ""
    return first.strip().strip("\"'`.").strip()[:120]


def _user_prompt(question: str, choices: list[str]) -> str:
    opts = "\n".join(f"{chr(65 + i)}. {c}" for i, c in enumerate(choices))
    return f"Question: {question}\n{opts}"


def parse_choices(text: str, num_choices: int, multi: bool) -> list[int]:
    """Extract 0-based choice indices from messy model output.

    Single mode returns at most one index; multi mode returns all distinct
    in-range letters in the order seen.
    """
    if not text:
        return []

    found: list[int] = []
    for ch in re.findall(r"\b([A-Za-z])\b", text):
        idx = ord(ch.upper()) - ord("A")
        if 0 <= idx < num_choices and idx not in found:
            found.append(idx)
    if not found:
        for digits in re.findall(r"\b(\d+)\b", text):
            idx = int(digits) - 1
            if 0 <= idx < num_choices and idx not in found:
                found.append(idx)
    if not found:
        # Last resort: first in-range letter anywhere (handles "(C)").
        for ch in text.upper():
            if "A" <= ch <= "Z":
                idx = ord(ch) - ord("A")
                if idx < num_choices:
                    found.append(idx)
                    break

    if not multi:
        return found[:1]
    return found


async def _call_model(
    session: aiohttp.ClientSession, cfg: Config, model: str, system: str, user: str, max_tokens: int
) -> str | None:
    headers = {
        "Authorization": f"Bearer {cfg.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    async with session.post(
        _OPENROUTER_URL,
        headers=headers,
        json=body,
        timeout=aiohttp.ClientTimeout(total=cfg.model_timeout),
    ) as r:
        status = r.status
        try:
            data = await r.json()
        except Exception:  # noqa: BLE001
            print(f"[Solver] {model} HTTP {status}: non-JSON response")
            return None

    if status != 200 or (isinstance(data, dict) and data.get("error")):
        err = data.get("error") if isinstance(data, dict) else data
        print(f"[Solver] {model} API error (HTTP {status}): {str(err)[:200]}")
        return None

    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        print(f"[Solver] {model} unexpected response: {str(data)[:200]}")
        return None

    # Some models return null content (reasoning models put text elsewhere).
    content = message.get("content") or message.get("reasoning") or ""
    content = content.strip() if isinstance(content, str) else ""
    if not content:
        print(f"[Solver] {model} returned empty content: {str(data)[:200]}")
        return None
    return content


async def solve(
    session: aiohttp.ClientSession,
    cfg: Config,
    question: str,
    choices: list[str],
    *,
    multi: bool = False,
) -> tuple[list[int], str | None]:
    """Return (choice_indices, raw_text). Empty list means total failure."""
    system = _SYSTEM_MULTI if multi else _SYSTEM_SINGLE
    user = _user_prompt(question, choices)
    max_tokens = 64 if multi else 32

    # Primary, then fallback model if set, else retry the primary once.
    models = [cfg.model]
    models.append(cfg.fallback_model if cfg.fallback_model else cfg.model)

    for model in models:
        try:
            text = await _call_model(session, cfg, model, system, user, max_tokens)
        except asyncio.TimeoutError:
            print(f"[Solver] {model} timed out after {cfg.model_timeout}s")
            text = None
        except Exception as e:  # noqa: BLE001
            print(f"[Solver] {model} error: {e}")
            text = None
        if text:
            idxs = parse_choices(text, len(choices), multi)
            if idxs:
                return idxs, text
    return [], None


async def solve_open(
    session: aiohttp.ClientSession, cfg: Config, question: str
) -> tuple[str | None, str | None]:
    """Answer an open-ended / type-the-answer question. Returns (answer, raw)."""
    user = f"Question: {question}\nAnswer:"
    models = [cfg.model, cfg.fallback_model if cfg.fallback_model else cfg.model]
    for model in models:
        try:
            text = await _call_model(session, cfg, model, _SYSTEM_OPEN, user, 32)
        except asyncio.TimeoutError:
            print(f"[Solver] {model} timed out after {cfg.model_timeout}s")
            text = None
        except Exception as e:  # noqa: BLE001
            print(f"[Solver] {model} error: {e}")
            text = None
        if text:
            ans = _clean_open(text)
            if ans:
                return ans, text
    return None, None
