from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from hashlib import sha256
from typing import Any


class Direction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class EntryType(StrEnum):
    MARKET = "MARKET"
    ZONE = "ZONE"


class SignalStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PARSED = "PARSED"
    VALIDATED = "VALIDATED"
    WAITING_ENTRY = "WAITING_ENTRY"
    EXECUTABLE = "EXECUTABLE"
    EXECUTING = "EXECUTING"
    OPEN = "OPEN"
    PARTIAL_TP = "PARTIAL_TP"
    BREAKEVEN = "BREAKEVEN"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


class DecisionAction(StrEnum):
    ENTER = "ENTER"
    WAIT = "WAIT"
    SKIP = "SKIP"
    MANAGE = "MANAGE"


class DecisionReason(StrEnum):
    OK = "OK"
    WAITING_FOR_ENTRY = "WAITING_FOR_ENTRY"
    PRICE_TOO_FAR = "PRICE_TOO_FAR"
    DEGRADED_RR = "DEGRADED_RR"
    SPREAD_TOO_HIGH = "SPREAD_TOO_HIGH"
    INVALID_SIGNAL = "INVALID_SIGNAL"
    DUPLICATE = "DUPLICATE"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    UNSUPPORTED_SYMBOL = "UNSUPPORTED_SYMBOL"
    DAILY_LOSS_LIMIT = "DAILY_LOSS_LIMIT"
    MAX_OPEN_RISK = "MAX_OPEN_RISK"
    MAX_POSITIONS = "MAX_POSITIONS"
    VOLUME_TOO_SMALL = "VOLUME_TOO_SMALL"


class ManagementAction(StrEnum):
    MOVE_SL_BREAKEVEN = "MOVE_SL_BREAKEVEN"
    CLOSE_FULL = "CLOSE_FULL"
    CLOSE_PARTIAL = "CLOSE_PARTIAL"
    MODIFY_SL = "MODIFY_SL"
    MODIFY_TP = "MODIFY_TP"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Entry:
    type: EntryType
    low: float
    high: float

    def __post_init__(self) -> None:
        low = float(self.low)
        high = float(self.high)
        if low > high:
            low, high = high, low
        object.__setattr__(self, "low", low)
        object.__setattr__(self, "high", high)

    @classmethod
    def market(cls, price: float) -> "Entry":
        return cls(EntryType.MARKET, price, price)

    @classmethod
    def zone(cls, first: float, second: float) -> "Entry":
        return cls(EntryType.ZONE, first, second)

    @property
    def midpoint(self) -> float:
        return (self.low + self.high) / 2

    def contains(self, price: float) -> bool:
        return self.low <= price <= self.high

    def distance_from(self, price: float) -> float:
        if self.contains(price):
            return 0.0
        if price < self.low:
            return self.low - price
        return price - self.high

    def worst_case_price(self, direction: Direction) -> float:
        return self.high if direction == Direction.BUY else self.low


@dataclass(frozen=True)
class TelegramMessage:
    provider_id: str
    chat_id: int | str
    message_id: int
    raw_text: str
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    edited_at: datetime | None = None
    reply_to_message_id: int | None = None


@dataclass(frozen=True)
class NormalizedSignal:
    provider_id: str
    telegram_chat_id: int | str | None
    telegram_message_id: int | None
    raw_text: str
    symbol: str | None
    direction: Direction | None
    entry: Entry | None
    stop_loss: float | None
    take_profits: tuple[float, ...]
    parser_confidence: float
    status: SignalStatus = SignalStatus.PARSED
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def fingerprint(self) -> str:
        entry_bits = "NO_ENTRY"
        if self.entry is not None:
            entry_bits = f"{self.entry.low:.5f}:{self.entry.high:.5f}"
        parts = [
            self.provider_id,
            str(self.symbol or "UNKNOWN"),
            self.direction.value if self.direction else "UNKNOWN",
            entry_bits,
            f"{self.stop_loss:.5f}" if self.stop_loss is not None else "NO_SL",
            ",".join(f"{tp:.5f}" for tp in self.take_profits) or "NO_TP",
        ]
        return sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "telegram_chat_id": self.telegram_chat_id,
            "telegram_message_id": self.telegram_message_id,
            "symbol": self.symbol,
            "direction": self.direction.value if self.direction else None,
            "entry": None
            if self.entry is None
            else {
                "type": self.entry.type.value,
                "low": self.entry.low,
                "high": self.entry.high,
            },
            "stop_loss": self.stop_loss,
            "take_profits": list(self.take_profits),
            "parser_confidence": self.parser_confidence,
            "status": self.status.value,
            "fingerprint": self.fingerprint(),
        }


@dataclass(frozen=True)
class ManagementCommand:
    provider_id: str
    telegram_chat_id: int | str | None
    telegram_message_id: int | None
    action: ManagementAction
    raw_text: str
    close_percent: float | None = None
    price: float | None = None
    parser_confidence: float = 0.0


@dataclass(frozen=True)
class MarketTick:
    symbol: str
    bid: float
    ask: float
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def spread(self) -> float:
        return max(0.0, self.ask - self.bid)

    def executable_price(self, direction: Direction) -> float:
        return self.ask if direction == Direction.BUY else self.bid


@dataclass(frozen=True)
class BrokerSymbolInfo:
    canonical_symbol: str
    broker_symbol: str
    point: float
    tick_size: float
    tick_value: float
    volume_min: float
    volume_max: float
    volume_step: float
    digits: int


@dataclass(frozen=True)
class AccountSnapshot:
    balance: float
    equity: float
    daily_realized_pnl: float = 0.0
    open_risk_percent: float = 0.0
    open_positions: int = 0


@dataclass(frozen=True)
class VolumePlan:
    volume: float
    requested_risk_amount: float
    actual_risk_amount: float
    loss_per_lot: float
    reason: DecisionReason = DecisionReason.OK


@dataclass(frozen=True)
class TradeDecision:
    action: DecisionAction
    reason: DecisionReason
    signal_fingerprint: str | None = None
    executable_price: float | None = None
    effective_rr: float | None = None
    volume_plan: VolumePlan | None = None
    notes: tuple[str, ...] = ()

    @classmethod
    def skip(cls, reason: DecisionReason, signal: NormalizedSignal | None = None, *notes: str) -> "TradeDecision":
        return cls(
            action=DecisionAction.SKIP,
            reason=reason,
            signal_fingerprint=signal.fingerprint() if signal else None,
            notes=tuple(notes),
        )

