from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def default_data_dir(
    environment: Mapping[str, str] | None = None,
    *,
    platform_name: str | None = None,
) -> Path:
    values = environment if environment is not None else os.environ
    local_app_data = values.get("LOCALAPPDATA")
    if (platform_name or os.name) == "nt" and local_app_data:
        return Path(local_app_data) / "MasterTradeCopier"
    if platform_name is None and getattr(sys, "frozen", False) and sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MasterTradeCopier"
    return PROJECT_ROOT / "runtime"


def parse_telegram_chats(value: str) -> tuple[int | str, ...]:
    chats: list[int | str] = []
    for item in value.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        chats.append(int(candidate) if candidate.lstrip("-").isdigit() else candidate)
    return tuple(chats)


def telegram_session_file(session_path: Path) -> Path:
    if session_path.suffix == ".session":
        return session_path
    return Path(f"{session_path}.session")


@dataclass(frozen=True)
class TelegramRuntimeSettings:
    api_id: int
    api_hash: str = field(repr=False)
    session_path: Path
    chats: tuple[int | str, ...] = ()

    @classmethod
    def from_environment(
        cls,
        environment: Mapping[str, str] | None = None,
        *,
        require_chats: bool = False,
    ) -> "TelegramRuntimeSettings":
        values = environment if environment is not None else os.environ
        api_id_value = values.get("MTC_TELEGRAM_API_ID", "").strip()
        api_hash = values.get("MTC_TELEGRAM_API_HASH", "").strip()
        if not api_id_value or not api_hash:
            raise RuntimeError(
                "MTC_TELEGRAM_API_ID and MTC_TELEGRAM_API_HASH must be configured on the Windows PC."
            )
        try:
            api_id = int(api_id_value)
        except ValueError as exc:
            raise RuntimeError("MTC_TELEGRAM_API_ID must be an integer.") from exc

        session_value = values.get("MTC_TELEGRAM_SESSION", "").strip()
        session_path = Path(session_value) if session_value else default_data_dir(values) / "telegram" / "master_trade_copier"
        chats = parse_telegram_chats(values.get("MTC_TELEGRAM_CHATS", ""))
        if require_chats and not chats:
            raise RuntimeError("MTC_TELEGRAM_CHATS must contain at least one channel username or numeric chat ID.")
        return cls(api_id=api_id, api_hash=api_hash, session_path=session_path, chats=chats)

    @property
    def session_file(self) -> Path:
        return telegram_session_file(self.session_path)
