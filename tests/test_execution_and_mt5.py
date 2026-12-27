from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from trade_copier.config import PositionManagementRules
from trade_copier.execution import ExecutionService
from trade_copier.models import (
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    HubMode,
    ManagementAction,
    ManagementCommand,
    MarketTick,
    MultiTpMode,
    NormalizedSignal,
    PositionStatus,
    SignalStatus,
    TradeDecision,
    VolumePlan,
)
from trade_copier.mt5_adapter import (
    MT5ConnectionError,
    MarketOrderRequest,
    MetaTrader5Gateway,
    PaperBrokerGateway,
    select_filling_mode,
)
from trade_copier.position_manager import PositionManager, plan_multi_tp_slices
from trade_copier.storage import Storage
from trade_copier.validation import ValidationResult


class FakeMT5:
    """Minimal dependency-injected MetaTrader5 mock for deterministic unit tests."""

    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_RETCODE_PLACED = 10008
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2

    def __init__(
        self,
        *,
        trade_mode: int = 0,
        filling_mode: int = 2,
        stops_level: int = 0,
        digits: int = 2,
        point: float = 0.01,
        visible: bool = True,
        bid: float = 3373.8,
        ask: float = 3374.0,
        check_retcode: int = 0,
        send_retcode: int = 10009,
        symbols: set[str] | None = None,
    ) -> None:
        self.initialized = False
        self.shutdown_called = False
        self.trade_mode = trade_mode
        self.filling_mode = filling_mode
        self.stops_level = stops_level
        self.digits = digits
        self.point = point
        self.visible = visible
        self.bid = bid
        self.ask = ask
        self.check_retcode = check_retcode
        self.send_retcode = send_retcode
        self.symbols = symbols if symbols is not None else {"XAUUSD", "XAUUSDm", "GOLD.pro", "EURUSD"}
        self.sent_requests: list[dict[str, Any]] = []
        self.checked_requests: list[dict[str, Any]] = []
        self.selected_symbols: list[str] = []
        self.next_ticket = 70001
        self.open_positions: list[SimpleNamespace] = []

    def initialize(self) -> bool:
        self.initialized = True
        return True

    def shutdown(self) -> None:
        self.shutdown_called = True
        self.initialized = False

    def last_error(self) -> tuple[int, str]:
        return (1, "OK")

    def account_info(self) -> SimpleNamespace:
        return SimpleNamespace(
            login=555001,
            server="Mock-MT5-Server",
            currency="USD",
            trade_mode=self.trade_mode,
            balance=10000.0,
            equity=10000.0,
            profit=0.0,
            margin_free=9500.0,
            leverage=100,
            company="MockBroker",
        )

    def symbol_info(self, symbol: str) -> SimpleNamespace | None:
        if symbol not in self.symbols:
            return None
        return SimpleNamespace(
            name=symbol,
            visible=self.visible,
            point=self.point,
            trade_tick_size=self.point,
            trade_tick_value=1.0,
            volume_min=0.01,
            volume_max=100.0,
            volume_step=0.01,
            digits=self.digits,
            trade_stops_level=self.stops_level,
            filling_mode=self.filling_mode,
        )

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        self.selected_symbols.append(symbol)
        self.visible = enable
        return True

    def symbol_info_tick(self, symbol: str) -> SimpleNamespace | None:
        return SimpleNamespace(bid=self.bid, ask=self.ask)

    def positions_get(self, ticket: int | None = None) -> list[SimpleNamespace]:
        if ticket is None:
            return list(self.open_positions)
        return [p for p in self.open_positions if p.ticket == ticket]

    def order_check(self, request: dict[str, Any]) -> SimpleNamespace:
        self.checked_requests.append(dict(request))
        comment = "Done" if self.check_retcode == 0 else "Invalid request"
        return SimpleNamespace(retcode=self.check_retcode, comment=comment)

    def order_send(self, request: dict[str, Any]) -> SimpleNamespace:
        self.sent_requests.append(dict(request))
        if self.send_retcode != self.TRADE_RETCODE_DONE:
            return SimpleNamespace(retcode=self.send_retcode, order=0, deal=0, price=0.0, volume=0.0, comment="Rejected")
        ticket = request.get("position") or self.next_ticket
        if request["action"] == self.TRADE_ACTION_DEAL and not request.get("position"):
            self.next_ticket += 1
            self.open_positions.append(
                SimpleNamespace(
                    ticket=ticket,
                    symbol=request["symbol"],
                    type=request["type"],
                    volume=request["volume"],
                    price_open=request["price"],
                    price_current=request["price"],
                    sl=request.get("sl", 0.0),
                    tp=request.get("tp", 0.0),
                    profit=0.0,
                    magic=request.get("magic", 0),
                    comment=request.get("comment", ""),
                )
            )
        elif request["action"] == self.TRADE_ACTION_SLTP:
            for pos in self.open_positions:
                if pos.ticket == ticket:
                    pos.sl = request["sl"]
                    pos.tp = request["tp"]
        elif request["action"] == self.TRADE_ACTION_DEAL and request.get("position"):
            for pos in list(self.open_positions):
                if pos.ticket == ticket:
                    rem = round(pos.volume - request["volume"], 8)
                    if rem <= 1e-9:
                        self.open_positions.remove(pos)
                    else:
                        pos.volume = rem
        return SimpleNamespace(
            retcode=self.send_retcode,
            order=ticket,
            deal=ticket,
            price=request.get("price", self.ask),
            volume=request.get("volume", 0.0),
            comment="Request executed",
        )


def _gold_buy_signal(msg_id: int = 77) -> NormalizedSignal:
    return NormalizedSignal(
        provider_id="vip",
        telegram_chat_id=-100,
        telegram_message_id=msg_id,
        raw_text="BUY GOLD 3374 SL 3365 TP1 3385 TP2 3395 TP3 3410",
        symbol="XAUUSD",
        direction=Direction.BUY,
        entry=Entry.market(3374.0),
        stop_loss=3365.0,
        take_profits=(3385.0, 3395.0, 3410.0),
        parser_confidence=0.99,
    )


def _gold_sell_signal(msg_id: int = 99) -> NormalizedSignal:
    return NormalizedSignal(
        provider_id="vip",
        telegram_chat_id=-100,
        telegram_message_id=msg_id,
        raw_text="SELL GOLD 3380 SL 3390 TP1 3370 TP2 3360 TP3 3345",
        symbol="XAUUSD",
        direction=Direction.SELL,
        entry=Entry.market(3380.0),
        stop_loss=3390.0,
        take_profits=(3370.0, 3360.0, 3345.0),
        parser_confidence=0.99,
    )


# ----------------------------------------------------------------------
# Required brief tests
# ----------------------------------------------------------------------
def test_mt5_select_filling_mode_prefers_ioc_then_fok_then_return() -> None:
    mt5 = SimpleNamespace(ORDER_FILLING_FOK=0, ORDER_FILLING_IOC=1, ORDER_FILLING_RETURN=2)
    assert select_filling_mode(2, mt5) == 1  # IOC
    assert select_filling_mode(3, mt5) == 1  # Both -> IOC
    assert select_filling_mode(1, mt5) == 0  # FOK only
    assert select_filling_mode(0, mt5) == 2  # Fallback RETURN


def test_smart_multi_tp_slices_with_min_lot_fallback() -> None:
    # 0.10 lot across (40, 30, 30) -> (0.04, 0.03, 0.03)
    assert plan_multi_tp_slices(0.10, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.04, 0.03, 0.03)
    # 0.02 lot cannot split 3 ways -> consolidates to (0.01, 0.01)
    assert plan_multi_tp_slices(0.02, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.01, 0.01)
    # 0.01 lot -> single (0.01,)
    assert plan_multi_tp_slices(0.01, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.01,)


def test_paper_execution_auto_tp1_partial_close_and_breakeven(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules())

    sig = _gold_buy_signal()
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    results = exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())
    assert len(results) == 1 and results[0].success is True

    # Simulate price hitting TP1 (3385.0)
    events = pos_mgr.process_tick(MarketTick("XAUUSD", bid=3385.2, ask=3385.4))
    assert any(e["event_type"] == "TP_PARTIAL_CLOSE" for e in events)
    assert any(e["event_type"] == "AUTO_BREAKEVEN" for e in events)

    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.06
    assert pos.stop_loss == 3374.0
    assert pos.breakeven_moved is True
    assert pos.realized_pnl > 0
    store.close()


def test_live_mode_requires_explicit_confirmation_and_remove_sl_is_blocked(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules(allow_remove_sl=False))

    with pytest.raises(PermissionError):
        exec_svc.set_mode(HubMode.LIVE, confirm_phrase="wrong")

    res = pos_mgr.apply_management_command(
        ManagementCommand("vip", -100, 88, ManagementAction.REMOVE_SL, "Remove SL", parser_confidence=0.95)
    )
    assert res["applied"] is False
    assert res["reason"] == DecisionReason.REMOVE_SL_FORBIDDEN.value
    store.close()


# ----------------------------------------------------------------------
# Hardened MetaTrader5Gateway tests (dependency-injected mock)
# ----------------------------------------------------------------------
def test_mt5_gateway_symbol_info_resolve_digits_stops_level_and_filling_mode() -> None:
    fake = FakeMT5(
        filling_mode=3,
        stops_level=50,
        digits=2,
        point=0.01,
        visible=False,
        bid=3373.8,
        ask=3374.0,
        symbols={"XAUUSD", "GOLD.pro"},
    )
    gw = MetaTrader5Gateway()
    gw.connect(mt5_module=fake)

    # Preferred override wins when available
    assert gw.resolve_broker_symbol("XAUUSD", preferred_broker_symbol="GOLD.pro") == "GOLD.pro"
    assert "GOLD.pro" in fake.selected_symbols

    # Falls back to canonical when preferred missing
    assert gw.resolve_broker_symbol("XAUUSD", preferred_broker_symbol="MISSING", candidates=("OTHER",)) == "XAUUSD"

    # Falls back to candidate list when both preferred and canonical are absent
    fake_suffix = FakeMT5(symbols={"XAUUSDm"}, visible=True)
    gw_suffix = MetaTrader5Gateway()
    gw_suffix.connect(mt5_module=fake_suffix)
    assert gw_suffix.resolve_broker_symbol("XAUUSD", preferred_broker_symbol="MISSING", candidates=("XAUUSDm",)) == "XAUUSDm"
    gw_suffix.shutdown()

    info = gw.symbol_info("XAUUSD", "XAUUSD")
    assert info.stops_level == 50
    assert info.filling_mode == 3

    # SL too close (0.20 < 0.50 stops_level) is rejected
    bad_req = MarketOrderRequest("XAUUSD", Direction.BUY, 0.10, stop_loss=3373.80, take_profit=3385.0)
    with pytest.raises(MT5ConnectionError, match="stops_level"):
        gw.order_check(bad_req)

    # Valid SL/TP are rounded to digits and filling mode selects IOC (1)
    good_req = MarketOrderRequest("XAUUSD", Direction.BUY, 0.10, stop_loss=3365.126, take_profit=3385.456)
    res = gw.order_send(good_req)
    assert res.success is True
    assert res.ticket == 70001
    assert res.filling_mode == fake.ORDER_FILLING_IOC
    assert len(fake.checked_requests) == 1
    assert len(fake.sent_requests) == 1
    sent = fake.sent_requests[0]
    assert sent["sl"] == 3365.13
    assert sent["tp"] == 3385.46
    assert sent["type_filling"] == fake.ORDER_FILLING_IOC

    # positions_get filters by magic
    assert len(gw.positions_get(magic=260827)) == 1
    assert gw.positions_get(magic=999999) == []

    # modify_position rounds SL/TP and checks stops_level
    with pytest.raises(MT5ConnectionError, match="stops_level"):
        gw.modify_position(70001, stop_loss=3373.60, take_profit=None)

    mod = gw.modify_position(70001, stop_loss=3370.129, take_profit=3390.556)
    assert mod.success is True
    assert fake.open_positions[0].sl == 3370.13
    assert fake.open_positions[0].tp == 3390.56

    # partial close and full close
    pclose = gw.close_position(70001, volume=0.04)
    assert pclose.success is True
    assert fake.open_positions[0].volume == 0.06
    assert fake.sent_requests[-1]["type"] == fake.ORDER_TYPE_SELL
    assert fake.sent_requests[-1]["type_filling"] == fake.ORDER_FILLING_IOC

    fclose = gw.close_position(70001)
    assert fclose.success is True
    assert fake.open_positions == []

    gw.shutdown()
    assert fake.shutdown_called is True


def test_mt5_gateway_order_send_stops_when_order_check_fails() -> None:
    fake = FakeMT5(check_retcode=10016, send_retcode=10009)
    gw = MetaTrader5Gateway()
    gw.connect(mt5_module=fake)

    req = MarketOrderRequest("XAUUSD", Direction.BUY, 0.10, stop_loss=3365.0, take_profit=3385.0)
    res = gw.order_send(req)
    assert res.success is False
    assert res.retcode == 10016
    assert fake.sent_requests == []
    gw.shutdown()


def test_mt5_account_info_maps_trade_mode_and_demo_blocks_real_account(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    real_mt5 = FakeMT5(trade_mode=FakeMT5.ACCOUNT_TRADE_MODE_REAL)
    gw = MetaTrader5Gateway()
    gw.connect(mt5_module=real_mt5)

    real_info = gw.account_info()
    assert real_info.trade_mode == "LIVE"
    assert real_info.is_demo is False

    exec_svc = ExecutionService(store, paper_gateway=paper, mt5_gateway=gw)
    with pytest.raises(PermissionError, match=DecisionReason.LIVE_ACCOUNT_BLOCKED.value):
        exec_svc.set_mode(HubMode.DEMO)
    assert exec_svc.current_mode() == HubMode.SIMULATION

    # Switch to demo account -> DEMO mode succeeds
    real_mt5.trade_mode = FakeMT5.ACCOUNT_TRADE_MODE_DEMO
    demo_info = gw.account_info()
    assert demo_info.trade_mode == "DEMO"
    assert demo_info.is_demo is True
    assert exec_svc.set_mode(HubMode.DEMO) == HubMode.DEMO

    # If broker account silently flips to REAL after DEMO mode was armed, execute_entry blocks it
    real_mt5.trade_mode = FakeMT5.ACCOUNT_TRADE_MODE_REAL
    sig = _gold_buy_signal()
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    blocked = exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())
    assert len(blocked) == 1
    assert blocked[0].success is False
    assert DecisionReason.LIVE_ACCOUNT_BLOCKED.value in blocked[0].comment
    assert real_mt5.sent_requests == []

    # LIVE mode succeeds only with exact phrase
    assert exec_svc.set_mode(HubMode.LIVE, confirm_phrase="ENABLE LIVE") == HubMode.LIVE
    live_res = exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())
    assert len(live_res) == 1 and live_res[0].success is True
    assert live_res[0].mode == HubMode.LIVE
    assert len(store.list_positions()) == 1

    gw.shutdown()
    store.close()


# ----------------------------------------------------------------------
# Multi-TP, Split Tickets, SL Hit, Management Commands & Kill-Switch
# ----------------------------------------------------------------------
def test_split_tickets_mode_creates_one_position_per_slice(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)

    sig = _gold_buy_signal()
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
    rules = PositionManagementRules(multi_tp_mode=MultiTpMode.SPLIT_TICKETS, tp_close_percentages=(40.0, 30.0, 30.0))

    results = exec_svc.execute_entry(sig, decision, sym, rules)
    assert len(results) == 3
    assert all(r.success for r in results)
    assert [r.volume for r in results] == [0.04, 0.03, 0.03]

    positions = store.list_positions()
    assert len(positions) == 3
    assert sorted(p.initial_volume for p in positions) == [0.03, 0.03, 0.04]
    assert sorted(p.take_profits[0] for p in positions) == [3385.0, 3395.0, 3410.0]
    store.close()


def test_full_tp1_tp2_tp3_and_min_lot_be_plus_sl_hit(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules())
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)

    # 1) 0.10 lot full TP1 -> BE -> TP2 -> TP3 close
    sig = _gold_buy_signal(msg_id=1)
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())

    pos_mgr.process_tick(MarketTick("XAUUSD", bid=3385.0, ask=3385.2))
    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.06 and pos.breakeven_moved is True and pos.status == PositionStatus.BREAKEVEN

    pos_mgr.process_tick(MarketTick("XAUUSD", bid=3395.0, ask=3395.2))
    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.03

    events3 = pos_mgr.process_tick(MarketTick("XAUUSD", bid=3410.0, ask=3410.2))
    assert any(e["event_type"] == "TP_FULL_CLOSE" for e in events3)
    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.0 and pos.status == PositionStatus.CLOSED
    # Realized: 0.04*11*100 + 0.03*21*100 + 0.03*36*100 = 44 + 63 + 108 = 215.0
    assert pos.realized_pnl == pytest.approx(215.0)
    assert paper.account_info().balance == pytest.approx(10215.0)
    assert store.get_setting_raw("paper_account")["peak_equity"] >= 10215.0

    # 2) 0.01 lot single slice still triggers AUTO_BREAKEVEN at TP1
    paper.update_tick(MarketTick("XAUUSD", bid=3373.8, ask=3374.0))
    sig_small = _gold_buy_signal(msg_id=2)
    dec_small = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig_small.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.01, 9.0, 9.0, 900.0),
    )
    exec_svc.execute_entry(sig_small, dec_small, sym, PositionManagementRules())
    events_be = pos_mgr.process_tick(MarketTick("XAUUSD", bid=3385.1, ask=3385.3))
    assert any(e["event_type"] == "AUTO_BREAKEVEN" for e in events_be)
    small_pos = store.list_positions()[0]
    assert small_pos.remaining_volume == 0.01 and small_pos.stop_loss == 3374.0 and small_pos.breakeven_moved is True

    # 3) SELL SL_HIT closes full position and records negative realized P&L
    paper.update_tick(MarketTick("XAUUSD", bid=3380.0, ask=3380.2))
    sig_sell = _gold_sell_signal(msg_id=3)
    dec_sell = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig_sell.fingerprint(), 3380.0, 1.0,
        volume_plan=VolumePlan(0.05, 50.0, 50.0, 1000.0),
    )
    exec_svc.execute_entry(sig_sell, dec_sell, sym, PositionManagementRules())
    sell_pos_id = store.list_positions()[0].id
    events_sl = pos_mgr.process_tick(MarketTick("XAUUSD", bid=3389.9, ask=3390.2))
    assert any(e["event_type"] == "SL_HIT" and e["position_id"] == sell_pos_id for e in events_sl)
    sell_pos = store.get_position(sell_pos_id)
    assert sell_pos is not None and sell_pos.status == PositionStatus.CLOSED and sell_pos.realized_pnl < 0
    store.close()


def test_kill_switch_blocks_entries_closes_all_and_cancels_waiting(tmp_path: Path) -> None:
    db_path = tmp_path / "mtc.db"
    store = Storage(db_path)
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)

    # Open one live paper position
    sig = _gold_buy_signal(msg_id=10)
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.05, 45.0, 45.0, 900.0),
    )
    sig_id = store.record_analysis(sig, ValidationResult(True), decision)
    exec_svc.execute_entry(sig, decision, sym, PositionManagementRules(), signal_id=sig_id)
    assert len(store.list_positions(open_only=True)) == 1

    # Add one waiting signal
    wait_sig = _gold_sell_signal(msg_id=11)
    wait_dec = TradeDecision(DecisionAction.WAIT, DecisionReason.WAITING_FOR_ENTRY, wait_sig.fingerprint(), 3378.0, 1.2)
    wait_id = store.record_analysis(
        wait_sig,
        ValidationResult(True),
        wait_dec,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=60),
    )
    assert len(store.list_waiting_signals()) == 1

    # Trip kill-switch with close_all + cancel_waiting
    summary = exec_svc.trip_kill_switch("Max DD breached", close_all=True, cancel_waiting=True)
    assert summary["active"] is True
    assert len(summary["closed_tickets"]) == 1
    assert wait_id in summary["cancelled_signals"]
    assert store.list_positions(open_only=True) == []
    assert store.list_waiting_signals() == []
    assert store.get_signal(wait_id)["status"] == SignalStatus.CANCELLED.value

    # New entries refused while kill-switch active
    blocked = exec_svc.execute_entry(sig, decision, sym, PositionManagementRules())
    assert len(blocked) == 1 and blocked[0].success is False
    assert blocked[0].comment == DecisionReason.KILL_SWITCH_ACTIVE.value

    # Persists across Storage reopen
    store.close()
    reopened = Storage(db_path)
    exec_reopened = ExecutionService(reopened, PaperBrokerGateway(reopened))
    assert exec_reopened.is_kill_switch_active() is True
    exec_reopened.reset_kill_switch()
    assert exec_reopened.is_kill_switch_active() is False
    reopened.close()


def test_management_commands_reply_linked_fallback_and_manual_actions(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    exec_svc = ExecutionService(store, paper_gateway=paper)
    pos_mgr = PositionManager(store, paper, PositionManagementRules(breakeven_offset_price=0.5))
    sym = BrokerSymbolInfo("XAUUSD", "XAUUSD", 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)

    sig = _gold_buy_signal(msg_id=501)
    decision = TradeDecision(
        DecisionAction.ENTER, DecisionReason.OK, sig.fingerprint(), 3374.0, 1.22,
        volume_plan=VolumePlan(0.10, 90.0, 90.0, 900.0),
    )
    sig_id = store.record_analysis(sig, ValidationResult(True), decision)
    exec_svc.execute_entry(sig, decision, sym, PositionManagementRules(), signal_id=sig_id)
    paper.update_tick(MarketTick("XAUUSD", bid=3380.0, ask=3380.2))

    # Reply-linked MOVE_SL_BREAKEVEN uses breakeven_offset_price
    be_res = pos_mgr.apply_management_command(
        ManagementCommand("vip", -100, 502, ManagementAction.MOVE_SL_BREAKEVEN, "BE now", parser_confidence=0.95),
        reply_to_message_id=501,
        chat_id=-100,
    )
    assert be_res["applied"] is True
    pos = store.list_positions()[0]
    assert pos.stop_loss == 3374.5 and pos.breakeven_moved is True

    # Fallback (no reply_to_message_id) CLOSE_PARTIAL 50%
    partial_res = pos_mgr.apply_management_command(
        ManagementCommand("vip", -100, 503, ManagementAction.CLOSE_PARTIAL, "Close 50%", close_percent=50.0, parser_confidence=0.95)
    )
    assert partial_res["applied"] is True
    pos = store.list_positions()[0]
    assert pos.remaining_volume == 0.05

    # Manual MODIFY_TP and CLOSE_FULL
    mod_tp = pos_mgr.manual_action(pos.id, ManagementAction.MODIFY_TP, price=3420.0)
    assert mod_tp["applied"] is True
    assert store.get_position(pos.id).take_profits[-1] == 3420.0

    close_res = pos_mgr.manual_action(pos.id, "CLOSE_FULL")
    assert close_res["applied"] is True
    assert store.get_position(pos.id).status == PositionStatus.CLOSED

    # CANCEL_WAITING cancels waiting signal
    wait_sig = _gold_sell_signal(msg_id=601)
    wait_dec = TradeDecision(DecisionAction.WAIT, DecisionReason.WAITING_FOR_ENTRY, wait_sig.fingerprint(), 3378.0, 1.2)
    wait_id = store.record_analysis(wait_sig, ValidationResult(True), wait_dec)
    cancel_res = pos_mgr.apply_management_command(
        ManagementCommand("vip", -100, 602, ManagementAction.CANCEL_WAITING, "Cancel", parser_confidence=0.95),
        reply_to_message_id=601,
        chat_id=-100,
    )
    assert cancel_res["applied"] is True
    assert store.get_signal(wait_id)["status"] == SignalStatus.CANCELLED.value
    store.close()


def test_plan_multi_tp_slices_edge_cases() -> None:
    assert plan_multi_tp_slices(0.05, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.02, 0.01, 0.02)
    assert plan_multi_tp_slices(0.03, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.01, 0.02)
    assert plan_multi_tp_slices(0.10, 1, (100.0,), 0.01, 0.01) == (0.10,)
    assert plan_multi_tp_slices(0.005, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == ()
    assert plan_multi_tp_slices(0.29, 3, (40.0, 30.0, 30.0), 0.01, 0.01) == (0.11, 0.08, 0.10)
    assert sum(plan_multi_tp_slices(0.29, 3, (40.0, 30.0, 30.0), 0.01, 0.01)) == pytest.approx(0.29)


def test_paper_gateway_standalone_lifecycle(tmp_path: Path) -> None:
    store = Storage(tmp_path / "mtc.db")
    paper = PaperBrokerGateway(store)
    paper.update_tick(MarketTick("XAUUSD", bid=3373.8, ask=3374.0))

    req = MarketOrderRequest("XAUUSD", Direction.BUY, 0.10, stop_loss=3365.0, take_profit=3390.0)
    open_res = paper.order_send(req)
    assert open_res.success is True and open_res.ticket is not None
    assert len(paper.positions_get()) == 1

    assert paper.modify_position(open_res.ticket, stop_loss=3374.0, take_profit=3395.0).success is True
    pos = store.get_position_by_ticket(open_res.ticket)
    assert pos is not None and pos.stop_loss == 3374.0 and pos.take_profits == (3395.0,)

    paper.update_tick(MarketTick("XAUUSD", bid=3384.0, ask=3384.2))
    close_res = paper.close_position(open_res.ticket)
    assert close_res.success is True
    acct = paper.account_info()
    # (3384.0 - 3374.0) / 0.01 * 1.0 * 0.10 = 100.0
    assert acct.balance == pytest.approx(10100.0)
    assert acct.equity == pytest.approx(10100.0)
    assert store.get_setting_raw("paper_account")["peak_equity"] == pytest.approx(10100.0)
    store.close()
