from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


TelegramHandler = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class TelegramConfig:
    api_id: int
    api_hash: str
    session_name: str = "master_trade_copier"


class TelegramSignalListener:
    """Optional Telethon listener for new and edited Telegram messages with reconnect backoff."""

    def __init__(self, config: TelegramConfig) -> None:
        self.config = config
        self._client: Any | None = None

    async def connect(self) -> None:
        try:
            from telethon import TelegramClient  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("Install the telegram optional dependency before starting the listener.") from exc
        self._client = TelegramClient(self.config.session_name, self.config.api_id, self.config.api_hash)
        await self._client.start()

    async def disconnect(self) -> None:
        client = self._client
        self._client = None
        if client is not None and hasattr(client, "disconnect"):
            await client.disconnect()

    async def listen(self, chats: list[int | str], handler: TelegramHandler) -> None:
        if self._client is None:
            await self.connect()
        assert self._client is not None

        from telethon import events  # type: ignore[import-not-found]

        @self._client.on(events.NewMessage(chats=chats))
        async def on_new_message(event: Any) -> None:
            await handler(_event_payload(event, edited=False))

        @self._client.on(events.MessageEdited(chats=chats))
        async def on_edited_message(event: Any) -> None:
            await handler(_event_payload(event, edited=True))

        await self._client.run_until_disconnected()

    async def listen_forever(
        self,
        chats: list[int | str],
        handler: TelegramHandler,
        *,
        stop_event: asyncio.Event | None = None,
        base_delay: float = 2.0,
        max_delay: float = 60.0,
    ) -> None:
        """Continuously listen for Telegram events, reconnecting with exponential backoff."""
        attempt = 0
        while stop_event is None or not stop_event.is_set():
            try:
                await self.listen(chats, handler)
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception:
                attempt += 1
            finally:
                try:
                    await self.disconnect()
                except Exception:
                    pass

            if stop_event is not None and stop_event.is_set():
                break

            delay = min(float(max_delay), float(base_delay) * (2 ** max(0, attempt - 1)))
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                except TimeoutError:
                    pass
            else:
                await asyncio.sleep(delay)


def _event_payload(event: Any, edited: bool) -> dict[str, Any]:
    message = event.message
    return {
        "provider_id": str(getattr(event, "chat_id", "unknown")),
        "telegram_chat_id": getattr(event, "chat_id", None),
        "telegram_message_id": getattr(message, "id", None),
        "raw_text": getattr(message, "message", "") or "",
        "edited": edited,
        "reply_to_message_id": getattr(getattr(message, "reply_to", None), "reply_to_msg_id", None),
        "received_at": getattr(message, "date", None),
        "edited_at": getattr(message, "edit_date", None),
    }
