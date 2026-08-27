from __future__ import annotations

from dataclasses import dataclass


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


@dataclass(frozen=True)
class RiskRules:
    risk_per_trade_percent: float = 0.50
    max_risk_per_trade_percent: float = 2.00
    daily_loss_limit_percent: float = 3.00
    max_open_risk_percent: float = 2.00
    max_positions: int = 4


@dataclass(frozen=True)
class PositionManagementRules:
    tp_close_percentages: tuple[float, ...] = (40.0, 30.0, 30.0)
    breakeven_after_tp_index: int = 0
    allow_remove_sl: bool = False

