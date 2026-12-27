from __future__ import annotations

from collections.abc import Mapping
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


class HubMode(StrEnum):
    SIMULATION = "SIMULATION"
    DEMO = "DEMO"
    LIVE = "LIVE"


class MultiTpMode(StrEnum):
    SINGLE_PARTIAL = "SINGLE_PARTIAL"
    SPLIT_TICKETS = "SPLIT_TICKETS"


class PositionStatus(StrEnum):
    OPEN = "OPEN"
    PARTIAL_TP = "PARTIAL_TP"
    BREAKEVEN = "BREAKEVEN"
    CLOSED = "CLOSED"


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
    CANCELLED = "CANCELLED"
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
    KILL_SWITCH_ACTIVE = "KILL_SWITCH_ACTIVE"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"
    OUTSIDE_TRADING_SESSION = "OUTSIDE_TRADING_SESSION"
    MAX_OVERALL_DRAWDOWN = "MAX_OVERALL_DRAWDOWN"
    SIGNAL_EXPIRED = "SIGNAL_EXPIRED"
    LIVE_ACCOUNT_BLOCKED = "LIVE_ACCOUNT_BLOCKED"
    REMOVE_SL_FORBIDDEN = "REMOVE_SL_FORBIDDEN"
    MT5_EXECUTION_FAILED = "MT5_EXECUTION_FAILED"


class ManagementAction(StrEnum):
    MOVE_SL_BREAKEVEN = "MOVE_SL_BREAKEVEN"
    CLOSE_FULL = "CLOSE_FULL"
    CLOSE_PARTIAL = "CLOSE_PARTIAL"
    MODIFY_SL = "MODIFY_SL"
    MODIFY_TP = "MODIFY_TP"
    CANCEL_WAITING = "CANCEL_WAITING"
    REMOVE_SL = "REMOVE_SL"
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
    stops_level: int = 0
    filling_mode: int = 0


@dataclass(frozen=True)
class SymbolSpec:
    canonical_symbol: str
    broker_symbol: str = ""
    aliases: tuple[str, ...] = ()
    asset_class: str = "fx"
    enabled: bool = True
    max_spread: float = 0.00035
    entry_tolerance: float = 0.0005
    max_wait_deviation: float = 0.0040
    digits: int = 5
    point: float = 0.00001
    tick_size: float = 0.00001
    tick_value: float = 1.0
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01
    stops_level: int = 0
    filling_mode: int = 0

    def __post_init__(self) -> None:
        canonical = self.canonical_symbol.upper().strip()
        object.__setattr__(self, "canonical_symbol", canonical)
        if not self.broker_symbol:
            object.__setattr__(self, "broker_symbol", canonical)
        aliases = tuple(alias.upper().strip() for alias in self.aliases if alias.strip())
        if not aliases:
            aliases = (canonical,)
        object.__setattr__(self, "aliases", aliases)

    def to_broker_info(self) -> BrokerSymbolInfo:
        return BrokerSymbolInfo(
            canonical_symbol=self.canonical_symbol,
            broker_symbol=self.broker_symbol,
            point=self.point,
            tick_size=self.tick_size,
            tick_value=self.tick_value,
            volume_min=self.volume_min,
            volume_max=self.volume_max,
            volume_step=self.volume_step,
            digits=self.digits,
            stops_level=self.stops_level,
            filling_mode=self.filling_mode,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_symbol": self.canonical_symbol,
            "broker_symbol": self.broker_symbol,
            "aliases": list(self.aliases),
            "asset_class": self.asset_class,
            "enabled": self.enabled,
            "max_spread": self.max_spread,
            "entry_tolerance": self.entry_tolerance,
            "max_wait_deviation": self.max_wait_deviation,
            "digits": self.digits,
            "point": self.point,
            "tick_size": self.tick_size,
            "tick_value": self.tick_value,
            "volume_min": self.volume_min,
            "volume_max": self.volume_max,
            "volume_step": self.volume_step,
            "stops_level": self.stops_level,
            "filling_mode": self.filling_mode,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SymbolSpec":
        canonical = str(data["canonical_symbol"])
        aliases_raw = data.get("aliases")
        aliases = tuple(str(a) for a in aliases_raw) if aliases_raw is not None else (canonical,)
        return cls(
            canonical_symbol=canonical,
            broker_symbol=str(data.get("broker_symbol") or canonical),
            aliases=aliases,
            asset_class=str(data.get("asset_class", "fx")),
            enabled=bool(data.get("enabled", True)),
            max_spread=float(data.get("max_spread", 0.00035)),
            entry_tolerance=float(data.get("entry_tolerance", 0.0005)),
            max_wait_deviation=float(data.get("max_wait_deviation", 0.0040)),
            digits=int(data.get("digits", 5)),
            point=float(data.get("point", 0.00001)),
            tick_size=float(data.get("tick_size", 0.00001)),
            tick_value=float(data.get("tick_value", 1.0)),
            volume_min=float(data.get("volume_min", 0.01)),
            volume_max=float(data.get("volume_max", 100.0)),
            volume_step=float(data.get("volume_step", 0.01)),
            stops_level=int(data.get("stops_level", 0)),
            filling_mode=int(data.get("filling_mode", 0)),
        )


@dataclass(frozen=True)
class ProviderProfile:
    id: str
    name: str
    chat_ref: str = ""
    enabled: bool = True
    risk_multiplier: float = 1.0
    allowed_symbols: tuple[str, ...] = ()
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "chat_ref": self.chat_ref,
            "enabled": self.enabled,
            "risk_multiplier": self.risk_multiplier,
            "allowed_symbols": list(self.allowed_symbols),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProviderProfile":
        allowed_raw = data.get("allowed_symbols") or ()
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            chat_ref=str(data.get("chat_ref", "")),
            enabled=bool(data.get("enabled", True)),
            risk_multiplier=float(data.get("risk_multiplier", 1.0)),
            allowed_symbols=tuple(str(sym) for sym in allowed_raw),
            created_at=str(data.get("created_at", "")),
        )


@dataclass(frozen=True)
class BrokerAccountInfo:
    login: int = 0
    server: str = ""
    currency: str = "USD"
    trade_mode: str = "DEMO"
    balance: float = 0.0
    equity: float = 0.0
    profit: float = 0.0
    margin_free: float = 0.0
    leverage: int = 100
    company: str = ""

    @property
    def is_demo(self) -> bool:
        return self.trade_mode.upper() == "DEMO"

    def to_dict(self) -> dict[str, Any]:
        return {
            "login": self.login,
            "server": self.server,
            "currency": self.currency,
            "trade_mode": self.trade_mode,
            "balance": self.balance,
            "equity": self.equity,
            "profit": self.profit,
            "margin_free": self.margin_free,
            "leverage": self.leverage,
            "company": self.company,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BrokerAccountInfo":
        return cls(
            login=int(data.get("login", 0)),
            server=str(data.get("server", "")),
            currency=str(data.get("currency", "USD")),
            trade_mode=str(data.get("trade_mode", "DEMO")),
            balance=float(data.get("balance", 0.0)),
            equity=float(data.get("equity", 0.0)),
            profit=float(data.get("profit", 0.0)),
            margin_free=float(data.get("margin_free", 0.0)),
            leverage=int(data.get("leverage", 100)),
            company=str(data.get("company", "")),
        )


@dataclass(frozen=True)
class AccountSnapshot:
    balance: float
    equity: float
    daily_realized_pnl: float = 0.0
    open_risk_percent: float = 0.0
    open_positions: int = 0
    floating_pnl: float = 0.0
    peak_equity: float | None = None
    daily_starting_equity: float | None = None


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


@dataclass(frozen=True)
class PositionRecord:
    ticket: int
    canonical_symbol: str
    broker_symbol: str
    direction: Direction
    initial_volume: float
    remaining_volume: float
    open_price: float
    stop_loss: float
    take_profits: tuple[float, ...] = ()
    id: int | None = None
    signal_id: int | None = None
    provider_id: str = ""
    mode: HubMode = HubMode.SIMULATION
    current_price: float = 0.0
    tp_plan: tuple[dict[str, Any], ...] = ()
    tp_hits: tuple[int, ...] = ()
    breakeven_moved: bool = False
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    status: PositionStatus = PositionStatus.OPEN
    opened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    closed_at: datetime | None = None


@dataclass(frozen=True)
class OrderExecutionResult:
    success: bool
    ticket: int | None = None
    price: float | None = None
    volume: float = 0.0
    retcode: int = 0
    comment: str = ""
    broker_symbol: str = ""
    filling_mode: int = 0
    mode: HubMode = HubMode.SIMULATION
    executed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class WaitingSignal:
    signal_id: int
    signal: NormalizedSignal
    broker_symbol: str
    expires_at: datetime
    status: SignalStatus = SignalStatus.WAITING_ENTRY


@dataclass(frozen=True)
class EquityPoint:
    balance: float
    equity: float
    peak_equity: float
    daily_realized_pnl: float = 0.0
    floating_pnl: float = 0.0
    open_risk_percent: float = 0.0
    open_positions: int = 0
    mode: HubMode = HubMode.SIMULATION
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
