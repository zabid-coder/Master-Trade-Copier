from __future__ import annotations

import math
from dataclasses import dataclass

from .config import RiskRules
from .models import AccountSnapshot, BrokerSymbolInfo, DecisionReason, Direction, VolumePlan


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    reasons: tuple[DecisionReason, ...] = ()


class RiskEngine:
    def __init__(self, rules: RiskRules | None = None) -> None:
        self.rules = rules or RiskRules()

    def check_account_guards(self, account: AccountSnapshot) -> GuardResult:
        reasons: list[DecisionReason] = []
        daily_limit_amount = account.balance * self.rules.daily_loss_limit_percent / 100
        if account.daily_realized_pnl <= -daily_limit_amount:
            reasons.append(DecisionReason.DAILY_LOSS_LIMIT)
        if account.open_risk_percent >= self.rules.max_open_risk_percent:
            reasons.append(DecisionReason.MAX_OPEN_RISK)
        if account.open_positions >= self.rules.max_positions:
            reasons.append(DecisionReason.MAX_POSITIONS)
        return GuardResult(not reasons, tuple(reasons))

    def calculate_volume(
        self,
        account: AccountSnapshot,
        symbol: BrokerSymbolInfo,
        direction: Direction,
        entry_price: float,
        stop_loss: float,
    ) -> VolumePlan:
        risk_percent = min(self.rules.risk_per_trade_percent, self.rules.max_risk_per_trade_percent)
        requested_risk_amount = account.equity * risk_percent / 100
        loss_per_lot = loss_per_lot_for_stop(symbol, direction, entry_price, stop_loss)
        if loss_per_lot <= 0:
            return VolumePlan(0.0, requested_risk_amount, 0.0, loss_per_lot, DecisionReason.INVALID_SIGNAL)

        raw_volume = requested_risk_amount / loss_per_lot
        volume = floor_to_step(raw_volume, symbol.volume_step)
        if volume < symbol.volume_min:
            return VolumePlan(0.0, requested_risk_amount, 0.0, loss_per_lot, DecisionReason.VOLUME_TOO_SMALL)
        volume = min(volume, symbol.volume_max)
        actual_risk_amount = round(volume * loss_per_lot, 2)
        return VolumePlan(
            volume=round(volume, 4),
            requested_risk_amount=round(requested_risk_amount, 2),
            actual_risk_amount=actual_risk_amount,
            loss_per_lot=round(loss_per_lot, 4),
        )


def loss_per_lot_for_stop(
    symbol: BrokerSymbolInfo,
    direction: Direction,
    entry_price: float,
    stop_loss: float,
) -> float:
    if symbol.tick_size <= 0 or symbol.tick_value <= 0:
        return 0.0
    distance = entry_price - stop_loss if direction == Direction.BUY else stop_loss - entry_price
    if distance <= 0:
        return 0.0
    ticks_to_stop = distance / symbol.tick_size
    return ticks_to_stop * symbol.tick_value


def floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    return math.floor(value / step) * step

