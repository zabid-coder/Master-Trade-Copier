from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .config import RiskRules, SessionRules, TradeRules
from .dedupe import DuplicateGuard
from .entry_engine import EntryEngine
from .models import (
    AccountSnapshot,
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    MarketTick,
    NormalizedSignal,
    ProviderProfile,
    TradeDecision,
)
from .parser import ParseContext, SignalParser
from .risk import RiskEngine, is_within_session, to_utc
from .symbols import SymbolMapper
from .validation import SignalValidator, ValidationResult


@dataclass(frozen=True)
class AnalysisResult:
    signal: NormalizedSignal
    validation: ValidationResult
    decision: TradeDecision


class TradeCopierEngine:
    """Pure analysis pipeline: parse -> validate -> provider/session/kill gates -> dedupe -> entry -> risk."""

    def __init__(
        self,
        trade_rules: TradeRules | None = None,
        risk_rules: RiskRules | None = None,
        symbols: SymbolMapper | None = None,
        duplicate_guard: DuplicateGuard | None = None,
        session_rules: SessionRules | None = None,
    ) -> None:
        self.trade_rules = trade_rules or TradeRules()
        self.risk_rules = risk_rules or RiskRules()
        self.symbols = symbols or SymbolMapper()
        self.session_rules = session_rules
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
        provider: ProviderProfile | None = None,
        session_rules: SessionRules | None = None,
        kill_switch_active: bool = False,
        now: datetime | None = None,
        remember_duplicate: bool = True,
    ) -> AnalysisResult:
        """Analyze a raw Telegram message and produce a deterministic trade decision."""
        eval_now = to_utc(now) if now is not None else datetime.now(timezone.utc)
        context = ParseContext(
            provider_id=provider_id,
            telegram_chat_id=telegram_chat_id,
            telegram_message_id=telegram_message_id,
            received_at=to_utc(received_at) if received_at is not None else eval_now,
        )
        signal = self.parser.parse(raw_text, context)
        tick_sym = (tick.symbol or "").upper().strip()
        sig_sym = (signal.symbol or "").upper().strip()
        if tick_sym and sig_sym:
            broker_sym = (self.symbols.broker_symbol(sig_sym) or "").upper().strip()
            if tick_sym not in {sig_sym, broker_sym}:
                validation = self.validator.validate(signal)
                return AnalysisResult(
                    signal,
                    validation,
                    TradeDecision.skip(
                        DecisionReason.INVALID_SIGNAL,
                        signal,
                        f"TICK_SYMBOL_MISMATCH:{tick.symbol}!={signal.symbol}",
                    ),
                )
        if signal.entry is None and signal.direction is not None:
            signal = self.parser.parse(raw_text, context, live_price=tick.executable_price(signal.direction))

        validation = self.validator.validate(signal)
        if not validation.valid:
            return AnalysisResult(
                signal,
                validation,
                TradeDecision.skip(DecisionReason.INVALID_SIGNAL, signal, *validation.reasons),
            )

        if kill_switch_active:
            return AnalysisResult(
                signal,
                validation,
                TradeDecision.skip(DecisionReason.KILL_SWITCH_ACTIVE, signal, "Master kill-switch is active."),
            )

        if provider is not None:
            if not provider.enabled:
                return AnalysisResult(
                    signal,
                    validation,
                    TradeDecision.skip(DecisionReason.PROVIDER_DISABLED, signal, f"Provider '{provider.id}' is disabled."),
                )
            if provider.allowed_symbols:
                allowed = {sym.upper().strip() for sym in provider.allowed_symbols if sym.strip()}
                if allowed and (signal.symbol or "").upper() not in allowed:
                    return AnalysisResult(
                        signal,
                        validation,
                        TradeDecision.skip(
                            DecisionReason.PROVIDER_DISABLED,
                            signal,
                            f"Symbol '{signal.symbol}' is not enabled for provider '{provider.id}'.",
                        ),
                    )

        active_session_rules = session_rules if session_rules is not None else self.session_rules
        if active_session_rules is not None and not is_within_session(eval_now, active_session_rules):
            return AnalysisResult(
                signal,
                validation,
                TradeDecision.skip(
                    DecisionReason.OUTSIDE_TRADING_SESSION,
                    signal,
                    "Current UTC time is outside enabled trading sessions.",
                ),
            )

        is_dup = (
            self.duplicate_guard.check_and_remember(signal, eval_now)
            if remember_duplicate
            else self.duplicate_guard.is_duplicate(signal, eval_now)
        )
        if is_dup:
            return AnalysisResult(signal, validation, TradeDecision.skip(DecisionReason.DUPLICATE, signal))

        symbol_spec = self.symbols.get_spec(signal.symbol) if signal.symbol else None
        decision = self.entry_engine.decide(signal, tick, now=eval_now, symbol_spec=symbol_spec)
        if decision.action != DecisionAction.ENTER:
            return AnalysisResult(signal, validation, decision)

        risk_multiplier = provider.risk_multiplier if provider is not None else 1.0
        effective_risk_pct = self.risk_engine.effective_risk_percent(risk_multiplier)

        if account is not None:
            guards = self.risk_engine.check_account_guards(
                account,
                new_trade_risk_percent=effective_risk_pct,
                kill_switch_active=kill_switch_active,
            )
            if not guards.allowed:
                notes = ("AUTO_KILL_SWITCH_TRIGGERED",) if guards.should_trip_kill_switch else ()
                return AnalysisResult(signal, validation, TradeDecision.skip(guards.reasons[0], signal, *notes))

        if account is not None and symbol_info is not None and signal.direction is not None and signal.stop_loss is not None:
            volume_plan = self.risk_engine.calculate_volume(
                account=account,
                symbol=symbol_info,
                direction=signal.direction,
                entry_price=decision.executable_price or tick.executable_price(signal.direction),
                stop_loss=signal.stop_loss,
                risk_multiplier=risk_multiplier,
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
