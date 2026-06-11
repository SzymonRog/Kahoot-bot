"""Shared error types and safe-wrap helpers.

The guiding principle: a single failing operation should degrade gracefully and
get reported, never take down the long-lived process.
"""

import asyncio


class KahootBotError(Exception):
    """Base class for expected, user-reportable errors."""


class GameNotFoundError(KahootBotError):
    """The reserve endpoint did not return a valid game for the PIN."""


class SessionError(KahootBotError):
    """Could not obtain or decode the session token."""


class BrowserUnavailableError(KahootBotError):
    """The Playwright browser could not start or join — caller may fall back
    to the raw-WebSocket player."""


async def safe(coro, *, default=None, on_error=None):
    """Await a coroutine, swallowing exceptions.

    Returns the coroutine result on success, or `default` on failure. If
    `on_error` is provided it is called with the exception (may be async).
    Used to make fire-and-forget side effects (e.g. Telegram sends) never
    crash the caller.
    """
    try:
        return await coro
    except Exception as e:  # noqa: BLE001 - deliberately broad
        if on_error is not None:
            result = on_error(e)
            if asyncio.iscoroutine(result):
                await result
        return default
