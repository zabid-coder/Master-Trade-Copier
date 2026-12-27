from __future__ import annotations

import pytest

from trade_copier import __version__
from trade_copier.config import HubSettings, PositionManagementRules, RiskRules, SessionRules, TradeRules
from trade_copier.models import (
    AccountSnapshot,
    BrokerAccountInfo,
    BrokerSymbolInfo,
    DecisionReason,
    Direction,
    HubMode,
    ManagementAction,
    MultiTpMode,
    OrderExecutionResult,
    PositionRecord,
    PositionStatus,
    ProviderProfile,
    SignalStatus,
    SymbolSpec,
)
from trade_copier.state import PositionStateMachine, SignalStateMachine
from trade_copier.symbols import SymbolMapper


def test_package_version_is_2_0_0() -> None:
    assert __version__ == "2.0.0"


def test_default_symbol_catalog_covers_metals_fx_indices_crypto() -> None:
    mapper = SymbolMapper()
    assert mapper.canonical_from_text("BUY GOLD 3375") == "XAUUSD"
    assert mapper.canonical_from_text("SELL EUR/USD 1.0850") == "EURUSD"
    assert mapper.canonical_from_text("BUY NASDAQ 21500") == "NAS100"
    assert mapper.canonical_from_text("SELL BITCOIN 95000") == "BTCUSD"
    assert mapper.supports("XAUUSD") is True
    assert mapper.supports("EURUSD") is True
    assert mapper.supports("UNKNOWNXYZ") is False


def test_default_catalog_has_all_15_expected_symbols() -> None:
    catalog = SymbolMapper.default_catalog()
    expected = {
        "XAUUSD",
        "XAGUSD",
        "EURUSD",
        "GBPUSD",
        "USDJPY",
        "GBPJPY",
        "AUDUSD",
        "USDCAD",
        "USDCHF",
        "US30",
        "NAS100",
        "SPX500",
        "GER40",
        "BTCUSD",
        "ETHUSD",
    }
    assert set(catalog.keys()) == expected
    assert catalog["XAUUSD"].digits == 2
    assert catalog["XAUUSD"].max_spread == 0.80
    assert catalog["EURUSD"].digits == 5
    assert catalog["USDJPY"].digits == 3
    assert isinstance(catalog["XAUUSD"].to_broker_info(), BrokerSymbolInfo)


def test_broker_suffix_and_explicit_override() -> None:
    mapper = SymbolMapper()
    mapper.set_broker_suffix("m")
    assert mapper.broker_symbol("XAUUSD") == "XAUUSDm"
    assert mapper.broker_symbol("EURUSD") == "EURUSDm"

    mapper.set_symbol_override("XAUUSD", "GOLD.pro")
    assert mapper.broker_symbol("XAUUSD") == "GOLD.pro"
    assert mapper.broker_symbol("EURUSD") == "EURUSDm"

    # Re-applying suffix preserves explicit per-symbol override
    mapper.set_broker_suffix(".raw")
    assert mapper.broker_symbol("XAUUSD") == "GOLD.pro"
    assert mapper.broker_symbol("EURUSD") == "EURUSD.raw"


def test_disabled_symbol_is_not_supported() -> None:
    mapper = SymbolMapper()
    mapper.set_symbol_enabled("BTCUSD", False)
    assert mapper.canonical_from_text("BUY BTCUSD 90000") == "BTCUSD"
    assert mapper.supports("BTCUSD") is False


def test_custom_v1_symbol_mapper_backwards_compatible() -> None:
    mapper = SymbolMapper(
        provider_aliases={"GOLD": "XAUUSD"},
        broker_symbols={"XAUUSD": "XAUUSD.vip"},
    )
    assert mapper.canonical_from_text("BUY GOLD 3375") == "XAUUSD"
    assert mapper.broker_symbol("XAUUSD") == "XAUUSD.vip"
    assert mapper.supports("XAUUSD") is True
    assert mapper.supports("EURUSD") is False


def test_hub_settings_round_trip() -> None:
    settings = HubSettings(
        mode=HubMode.DEMO,
        broker_suffix=".raw",
        trade_rules=TradeRules(min_executable_rr=1.5),
        risk_rules=RiskRules(max_overall_drawdown_percent=8.0, include_floating_in_daily_dd=True),
        position_rules=PositionManagementRules(
            multi_tp_mode=MultiTpMode.SPLIT_TICKETS,
            breakeven_offset_price=0.5,
        ),
        session_rules=SessionRules(enabled=True, allow_london=True, allow_new_york=True, allow_asian=False),
    )
    restored = HubSettings.from_dict(settings.to_dict())
    assert restored == settings


def test_symbol_spec_and_provider_profile_round_trip() -> None:
    spec = SymbolMapper.default_catalog()["XAUUSD"]
    assert SymbolSpec.from_dict(spec.to_dict()) == spec

    profile = ProviderProfile(
        id="prov_1",
        name="Alpha Gold",
        chat_ref="@alphagold",
        enabled=True,
        risk_multiplier=1.25,
        allowed_symbols=("XAUUSD", "EURUSD"),
    )
    assert ProviderProfile.from_dict(profile.to_dict()) == profile


def test_models_enums_and_backwards_compatible_constructors() -> None:
    info = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    assert info.stops_level == 0
    assert info.filling_mode == 0

    snap = AccountSnapshot(balance=10_000.0, equity=9_900.0)
    assert snap.floating_pnl == 0.0
    assert snap.peak_equity is None
    assert snap.daily_starting_equity is None

    acct = BrokerAccountInfo(login=12345, server="Demo-Server", trade_mode="DEMO", balance=10_000.0, equity=10_000.0)
    assert acct.trade_mode == "DEMO"

    pos = PositionRecord(
        ticket=1001,
        canonical_symbol="XAUUSD",
        broker_symbol="XAUUSD",
        direction=Direction.BUY,
        initial_volume=0.10,
        remaining_volume=0.10,
        open_price=3375.0,
        stop_loss=3365.0,
        take_profits=(3385.0, 3395.0),
    )
    assert pos.status == PositionStatus.OPEN

    res = OrderExecutionResult(success=True, ticket=1001, price=3375.0, volume=0.10)
    assert res.success is True

    for reason in (
        DecisionReason.KILL_SWITCH_ACTIVE,
        DecisionReason.PROVIDER_DISABLED,
        DecisionReason.OUTSIDE_TRADING_SESSION,
        DecisionReason.MAX_OVERALL_DRAWDOWN,
        DecisionReason.SIGNAL_EXPIRED,
        DecisionReason.LIVE_ACCOUNT_BLOCKED,
        DecisionReason.REMOVE_SL_FORBIDDEN,
        DecisionReason.MT5_EXECUTION_FAILED,
    ):
        assert isinstance(reason.value, str)

    assert ManagementAction.CANCEL_WAITING.value == "CANCEL_WAITING"
    assert ManagementAction.REMOVE_SL.value == "REMOVE_SL"


def test_signal_state_machine_allows_waiting_to_cancelled() -> None:
    sm = SignalStateMachine(SignalStatus.WAITING_ENTRY)
    sm.transition(SignalStatus.CANCELLED)
    assert sm.status == SignalStatus.CANCELLED
    with pytest.raises(ValueError):
        sm.transition(SignalStatus.OPEN)


def test_position_state_machine_transitions() -> None:
    pm = PositionStateMachine()
    assert pm.status == PositionStatus.OPEN
    pm.transition(PositionStatus.PARTIAL_TP)
    pm.transition(PositionStatus.BREAKEVEN)
    pm.transition(PositionStatus.CLOSED)
    assert pm.status == PositionStatus.CLOSED
    with pytest.raises(ValueError):
        pm.transition(PositionStatus.OPEN)
