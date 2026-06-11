"""check() should return questions whenever the quiz API serves them — not only
when the quiz is flagged fully public (visibility == 1)."""

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from kahoot.visibility import check


def _quiz_doc(visibility: int) -> dict:
    return {
        "visibility": visibility,
        "questions": [
            {"question": "Capital of France?",
             "choices": [{"answer": "Paris", "correct": True},
                         {"answer": "Rome", "correct": False}]},
        ],
    }


async def _serve(uuid: str, status: int, body: dict | None):
    async def handler(request: web.Request) -> web.Response:
        if body is None:
            return web.Response(status=status)
        return web.json_response(body, status=status)

    app = web.Application()
    app.router.add_get("/rest/kahoots/" + uuid, handler)
    server = TestServer(app)
    await server.start_server()
    return server


async def test_check_returns_questions_for_unlisted_quiz():
    # visibility 0 (not flagged public) but the API still serves the doc.
    server = await _serve("UID", 200, _quiz_doc(visibility=0))
    try:
        async with aiohttp.ClientSession() as session:
            have, questions = await check(
                session, "UID", base_url=f"http://{server.host}:{server.port}"
            )
    finally:
        await server.close()
    assert have is True
    assert questions[0]["question"] == "Capital of France?"


async def test_check_falls_through_on_403():
    server = await _serve("UID", 403, None)
    try:
        async with aiohttp.ClientSession() as session:
            have, questions = await check(
                session, "UID", base_url=f"http://{server.host}:{server.port}"
            )
    finally:
        await server.close()
    assert have is False
    assert questions == []


async def test_check_empty_uuid_is_false():
    async with aiohttp.ClientSession() as session:
        assert await check(session, "") == (False, [])
