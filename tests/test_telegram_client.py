"""send_photo must POST multipart/form-data to /sendPhoto with the PNG bytes."""

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from telegram_client import TelegramClient


async def test_send_photo_posts_multipart():
    received = {}

    async def handler(request: web.Request) -> web.Response:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "photo":
                received["photo"] = await part.read()
                received["filename"] = part.filename
            else:
                received[part.name] = (await part.read()).decode()
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_post("/botTOKEN/sendPhoto", handler)
    server = TestServer(app)
    await server.start_server()
    try:
        async with aiohttp.ClientSession() as session:
            tg = TelegramClient(
                "TOKEN", session, chat_id="42",
                api_base=f"http://{server.host}:{server.port}",
            )
            await tg.send_photo(b"\x89PNG-fake-bytes", caption="hello <b>world</b>")
    finally:
        await server.close()

    assert received["photo"] == b"\x89PNG-fake-bytes"
    assert received["filename"] == "result.png"
    assert received["chat_id"] == "42"
    assert received["caption"] == "hello <b>world</b>"
    assert received["parse_mode"] == "HTML"


async def test_send_photo_without_target_chat_is_a_noop():
    async with aiohttp.ClientSession() as session:
        tg = TelegramClient("TOKEN", session, chat_id=None)
        # Must simply return without raising (no chat to send to).
        await tg.send_photo(b"png")
