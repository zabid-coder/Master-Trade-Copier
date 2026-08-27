from __future__ import annotations

import asyncio
from datetime import datetime

from trade_copier.parser import ParseContext, SignalParser
from trade_copier.runtime_config import TelegramRuntimeSettings
from trade_copier.telegram_listener import TelegramConfig, TelegramSignalListener
from trade_copier.validation import SignalValidator


async def main() -> None:
    settings = TelegramRuntimeSettings.from_environment(require_chats=True)
    if not settings.session_file.is_file():
        raise RuntimeError("Telegram is not connected. Run scripts/connect_telegram.py first.")

    parser = SignalParser()
    validator = SignalValidator()
    listener = TelegramSignalListener(
        TelegramConfig(
            api_id=settings.api_id,
            api_hash=settings.api_hash,
            session_name=str(settings.session_path),
        )
    )

    async def handle_message(payload: dict[str, object]) -> None:
        raw_text = str(payload.get("raw_text", ""))
        signal = parser.parse(
            raw_text,
            ParseContext(
                provider_id=str(payload.get("provider_id", "unknown")),
                telegram_chat_id=payload.get("telegram_chat_id"),
                telegram_message_id=payload.get("telegram_message_id"),
                received_at=payload.get("received_at") if isinstance(payload.get("received_at"), datetime) else datetime.now().astimezone(),
            ),
        )
        validation = validator.validate(signal)
        event_type = "EDIT" if payload.get("edited") else "NEW"
        status = "VALID" if validation.valid else "REJECTED"
        print(
            f"[{event_type}] {status} provider={signal.provider_id} symbol={signal.symbol} "
            f"direction={signal.direction} confidence={signal.parser_confidence:.2f}"
        )
        if not validation.valid:
            print(f"  reasons={', '.join(validation.reasons)}")

    print(f"Monitoring {len(settings.chats)} Telegram source(s). Press Ctrl+C to stop.")
    await listener.listen(list(settings.chats), handle_message)


if __name__ == "__main__":
    asyncio.run(main())
