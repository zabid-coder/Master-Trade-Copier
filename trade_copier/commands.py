from __future__ import annotations

import re

from .models import ManagementAction, ManagementCommand
from .parser import (
    BUY_RE,
    NUMBER_RE,
    SELL_RE,
    SL_RE as SIGNAL_SL_RE,
    TP_RE as SIGNAL_TP_RE,
    ParseContext,
    SignalParser,
    _normalize_text,
)
from .validation import SignalValidator


REMOVE_SL_RE = re.compile(
    r"\b(?:REMOVE|DELETE|CLEAR|DROP|CANCEL)\s+(?:THE\s+)?(?:SL|STOP\s*LOSS)\b"
    r"|\bNO\s+(?:SL|STOP\s*LOSS)\b",
    re.IGNORECASE,
)
CANCEL_RE = re.compile(
    r"\b(?:CANCEL(?:\s+(?:ORDER|LIMIT|STOP|SIGNAL))?|DELETE\s+ORDER|INVALIDATED|VOID)\b",
    re.IGNORECASE,
)
BREAKEVEN_RE = re.compile(
    r"\b(?:BE|BREAKEVEN|BREAK\s*EVEN|(?:MOVE|SET)\s+SL\s+(?:TO\s+)?(?:BE|ENTRY)|SL\s+(?:TO\s+)?(?:BE|ENTRY))\b",
    re.IGNORECASE,
)
CLOSE_RE = re.compile(
    r"\b(?:CLOSE(?:\s+(?:NOW|FULL|ALL|HALF|PARTIAL))?\b"
    r"|EXIT\b"
    r"|SECURE(?:\s+(?:HALF\b|PARTIAL\b|PROFIT(?:S)?\b|NOW\b|ALL\b|FULL\b|\d+(?:\.\d+)?\s*%))?"
    r"|BOOK\s+(?:PARTIAL\b|HALF\b|\d+(?:\.\d+)?\s*%)"
    r"|CUT\s+(?:HALF\b|PARTIAL\b|\d+(?:\.\d+)?\s*%)"
    r"|TAKE\s+(?:HALF\b|PARTIAL\b|\d+(?:\.\d+)?\s*%))",
    re.IGNORECASE,
)
HALF_RE = re.compile(r"\bHALF\b|(?<!\d)50\s*%", re.IGNORECASE)
PARTIAL_WORD_RE = re.compile(r"\bPARTIAL\b", re.IGNORECASE)
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
SL_MOD_RE = re.compile(
    r"\b(?:(?:MOVE|UPDATE|SET|ADJUST|TRAIL)\s+)?(?:SL|STOP\s*LOSS)\b(?:\s+TO)?\s*[:=@]?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
TP_MOD_RE = re.compile(
    r"\b(?:(?:MOVE|UPDATE|SET|ADJUST)\s+)?(?:TP\d*|TARGET\d*|TAKE\s*PROFIT\d*)\b"
    r"(?:\s+(?:10|[1-9])(?=\s*[:=@]|\s+\d))?"
    r"(?:\s+TO)?\s*[:=@]?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _looks_like_trade_signal(text: str, provider_id: str) -> bool:
    has_direction = (BUY_RE.search(text) is not None) or (SELL_RE.search(text) is not None)
    has_sl = SIGNAL_SL_RE.search(text) is not None
    has_tp = SIGNAL_TP_RE.search(text) is not None
    if has_direction and has_sl and has_tp:
        return True

    signal = SignalParser().parse(text, ParseContext(provider_id=provider_id))
    return SignalValidator().validate(signal).valid


def parse_management_command(
    raw_text: str,
    provider_id: str,
    telegram_chat_id: int | str | None = None,
    telegram_message_id: int | None = None,
) -> ManagementCommand | None:
    text = _normalize_text(raw_text).strip()
    if not text:
        return None

    if _looks_like_trade_signal(text, provider_id):
        return None

    if REMOVE_SL_RE.search(text):
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            ManagementAction.REMOVE_SL,
            raw_text,
            parser_confidence=0.95,
        )

    if CANCEL_RE.search(text):
        return ManagementCommand(
            provider_id,
            telegram_chat_id,
            telegram_message_id,
            ManagementAction.CANCEL_WAITING,
            raw_text,
            parser_confidence=0.95,
        )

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
        percent_match = PERCENT_RE.search(text)
        if percent_match:
            pct = float(percent_match.group(1))
            if 0 < pct <= 100:
                close_percent = pct
        elif HALF_RE.search(text) or PARTIAL_WORD_RE.search(text):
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

    sl_match = SL_MOD_RE.search(text)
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

    tp_match = TP_MOD_RE.search(text)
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
