from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .config import RiskRules, TradeRules
from .dedupe import DuplicateGuard
from .entry_engine import EntryEngine
from .models import (
    AccountSnapshot,
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    MarketTick,
    NormalizedSignal,
    TradeDecision,
)
from .parser import ParseContext, SignalParser
from .risk import RiskEngine
from .symbols import SymbolMapper
from .validation import SignalValidator, ValidationResult


@dataclass(frozen=True)
class AnalysisResult:
    signal: NormalizedSignal
    validation: ValidationResult
    decision: TradeDecision


class TradeCopierEngine:
    def __init__(
        self,
        trade_rules: TradeRules | None = None,
        risk_rules: RiskRules | None = None,
        symbols: SymbolMapper | None = None,
        duplicate_guard: DuplicateGuard | None = None,
    ) -> None:
        self.trade_rules = trade_rules or TradeRules()
        self.risk_rules = risk_rules or RiskRules()
        self.symbols = symbols or SymbolMapper()
        self.parser = SignalParser(self.symbols)
        self.validator = SignalValidator(self.trade_rules, self.symbols)
        self.entry_engine = EntryEngine(self.trade_rules)
        self.risk_engine = RiskEngine(self.risk_rules)
        self.duplicate_guard = duplicate_guard or DuplicateGuard()

    def analyze_message(
        self,
        raw_text: str,
        provider_id: str,
        tick: MarketTick,
        telegram_chat_id: int | str | None = None,
        telegram_message_id: int | None = None,
        account: AccountSnapshot | None = None,
        symbol_info: BrokerSymbolInfo | None = None,
        received_at: datetime | None = None,
    ) -> AnalysisResult:
        context = ParseContext(
            provider_id=provider_id,
            telegram_chat_id=telegram_chat_id,
            telegram_message_id=telegram_message_id,
            received_at=received_at or datetime.now(timezone.utc),
        )
        signal = self.parser.parse(raw_text, context)
        validation = self.validator.validate(signal)
        if not validation.valid:
            return AnalysisResult(signal, validation, TradeDecision.skip(DecisionReason.INVALID_SIGNAL, signal, *validation.reasons))

        if self.duplicate_guard.check_and_remember(signal):
            return AnalysisResult(signal, validation, TradeDecision.skip(DecisionReason.DUPLICATE, signal))

        decision = self.entry_engine.decide(signal, tick)
        if decision.action != DecisionAction.ENTER:
            return AnalysisResult(signal, validation, decision)

        if account is not None:
            guards = self.risk_engine.check_account_guards(account)
            if not guards.allowed:
                return AnalysisResult(signal, validation, TradeDecision.skip(guards.reasons[0], signal))

        if account is not None and symbol_info is not None and signal.direction is not None and signal.stop_loss is not None:
            volume_plan = self.risk_engine.calculate_volume(
                account=account,
                symbol=symbol_info,
                direction=signal.direction,
                entry_price=decision.executable_price or tick.executable_price(signal.direction),
                stop_loss=signal.stop_loss,
            )
            if volume_plan.reason != DecisionReason.OK:
                return AnalysisResult(signal, validation, TradeDecision.skip(volume_plan.reason, signal))
            decision = TradeDecision(
                action=decision.action,
                reason=decision.reason,
                signal_fingerprint=decision.signal_fingerprint,
                executable_price=decision.executable_price,
                effective_rr=decision.effective_rr,
                volume_plan=volume_plan,
                notes=decision.notes,
            )

        return AnalysisResult(signal, validation, decision)

