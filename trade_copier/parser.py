from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .models import Direction, Entry, NormalizedSignal
from .symbols import SymbolMapper


NUMBER_RE = re.compile(r"(?<![A-Z0-9])(\d+(?:\.\d+)?)(?![A-Z0-9])", re.IGNORECASE)
BUY_RE = re.compile(r"\b(BUY|LONG)\b", re.IGNORECASE)
SELL_RE = re.compile(r"\b(SELL|SHORT)\b", re.IGNORECASE)
SL_RE = re.compile(r"\b(SL|STOP\s*LOSS)\b", re.IGNORECASE)
TP_RE = re.compile(r"\b(TP\d*|TARGET\d*|TAKE\s*PROFIT)\b", re.IGNORECASE)
ENTRY_HINT_RE = re.compile(r"\b(ENTRY|ENTER|BUY|SELL|LONG|SHORT|GOLD|XAUUSD|XAU/USD|XAU)\b|@", re.IGNORECASE)
RELATIVE_RE = re.compile(r"\b(PIP|PIPS|POINT|POINTS)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ParseContext:
    provider_id: str
    telegram_chat_id: int | str | None = None
    telegram_message_id: int | None = None
    received_at: datetime = datetime.now(timezone.utc)


class SignalParser:
    def __init__(self, symbols: SymbolMapper | None = None) -> None:
        self.symbols = symbols or SymbolMapper()

    def parse(self, raw_text: str, context: ParseContext) -> NormalizedSignal:
        cleaned = _normalize_text(raw_text)
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]

        symbol = self.symbols.canonical_from_text(cleaned)
        direction = _extract_direction(cleaned)
        entry = _extract_entry(lines)
        stop_loss = _extract_stop_loss(lines)
        take_profits = tuple(_extract_take_profits(lines))
        confidence = _confidence(symbol, direction, entry, stop_loss, take_profits, cleaned)

        return NormalizedSignal(
            provider_id=context.provider_id,
            telegram_chat_id=context.telegram_chat_id,
            telegram_message_id=context.telegram_message_id,
            raw_text=raw_text,
            symbol=symbol,
            direction=direction,
            entry=entry,
            stop_loss=stop_loss,
            take_profits=take_profits,
            parser_confidence=confidence,
            received_at=context.received_at,
        )


def _normalize_text(text: str) -> str:
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = text.replace("\u2212", "-").replace("\u00a0", " ")
    return "\n".join(part.strip() for part in text.splitlines())


def _extract_direction(text: str) -> Direction | None:
    has_buy = BUY_RE.search(text) is not None
    has_sell = SELL_RE.search(text) is not None
    if has_buy == has_sell:
        return None
    return Direction.BUY if has_buy else Direction.SELL


def _numbers(line: str) -> list[float]:
    return [float(value) for value in NUMBER_RE.findall(line)]


def _is_labeled_risk_line(line: str) -> bool:
    return bool(SL_RE.search(line) or TP_RE.search(line))


def _extract_entry(lines: list[str]) -> Entry | None:
    candidate_lines: list[str] = []
    for line in lines:
        if _is_labeled_risk_line(line):
            continue
        nums = _numbers(line)
        if not nums:
            continue
        if ENTRY_HINT_RE.search(line) or _line_is_probable_bare_entry(line):
            candidate_lines.append(line)

    for line in candidate_lines:
        nums = _numbers(line)
        if len(nums) >= 2:
            return Entry.zone(nums[0], nums[1])
        if len(nums) == 1:
            return Entry.market(nums[0])
    return None


def _line_is_probable_bare_entry(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) > 40:
        return False
    if re.search(r"[A-Za-z]{4,}", stripped):
        return False
    return len(_numbers(stripped)) in {1, 2}


def _extract_stop_loss(lines: list[str]) -> float | None:
    for line in lines:
        if not SL_RE.search(line) or RELATIVE_RE.search(line):
            continue
        nums = _numbers(line)
        if nums:
            return nums[-1]
    return None


def _extract_take_profits(lines: list[str]) -> list[float]:
    tps: list[float] = []
    for line in lines:
        if not TP_RE.search(line) or RELATIVE_RE.search(line):
            continue
        tps.extend(_numbers(line))
    return _dedupe_prices(tps)


def _dedupe_prices(values: list[float]) -> list[float]:
    seen: set[float] = set()
    result: list[float] = []
    for value in values:
        key = round(value, 5)
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _confidence(
    symbol: str | None,
    direction: Direction | None,
    entry: Entry | None,
    stop_loss: float | None,
    take_profits: tuple[float, ...],
    text: str,
) -> float:
    score = 0.10
    score += 0.20 if symbol else 0.0
    score += 0.20 if direction else 0.0
    score += 0.20 if entry else 0.0
    score += 0.15 if stop_loss is not None else 0.0
    score += 0.15 if take_profits else 0.0
    if re.search(r"\b(POSSIBLE|MAYBE|LOOKS|AROUND|IDEA)\b", text, re.IGNORECASE):
        score -= 0.20
    return max(0.0, min(0.99, round(score, 2)))

