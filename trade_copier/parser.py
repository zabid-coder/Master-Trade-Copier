from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .models import Direction, Entry, NormalizedSignal
from .symbols import SymbolMapper


NUMBER_RE = re.compile(r"(?<![A-Z0-9])(\d+(?:\.\d+)?)(?![A-Z0-9])", re.IGNORECASE)
BUY_RE = re.compile(r"\b(BUY|LONG)\b", re.IGNORECASE)
SELL_RE = re.compile(r"\b(SELL|SHORT)\b", re.IGNORECASE)
SL_RE = re.compile(r"\b(SL|STOP\s*LOSS)\b", re.IGNORECASE)
TP_RE = re.compile(r"\b(TP\d*|TARGET\d*|TAKE\s*PROFIT\d*)\b", re.IGNORECASE)
ENTRY_HINT_RE = re.compile(
    r"\b(ENTRY|ENTER|BUY|SELL|LONG|SHORT|BUY\s+LIMIT|SELL\s+LIMIT|BUY\s+STOP|SELL\s+STOP|ZONE|NOW|MARKET)\b|@",
    re.IGNORECASE,
)
MARKET_ENTRY_RE = re.compile(
    r"\b(?:BUY|LONG|SELL|SHORT)\s+(?:NOW|MARKET|AT\s+MARKET|EXECUTION)\b"
    r"|\b(?:NOW|AT\s+MARKET|MARKET\s+EXECUTION)\b",
    re.IGNORECASE,
)
PENDING_ORDER_RE = re.compile(
    r"\b(?:BUY|LONG|SELL|SHORT)\s+(?:LIMIT|STOP)\b|\bLIMIT\b",
    re.IGNORECASE,
)
EMOJI_BULLET_RE = re.compile(
    r"[\U00010000-\U0010FFFF"
    r"\u2600-\u27BF"
    r"\u25A0-\u25FF"
    r"\u2B00-\u2BFF"
    r"\u2022\u2023\u25E6\u2043"
    r"\u200B\u200D\u20E3\uFE0E\uFE0F\uFEFF]",
)
INLINE_CLAUSE_SPLIT_RE = re.compile(
    r"(?<=\S)(?:\s*[|;]\s*|\s+)(?=(?:STOP\s*LOSS|SL|TAKE\s*PROFIT(?:\s*\d+)?|TP(?:\s*\d+)?|TARGET(?:\s*\d+)?|ENTRY(?:\s+ZONE)?)\b)",
    re.IGNORECASE,
)
PAREN_PIP_RE = re.compile(r"\([^)]*(?:PIPS?|POINTS?|PTS?)\b[^)]*\)", re.IGNORECASE)
INLINE_PIP_RE = re.compile(r"[+-]?\s*\d+(?:\.\d+)?\s*(?:PIPS?|POINTS?|PTS?)\b", re.IGNORECASE)
TP_LABEL_RE = re.compile(
    r"\b(?:TAKE\s*PROFIT|TARGET|TP)(?:\d+|\s+(?:10|[1-9])(?=\s*[:\-=@]|\s+(?:\d|OPEN\b)))?\s*[:\-=@]?",
    re.IGNORECASE,
)
SL_LABEL_RE = re.compile(
    r"\b(?:STOP\s*LOSS|SL)(?:\d+|\s+(?:10|[1-9])(?=\s*[:\-=@]|\s+\d))?\s*[:\-=@]?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParseContext:
    provider_id: str
    telegram_chat_id: int | str | None = None
    telegram_message_id: int | None = None
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class SignalParser:
    def __init__(self, symbols: SymbolMapper | None = None) -> None:
        self.symbols = symbols or SymbolMapper()

    def parse(
        self,
        raw_text: str,
        context: ParseContext,
        live_price: float | None = None,
    ) -> NormalizedSignal:
        cleaned = _normalize_text(raw_text)
        lines = _split_virtual_lines(cleaned)

        symbol = self.symbols.canonical_from_text(cleaned)
        direction = _extract_direction(cleaned)
        entry = self._extract_entry(lines)
        if (
            entry is None
            and live_price is not None
            and direction is not None
            and MARKET_ENTRY_RE.search(cleaned)
            and not PENDING_ORDER_RE.search(cleaned)
        ):
            entry = Entry.market(float(live_price))

        stop_loss = _extract_stop_loss(lines)
        take_profits = tuple(_extract_take_profits(lines, direction))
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

    def _has_entry_hint(self, line: str) -> bool:
        if ENTRY_HINT_RE.search(line):
            return True
        return self.symbols.canonical_from_text(line) is not None

    def _extract_entry(self, lines: list[str]) -> Entry | None:
        candidate_lines: list[str] = []
        for line in lines:
            if _is_labeled_risk_line(line):
                continue
            nums = _numbers(_strip_pip_annotations(line))
            if not nums:
                continue
            if self._has_entry_hint(line) or _line_is_probable_bare_entry(line):
                candidate_lines.append(line)

        for line in candidate_lines:
            nums = _numbers(_strip_pip_annotations(line))
            if len(nums) >= 2:
                return Entry.zone(nums[0], nums[1])
            if len(nums) == 1:
                return Entry.market(nums[0])
        return None


def _normalize_text(text: str) -> str:
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = text.replace("\u2212", "-").replace("\u00a0", " ")
    text = EMOJI_BULLET_RE.sub(" ", text)
    lines = [re.sub(r"[ \t]+", " ", part).strip() for part in text.splitlines()]
    return "\n".join(lines)


def _split_virtual_lines(cleaned: str) -> list[str]:
    virtual_lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        split_block = INLINE_CLAUSE_SPLIT_RE.sub("\n", line)
        for segment in split_block.splitlines():
            seg = segment.strip()
            if seg:
                virtual_lines.append(seg)
    return virtual_lines


def _strip_pip_annotations(line: str) -> str:
    cleaned = PAREN_PIP_RE.sub(" ", line)
    return INLINE_PIP_RE.sub(" ", cleaned)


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


def _line_is_probable_bare_entry(line: str) -> bool:
    stripped = line.strip()
    if len(stripped) > 40:
        return False
    if re.search(r"[A-Za-z]{4,}", stripped):
        return False
    return len(_numbers(_strip_pip_annotations(stripped))) in {1, 2}


def _extract_stop_loss(lines: list[str]) -> float | None:
    for line in lines:
        if not SL_RE.search(line):
            continue
        cleaned = SL_LABEL_RE.sub(" ", _strip_pip_annotations(line))
        nums = _numbers(cleaned)
        if nums:
            return nums[-1]
    return None


def _extract_take_profits(lines: list[str], direction: Direction | None = None) -> list[float]:
    tps: list[float] = []
    for line in lines:
        if not TP_RE.search(line):
            continue
        cleaned = TP_LABEL_RE.sub(" ", _strip_pip_annotations(line))
        tps.extend(_numbers(cleaned))
    deduped = _dedupe_prices(tps)
    if direction == Direction.BUY:
        deduped.sort()
    elif direction == Direction.SELL:
        deduped.sort(reverse=True)
    return deduped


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
