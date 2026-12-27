from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from trade_copier.hub import TradingHub
from trade_copier.models import HubMode
from trade_copier.runtime_config import TelegramRuntimeSettings
from trade_copier.telegram_listener import TelegramConfig, TelegramSignalListener


async def main() -> None:
    settings = TelegramRuntimeSettings.from_environment(require_chats=True)
    if not settings.session_file.is_file():
        raise RuntimeError("Telegram is not connected. Run scripts/connect_telegram.py first.")

    hub = TradingHub()
    if hub.execution.current_mode() == HubMode.LIVE:
        hub.execution.set_mode(HubMode.SIMULATION)
        print("[SAFETY] Standalone monitor does not auto-enable LIVE mode; reverted to SIMULATION.")

    listener = TelegramSignalListener(
        TelegramConfig(
            api_id=settings.api_id,
            api_hash=settings.api_hash,
            session_name=str(settings.session_path),
        )
    )

    async def handle_message(payload: dict[str, Any]) -> None:
        raw_text = str(payload.get("raw_text", "")).strip()
        if not raw_text:
            return
        event_type = "EDIT" if payload.get("edited") else "NEW"
        received = payload.get("received_at")
        received_dt = received if isinstance(received, datetime) else datetime.now(timezone.utc)
        try:
            result = hub.process_incoming_message(
                raw_text=raw_text,
                provider_id=str(payload.get("provider_id", "unknown")),
                telegram_chat_id=payload.get("telegram_chat_id"),
                telegram_message_id=payload.get("telegram_message_id"),
                reply_to_message_id=payload.get("reply_to_message_id"),
                received_at=received_dt,
                execute=False,
            )
        except Exception as exc:
            hub.storage.add_audit("WARNING", "telegram", f"[{event_type}] Processing error: {exc}")
            print(f"[{event_type}] ERROR: {exc}")
            return

        if result.get("kind") == "command":
            cmd = result.get("command") or {}
            res = result.get("result") or {}
            print(
                f"[{event_type}] COMMAND action={cmd.get('action')} "
                f"applied={res.get('applied')} reason={res.get('reason')}"
            )
        else:
            sig = result.get("signal") or {}
            dec = result.get("decision") or {}
            print(
                f"[{event_type}] SIGNAL id={result.get('signal_id')} symbol={sig.get('symbol')} "
                f"direction={sig.get('direction')} action={dec.get('action')} reason={dec.get('reason')}"
            )

    print(
        f"Monitoring {len(settings.chats)} Telegram source(s) via TradingHub "
        f"(mode={hub.execution.current_mode().value}, execute=False). Press Ctrl+C to stop."
    )
    try:
        await listener.listen_forever(list(settings.chats), handle_message)
    finally:
        hub.stop()


if __name__ == "__main__":
    asyncio.run(main())
