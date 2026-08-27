from __future__ import annotations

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
    """Optional Telethon listener for new and edited Telegram messages."""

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

