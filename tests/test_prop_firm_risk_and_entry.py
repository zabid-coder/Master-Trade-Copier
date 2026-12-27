from __future__ import annotations

from datetime import datetime, timedelta, timezone

from trade_copier.config import RiskRules, SessionRules, TradeRules
from trade_copier.entry_engine import EntryEngine
from trade_copier.models import (
    AccountSnapshot,
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    MarketTick,
    NormalizedSignal,
    ProviderProfile,
)
from trade_copier.orchestrator import TradeCopierEngine
from trade_copier.risk import RiskEngine, floor_to_step, is_within_session
from trade_copier.symbols import SymbolMapper


def test_decimal_floor_to_step_avoids_ieee754_truncation() -> None:
    assert floor_to_step(0.29, 0.01) == 0.29
    assert floor_to_step(0.57, 0.01) == 0.57
    assert floor_to_step(0.137, 0.01) == 0.13
    assert floor_to_step(1.9999, 0.05) == 1.95
    assert floor_to_step(0.5, 0.0) == 0.5


def test_prop_firm_floating_daily_dd_and_overall_dd_and_projected_risk() -> None:
    engine = RiskEngine(
        RiskRules(
            risk_per_trade_percent=1.0,
            daily_loss_limit_percent=3.0,
            max_overall_drawdown_percent=8.0,
            max_open_risk_percent=2.0,
            include_floating_in_daily_dd=True,
        )
    )
    # Realized -200 + floating -150 = -350 <= -300 (3% of 10k)
    daily = engine.check_account_guards(
        AccountSnapshot(
            balance=10_000,
            equity=9_850,
            daily_realized_pnl=-200.0,
            floating_pnl=-150.0,
            peak_equity=10_000,
        )
    )
    assert not daily.allowed
    assert DecisionReason.DAILY_LOSS_LIMIT in daily.reasons
    assert daily.overall_dd_breached is False
    assert daily.should_trip_kill_switch is False

    # Overall DD: peak 10k, equity 9150 -> 8.5% >= 8.0%
    overall = engine.check_account_guards(
        AccountSnapshot(balance=9_200, equity=9_150, peak_equity=10_000)
    )
    assert not overall.allowed
    assert DecisionReason.MAX_OVERALL_DRAWDOWN in overall.reasons
    assert overall.overall_dd_breached is True
    assert overall.should_trip_kill_switch is True

    # Projected open risk: existing 1.5% + new 1.0% = 2.5% > 2.0%
    projected = engine.check_account_guards(
        AccountSnapshot(balance=10_000, equity=10_000, open_risk_percent=1.5),
        new_trade_risk_percent=1.0,
    )
    assert not projected.allowed
    assert DecisionReason.MAX_OPEN_RISK in projected.reasons

    # Exact cap: existing 1.0% + new 1.0% = 2.0% <= 2.0% -> allowed
    at_cap = engine.check_account_guards(
        AccountSnapshot(balance=10_000, equity=10_000, open_risk_percent=1.0),
        new_trade_risk_percent=1.0,
    )
    assert at_cap.allowed


def test_prop_firm_daily_starting_equity_positive_floating_and_toggle() -> None:
    # With include_floating_in_daily_dd=False, floating losses do not trigger daily DD
    no_float_engine = RiskEngine(
        RiskRules(
            daily_loss_limit_percent=3.0,
            max_overall_drawdown_percent=10.0,
            include_floating_in_daily_dd=False,
        )
    )
    res = no_float_engine.check_account_guards(
        AccountSnapshot(
            balance=10_000,
            equity=9_500,
            daily_realized_pnl=-100.0,
            floating_pnl=-500.0,
            daily_starting_equity=10_000,
            peak_equity=10_000,
        )
    )
    assert res.allowed

    # Positive floating_pnl should not offset realized loss past daily_starting_equity
    float_engine = RiskEngine(
        RiskRules(daily_loss_limit_percent=3.0, max_overall_drawdown_percent=10.0)
    )
    breached = float_engine.check_account_guards(
        AccountSnapshot(
            balance=10_000,
            equity=10_100,
            daily_realized_pnl=-300.0,
            floating_pnl=400.0,
            daily_starting_equity=10_000,
            peak_equity=10_000,
        )
    )
    assert not breached.allowed
    assert DecisionReason.DAILY_LOSS_LIMIT in breached.reasons

    # Kill switch active guard
    killed = float_engine.check_account_guards(
        AccountSnapshot(balance=10_000, equity=10_000),
        kill_switch_active=True,
    )
    assert not killed.allowed
    assert DecisionReason.KILL_SWITCH_ACTIVE in killed.reasons


def test_session_filter_utc_windows_and_custom_range() -> None:
    disabled = SessionRules(enabled=False, allow_asian=False, allow_london=False, allow_new_york=False)
    assert is_within_session(datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc), disabled) is True

    rules = SessionRules(enabled=True, allow_asian=False, allow_london=True, allow_new_york=True)
    assert is_within_session(datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc), rules) is False
    assert is_within_session(datetime(2026, 12, 27, 9, 30, tzinfo=timezone.utc), rules) is True
    assert is_within_session(datetime(2026, 12, 27, 15, 0, tzinfo=timezone.utc), rules) is True
    assert is_within_session(datetime(2026, 12, 27, 21, 0, tzinfo=timezone.utc), rules) is False

    # Non-UTC aware datetime converted properly (UTC+2 09:00 -> 07:00 UTC, London start)
    utc_plus_2 = timezone(timedelta(hours=2))
    assert is_within_session(datetime(2026, 12, 27, 9, 0, tzinfo=utc_plus_2), rules) is True

    # Custom UTC range including overnight wrap-around
    custom_only = SessionRules(
        enabled=True,
        allow_asian=False,
        allow_london=False,
        allow_new_york=False,
        custom_start_utc="22:00",
        custom_end_utc="02:30",
    )
    assert is_within_session(datetime(2026, 12, 27, 23, 15, tzinfo=timezone.utc), custom_only) is True
    assert is_within_session(datetime(2026, 12, 27, 2, 0, tzinfo=timezone.utc), custom_only) is True
    assert is_within_session(datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc), custom_only) is False


def test_entry_engine_expires_stale_signal_and_uses_eurusd_spread_limit() -> None:
    mapper = SymbolMapper()
    eur_spec = mapper.get_spec("EURUSD")
    old_sig = NormalizedSignal(
        provider_id="fx",
        telegram_chat_id=None,
        telegram_message_id=None,
        raw_text="BUY EURUSD 1.0850 SL 1.0800 TP 1.0950",
        symbol="EURUSD",
        direction=Direction.BUY,
        entry=Entry.market(1.0850),
        stop_loss=1.0800,
        take_profits=(1.0950,),
        parser_confidence=0.99,
        received_at=datetime(2026, 12, 27, 8, 0, tzinfo=timezone.utc),
    )
    expired = EntryEngine(TradeRules(signal_expiration_minutes=60)).decide(
        old_sig,
        MarketTick("EURUSD", bid=1.0849, ask=1.0850),
        now=datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc),
        symbol_spec=eur_spec,
    )
    assert expired.action == DecisionAction.SKIP
    assert expired.reason == DecisionReason.SIGNAL_EXPIRED

    wide_spread = EntryEngine().decide(
        old_sig,
        MarketTick("EURUSD", bid=1.0840, ask=1.0850),  # 10 pips spread > 3.5 pips default
        now=datetime(2026, 12, 27, 8, 5, tzinfo=timezone.utc),
        symbol_spec=eur_spec,
    )
    assert wide_spread.action == DecisionAction.WAIT
    assert wide_spread.reason == DecisionReason.SPREAD_TOO_HIGH

    # Within EURUSD spread (1 pip) and tolerance (5 pips = 0.0005) -> ENTER
    ok_eur = EntryEngine().decide(
        old_sig,
        MarketTick("EURUSD", bid=1.0851, ask=1.0852),
        now=datetime(2026, 12, 27, 8, 5, tzinfo=timezone.utc),
        symbol_spec=eur_spec,
    )
    assert ok_eur.action == DecisionAction.ENTER
    assert ok_eur.reason == DecisionReason.OK


def test_orchestrator_applies_provider_multiplier_kill_switch_session_and_live_quote() -> None:
    engine = TradeCopierEngine()
    symbol = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    account = AccountSnapshot(balance=10_000, equity=10_000)
    tick = MarketTick("XAUUSD", bid=3373.8, ask=3374.0)
    raw = "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385"

    halved = engine.analyze_message(
        raw,
        "vip",
        tick,
        account=account,
        symbol_info=symbol,
        provider=ProviderProfile(id="vip", name="VIP", enabled=True, risk_multiplier=0.5),
    )
    assert halved.decision.action == DecisionAction.ENTER
    assert halved.decision.volume_plan is not None
    assert halved.decision.volume_plan.requested_risk_amount == 25.0

    # Killed request should be skipped and must NOT poison dedupe cache
    killed = engine.analyze_message(
        raw,
        "vip2",
        tick,
        account=account,
        symbol_info=symbol,
        kill_switch_active=True,
    )
    assert killed.decision.action == DecisionAction.SKIP
    assert killed.decision.reason == DecisionReason.KILL_SWITCH_ACTIVE

    after_unkill = engine.analyze_message(
        raw,
        "vip2",
        tick,
        account=account,
        symbol_info=symbol,
        kill_switch_active=False,
    )
    assert after_unkill.decision.action == DecisionAction.ENTER

    # Disabled provider & disallowed symbol
    disabled_provider = engine.analyze_message(
        raw,
        "vip3",
        tick,
        account=account,
        symbol_info=symbol,
        provider=ProviderProfile(id="vip3", name="VIP3", enabled=False),
    )
    assert disabled_provider.decision.action == DecisionAction.SKIP
    assert disabled_provider.decision.reason == DecisionReason.PROVIDER_DISABLED

    fx_only_provider = engine.analyze_message(
        raw,
        "vip4",
        tick,
        account=account,
        symbol_info=symbol,
        provider=ProviderProfile(id="vip4", name="VIP4", enabled=True, allowed_symbols=("EURUSD",)),
    )
    assert fx_only_provider.decision.action == DecisionAction.SKIP
    assert fx_only_provider.decision.reason == DecisionReason.PROVIDER_DISABLED

    # Outside trading session
    outside_session = engine.analyze_message(
        raw,
        "vip5",
        tick,
        account=account,
        symbol_info=symbol,
        session_rules=SessionRules(enabled=True, allow_asian=False, allow_london=True, allow_new_york=False),
        now=datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc),
        received_at=datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc),
    )
    assert outside_session.decision.action == DecisionAction.SKIP
    assert outside_session.decision.reason == DecisionReason.OUTSIDE_TRADING_SESSION

    # BUY NOW without explicit entry anchors to live tick ask price
    buy_now = engine.analyze_message(
        "BUY NOW GOLD\nSL 3365\nTP1 3390",
        "vip_now",
        tick,
        account=account,
        symbol_info=symbol,
    )
    assert buy_now.decision.action == DecisionAction.ENTER
    assert buy_now.signal.entry is not None
    assert buy_now.signal.entry.low == 3374.0

    # Overall DD breach sets AUTO_KILL_SWITCH_TRIGGERED note
    dd_breach = engine.analyze_message(
        "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3390",
        "vip_dd",
        tick,
        account=AccountSnapshot(balance=9_200, equity=9_150, peak_equity=10_000),
        symbol_info=symbol,
    )
    assert dd_breach.decision.action == DecisionAction.SKIP
    assert dd_breach.decision.reason == DecisionReason.MAX_OVERALL_DRAWDOWN
    assert "AUTO_KILL_SWITCH_TRIGGERED" in dd_breach.decision.notes


def test_orchestrator_skips_tick_symbol_mismatch_and_whitespace_allowed_symbols() -> None:
    engine = TradeCopierEngine()
    xau_tick = MarketTick("XAUUSD", bid=3373.8, ask=3374.0)
    mismatch = engine.analyze_message(
        "BUY NOW EURUSD\nSL 1.0800\nTP1 1.0950",
        "fx_desk",
        xau_tick,
    )
    assert mismatch.decision.action == DecisionAction.SKIP
    assert mismatch.decision.reason == DecisionReason.INVALID_SIGNAL
    assert any("TICK_SYMBOL_MISMATCH:XAUUSD!=EURUSD" in note for note in mismatch.decision.notes)
    assert mismatch.signal.entry is None

    # Whitespace-only allowed_symbols should not block all symbols
    allowed_blank = engine.analyze_message(
        "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3390",
        "ws_prov",
        xau_tick,
        provider=ProviderProfile(id="ws_prov", name="WS", enabled=True, allowed_symbols=("   ", "")),
    )
    assert allowed_blank.decision.action == DecisionAction.ENTER
