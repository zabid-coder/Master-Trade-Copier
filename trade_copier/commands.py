from __future__ import annotations

import re

from .models import ManagementAction, ManagementCommand
from .parser import NUMBER_RE


BREAKEVEN_RE = re.compile(r"\b(BE|BREAKEVEN|BREAK\s*EVEN|MOVE\s+SL\s+BE|SL\s+BE)\b", re.IGNORECASE)
CLOSE_RE = re.compile(r"\b(CLOSE|EXIT|CLOSE\s+NOW|CLOSE\s+FULL)\b", re.IGNORECASE)
HALF_RE = re.compile(r"\b(HALF|50%)\b", re.IGNORECASE)
SL_RE = re.compile(r"\bSL\b\s*[:@]?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
TP_RE = re.compile(r"\bTP\d*\b\s*[:@]?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def parse_management_command(
    raw_text: str,
    provider_id: str,
    telegram_chat_id: int | str | None = None,
    telegram_message_id: int | None = None,
) -> ManagementCommand | None:
    text = raw_text.strip()
    if BREAKEVEN_RE.search(text):
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            ManagementAction.MOVE_SL_BREAKEVEN,
            raw_text,
            parser_confidence=0.95,
        )

    if CLOSE_RE.search(text):
        close_percent = 100.0
        if HALF_RE.search(text):
            close_percent = 50.0
        else:
            numbers = [float(value) for value in NUMBER_RE.findall(text)]
            if numbers and 0 < numbers[0] <= 100:
                close_percent = numbers[0]
        action = ManagementAction.CLOSE_FULL if close_percent >= 100 else ManagementAction.CLOSE_PARTIAL
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            action,
            raw_text,
            close_percent=close_percent,
            parser_confidence=0.95,
        )

    sl_match = SL_RE.search(text)
    if sl_match:
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            ManagementAction.MODIFY_SL,
            raw_text,
            price=float(sl_match.group(1)),
            parser_confidence=0.90,
        )

    tp_match = TP_RE.search(text)
    if tp_match:
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            ManagementAction.MODIFY_TP,
            raw_text,
            price=float(tp_match.group(1)),
            parser_confidence=0.90,
        )

    return None

