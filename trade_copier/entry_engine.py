from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .config import TradeRules
from .models import (
    DecisionAction,
    DecisionReason,
    Direction,
    MarketTick,
    NormalizedSignal,
    SymbolSpec,
    TradeDecision,
)
from .risk import to_utc


class EntryEngine:
    """Evaluates signal expiration, spread, R:R, and price proximity against trade/symbol rules."""

    def __init__(self, rules: TradeRules | None = None) -> None:
        self.rules = rules or TradeRules()

    def decide(
        self,
        signal: NormalizedSignal,
        tick: MarketTick,
        *,
        now: datetime | None = None,
        symbol_spec: SymbolSpec | None = None,
    ) -> TradeDecision:
        """Return ENTER, WAIT, or SKIP for a normalized signal given the current market tick."""
        if signal.direction is None or signal.entry is None or signal.stop_loss is None or not signal.take_profits:
            return TradeDecision.skip(DecisionReason.INVALID_SIGNAL, signal, "Signal is missing required trading fields.")

        if self.rules.signal_expiration_minutes > 0:
            current_time = to_utc(now) if now is not None else datetime.now(timezone.utc)
            received_at = to_utc(signal.received_at)
            if current_time - received_at >= timedelta(minutes=self.rules.signal_expiration_minutes):
                return TradeDecision.skip(
                    DecisionReason.SIGNAL_EXPIRED,
                    signal,
                    f"Signal exceeded {self.rules.signal_expiration_minutes}m expiration window.",
                )

        max_spread = symbol_spec.max_spread if symbol_spec is not None else self.rules.max_spread_price
        entry_tolerance = symbol_spec.entry_tolerance if symbol_spec is not None else self.rules.entry_tolerance_price
        max_wait_deviation = (
            symbol_spec.max_wait_deviation if symbol_spec is not None else self.rules.max_wait_price_deviation
        )

        if tick.spread > max_spread + 1e-12:
            return TradeDecision(
                action=DecisionAction.WAIT,
                reason=DecisionReason.SPREAD_TOO_HIGH,
                signal_fingerprint=signal.fingerprint(),
                notes=(f"Spread {tick.spread:.5f} exceeds {max_spread:.5f}.",),
            )

        price = tick.executable_price(signal.direction)
        rr = effective_rr(signal, price, self.rules.rr_target_index)
        if rr is None:
            return TradeDecision.skip(DecisionReason.PRICE_TOO_FAR, signal, "Target or stop is no longer reachable.")
        if rr < self.rules.min_executable_rr:
            return TradeDecision(
                action=DecisionAction.SKIP,
                reason=DecisionReason.DEGRADED_RR,
                signal_fingerprint=signal.fingerprint(),
                executable_price=price,
                effective_rr=rr,
                notes=(f"Effective RR {rr:.2f} is below {self.rules.min_executable_rr:.2f}.",),
            )

        entry = signal.entry
        if entry.contains(price) or entry.distance_from(price) <= entry_tolerance + 1e-12:
            return TradeDecision(
                action=DecisionAction.ENTER,
                reason=DecisionReason.OK,
                signal_fingerprint=signal.fingerprint(),
                executable_price=price,
                effective_rr=rr,
            )

        if _is_chasing(signal.direction, price, entry.low, entry.high):
            if entry.distance_from(price) > max_wait_deviation + 1e-12:
                return TradeDecision(
                    action=DecisionAction.SKIP,
                    reason=DecisionReason.PRICE_TOO_FAR,
                    signal_fingerprint=signal.fingerprint(),
                    executable_price=price,
                    effective_rr=rr,
                    notes=("Price moved too far beyond the entry zone.",),
                )
            return TradeDecision(
                action=DecisionAction.WAIT,
                reason=DecisionReason.WAITING_FOR_ENTRY,
                signal_fingerprint=signal.fingerprint(),
                executable_price=price,
                effective_rr=rr,
                notes=("Price is beyond the entry zone; wait for a retrace.",),
            )

        if self.rules.enter_better_price:
            return TradeDecision(
                action=DecisionAction.ENTER,
                reason=DecisionReason.OK,
                signal_fingerprint=signal.fingerprint(),
                executable_price=price,
                effective_rr=rr,
                notes=("Entered at a better-than-zone price by configuration.",),
            )

        return TradeDecision(
            action=DecisionAction.WAIT,
            reason=DecisionReason.WAITING_FOR_ENTRY,
            signal_fingerprint=signal.fingerprint(),
            executable_price=price,
            effective_rr=rr,
            notes=("Price is outside the entry zone; wait for confirmation.",),
        )


def effective_rr(signal: NormalizedSignal, executable_price: float, target_index: int = 0) -> float | None:
    if signal.direction is None or signal.stop_loss is None or not signal.take_profits:
        return None
    target_index = max(0, min(target_index, len(signal.take_profits) - 1))
    target = signal.take_profits[target_index]

    if signal.direction == Direction.BUY:
        risk = executable_price - signal.stop_loss
        reward = target - executable_price
    else:
        risk = signal.stop_loss - executable_price
        reward = executable_price - target

    if risk <= 0 or reward <= 0:
        return None
    return round(reward / risk, 4)


def _is_chasing(direction: Direction, price: float, entry_low: float, entry_high: float) -> bool:
    if direction == Direction.BUY:
        return price > entry_high
    return price < entry_low
