from __future__ import annotations

from dataclasses import dataclass

from .config import TradeRules
from .models import Direction, NormalizedSignal
from .symbols import SymbolMapper


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reasons: tuple[str, ...] = ()


class SignalValidator:
    def __init__(self, rules: TradeRules | None = None, symbols: SymbolMapper | None = None) -> None:
        self.rules = rules or TradeRules()
        self.symbols = symbols or SymbolMapper()

    def validate(self, signal: NormalizedSignal) -> ValidationResult:
        reasons: list[str] = []
        if signal.parser_confidence < self.rules.min_parser_confidence:
            reasons.append("LOW_CONFIDENCE")
        if not signal.symbol:
            reasons.append("NO_SYMBOL")
        elif not self.symbols.supports(signal.symbol):
            reasons.append("UNSUPPORTED_SYMBOL")
        if signal.direction is None:
            reasons.append("NO_DIRECTION")
        if signal.entry is None:
            reasons.append("NO_ENTRY")
        if signal.stop_loss is None:
            reasons.append("NO_SL")
        if not signal.take_profits:
            reasons.append("NO_TP")

        if reasons:
            return ValidationResult(False, tuple(reasons))

        assert signal.direction is not None
        assert signal.entry is not None
        assert signal.stop_loss is not None

        if signal.entry.low <= 0:
            reasons.append("INVALID_ENTRY")
        if signal.stop_loss <= 0:
            reasons.append("INVALID_SL")
        elif signal.direction == Direction.BUY:
            if signal.stop_loss >= signal.entry.low:
                reasons.append("INVALID_SL")
        else:
            if signal.stop_loss <= signal.entry.high:
                reasons.append("INVALID_SL")

        if signal.direction == Direction.BUY:
            invalid_tps = [tp for tp in signal.take_profits if tp <= 0 or tp <= signal.entry.high]
        else:
            invalid_tps = [tp for tp in signal.take_profits if tp <= 0 or tp >= signal.entry.low]
        if invalid_tps:
            reasons.append("INVALID_TP")

        return ValidationResult(not reasons, tuple(reasons))
