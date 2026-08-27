from __future__ import annotations

import asyncio
import getpass

from trade_copier.runtime_config import TelegramRuntimeSettings


async def connect_account() -> None:
    try:
        from telethon import TelegramClient  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError('Install the Telegram dependency with: pip install -e ".[telegram]"') from exc

    settings = TelegramRuntimeSettings.from_environment()
    settings.session_path.parent.mkdir(parents=True, exist_ok=True)
    phone = getpass.getpass("Telegram phone number (including country code): ")

    client = TelegramClient(str(settings.session_path), settings.api_id, settings.api_hash)
    try:
        await client.start(phone=phone)
        account = await client.get_me()
        display_name = " ".join(part for part in (account.first_name, account.last_name) if part).strip()
        username = f"@{account.username}" if account.username else "no username"
        print(f"Connected Telegram account: {display_name or account.id} ({username})")
        print(f"Sensitive Telegram session created at: {settings.session_file}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(connect_account())
