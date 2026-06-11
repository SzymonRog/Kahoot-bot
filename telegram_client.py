"""Telegram client over a shared aiohttp session.

Uses long-polling (getUpdates) so the bot needs no public URL or open ports —
works identically on a phone (Termux) or a free VPS, behind any NAT.
"""

import asyncio

import aiohttp


class TelegramClient:
    def __init__(
        self,
        token: str,
        session: aiohttp.ClientSession,
        chat_id: str | None = None,
        api_base: str = "https://api.telegram.org",
    ):
        self._base = f"{api_base}/bot{token}"
        self._session = session
        # Default chat for outgoing messages and (if set) the only allowed sender.
        self._chat_id = chat_id
        self._offset = 0

    async def send(self, text: str, chat_id: str | None = None) -> None:
        """Send a message. Never raises — a failed send must not break a solve."""
        target = chat_id or self._chat_id
        if not target:
            return
        payload = {"chat_id": target, "text": text, "parse_mode": "HTML"}
        for attempt in range(2):
            try:
                async with self._session.post(
                    f"{self._base}/sendMessage",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as r:
                    if r.status == 200:
                        return
            except Exception as e:  # noqa: BLE001
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                print(f"[Telegram send error] {e}")

    async def send_photo(
        self, photo: bytes, caption: str = "", chat_id: str | None = None
    ) -> None:
        """Send a PNG photo. Never raises — a failed send must not break a solve."""
        target = chat_id or self._chat_id
        if not target:
            return
        for attempt in range(2):
            # FormData is single-use; rebuild it for the retry.
            form = aiohttp.FormData()
            form.add_field("chat_id", target)
            if caption:
                form.add_field("caption", caption)
                form.add_field("parse_mode", "HTML")
            form.add_field("photo", photo, filename="result.png", content_type="image/png")
            try:
                async with self._session.post(
                    f"{self._base}/sendPhoto",
                    data=form,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as r:
                    if r.status == 200:
                        return
            except Exception as e:  # noqa: BLE001
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                print(f"[Telegram photo error] {e}")

    async def get_updates(self, timeout: int = 25):
        """Long-poll for new updates. Yields (chat_id, text) tuples.

        Returns an empty list on any transient error so the caller loop keeps
        running.
        """
        params = {"timeout": timeout, "offset": self._offset, "allowed_updates": '["message"]'}
        try:
            async with self._session.get(
                f"{self._base}/getUpdates",
                params=params,
                timeout=aiohttp.ClientTimeout(total=timeout + 10),
            ) as r:
                if r.status != 200:
                    await asyncio.sleep(1)
                    return []
                data = await r.json()
        except asyncio.TimeoutError:
            return []
        except Exception as e:  # noqa: BLE001
            print(f"[Telegram poll error] {e}")
            await asyncio.sleep(1)
            return []

        out = []
        for update in data.get("result", []):
            self._offset = max(self._offset, update.get("update_id", 0) + 1)
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            chat_id = str(chat.get("id", ""))
            text = (message.get("text") or "").strip()
            if chat_id and text:
                out.append((chat_id, text))
        return out

    def is_allowed(self, chat_id: str) -> bool:
        """If a chat lock is configured, only that chat may drive the bot."""
        return self._chat_id is None or chat_id == self._chat_id
