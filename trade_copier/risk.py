from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR

from .config import RiskRules, SessionRules
from .models import AccountSnapshot, BrokerSymbolInfo, DecisionReason, Direction, VolumePlan


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    reasons: tuple[DecisionReason, ...] = ()
    should_trip_kill_switch: bool = False

    @property
    def overall_dd_breached(self) -> bool:
        return DecisionReason.MAX_OVERALL_DRAWDOWN in self.reasons


class RiskEngine:
    """Evaluates prop-firm account guards and calculates Decimal-floored position sizes."""

    def __init__(self, rules: RiskRules | None = None) -> None:
        self.rules = rules or RiskRules()

    def effective_risk_percent(self, risk_multiplier: float = 1.0) -> float:
        """Compute per-trade risk percent scaled by provider multiplier and capped at max risk."""
        multiplier = max(0.0, float(risk_multiplier))
        return min(self.rules.risk_per_trade_percent * multiplier, self.rules.max_risk_per_trade_percent)

    def check_account_guards(
        self,
        account: AccountSnapshot,
        *,
        new_trade_risk_percent: float = 0.0,
        kill_switch_active: bool = False,
    ) -> GuardResult:
        """Evaluate kill-switch, daily DD, overall peak DD, projected open risk, and position caps."""
        reasons: list[DecisionReason] = []
        should_trip_kill_switch = False

        if kill_switch_active:
            reasons.append(DecisionReason.KILL_SWITCH_ACTIVE)

        daily_baseline = (
            account.daily_starting_equity
            if account.daily_starting_equity is not None and account.daily_starting_equity > 0
            else account.balance
        )
        daily_limit_amount = daily_baseline * self.rules.daily_loss_limit_percent / 100
        floating_loss = min(0.0, account.floating_pnl) if self.rules.include_floating_in_daily_dd else 0.0
        effective_daily_pnl = account.daily_realized_pnl + floating_loss
        if daily_baseline > 0 and effective_daily_pnl <= -daily_limit_amount:
            reasons.append(DecisionReason.DAILY_LOSS_LIMIT)

        peak = (
            account.peak_equity
            if account.peak_equity is not None and account.peak_equity > 0
            else max(account.balance, account.equity)
        )
        if peak > 0:
            overall_dd_pct = (peak - account.equity) / peak * 100.0
            if overall_dd_pct >= self.rules.max_overall_drawdown_percent:
                reasons.append(DecisionReason.MAX_OVERALL_DRAWDOWN)
                should_trip_kill_switch = True

        if new_trade_risk_percent > 0:
            if account.open_risk_percent + new_trade_risk_percent > self.rules.max_open_risk_percent + 1e-9:
                reasons.append(DecisionReason.MAX_OPEN_RISK)
        elif account.open_risk_percent >= self.rules.max_open_risk_percent:
            reasons.append(DecisionReason.MAX_OPEN_RISK)

        if account.open_positions >= self.rules.max_positions:
            reasons.append(DecisionReason.MAX_POSITIONS)

        return GuardResult(
            allowed=not reasons,
            reasons=tuple(reasons),
            should_trip_kill_switch=should_trip_kill_switch,
        )

    def calculate_volume(
        self,
        account: AccountSnapshot,
        symbol: BrokerSymbolInfo,
        direction: Direction,
        entry_price: float,
        stop_loss: float,
        risk_multiplier: float = 1.0,
    ) -> VolumePlan:
        """Calculate broker-aligned position volume using exact Decimal step flooring."""
        risk_percent = self.effective_risk_percent(risk_multiplier)
        requested_risk_amount = account.equity * risk_percent / 100
        loss_per_lot = loss_per_lot_for_stop(symbol, direction, entry_price, stop_loss)
        if loss_per_lot <= 0:
            return VolumePlan(0.0, round(requested_risk_amount, 2), 0.0, loss_per_lot, DecisionReason.INVALID_SIGNAL)

        raw_volume = requested_risk_amount / loss_per_lot
        volume = floor_to_step(raw_volume, symbol.volume_step)
        if volume < symbol.volume_min:
            return VolumePlan(
                0.0,
                round(requested_risk_amount, 2),
                0.0,
                round(loss_per_lot, 4),
                DecisionReason.VOLUME_TOO_SMALL,
            )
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
    """Floor a positive quantity down to an exact multiple of step without IEEE-754 truncation."""
    if step <= 0 or not math.isfinite(value) or not math.isfinite(step):
        return float(value)
    step_dec = Decimal(str(step))
    if step_dec <= 0:
        return float(value)
    value_dec = Decimal(str(value))
    steps = (value_dec / step_dec).to_integral_value(rounding=ROUND_FLOOR)
    return float(steps * step_dec)


def is_within_session(now_utc: datetime, rules: SessionRules) -> bool:
    """Return True if session filtering is disabled or now_utc falls inside an enabled UTC window."""
    if not rules.enabled:
        return True

    utc_dt = to_utc(now_utc)
    minute_of_day = utc_dt.hour * 60 + utc_dt.minute

    if rules.allow_asian and 0 <= minute_of_day < 8 * 60:
        return True
    if rules.allow_london and 7 * 60 <= minute_of_day < 16 * 60:
        return True
    if rules.allow_new_york and 12 * 60 <= minute_of_day < 21 * 60:
        return True

    if rules.custom_start_utc and rules.custom_end_utc:
        start_m = _parse_hhmm(rules.custom_start_utc)
        end_m = _parse_hhmm(rules.custom_end_utc)
        if start_m is not None and end_m is not None:
            if start_m < end_m:
                if start_m <= minute_of_day < end_m:
                    return True
            elif start_m > end_m:
                if minute_of_day >= start_m or minute_of_day < end_m:
                    return True

    return False


def to_utc(dt: datetime) -> datetime:
    """Normalize naive or aware datetime values to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_hhmm(value: str) -> int | None:
    parts = value.strip().split(":")
    if len(parts) not in (1, 2):
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) == 2 else 0
    except ValueError:
        return None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    return hour * 60 + minute
