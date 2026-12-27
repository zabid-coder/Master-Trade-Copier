from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from .config import PositionManagementRules
from .models import (
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    HubMode,
    MultiTpMode,
    NormalizedSignal,
    OrderExecutionResult,
    PositionRecord,
    PositionStatus,
    SignalStatus,
    TradeDecision,
)
from .mt5_adapter import (
    BrokerGateway,
    MT5ConnectionError,
    MarketOrderRequest,
    MetaTrader5Gateway,
    PaperBrokerGateway,
    calculate_pnl,
    round_price,
)
from .position_manager import build_tp_plan, plan_multi_tp_slices
from .storage import Storage

LIVE_CONFIRM_PHRASE = "ENABLE LIVE"


class ExecutionService:
    """3-tier execution safety gate (SIMULATION / DEMO / LIVE), Kill-Switch, and order router."""

    def __init__(
        self,
        storage: Storage,
        paper_gateway: PaperBrokerGateway,
        mt5_gateway: MetaTrader5Gateway | None = None,
    ) -> None:
        self.storage = storage
        self.paper_gateway = paper_gateway
        self.mt5_gateway = mt5_gateway

    def current_mode(self) -> HubMode:
        return self.storage.load_settings().mode

    def is_kill_switch_active(self) -> bool:
        return bool(self.storage.get_setting_raw("kill_switch_active", False))

    def kill_switch_reason(self) -> str:
        return str(self.storage.get_setting_raw("kill_switch_reason", ""))

    def active_gateway(self, mode: HubMode | None = None) -> BrokerGateway:
        target = mode if mode is not None else self.current_mode()
        if target == HubMode.SIMULATION:
            return self.paper_gateway
        if self.mt5_gateway is None:
            raise MT5ConnectionError(f"MT5 gateway is not configured for {target.value} mode.")
        return self.mt5_gateway

    def set_mode(self, mode: HubMode | str, confirm_phrase: str | None = None) -> HubMode:
        target = mode if isinstance(mode, HubMode) else HubMode(str(mode).upper().strip())
        if target == HubMode.DEMO:
            gw = self._require_connected_mt5(target)
            info = gw.account_info()
            if not info.is_demo:
                self.storage.add_audit(
                    "ERROR",
                    "safety",
                    f"{DecisionReason.LIVE_ACCOUNT_BLOCKED.value}: Refused DEMO mode on {info.trade_mode} account.",
                    {"login": info.login, "server": info.server, "trade_mode": info.trade_mode},
                )
                raise PermissionError(
                    f"{DecisionReason.LIVE_ACCOUNT_BLOCKED.value}: MT5 account is {info.trade_mode}, not DEMO."
                )
        elif target == HubMode.LIVE:
            if confirm_phrase != LIVE_CONFIRM_PHRASE:
                self.storage.add_audit(
                    "WARNING",
                    "safety",
                    "Rejected LIVE mode arming without exact confirmation phrase.",
                )
                raise PermissionError(f"LIVE mode requires confirm_phrase == '{LIVE_CONFIRM_PHRASE}'.")
            gw = self._require_connected_mt5(target)
            gw.account_info()

        settings = self.storage.load_settings()
        self.storage.save_settings(replace(settings, mode=target))
        self.storage.add_audit("INFO", "safety", f"Execution mode switched to {target.value}.")
        return target

    def trip_kill_switch(
        self,
        reason: str,
        *,
        close_all: bool = False,
        cancel_waiting: bool = False,
    ) -> dict[str, Any]:
        self.storage.set_setting_raw("kill_switch_active", True)
        self.storage.set_setting_raw("kill_switch_reason", reason)

        closed_tickets: list[int] = []
        close_errors: list[dict[str, Any]] = []
        cancelled_signals: list[int] = []

        if close_all:
            for pos in self.storage.list_positions(open_only=True):
                gw: BrokerGateway
                try:
                    gw = self.paper_gateway if pos.mode == HubMode.SIMULATION else self.active_gateway(pos.mode)
                    res = gw.close_position(pos.ticket, volume=pos.remaining_volume)
                except Exception as exc:
                    close_errors.append({"ticket": pos.ticket, "error": str(exc)})
                    continue
                if res.success:
                    self._mark_closed_if_needed(pos, res)
                    closed_tickets.append(pos.ticket)
                else:
                    close_errors.append({"ticket": pos.ticket, "error": res.comment})

        if cancel_waiting:
            for row in self.storage.list_waiting_signals():
                sid = int(row["id"])
                self.storage.update_signal_status(sid, SignalStatus.CANCELLED)
                cancelled_signals.append(sid)

        summary = {
            "active": True,
            "reason": reason,
            "closed_tickets": closed_tickets,
            "cancelled_signals": cancelled_signals,
            "close_errors": close_errors,
        }
        self.storage.add_audit("CRITICAL", "kill_switch", f"Kill-switch tripped: {reason}", summary)
        return summary

    def reset_kill_switch(self) -> None:
        self.storage.set_setting_raw("kill_switch_active", False)
        self.storage.set_setting_raw("kill_switch_reason", "")
        self.storage.add_audit("INFO", "kill_switch", "Kill-switch reset.")

    def execute_entry(
        self,
        signal: NormalizedSignal,
        decision: TradeDecision,
        symbol_info: BrokerSymbolInfo,
        pos_rules: PositionManagementRules,
        *,
        signal_id: int | None = None,
    ) -> list[OrderExecutionResult]:
        mode = self.current_mode()
        if self.is_kill_switch_active():
            self.storage.add_audit(
                "WARNING",
                "execution",
                f"Blocked entry due to active kill-switch ({self.kill_switch_reason()}).",
                {"symbol": symbol_info.canonical_symbol, "signal_id": signal_id},
            )
            return [
                OrderExecutionResult(
                    success=False,
                    retcode=-1,
                    comment=DecisionReason.KILL_SWITCH_ACTIVE.value,
                    broker_symbol=symbol_info.broker_symbol,
                    mode=mode,
                )
            ]

        if (
            decision.action != DecisionAction.ENTER
            or decision.volume_plan is None
            or decision.volume_plan.volume <= 0
            or signal.direction is None
            or signal.stop_loss is None
        ):
            return [
                OrderExecutionResult(
                    success=False,
                    retcode=-1,
                    comment=DecisionReason.INVALID_SIGNAL.value,
                    broker_symbol=symbol_info.broker_symbol,
                    mode=mode,
                )
            ]

        try:
            gw = self.active_gateway(mode)
            if mode == HubMode.DEMO:
                info = gw.account_info()
                if not info.is_demo:
                    self.storage.add_audit(
                        "ERROR",
                        "safety",
                        f"{DecisionReason.LIVE_ACCOUNT_BLOCKED.value}: Blocked DEMO execution on {info.trade_mode} account.",
                        {"login": info.login, "server": info.server},
                    )
                    self._mark_signal_failed(signal_id)
                    return [
                        OrderExecutionResult(
                            success=False,
                            retcode=-1,
                            comment=DecisionReason.LIVE_ACCOUNT_BLOCKED.value,
                            broker_symbol=symbol_info.broker_symbol,
                            mode=mode,
                        )
                    ]
        except MT5ConnectionError as exc:
            self.storage.add_audit(
                "ERROR",
                "execution",
                f"{DecisionReason.MT5_EXECUTION_FAILED.value}: {exc}",
                {"mode": mode.value, "symbol": symbol_info.broker_symbol, "signal_id": signal_id},
            )
            self._mark_signal_failed(signal_id)
            return [
                OrderExecutionResult(
                    success=False,
                    retcode=-1,
                    comment=f"{DecisionReason.MT5_EXECUTION_FAILED.value}: {exc}",
                    broker_symbol=symbol_info.broker_symbol,
                    mode=mode,
                )
            ]

        total_volume = decision.volume_plan.volume
        tp_count = max(1, len(signal.take_profits))
        slices = plan_multi_tp_slices(
            total_volume=total_volume,
            tp_count=tp_count,
            percentages=pos_rules.tp_close_percentages,
            volume_min=symbol_info.volume_min,
            volume_step=symbol_info.volume_step,
        )
        if not slices:
            self._mark_signal_failed(signal_id)
            return [
                OrderExecutionResult(
                    success=False,
                    retcode=-1,
                    comment=DecisionReason.VOLUME_TOO_SMALL.value,
                    broker_symbol=symbol_info.broker_symbol,
                    mode=mode,
                )
            ]

        tp_plan = build_tp_plan(signal.take_profits, slices)
        results: list[OrderExecutionResult] = []

        if pos_rules.multi_tp_mode == MultiTpMode.SPLIT_TICKETS and signal.take_profits and len(tp_plan) > 1:
            for entry in tp_plan:
                slice_vol = float(entry["volume"])
                slice_tp = float(entry["price"])
                req = MarketOrderRequest(
                    broker_symbol=symbol_info.broker_symbol,
                    direction=signal.direction,
                    volume=slice_vol,
                    stop_loss=signal.stop_loss,
                    take_profit=slice_tp,
                    requested_price=decision.executable_price,
                )
                res = self._safe_order_send(gw, req, symbol_info.broker_symbol, mode)
                results.append(res)
                if res.success and res.ticket is not None:
                    self._persist_opened_position(
                        res=res,
                        signal=signal,
                        decision=decision,
                        symbol_info=symbol_info,
                        mode=mode,
                        signal_id=signal_id,
                        take_profits=(slice_tp,),
                        tp_plan=({"index": 0, "price": slice_tp, "volume": slice_vol},),
                    )
        else:
            order_volume = float(sum((Decimal(str(s)) for s in slices), Decimal("0")))
            broker_tp = signal.take_profits[-1] if signal.take_profits else None
            req = MarketOrderRequest(
                broker_symbol=symbol_info.broker_symbol,
                direction=signal.direction,
                volume=order_volume,
                stop_loss=signal.stop_loss,
                take_profit=broker_tp,
                requested_price=decision.executable_price,
            )
            res = self._safe_order_send(gw, req, symbol_info.broker_symbol, mode)
            results.append(res)
            if res.success and res.ticket is not None:
                self._persist_opened_position(
                    res=res,
                    signal=signal,
                    decision=decision,
                    symbol_info=symbol_info,
                    mode=mode,
                    signal_id=signal_id,
                    take_profits=signal.take_profits,
                    tp_plan=tp_plan,
                )

        if signal_id is not None:
            if any(item.success for item in results):
                self.storage.update_signal_status(signal_id, SignalStatus.OPEN)
            else:
                self.storage.update_signal_status(signal_id, SignalStatus.EXECUTION_FAILED)

        return results

    def _safe_order_send(
        self,
        gw: BrokerGateway,
        request: MarketOrderRequest,
        broker_symbol: str,
        mode: HubMode,
    ) -> OrderExecutionResult:
        try:
            res = gw.order_send(request)
        except Exception as exc:
            self.storage.add_audit(
                "ERROR",
                "execution",
                f"order_send exception for {broker_symbol}: {exc}",
                {"mode": mode.value, "volume": request.volume},
            )
            return OrderExecutionResult(
                success=False,
                retcode=-1,
                comment=f"{DecisionReason.MT5_EXECUTION_FAILED.value}: {exc}",
                broker_symbol=broker_symbol,
                mode=mode,
            )
        level = "INFO" if res.success else "ERROR"
        self.storage.add_audit(
            level,
            "execution",
            f"order_send {broker_symbol} vol={request.volume} success={res.success} retcode={res.retcode}",
            {"mode": mode.value, "ticket": res.ticket, "comment": res.comment, "filling_mode": res.filling_mode},
        )
        return res

    def _persist_opened_position(
        self,
        *,
        res: OrderExecutionResult,
        signal: NormalizedSignal,
        decision: TradeDecision,
        symbol_info: BrokerSymbolInfo,
        mode: HubMode,
        signal_id: int | None,
        take_profits: tuple[float, ...],
        tp_plan: tuple[dict[str, Any], ...],
    ) -> PositionRecord:
        assert res.ticket is not None
        assert signal.direction is not None
        assert signal.stop_loss is not None
        fill_price = round_price(
            res.price if res.price is not None else (decision.executable_price or 0.0),
            symbol_info.digits,
        )
        rounded_sl = round_price(signal.stop_loss, symbol_info.digits)
        existing = self.storage.get_position_by_ticket(res.ticket)
        if existing is not None:
            pos = self.storage.update_position(
                replace(
                    existing,
                    signal_id=signal_id,
                    provider_id=signal.provider_id,
                    canonical_symbol=symbol_info.canonical_symbol,
                    broker_symbol=symbol_info.broker_symbol,
                    mode=mode,
                    stop_loss=rounded_sl,
                    take_profits=take_profits,
                    tp_plan=tp_plan,
                )
            )
        else:
            pos = self.storage.create_position(
                PositionRecord(
                    signal_id=signal_id,
                    provider_id=signal.provider_id,
                    ticket=res.ticket,
                    mode=mode,
                    canonical_symbol=symbol_info.canonical_symbol,
                    broker_symbol=symbol_info.broker_symbol,
                    direction=signal.direction,
                    initial_volume=res.volume,
                    remaining_volume=res.volume,
                    open_price=fill_price,
                    current_price=fill_price,
                    stop_loss=rounded_sl,
                    take_profits=take_profits,
                    tp_plan=tp_plan,
                    status=PositionStatus.OPEN,
                )
            )
        self.storage.record_position_event(
            pos.id,
            pos.signal_id,
            "POSITION_OPENED",
            {
                "ticket": pos.ticket,
                "volume": pos.initial_volume,
                "open_price": pos.open_price,
                "stop_loss": pos.stop_loss,
                "take_profits": list(pos.take_profits),
                "mode": pos.mode.value,
            },
        )
        return pos

    def _mark_closed_if_needed(self, pos: PositionRecord, res: OrderExecutionResult) -> None:
        fresh = self.storage.get_position(pos.id) if pos.id is not None else self.storage.get_position_by_ticket(pos.ticket)
        if fresh is None:
            return
        if fresh.status != PositionStatus.CLOSED:
            spec = self.storage.get_symbol(fresh.canonical_symbol)
            sym_info = (
                spec.to_broker_info()
                if spec is not None
                else BrokerSymbolInfo(fresh.canonical_symbol, fresh.broker_symbol, 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)
            )
            exit_px = res.price if res.price is not None else (fresh.current_price or fresh.open_price)
            pnl = calculate_pnl(sym_info, fresh.direction, fresh.open_price, exit_px, fresh.remaining_volume)
            fresh = self.storage.update_position(
                replace(
                    fresh,
                    remaining_volume=0.0,
                    current_price=exit_px,
                    realized_pnl=round(fresh.realized_pnl + pnl, 2),
                    unrealized_pnl=0.0,
                    status=PositionStatus.CLOSED,
                    closed_at=datetime.now(timezone.utc),
                )
            )
        if fresh.signal_id is not None:
            self.storage.update_signal_status(fresh.signal_id, SignalStatus.CLOSED)
        self.storage.record_position_event(
            fresh.id,
            fresh.signal_id,
            "KILL_SWITCH_CLOSE",
            {"ticket": fresh.ticket, "realized_pnl": fresh.realized_pnl},
        )

    def _mark_signal_failed(self, signal_id: int | None) -> None:
        if signal_id is not None:
            self.storage.update_signal_status(signal_id, SignalStatus.EXECUTION_FAILED)

    def _require_connected_mt5(self, target: HubMode) -> MetaTrader5Gateway:
        if self.mt5_gateway is None or not self.mt5_gateway.is_connected:
            raise MT5ConnectionError(f"Connect the MT5 gateway before switching to {target.value} mode.")
        return self.mt5_gateway
