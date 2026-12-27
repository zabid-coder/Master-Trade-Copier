from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .models import HubMode, MultiTpMode


@dataclass(frozen=True)
class TradeRules:
    min_parser_confidence: float = 0.95
    min_executable_rr: float = 1.20
    entry_tolerance_price: float = 1.0
    max_wait_price_deviation: float = 8.0
    max_spread_price: float = 0.80
    signal_expiration_minutes: int = 120
    rr_target_index: int = 0
    enter_better_price: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_parser_confidence": self.min_parser_confidence,
            "min_executable_rr": self.min_executable_rr,
            "entry_tolerance_price": self.entry_tolerance_price,
            "max_wait_price_deviation": self.max_wait_price_deviation,
            "max_spread_price": self.max_spread_price,
            "signal_expiration_minutes": self.signal_expiration_minutes,
            "rr_target_index": self.rr_target_index,
            "enter_better_price": self.enter_better_price,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TradeRules":
        return cls(
            min_parser_confidence=float(data.get("min_parser_confidence", 0.95)),
            min_executable_rr=float(data.get("min_executable_rr", 1.20)),
            entry_tolerance_price=float(data.get("entry_tolerance_price", 1.0)),
            max_wait_price_deviation=float(data.get("max_wait_price_deviation", 8.0)),
            max_spread_price=float(data.get("max_spread_price", 0.80)),
            signal_expiration_minutes=int(data.get("signal_expiration_minutes", 120)),
            rr_target_index=int(data.get("rr_target_index", 0)),
            enter_better_price=bool(data.get("enter_better_price", False)),
        )


@dataclass(frozen=True)
class RiskRules:
    risk_per_trade_percent: float = 0.50
    max_risk_per_trade_percent: float = 2.00
    daily_loss_limit_percent: float = 3.00
    max_open_risk_percent: float = 2.00
    max_positions: int = 4
    max_overall_drawdown_percent: float = 8.0
    include_floating_in_daily_dd: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_per_trade_percent": self.risk_per_trade_percent,
            "max_risk_per_trade_percent": self.max_risk_per_trade_percent,
            "daily_loss_limit_percent": self.daily_loss_limit_percent,
            "max_open_risk_percent": self.max_open_risk_percent,
            "max_positions": self.max_positions,
            "max_overall_drawdown_percent": self.max_overall_drawdown_percent,
            "include_floating_in_daily_dd": self.include_floating_in_daily_dd,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RiskRules":
        return cls(
            risk_per_trade_percent=float(data.get("risk_per_trade_percent", 0.50)),
            max_risk_per_trade_percent=float(data.get("max_risk_per_trade_percent", 2.00)),
            daily_loss_limit_percent=float(data.get("daily_loss_limit_percent", 3.00)),
            max_open_risk_percent=float(data.get("max_open_risk_percent", 2.00)),
            max_positions=int(data.get("max_positions", 4)),
            max_overall_drawdown_percent=float(data.get("max_overall_drawdown_percent", 8.0)),
            include_floating_in_daily_dd=bool(data.get("include_floating_in_daily_dd", True)),
        )


@dataclass(frozen=True)
class PositionManagementRules:
    tp_close_percentages: tuple[float, ...] = (40.0, 30.0, 30.0)
    breakeven_after_tp_index: int = 0
    allow_remove_sl: bool = False
    multi_tp_mode: MultiTpMode = MultiTpMode.SINGLE_PARTIAL
    breakeven_offset_price: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "tp_close_percentages": list(self.tp_close_percentages),
            "breakeven_after_tp_index": self.breakeven_after_tp_index,
            "allow_remove_sl": self.allow_remove_sl,
            "multi_tp_mode": self.multi_tp_mode.value,
            "breakeven_offset_price": self.breakeven_offset_price,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PositionManagementRules":
        raw_tp = data.get("tp_close_percentages", (40.0, 30.0, 30.0))
        tp_pcts = tuple(float(item) for item in raw_tp)
        raw_mode = data.get("multi_tp_mode", MultiTpMode.SINGLE_PARTIAL)
        mode = raw_mode if isinstance(raw_mode, MultiTpMode) else MultiTpMode(str(raw_mode))
        return cls(
            tp_close_percentages=tp_pcts,
            breakeven_after_tp_index=int(data.get("breakeven_after_tp_index", 0)),
            allow_remove_sl=bool(data.get("allow_remove_sl", False)),
            multi_tp_mode=mode,
            breakeven_offset_price=float(data.get("breakeven_offset_price", 0.0)),
        )


@dataclass(frozen=True)
class SessionRules:
    enabled: bool = False
    allow_asian: bool = True
    allow_london: bool = True
    allow_new_york: bool = True
    custom_start_utc: str | None = None
    custom_end_utc: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "allow_asian": self.allow_asian,
            "allow_london": self.allow_london,
            "allow_new_york": self.allow_new_york,
            "custom_start_utc": self.custom_start_utc,
            "custom_end_utc": self.custom_end_utc,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SessionRules":
        return cls(
            enabled=bool(data.get("enabled", False)),
            allow_asian=bool(data.get("allow_asian", True)),
            allow_london=bool(data.get("allow_london", True)),
            allow_new_york=bool(data.get("allow_new_york", True)),
            custom_start_utc=data.get("custom_start_utc"),
            custom_end_utc=data.get("custom_end_utc"),
        )


@dataclass(frozen=True)
class HubSettings:
    mode: HubMode = HubMode.SIMULATION
    broker_suffix: str = ""
    persist_live_mode: bool = False
    trade_rules: TradeRules = field(default_factory=TradeRules)
    risk_rules: RiskRules = field(default_factory=RiskRules)
    position_rules: PositionManagementRules = field(default_factory=PositionManagementRules)
    session_rules: SessionRules = field(default_factory=SessionRules)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "broker_suffix": self.broker_suffix,
            "persist_live_mode": self.persist_live_mode,
            "trade_rules": self.trade_rules.to_dict(),
            "risk_rules": self.risk_rules.to_dict(),
            "position_rules": self.position_rules.to_dict(),
            "session_rules": self.session_rules.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HubSettings":
        raw_mode = data.get("mode", HubMode.SIMULATION)
        mode = raw_mode if isinstance(raw_mode, HubMode) else HubMode(str(raw_mode))
        return cls(
            mode=mode,
            broker_suffix=str(data.get("broker_suffix", "")),
            persist_live_mode=bool(data.get("persist_live_mode", False)),
            trade_rules=TradeRules.from_dict(data.get("trade_rules", {})),
            risk_rules=RiskRules.from_dict(data.get("risk_rules", {})),
            position_rules=PositionManagementRules.from_dict(data.get("position_rules", {})),
            session_rules=SessionRules.from_dict(data.get("session_rules", {})),
        )
