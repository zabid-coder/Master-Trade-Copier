from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR
import math
from typing import Any

from .config import PositionManagementRules
from .models import (
    BrokerSymbolInfo,
    DecisionReason,
    Direction,
    HubMode,
    ManagementAction,
    ManagementCommand,
    MarketTick,
    OrderExecutionResult,
    PositionRecord,
    PositionStatus,
    SignalStatus,
)
from .mt5_adapter import (
    BrokerGateway,
    MT5ConnectionError,
    PaperBrokerGateway,
    calculate_pnl,
    decimal_sub,
    round_price,
)
from .risk import floor_to_step
from .storage import Storage


def _floor_dec(value: Decimal, step: Decimal) -> Decimal:
    steps = (value / step).to_integral_value(rounding=ROUND_FLOOR)
    return steps * step


def plan_multi_tp_slices(
    total_volume: float,
    tp_count: int,
    percentages: tuple[float, ...],
    volume_min: float,
    volume_step: float,
) -> tuple[float, ...]:
    """Split total_volume into exact Decimal step-floored slices >= volume_min with smart consolidation."""
    total = Decimal(str(total_volume))
    vmin = Decimal(str(volume_min))
    step = Decimal(str(volume_step))
    if total <= 0 or vmin <= 0 or step <= 0:
        return ()

    total = _floor_dec(total, step)
    if total < vmin:
        return ()
    if tp_count <= 1:
        return (float(total),)

    max_slices = int((total / vmin).to_integral_value(rounding=ROUND_FLOOR))
    effective_max = min(int(tp_count), max(1, max_slices))

    for count in range(effective_max, 0, -1):
        if count == 1:
            return (float(total),)
        if len(percentages) >= count and all(p > 0 for p in percentages[:count]):
            weights = [Decimal(str(p)) for p in percentages[:count]]
        else:
            weights = [Decimal("1")] * count
        weight_sum = sum(weights)
        if weight_sum <= 0:
            weights = [Decimal("1")] * count
            weight_sum = Decimal(str(count))

        slices: list[Decimal] = []
        used = Decimal("0")
        valid = True
        for weight in weights[:-1]:
            share = _floor_dec(total * weight / weight_sum, step)
            if share < vmin:
                valid = False
                break
            slices.append(share)
            used += share
        if not valid:
            continue

        remainder = _floor_dec(total - used, step)
        if remainder < vmin:
            continue
        slices.append(remainder)
        return tuple(float(item) for item in slices)

    return (float(total),)


def build_tp_plan(
    take_profits: tuple[float, ...],
    slices: tuple[float, ...],
) -> tuple[dict[str, Any], ...]:
    """Map planned volume slices onto TP levels, anchoring the final slice to the final TP."""
    if not take_profits or not slices:
        return ()
    if len(slices) == len(take_profits):
        return tuple(
            {"index": idx, "price": float(price), "volume": float(vol)}
            for idx, (price, vol) in enumerate(zip(take_profits, slices))
        )
    if len(slices) == 1:
        last_idx = len(take_profits) - 1
        return ({"index": last_idx, "price": float(take_profits[last_idx]), "volume": float(slices[0])},)
    plan: list[dict[str, Any]] = []
    for idx, vol in enumerate(slices[:-1]):
        tp_idx = min(idx, len(take_profits) - 2)
        plan.append({"index": tp_idx, "price": float(take_profits[tp_idx]), "volume": float(vol)})
    last_idx = len(take_profits) - 1
    plan.append({"index": last_idx, "price": float(take_profits[last_idx]), "volume": float(slices[-1])})
    return tuple(plan)


def _tp_hit(direction: Direction, close_price: float, tp_price: float) -> bool:
    if direction == Direction.BUY:
        return close_price + 1e-9 >= tp_price
    return close_price - 1e-9 <= tp_price


def _sl_hit(direction: Direction, close_price: float, sl_price: float) -> bool:
    if direction == Direction.BUY:
        return close_price - 1e-9 <= sl_price
    return close_price + 1e-9 >= sl_price


class PositionManager:
    """Tick-driven Smart Multi-TP, auto-breakeven, SL monitor, and command executor."""

    def __init__(
        self,
        storage: Storage,
        gateway: BrokerGateway,
        rules: PositionManagementRules | None = None,
        *,
        allowed_modes: set[HubMode] | frozenset[HubMode] | None = None,
        gateway_resolver: Callable[[HubMode], BrokerGateway] | None = None,
    ) -> None:
        self.storage = storage
        self.gateway = gateway
        self.rules = rules or PositionManagementRules()
        self.gateway_resolver = gateway_resolver
        if allowed_modes is not None:
            self.allowed_modes: frozenset[HubMode] = frozenset(allowed_modes)
        elif isinstance(gateway, PaperBrokerGateway):
            self.allowed_modes = frozenset({HubMode.SIMULATION})
        else:
            self.allowed_modes = frozenset({HubMode.DEMO, HubMode.LIVE})

    def process_tick(self, tick: MarketTick) -> list[dict[str, Any]]:
        """Update unrealized P&L, enforce SL/TP partial closes, and trigger auto-breakeven."""
        events: list[dict[str, Any]] = []
        sync_gateways: list[BrokerGateway] = []
        if hasattr(self.gateway, "update_tick"):
            self.gateway.update_tick(tick)
        if hasattr(self.gateway, "sync_equity"):
            sync_gateways.append(self.gateway)

        tick_sym = tick.symbol.upper().strip()
        open_positions = self.storage.list_positions(open_only=True)
        for pos in open_positions:
            if tick_sym not in {pos.canonical_symbol.upper(), pos.broker_symbol.upper()}:
                continue

            try:
                gw = self._gateway_for(pos)
            except MT5ConnectionError as exc:
                events.append(self._record_gateway_error(pos, "GATEWAY_ERROR", exc))
                continue
            if gw is None:
                continue

            if hasattr(gw, "update_tick") and gw is not self.gateway:
                gw.update_tick(tick)
            if hasattr(gw, "sync_equity") and all(existing is not gw for existing in sync_gateways):
                sync_gateways.append(gw)

            sym_info = self._symbol_info(pos, gw)
            close_price = round_price(
                tick.bid if pos.direction == Direction.BUY else tick.ask,
                sym_info.digits,
            )
            unrealized = calculate_pnl(sym_info, pos.direction, pos.open_price, close_price, pos.remaining_volume)
            pos = self.storage.update_position(
                replace(pos, current_price=close_price, unrealized_pnl=unrealized)
            )

            # 1) Stop-loss check takes precedence
            if pos.stop_loss > 0 and _sl_hit(pos.direction, close_price, pos.stop_loss):
                closed, err = self._close_full_position(pos, gw, sym_info, close_price, event_type="SL_HIT")
                if closed is not None:
                    events.append(closed)
                elif err is not None:
                    events.append(self._record_failure(pos, "SL_CLOSE_FAILED", err))
                continue

            # 2) Unhit TP slices in order
            plan = pos.tp_plan
            if not plan and pos.take_profits:
                plan = build_tp_plan(pos.take_profits, (pos.remaining_volume,))
            ordered_plan = sorted(plan, key=lambda item: int(item["index"]))
            be_attempted = False

            for pos_idx, entry in enumerate(ordered_plan):
                if pos.status == PositionStatus.CLOSED or pos.remaining_volume <= 1e-9:
                    break
                tp_idx = int(entry["index"])
                if tp_idx in pos.tp_hits:
                    continue
                tp_price = float(entry["price"])
                tp_vol = float(entry["volume"])
                if not _tp_hit(pos.direction, close_price, tp_price):
                    continue

                remaining_after_this = [
                    other for other in ordered_plan[pos_idx + 1 :] if int(other["index"]) not in pos.tp_hits
                ]
                is_final = (not remaining_after_this) or (tp_vol >= pos.remaining_volume - 1e-9)
                close_vol = pos.remaining_volume if is_final else min(tp_vol, pos.remaining_volume)

                before_rem = pos.remaining_volume
                try:
                    res = gw.close_position(pos.ticket, volume=close_vol, exit_price=close_price)
                except MT5ConnectionError as exc:
                    events.append(self._record_gateway_error(pos, "TP_CLOSE_FAILED", exc, tp_index=tp_idx))
                    continue
                if not res.success:
                    events.append(self._record_broker_rejection(pos, "TP_CLOSE_FAILED", res, tp_index=tp_idx))
                    continue

                actual_closed = float(res.volume) if (res.volume is not None and res.volume > 0) else close_vol
                fill_price = res.price if res.price is not None else close_price
                pos = self._reconcile_after_close(
                    pos=pos,
                    before_remaining=before_rem,
                    closed_volume=actual_closed,
                    close_price=fill_price,
                    sym_info=sym_info,
                    tp_index=tp_idx,
                )
                event_type = "TP_FULL_CLOSE" if pos.status == PositionStatus.CLOSED else "TP_PARTIAL_CLOSE"
                payload = {
                    "tp_index": tp_idx,
                    "tp_price": tp_price,
                    "requested_volume": close_vol,
                    "closed_volume": actual_closed,
                    "remaining_volume": pos.remaining_volume,
                    "exit_price": fill_price,
                    "realized_pnl": pos.realized_pnl,
                }
                self.storage.record_position_event(pos.id, pos.signal_id, event_type, payload)
                events.append(
                    {
                        "position_id": pos.id,
                        "ticket": pos.ticket,
                        "event_type": event_type,
                        **payload,
                    }
                )

                if (
                    tp_idx == self.rules.breakeven_after_tp_index
                    and not pos.breakeven_moved
                    and pos.remaining_volume > 1e-9
                ):
                    be_attempted = True
                    be_event, be_err = self._move_to_breakeven(pos, gw, sym_info, event_type="AUTO_BREAKEVEN")
                    if be_event is not None:
                        pos = self._refresh(pos)
                        events.append(be_event)
                    elif be_err is not None:
                        events.append(self._record_failure(pos, "AUTO_BREAKEVEN_FAILED", be_err))

            # 3) Standalone auto-BE trigger (handles min-lot consolidated positions like 0.01 targeting TP3)
            if (
                pos.status != PositionStatus.CLOSED
                and not pos.breakeven_moved
                and not be_attempted
                and pos.remaining_volume > 1e-9
                and 0 <= self.rules.breakeven_after_tp_index < len(pos.take_profits)
            ):
                be_trigger_price = float(pos.take_profits[self.rules.breakeven_after_tp_index])
                if _tp_hit(pos.direction, close_price, be_trigger_price):
                    be_event, be_err = self._move_to_breakeven(pos, gw, sym_info, event_type="AUTO_BREAKEVEN")
                    if be_event is not None:
                        events.append(be_event)
                    elif be_err is not None:
                        events.append(self._record_failure(pos, "AUTO_BREAKEVEN_FAILED", be_err))

        for gw in sync_gateways:
            gw.sync_equity()
        return events

    def apply_management_command(
        self,
        command: ManagementCommand,
        *,
        reply_to_message_id: int | None = None,
        chat_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Apply a parsed Telegram management command to reply-linked or latest open positions."""
        if command.action == ManagementAction.REMOVE_SL and not self.rules.allow_remove_sl:
            self.storage.add_audit(
                "WARNING",
                "execution",
                "Blocked REMOVE_SL management command.",
                {"provider_id": command.provider_id, "raw_text": command.raw_text},
            )
            return {
                "applied": False,
                "action": command.action.value,
                "reason": DecisionReason.REMOVE_SL_FORBIDDEN.value,
            }

        if command.action == ManagementAction.UNKNOWN:
            return {
                "applied": False,
                "action": command.action.value,
                "reason": "UNKNOWN_COMMAND",
            }

        effective_chat = chat_id if chat_id is not None else command.telegram_chat_id
        if command.action == ManagementAction.CANCEL_WAITING:
            return self._cancel_waiting_signal(command.provider_id, effective_chat, reply_to_message_id)

        targets: list[PositionRecord] = []
        if reply_to_message_id is not None:
            targets = [
                pos
                for pos in self.storage.find_position_by_telegram_msg(effective_chat, reply_to_message_id)
                if pos.status != PositionStatus.CLOSED
            ]
            if not targets:
                return {
                    "applied": False,
                    "action": command.action.value,
                    "reason": "NO_MATCHING_OPEN_POSITION",
                }
        else:
            for pos in self.storage.list_positions(open_only=True):
                if pos.provider_id != command.provider_id:
                    continue
                if self.gateway_resolver is None and pos.mode not in self.allowed_modes:
                    continue
                targets = [pos]
                break
            if not targets:
                return {
                    "applied": False,
                    "action": command.action.value,
                    "reason": "NO_OPEN_POSITION",
                }

        results = [
            self._execute_position_action(
                pos,
                command.action,
                close_percent=command.close_percent,
                price=command.price,
                source="TELEGRAM_COMMAND",
            )
            for pos in targets
        ]
        applied = any(item["applied"] for item in results)
        return {
            "applied": applied,
            "action": command.action.value,
            "reason": "OK" if applied else str(results[0].get("reason", "ACTION_FAILED")),
            "results": results,
        }

    def manual_action(
        self,
        position_id: int,
        action: ManagementAction | str,
        *,
        close_percent: float | None = None,
        price: float | None = None,
    ) -> dict[str, Any]:
        """Execute a dashboard manual action against a specific position ID."""
        act = action if isinstance(action, ManagementAction) else ManagementAction(str(action).upper().strip())
        if act == ManagementAction.REMOVE_SL and not self.rules.allow_remove_sl:
            self.storage.add_audit(
                "WARNING",
                "execution",
                "Blocked manual REMOVE_SL action.",
                {"position_id": position_id},
            )
            return {
                "applied": False,
                "action": act.value,
                "position_id": position_id,
                "reason": DecisionReason.REMOVE_SL_FORBIDDEN.value,
            }
        pos = self.storage.get_position(position_id)
        if pos is None or pos.status == PositionStatus.CLOSED:
            return {
                "applied": False,
                "action": act.value,
                "position_id": position_id,
                "reason": "POSITION_NOT_FOUND",
            }
        return self._execute_position_action(
            pos,
            act,
            close_percent=close_percent,
            price=price,
            source="MANUAL",
        )

    def _gateway_for(self, pos: PositionRecord) -> BrokerGateway | None:
        if self.gateway_resolver is not None:
            return self.gateway_resolver(pos.mode)
        if pos.mode in self.allowed_modes:
            return self.gateway
        return None

    def _record_broker_rejection(
        self,
        pos: PositionRecord,
        event_type: str,
        res: OrderExecutionResult,
        *,
        tp_index: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ticket": pos.ticket,
            "retcode": res.retcode,
            "comment": res.comment,
        }
        if tp_index is not None:
            payload["tp_index"] = tp_index
        self.storage.add_audit(
            "WARNING",
            "position_manager",
            f"Broker rejected {event_type} on ticket {pos.ticket} (retcode={res.retcode}): {res.comment}",
            {"position_id": pos.id, **payload},
        )
        self.storage.record_position_event(pos.id, pos.signal_id, event_type, payload)
        return {"position_id": pos.id, "ticket": pos.ticket, "event_type": event_type, **payload}

    def _record_failure(
        self,
        pos: PositionRecord,
        event_type: str,
        failure: MT5ConnectionError | OrderExecutionResult,
        *,
        tp_index: int | None = None,
    ) -> dict[str, Any]:
        if isinstance(failure, OrderExecutionResult):
            return self._record_broker_rejection(pos, event_type, failure, tp_index=tp_index)
        return self._record_gateway_error(pos, event_type, failure, tp_index=tp_index)

    def _record_gateway_error(
        self,
        pos: PositionRecord,
        event_type: str,
        exc: Exception,
        *,
        tp_index: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"ticket": pos.ticket, "error": str(exc)}
        if tp_index is not None:
            payload["tp_index"] = tp_index
        self.storage.add_audit(
            "ERROR",
            "position_manager",
            f"MT5 gateway error ({event_type}) on ticket {pos.ticket}: {exc}",
            {"position_id": pos.id, **payload},
        )
        self.storage.record_position_event(pos.id, pos.signal_id, event_type, payload)
        return {"position_id": pos.id, "ticket": pos.ticket, "event_type": event_type, **payload}

    def _cancel_waiting_signal(
        self,
        provider_id: str,
        chat_id: int | str | None,
        reply_to_message_id: int | None,
    ) -> dict[str, Any]:
        waiting = self.storage.list_waiting_signals()
        target_id: int | None = None
        if reply_to_message_id is not None:
            for row in waiting:
                if row["telegram_message_id"] != int(reply_to_message_id):
                    continue
                if chat_id is not None and str(row["telegram_chat_id"]) != str(chat_id):
                    continue
                if chat_id is None and row["provider_id"] != provider_id:
                    continue
                target_id = int(row["id"])
                break
            if target_id is None:
                return {
                    "applied": False,
                    "action": ManagementAction.CANCEL_WAITING.value,
                    "reason": "NO_MATCHING_WAITING_SIGNAL",
                }
        else:
            for row in reversed(waiting):
                if row["provider_id"] == provider_id:
                    target_id = int(row["id"])
                    break
            if target_id is None:
                return {
                    "applied": False,
                    "action": ManagementAction.CANCEL_WAITING.value,
                    "reason": "NO_WAITING_SIGNAL",
                }

        self.storage.update_signal_status(target_id, SignalStatus.CANCELLED)
        self.storage.add_audit(
            "INFO",
            "execution",
            f"Cancelled waiting signal {target_id}.",
            {"provider_id": provider_id, "signal_id": target_id},
        )
        return {
            "applied": True,
            "action": ManagementAction.CANCEL_WAITING.value,
            "signal_id": target_id,
            "reason": "OK",
        }

    def _execute_position_action(
        self,
        pos: PositionRecord,
        action: ManagementAction,
        *,
        close_percent: float | None,
        price: float | None,
        source: str,
    ) -> dict[str, Any]:
        try:
            gw = self._gateway_for(pos)
        except MT5ConnectionError as exc:
            self._record_gateway_error(pos, "GATEWAY_ERROR", exc)
            return {
                "applied": False,
                "action": action.value,
                "position_id": pos.id,
                "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                "error": str(exc),
            }
        if gw is None:
            return {
                "applied": False,
                "action": action.value,
                "position_id": pos.id,
                "reason": "MODE_MISMATCH",
            }

        sym_info = self._symbol_info(pos, gw)
        if action == ManagementAction.MOVE_SL_BREAKEVEN:
            event, err = self._move_to_breakeven(pos, gw, sym_info, event_type="MOVE_SL_BREAKEVEN")
            if isinstance(err, MT5ConnectionError):
                self._record_gateway_error(pos, "BREAKEVEN_FAILED", err)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(err),
                }
            if isinstance(err, OrderExecutionResult):
                self._record_broker_rejection(pos, "BREAKEVEN_FAILED", err)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": err.comment or "MODIFY_FAILED"}
            if event is None:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "MODIFY_FAILED"}
            return {"applied": True, "action": action.value, "position_id": pos.id, "ticket": pos.ticket, "reason": "OK", "event": event}

        if action == ManagementAction.CLOSE_FULL:
            exit_px = self._close_side_price(pos, gw, sym_info)
            event, err = self._close_full_position(pos, gw, sym_info, exit_px, event_type="CLOSE_FULL")
            if isinstance(err, MT5ConnectionError):
                self._record_gateway_error(pos, "CLOSE_FAILED", err)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(err),
                }
            if isinstance(err, OrderExecutionResult):
                self._record_broker_rejection(pos, "CLOSE_FAILED", err)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": err.comment or "CLOSE_FAILED"}
            if event is None:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "CLOSE_FAILED"}
            return {"applied": True, "action": action.value, "position_id": pos.id, "ticket": pos.ticket, "reason": "OK", "event": event}

        if action == ManagementAction.CLOSE_PARTIAL:
            pct = float(close_percent if close_percent is not None else 50.0)
            vol = floor_to_step(pos.remaining_volume * pct / 100.0, sym_info.volume_step)
            if vol < sym_info.volume_min:
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.VOLUME_TOO_SMALL.value,
                }
            exit_px = self._close_side_price(pos, gw, sym_info)
            if vol >= pos.remaining_volume - 1e-9:
                event, err = self._close_full_position(pos, gw, sym_info, exit_px, event_type="CLOSE_FULL")
                if isinstance(err, MT5ConnectionError):
                    self._record_gateway_error(pos, "CLOSE_FAILED", err)
                    return {
                        "applied": False,
                        "action": action.value,
                        "position_id": pos.id,
                        "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                        "error": str(err),
                    }
                if isinstance(err, OrderExecutionResult):
                    self._record_broker_rejection(pos, "CLOSE_FAILED", err)
                    return {"applied": False, "action": action.value, "position_id": pos.id, "reason": err.comment or "CLOSE_FAILED"}
                if event is None:
                    return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "CLOSE_FAILED"}
                return {"applied": True, "action": action.value, "position_id": pos.id, "ticket": pos.ticket, "reason": "OK", "event": event}

            before_rem = pos.remaining_volume
            try:
                res = gw.close_position(pos.ticket, volume=vol, exit_price=exit_px)
            except MT5ConnectionError as exc:
                self._record_gateway_error(pos, "CLOSE_PARTIAL_FAILED", exc)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(exc),
                }
            if not res.success:
                self._record_broker_rejection(pos, "CLOSE_PARTIAL_FAILED", res)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": res.comment or "CLOSE_FAILED"}

            actual_closed = float(res.volume) if (res.volume is not None and res.volume > 0) else vol
            fill_price = res.price if res.price is not None else exit_px
            updated = self._reconcile_after_close(
                pos=pos,
                before_remaining=before_rem,
                closed_volume=actual_closed,
                close_price=fill_price,
                sym_info=sym_info,
                tp_index=None,
            )
            payload = {
                "source": source,
                "close_percent": pct,
                "requested_volume": vol,
                "closed_volume": actual_closed,
                "remaining_volume": updated.remaining_volume,
                "exit_price": fill_price,
                "realized_pnl": updated.realized_pnl,
            }
            self.storage.record_position_event(updated.id, updated.signal_id, "CLOSE_PARTIAL", payload)
            return {
                "applied": True,
                "action": action.value,
                "position_id": updated.id,
                "ticket": updated.ticket,
                "reason": "OK",
                "event": {"position_id": updated.id, "ticket": updated.ticket, "event_type": "CLOSE_PARTIAL", **payload},
            }

        if action == ManagementAction.MODIFY_SL:
            if price is None:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "MISSING_PRICE"}
            if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price < 0:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "INVALID_PRICE"}
            if price == 0 and not self.rules.allow_remove_sl:
                self.storage.add_audit(
                    "WARNING",
                    "execution",
                    f"Blocked MODIFY_SL to 0 (REMOVE_SL) on ticket {pos.ticket}.",
                    {"position_id": pos.id, "ticket": pos.ticket, "source": source},
                )
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.REMOVE_SL_FORBIDDEN.value,
                }
            new_sl = round_price(price, sym_info.digits)
            if price > 0 and new_sl <= 0:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "INVALID_PRICE"}
            try:
                res = gw.modify_position(pos.ticket, new_sl, None)
            except MT5ConnectionError as exc:
                self._record_gateway_error(pos, "MODIFY_SL_FAILED", exc)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(exc),
                }
            if not res.success:
                self._record_broker_rejection(pos, "MODIFY_SL_FAILED", res)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": res.comment or "MODIFY_FAILED"}
            pos = self._refresh(pos)
            pos = self.storage.update_position(replace(pos, stop_loss=new_sl))
            payload = {"source": source, "new_sl": new_sl}
            self.storage.record_position_event(pos.id, pos.signal_id, "MODIFY_SL", payload)
            return {
                "applied": True,
                "action": action.value,
                "position_id": pos.id,
                "ticket": pos.ticket,
                "reason": "OK",
                "event": {"position_id": pos.id, "ticket": pos.ticket, "event_type": "MODIFY_SL", **payload},
            }

        if action == ManagementAction.MODIFY_TP:
            if price is None:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "MISSING_PRICE"}
            if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "INVALID_PRICE"}
            new_tp = round_price(price, sym_info.digits)
            if new_tp <= 0:
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "INVALID_PRICE"}
            try:
                res = gw.modify_position(pos.ticket, None, new_tp)
            except MT5ConnectionError as exc:
                self._record_gateway_error(pos, "MODIFY_TP_FAILED", exc)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(exc),
                }
            if not res.success:
                self._record_broker_rejection(pos, "MODIFY_TP_FAILED", res)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": res.comment or "MODIFY_FAILED"}
            pos = self._refresh(pos)
            new_tps = (new_tp,) if len(pos.take_profits) <= 1 else (*pos.take_profits[:-1], new_tp)
            new_plan = list(pos.tp_plan)
            if new_plan:
                last_entry = dict(new_plan[-1])
                last_entry["price"] = new_tp
                new_plan[-1] = last_entry
            pos = self.storage.update_position(replace(pos, take_profits=new_tps, tp_plan=tuple(new_plan)))
            payload = {"source": source, "new_tp": new_tp}
            self.storage.record_position_event(pos.id, pos.signal_id, "MODIFY_TP", payload)
            return {
                "applied": True,
                "action": action.value,
                "position_id": pos.id,
                "ticket": pos.ticket,
                "reason": "OK",
                "event": {"position_id": pos.id, "ticket": pos.ticket, "event_type": "MODIFY_TP", **payload},
            }

        if action == ManagementAction.REMOVE_SL and self.rules.allow_remove_sl:
            try:
                res = gw.modify_position(pos.ticket, 0.0, None)
            except MT5ConnectionError as exc:
                self._record_gateway_error(pos, "REMOVE_SL_FAILED", exc)
                return {
                    "applied": False,
                    "action": action.value,
                    "position_id": pos.id,
                    "reason": DecisionReason.MT5_EXECUTION_FAILED.value,
                    "error": str(exc),
                }
            if not res.success:
                self._record_broker_rejection(pos, "REMOVE_SL_FAILED", res)
                return {"applied": False, "action": action.value, "position_id": pos.id, "reason": res.comment or "MODIFY_FAILED"}
            pos = self._refresh(pos)
            pos = self.storage.update_position(replace(pos, stop_loss=0.0))
            payload = {"source": source, "new_sl": 0.0}
            self.storage.record_position_event(pos.id, pos.signal_id, "REMOVE_SL", payload)
            return {
                "applied": True,
                "action": action.value,
                "position_id": pos.id,
                "ticket": pos.ticket,
                "reason": "OK",
                "event": {"position_id": pos.id, "ticket": pos.ticket, "event_type": "REMOVE_SL", **payload},
            }

        return {"applied": False, "action": action.value, "position_id": pos.id, "reason": "UNSUPPORTED_ACTION"}

    def _move_to_breakeven(
        self,
        pos: PositionRecord,
        gw: BrokerGateway,
        sym_info: BrokerSymbolInfo,
        *,
        event_type: str,
    ) -> tuple[dict[str, Any] | None, MT5ConnectionError | OrderExecutionResult | None]:
        offset = float(self.rules.breakeven_offset_price)
        be_sl = (pos.open_price + offset) if pos.direction == Direction.BUY else (pos.open_price - offset)
        be_sl = round_price(be_sl, sym_info.digits)
        try:
            res = gw.modify_position(pos.ticket, be_sl, None)
        except MT5ConnectionError as exc:
            return None, exc
        if not res.success:
            return None, res
        pos = self._refresh(pos)
        updated = self.storage.update_position(
            replace(pos, stop_loss=be_sl, breakeven_moved=True, status=PositionStatus.BREAKEVEN)
        )
        if updated.signal_id is not None:
            self.storage.update_signal_status(updated.signal_id, SignalStatus.BREAKEVEN)
        payload = {"new_sl": be_sl, "offset": offset}
        self.storage.record_position_event(updated.id, updated.signal_id, event_type, payload)
        return {"position_id": updated.id, "ticket": updated.ticket, "event_type": event_type, **payload}, None

    def _close_full_position(
        self,
        pos: PositionRecord,
        gw: BrokerGateway,
        sym_info: BrokerSymbolInfo,
        exit_price: float,
        *,
        event_type: str,
    ) -> tuple[dict[str, Any] | None, MT5ConnectionError | OrderExecutionResult | None]:
        before_rem = pos.remaining_volume
        try:
            res = gw.close_position(pos.ticket, volume=before_rem, exit_price=exit_price)
        except MT5ConnectionError as exc:
            return None, exc
        if not res.success:
            return None, res
        actual_closed = float(res.volume) if (res.volume is not None and res.volume > 0) else before_rem
        partially_filled = actual_closed < before_rem - 1e-9
        fill_price = res.price if res.price is not None else exit_price
        updated = self._reconcile_after_close(
            pos=pos,
            before_remaining=before_rem,
            closed_volume=actual_closed,
            close_price=fill_price,
            sym_info=sym_info,
            tp_index=None,
            force_closed=not partially_filled,
        )
        payload = {
            "requested_volume": before_rem,
            "closed_volume": actual_closed,
            "remaining_volume": updated.remaining_volume,
            "exit_price": fill_price,
            "realized_pnl": updated.realized_pnl,
        }
        self.storage.record_position_event(updated.id, updated.signal_id, event_type, payload)
        return {"position_id": updated.id, "ticket": updated.ticket, "event_type": event_type, **payload}, None

    def _reconcile_after_close(
        self,
        *,
        pos: PositionRecord,
        before_remaining: float,
        closed_volume: float,
        close_price: float,
        sym_info: BrokerSymbolInfo,
        tp_index: int | None,
        force_closed: bool = False,
    ) -> PositionRecord:
        fresh = self._refresh(pos)
        gateway_updated = (fresh.status == PositionStatus.CLOSED) or (fresh.remaining_volume < before_remaining - 1e-9)
        if gateway_updated:
            remaining = fresh.remaining_volume
            realized = fresh.realized_pnl
            unrealized = fresh.unrealized_pnl
            closed_at = fresh.closed_at
        else:
            pnl = calculate_pnl(sym_info, pos.direction, pos.open_price, close_price, closed_volume)
            remaining = 0.0 if force_closed else decimal_sub(before_remaining, closed_volume)
            if remaining <= 1e-9:
                remaining = 0.0
            realized = round(fresh.realized_pnl + pnl, 2)
            unrealized = 0.0 if remaining == 0.0 else calculate_pnl(sym_info, pos.direction, pos.open_price, close_price, remaining)
            closed_at = datetime.now(timezone.utc) if remaining == 0.0 else None

        hits = list(fresh.tp_hits)
        if tp_index is not None and tp_index not in hits:
            hits.append(tp_index)

        if force_closed or remaining <= 1e-9:
            remaining = 0.0
            new_status = PositionStatus.CLOSED
            closed_at = closed_at or datetime.now(timezone.utc)
            unrealized = 0.0
        elif fresh.breakeven_moved:
            new_status = PositionStatus.BREAKEVEN
        else:
            new_status = PositionStatus.PARTIAL_TP

        updated = self.storage.update_position(
            replace(
                fresh,
                remaining_volume=remaining,
                current_price=close_price,
                realized_pnl=realized,
                unrealized_pnl=unrealized,
                tp_hits=tuple(hits),
                status=new_status,
                closed_at=closed_at,
            )
        )
        if updated.signal_id is not None:
            sig_status = (
                SignalStatus.CLOSED
                if new_status == PositionStatus.CLOSED
                else (SignalStatus.BREAKEVEN if new_status == PositionStatus.BREAKEVEN else SignalStatus.PARTIAL_TP)
            )
            self.storage.update_signal_status(updated.signal_id, sig_status)
        return updated

    def _refresh(self, pos: PositionRecord) -> PositionRecord:
        if pos.id is not None:
            found = self.storage.get_position(pos.id)
            if found is not None:
                return found
        found_by_ticket = self.storage.get_position_by_ticket(pos.ticket)
        return found_by_ticket if found_by_ticket is not None else pos

    def _symbol_info(self, pos: PositionRecord, gw: BrokerGateway) -> BrokerSymbolInfo:
        spec = self.storage.get_symbol(pos.canonical_symbol)
        if spec is not None:
            return spec.to_broker_info()
        try:
            return gw.symbol_info(pos.canonical_symbol, pos.broker_symbol)
        except Exception:
            return BrokerSymbolInfo(pos.canonical_symbol, pos.broker_symbol, 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)

    def _close_side_price(self, pos: PositionRecord, gw: BrokerGateway, sym_info: BrokerSymbolInfo) -> float:
        for sym_key in (pos.broker_symbol, pos.canonical_symbol):
            try:
                t = gw.tick(sym_key)
                return round_price(t.bid if pos.direction == Direction.BUY else t.ask, sym_info.digits)
            except Exception:
                continue
        return round_price(pos.current_price or pos.open_price, sym_info.digits)
