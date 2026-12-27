from __future__ import annotations

import importlib.util
import math
import os
import platform
import queue
import threading
from dataclasses import fields, is_dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from . import __version__
from .auth import AuthManager
from .commands import parse_management_command
from .config import HubSettings, PositionManagementRules, RiskRules, SessionRules, TradeRules
from .dedupe import SQLiteDuplicateGuard
from .entry_engine import EntryEngine
from .execution import ExecutionService
from .models import (
    AccountSnapshot,
    BrokerSymbolInfo,
    DecisionAction,
    DecisionReason,
    Direction,
    Entry,
    EntryType,
    HubMode,
    ManagementAction,
    MarketTick,
    NormalizedSignal,
    OrderExecutionResult,
    PositionStatus,
    ProviderProfile,
    SignalStatus,
    SymbolSpec,
    TradeDecision,
)
from .mt5_adapter import MT5ConnectionError, MetaTrader5Gateway, PaperBrokerGateway
from .orchestrator import TradeCopierEngine
from .position_manager import PositionManager
from .risk import RiskEngine, is_within_session, loss_per_lot_for_stop, to_utc
from .runtime_config import default_data_dir, telegram_session_file
from .storage import Storage
from .symbols import SymbolMapper


def jsonable(value: Any) -> Any:
    """Recursively convert dataclasses, enums, datetimes, and paths to JSON-safe values."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    return value


def _to_utc_iso(dt: datetime | None = None) -> str:
    value = to_utc(dt) if dt is not None else datetime.now(timezone.utc)
    return value.isoformat()


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00") if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    return to_utc(parsed)


def _require_dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    if key not in payload or payload[key] is None:
        return {}
    raw = payload[key]
    if not isinstance(raw, dict):
        raise ValueError(f"{key} must be an object")
    return raw


def _require_finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def normalize_allowed_symbols(raw: Any) -> tuple[str, ...]:
    """Normalize provider allowed_symbols from a list/tuple or comma-separated string."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        return tuple(part.strip().upper() for part in raw.split(",") if part.strip())
    if isinstance(raw, (list, tuple)):
        return tuple(str(item).strip().upper() for item in raw if str(item).strip())
    raise ValueError("allowed_symbols must be a list of strings or a comma-separated string")


def _validate_trade_rules(rules: TradeRules) -> None:
    conf = _require_finite("min_parser_confidence", rules.min_parser_confidence)
    if not (0.0 < conf <= 1.0):
        raise ValueError("min_parser_confidence must be in (0, 1.0]")
    rr = _require_finite("min_executable_rr", rules.min_executable_rr)
    if rr <= 0:
        raise ValueError("min_executable_rr must be > 0")
    if _require_finite("entry_tolerance_price", rules.entry_tolerance_price) < 0:
        raise ValueError("entry_tolerance_price must be >= 0")
    if _require_finite("max_wait_price_deviation", rules.max_wait_price_deviation) < 0:
        raise ValueError("max_wait_price_deviation must be >= 0")
    if _require_finite("max_spread_price", rules.max_spread_price) < 0:
        raise ValueError("max_spread_price must be >= 0")
    if isinstance(rules.signal_expiration_minutes, bool) or rules.signal_expiration_minutes < 1:
        raise ValueError("signal_expiration_minutes must be >= 1")
    if isinstance(rules.rr_target_index, bool) or rules.rr_target_index < 0:
        raise ValueError("rr_target_index must be >= 0")


def _validate_risk_rules(rules: RiskRules) -> None:
    for field_name in (
        "risk_per_trade_percent",
        "max_risk_per_trade_percent",
        "daily_loss_limit_percent",
        "max_overall_drawdown_percent",
        "max_open_risk_percent",
    ):
        val = _require_finite(field_name, getattr(rules, field_name))
        if not (0.0 < val <= 100.0):
            raise ValueError(f"{field_name} must be in (0, 100]")
    if isinstance(rules.max_positions, bool) or rules.max_positions < 1:
        raise ValueError("max_positions must be >= 1")


def _validate_position_rules(rules: PositionManagementRules) -> None:
    for pct in rules.tp_close_percentages:
        val = _require_finite("tp_close_percentages", pct)
        if val < 0:
            raise ValueError("tp_close_percentages entries must be >= 0")
    if _require_finite("breakeven_offset_price", rules.breakeven_offset_price) < 0:
        raise ValueError("breakeven_offset_price must be >= 0")


def _validate_symbol_spec(spec: SymbolSpec) -> None:
    if _require_finite("max_spread", spec.max_spread) < 0:
        raise ValueError("max_spread must be >= 0")
    if _require_finite("entry_tolerance", spec.entry_tolerance) < 0:
        raise ValueError("entry_tolerance must be >= 0")
    if _require_finite("max_wait_deviation", spec.max_wait_deviation) < 0:
        raise ValueError("max_wait_deviation must be >= 0")
    if _require_finite("tick_size", spec.tick_size) <= 0:
        raise ValueError("tick_size must be > 0")
    if _require_finite("tick_value", spec.tick_value) <= 0:
        raise ValueError("tick_value must be > 0")
    if _require_finite("point", spec.point) < 0:
        raise ValueError("point must be >= 0")
    vol_min = _require_finite("volume_min", spec.volume_min)
    vol_step = _require_finite("volume_step", spec.volume_step)
    vol_max = _require_finite("volume_max", spec.volume_max)
    if vol_min <= 0:
        raise ValueError("volume_min must be > 0")
    if vol_step <= 0:
        raise ValueError("volume_step must be > 0")
    if vol_max < vol_min:
        raise ValueError("volume_max must be >= volume_min")
    if isinstance(spec.digits, bool) or spec.digits < 0:
        raise ValueError("digits must be >= 0")


class EventBus:
    """Thread-safe non-blocking pub/sub event bus backing SSE /api/events streams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def subscribe(self, maxsize: int = 100) -> queue.Queue[dict[str, Any]]:
        subscriber: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=max(1, int(maxsize)))
        with self._lock:
            self._subscribers.append(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(subscriber)
            except ValueError:
                pass

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        event = {
            "event": str(event_type),
            "data": jsonable(payload or {}),
            "timestamp": _to_utc_iso(),
        }
        with self._lock:
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                except queue.Full:
                    pass
        return event


class TradingHub:
    """Unified single-process supervisor coordinating storage, engine, execution, positions, auth, and SSE."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        mt5_gateway: MetaTrader5Gateway | None = None,
    ) -> None:
        resolved_db = Path(db_path) if db_path is not None else default_data_dir() / "mtc.db"
        self.storage = Storage(resolved_db)
        self.paper_gateway = PaperBrokerGateway(self.storage)
        self.mt5_gateway = mt5_gateway if mt5_gateway is not None else MetaTrader5Gateway()
        self.execution = ExecutionService(self.storage, self.paper_gateway, self.mt5_gateway)
        self.auth = AuthManager(self.storage)
        self.event_bus = EventBus()
        self._stop_event = threading.Event()
        self._bg_thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._closed = False

        settings = self.storage.load_settings()
        if settings.mode == HubMode.LIVE and not settings.persist_live_mode:
            self.storage.save_settings(replace(settings, mode=HubMode.SIMULATION))
            self.storage.add_audit(
                "WARNING",
                "safety",
                "Reverted LIVE mode to SIMULATION on startup (persist_live_mode=False)",
            )

    def position_manager(self) -> PositionManager:
        rules = self.storage.load_settings().position_rules
        return PositionManager(
            storage=self.storage,
            gateway=self.paper_gateway,
            rules=rules,
            gateway_resolver=self.execution.active_gateway,
        )

    def _default_symbol_info(self, canonical: str, mapper: SymbolMapper) -> BrokerSymbolInfo:
        spec = mapper.get_spec(canonical)
        if spec is not None:
            return spec.to_broker_info()
        fallback = SymbolMapper.default_catalog()["XAUUSD"]
        return fallback.to_broker_info()

    def _open_risk_percent(self, mode: HubMode, equity: float, mapper: SymbolMapper) -> float:
        if equity <= 0:
            return 0.0
        total_risk = 0.0
        for pos in self.storage.list_positions(open_only=True):
            if pos.mode != mode or pos.breakeven_moved or pos.stop_loss <= 0:
                continue
            sym_info = self._default_symbol_info(pos.canonical_symbol, mapper)
            loss_per_lot = loss_per_lot_for_stop(sym_info, pos.direction, pos.open_price, pos.stop_loss)
            if loss_per_lot > 0:
                total_risk += loss_per_lot * pos.remaining_volume
        return round(total_risk / equity * 100.0, 4)

    def account_snapshot(self) -> AccountSnapshot:
        with self._lock:
            mode = self.execution.current_mode()
            mapper = self.storage.build_symbol_mapper()
            open_positions = [p for p in self.storage.list_positions(open_only=True) if p.mode == mode]

            if mode == HubMode.SIMULATION:
                raw = self.storage.get_setting_raw("paper_account")
                acct = raw if isinstance(raw, dict) else {}
                balance = float(acct.get("balance", 10_000.0))
                floating_pnl = round(sum(pos.unrealized_pnl for pos in open_positions), 2)
                equity = round(balance + floating_pnl, 2)
                peak_equity = round(max(float(acct.get("peak_equity", balance)), equity, balance), 2)
                daily_starting_equity = float(acct.get("daily_starting_equity", balance))
                daily_realized_pnl = float(acct.get("daily_realized_pnl", 0.0))
                open_risk_pct = self._open_risk_percent(mode, equity, mapper)
                return AccountSnapshot(
                    balance=round(balance, 2),
                    equity=equity,
                    daily_realized_pnl=round(daily_realized_pnl, 2),
                    open_risk_percent=open_risk_pct,
                    open_positions=len(open_positions),
                    floating_pnl=floating_pnl,
                    peak_equity=peak_equity,
                    daily_starting_equity=round(daily_starting_equity, 2),
                )

            if self.mt5_gateway.is_connected:
                try:
                    info = self.mt5_gateway.account_info()
                    floating_pnl = round(info.profit, 2)
                    equity = round(info.equity, 2)
                    balance = round(info.balance, 2)
                    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    baseline_key = f"mt5_dd_baseline_{info.login}"
                    raw_baseline = self.storage.get_setting_raw(baseline_key)
                    stored = raw_baseline if isinstance(raw_baseline, dict) else {}
                    peak_equity = round(max(float(stored.get("peak_equity", 0.0)), equity, balance), 2)
                    if stored.get("utc_day") == today_utc and float(stored.get("daily_starting_equity", 0.0)) > 0:
                        daily_starting_equity = round(float(stored["daily_starting_equity"]), 2)
                    else:
                        daily_starting_equity = balance if balance > 0 else equity
                    daily_realized_pnl = round(balance - daily_starting_equity, 2)
                    updated_baseline = {
                        "utc_day": today_utc,
                        "peak_equity": peak_equity,
                        "daily_starting_equity": daily_starting_equity,
                        "daily_realized_pnl": daily_realized_pnl,
                    }
                    if stored != updated_baseline:
                        self.storage.set_setting_raw(baseline_key, updated_baseline)
                    open_risk_pct = self._open_risk_percent(mode, equity, mapper)
                    return AccountSnapshot(
                        balance=balance,
                        equity=equity,
                        daily_realized_pnl=daily_realized_pnl,
                        open_risk_percent=open_risk_pct,
                        open_positions=len(open_positions),
                        floating_pnl=floating_pnl,
                        peak_equity=peak_equity,
                        daily_starting_equity=daily_starting_equity,
                    )
                except MT5ConnectionError:
                    pass

            return AccountSnapshot(
                balance=0.0,
                equity=0.0,
                open_positions=len(open_positions),
            )

    def _record_equity_snapshot(self) -> None:
        snap = self.account_snapshot()
        if snap.balance <= 0 and snap.equity <= 0:
            return
        self.storage.record_equity_snapshot(
            balance=snap.balance,
            equity=snap.equity,
            peak_equity=snap.peak_equity if snap.peak_equity is not None else max(snap.balance, snap.equity),
            daily_realized_pnl=snap.daily_realized_pnl,
            floating_pnl=snap.floating_pnl,
            open_risk_percent=snap.open_risk_percent,
            open_positions=snap.open_positions,
            mode=self.execution.current_mode(),
        )

    def _resolve_tick_for_signal(
        self,
        canonical: str,
        mapper: SymbolMapper,
        *,
        tick: MarketTick | None,
        bid: float | None,
        ask: float | None,
    ) -> MarketTick:
        if tick is not None:
            if tick.bid <= 0 or tick.ask <= 0 or tick.ask < tick.bid:
                raise ValueError("Bid and ask prices are invalid.")
            return tick
        if bid is not None and ask is not None:
            bid_val = float(bid)
            ask_val = float(ask)
            if bid_val <= 0 or ask_val <= 0 or ask_val < bid_val:
                raise ValueError("Bid and ask prices are invalid.")
            return MarketTick(symbol=canonical, bid=bid_val, ask=ask_val)
        broker_symbol = mapper.broker_symbol(canonical) or canonical
        mode = self.execution.current_mode()
        gw = self.paper_gateway if mode == HubMode.SIMULATION else self.mt5_gateway
        for sym in (broker_symbol, canonical):
            try:
                return gw.tick(sym)
            except MT5ConnectionError:
                continue
        raise ValueError(f"bid and ask prices are required when no live tick is cached for {canonical}.")

    def process_incoming_message(
        self,
        raw_text: str,
        provider_id: str = "gold-desk",
        *,
        tick: MarketTick | None = None,
        bid: float | None = None,
        ask: float | None = None,
        symbol: str | None = None,
        telegram_chat_id: int | str | None = None,
        telegram_message_id: int | None = None,
        reply_to_message_id: int | None = None,
        execute: bool = False,
        account_override: AccountSnapshot | None = None,
        received_at: datetime | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Route a Telegram or Lab message as either a management command or a trade signal."""
        cleaned = str(raw_text or "").strip()
        if not cleaned:
            raise ValueError("Signal or command text is required.")

        with self._lock:
            eval_now = to_utc(now) if now is not None else datetime.now(timezone.utc)
            mode = self.execution.current_mode()
            command = parse_management_command(cleaned, provider_id, telegram_chat_id, telegram_message_id)
            if command is not None:
                result = self.position_manager().apply_management_command(
                    command,
                    reply_to_message_id=reply_to_message_id,
                    chat_id=telegram_chat_id,
                )
                payload = {
                    "kind": "command",
                    "command": jsonable(command),
                    "result": jsonable(result),
                    "mode": mode.value,
                    "analyzed_at": _to_utc_iso(eval_now),
                }
                if result.get("applied"):
                    self._record_equity_snapshot()
                    self.event_bus.publish("position", {"command": payload["command"], "result": payload["result"]})
                self.event_bus.publish("command", payload)
                return payload

            settings = self.storage.load_settings()
            mapper = self.storage.build_symbol_mapper()
            provider = (
                self.storage.get_provider(provider_id)
                or self.storage.find_provider_by_chat_ref(telegram_chat_id)
                or self.storage.find_provider_by_chat_ref(provider_id)
            )
            parsed_canonical = mapper.canonical_from_text(cleaned)
            explicit_symbol = symbol.upper().strip() if symbol else None
            tick_symbol = explicit_symbol or parsed_canonical or "XAUUSD"
            canonical = parsed_canonical or explicit_symbol or "XAUUSD"
            market_tick = self._resolve_tick_for_signal(tick_symbol, mapper, tick=tick, bid=bid, ask=ask)
            symbol_info = self._default_symbol_info(canonical, mapper)
            account = (
                account_override
                if (account_override is not None and not execute and mode == HubMode.SIMULATION)
                else self.account_snapshot()
            )

            engine = TradeCopierEngine(
                trade_rules=settings.trade_rules,
                risk_rules=settings.risk_rules,
                symbols=mapper,
                duplicate_guard=SQLiteDuplicateGuard(self.storage),
                session_rules=settings.session_rules,
            )
            analysis = engine.analyze_message(
                raw_text=cleaned,
                provider_id=provider_id,
                tick=market_tick,
                telegram_chat_id=telegram_chat_id,
                telegram_message_id=telegram_message_id,
                account=account,
                symbol_info=symbol_info,
                received_at=received_at,
                provider=provider,
                session_rules=settings.session_rules,
                kill_switch_active=self.execution.is_kill_switch_active(),
                now=eval_now,
            )

            if analysis.signal.symbol and analysis.signal.symbol.upper() != symbol_info.canonical_symbol:
                symbol_info = self._default_symbol_info(analysis.signal.symbol, mapper)

            expires_at: datetime | None = None
            if analysis.decision.action == DecisionAction.WAIT and settings.trade_rules.signal_expiration_minutes > 0:
                expires_at = to_utc(analysis.signal.received_at) + timedelta(
                    minutes=settings.trade_rules.signal_expiration_minutes
                )

            signal_id = self.storage.record_analysis(
                analysis.signal,
                analysis.validation,
                analysis.decision,
                expires_at=expires_at,
                spread=market_tick.spread,
            )

            if (
                analysis.decision.reason == DecisionReason.MAX_OVERALL_DRAWDOWN
                or "AUTO_KILL_SWITCH_TRIGGERED" in analysis.decision.notes
            ):
                ks_summary = self.execution.trip_kill_switch("Max overall drawdown breached")
                self.event_bus.publish("kill_switch", ks_summary)

            executions: list[OrderExecutionResult] = []
            if execute and analysis.decision.action == DecisionAction.ENTER:
                if mode == HubMode.SIMULATION:
                    self.paper_gateway.update_tick(market_tick)
                executions = self.execution.execute_entry(
                    analysis.signal,
                    analysis.decision,
                    symbol_info,
                    settings.position_rules,
                    signal_id=signal_id,
                )
                self._record_equity_snapshot()
                if any(item.success for item in executions):
                    self.event_bus.publish(
                        "position",
                        {"signal_id": signal_id, "executions": jsonable(executions)},
                    )

            if analysis.decision.action == DecisionAction.WAIT:
                self.event_bus.publish(
                    "waiting",
                    {
                        "signal_id": signal_id,
                        "symbol": analysis.signal.symbol,
                        "expires_at": _to_utc_iso(expires_at) if expires_at else None,
                    },
                )

            stored_signal = self.storage.get_signal(signal_id)
            signal_dict = jsonable(analysis.signal)
            if stored_signal is not None:
                signal_dict["status"] = stored_signal["status"]

            response = {
                "kind": "signal",
                "signal_id": signal_id,
                "mode": mode.value,
                "analyzed_at": _to_utc_iso(eval_now),
                "spread": round(market_tick.spread, 6),
                "signal": signal_dict,
                "validation": jsonable(analysis.validation),
                "decision": jsonable(analysis.decision),
                "executions": jsonable(executions),
                "expires_at": _to_utc_iso(expires_at) if expires_at is not None else None,
            }
            self.event_bus.publish(
                "signal",
                {
                    "signal_id": signal_id,
                    "symbol": analysis.signal.symbol,
                    "direction": analysis.signal.direction.value if analysis.signal.direction else None,
                    "action": analysis.decision.action.value,
                    "reason": analysis.decision.reason.value,
                },
            )
            self.event_bus.publish(
                "decision",
                {
                    "signal_id": signal_id,
                    "action": analysis.decision.action.value,
                    "reason": analysis.decision.reason.value,
                    "executable_price": analysis.decision.executable_price,
                },
            )
            return response

    def expire_waiting_signals(self, now: datetime | None = None) -> list[int]:
        """Expire WAITING_ENTRY signals that have passed their expiration timestamp."""
        with self._lock:
            current = to_utc(now) if now is not None else datetime.now(timezone.utc)
            settings = self.storage.load_settings()
            ttl_minutes = settings.trade_rules.signal_expiration_minutes
            expired_ids: list[int] = []
            for row in self.storage.list_waiting_signals():
                sid = int(row["id"])
                expires_dt = _parse_iso_utc(row.get("expires_at"))
                if expires_dt is None and ttl_minutes > 0:
                    received_dt = _parse_iso_utc(row.get("received_at"))
                    if received_dt is not None:
                        expires_dt = received_dt + timedelta(minutes=ttl_minutes)
                if expires_dt is not None and current >= expires_dt:
                    self.storage.update_signal_status(sid, SignalStatus.EXPIRED)
                    self.storage.add_audit(
                        "INFO",
                        "waiting",
                        f"Waiting signal {sid} expired.",
                        {"signal_id": sid, "symbol": row.get("canonical_symbol")},
                    )
                    expired_ids.append(sid)
            if expired_ids:
                self.event_bus.publish("waiting", {"expired_ids": expired_ids})
            return expired_ids

    def _row_to_signal(self, row: dict[str, Any]) -> NormalizedSignal | None:
        if (
            not row.get("canonical_symbol")
            or not row.get("direction")
            or row.get("entry_low") is None
            or row.get("entry_high") is None
            or row.get("stop_loss") is None
            or not row.get("take_profits")
        ):
            return None
        entry_type = EntryType(str(row.get("entry_type") or EntryType.ZONE.value))
        received_dt = _parse_iso_utc(row.get("received_at")) or datetime.now(timezone.utc)
        return NormalizedSignal(
            provider_id=str(row["provider_id"]),
            telegram_chat_id=row.get("telegram_chat_id"),
            telegram_message_id=row.get("telegram_message_id"),
            raw_text=str(row.get("raw_text", "")),
            symbol=str(row["canonical_symbol"]),
            direction=Direction(str(row["direction"])),
            entry=Entry(entry_type, float(row["entry_low"]), float(row["entry_high"])),
            stop_loss=float(row["stop_loss"]),
            take_profits=tuple(float(tp) for tp in row["take_profits"]),
            parser_confidence=float(row.get("parser_confidence", 1.0)),
            status=SignalStatus.WAITING_ENTRY,
            received_at=received_dt,
        )

    def _evaluate_waiting_signal(
        self,
        row: dict[str, Any],
        tick: MarketTick,
        *,
        eval_now: datetime,
        settings: Any,
        mapper: SymbolMapper,
    ) -> dict[str, Any] | None:
        sid = int(row["id"])
        sig = self._row_to_signal(row)
        if sig is None or sig.symbol is None or sig.direction is None or sig.stop_loss is None:
            return None

        spec = mapper.get_spec(sig.symbol)
        decision = EntryEngine(settings.trade_rules).decide(sig, tick, now=eval_now, symbol_spec=spec)
        if decision.action == DecisionAction.WAIT:
            return None

        if decision.action == DecisionAction.SKIP:
            new_status = SignalStatus.EXPIRED if decision.reason == DecisionReason.SIGNAL_EXPIRED else SignalStatus.REJECTED
            self.storage.update_signal_status(sid, new_status)
            self.storage.add_audit(
                "INFO",
                "waiting",
                f"Waiting signal {sid} transitioned to {new_status.value}: {decision.reason.value}",
                {"signal_id": sid, "symbol": sig.symbol, "reason": decision.reason.value},
            )
            return {
                "signal_id": sid,
                "symbol": sig.symbol,
                "event_type": "WAITING_SKIPPED",
                "status": new_status.value,
                "reason": decision.reason.value,
            }

        # Promoted to ENTER: re-check kill-switch, provider, session, and prop-firm risk guards
        if self.execution.is_kill_switch_active():
            return None
        provider = (
            self.storage.get_provider(sig.provider_id)
            or self.storage.find_provider_by_chat_ref(sig.telegram_chat_id)
            or self.storage.find_provider_by_chat_ref(sig.provider_id)
        )
        if provider is not None:
            if not provider.enabled:
                self.storage.update_signal_status(sid, SignalStatus.REJECTED)
                return {
                    "signal_id": sid,
                    "symbol": sig.symbol,
                    "event_type": "WAITING_SKIPPED",
                    "status": SignalStatus.REJECTED.value,
                    "reason": DecisionReason.PROVIDER_DISABLED.value,
                }
            if provider.allowed_symbols:
                allowed = {s.upper().strip() for s in provider.allowed_symbols if s.strip()}
                if allowed and sig.symbol.upper() not in allowed:
                    self.storage.update_signal_status(sid, SignalStatus.REJECTED)
                    return {
                        "signal_id": sid,
                        "symbol": sig.symbol,
                        "event_type": "WAITING_SKIPPED",
                        "status": SignalStatus.REJECTED.value,
                        "reason": DecisionReason.PROVIDER_DISABLED.value,
                    }

        if not is_within_session(eval_now, settings.session_rules):
            return None

        risk_engine = RiskEngine(settings.risk_rules)
        risk_multiplier = provider.risk_multiplier if provider is not None else 1.0
        effective_risk_pct = risk_engine.effective_risk_percent(risk_multiplier)
        account = self.account_snapshot()
        guards = risk_engine.check_account_guards(
            account,
            new_trade_risk_percent=effective_risk_pct,
            kill_switch_active=self.execution.is_kill_switch_active(),
        )
        if not guards.allowed:
            reason = guards.reasons[0]
            if guards.should_trip_kill_switch:
                ks_summary = self.execution.trip_kill_switch("Max overall drawdown breached")
                self.event_bus.publish("kill_switch", ks_summary)
            self.storage.update_signal_status(sid, SignalStatus.REJECTED)
            return {
                "signal_id": sid,
                "symbol": sig.symbol,
                "event_type": "WAITING_SKIPPED",
                "status": SignalStatus.REJECTED.value,
                "reason": reason.value,
            }

        symbol_info = self._default_symbol_info(sig.symbol, mapper)
        entry_price = decision.executable_price or tick.executable_price(sig.direction)
        volume_plan = risk_engine.calculate_volume(
            account=account,
            symbol=symbol_info,
            direction=sig.direction,
            entry_price=entry_price,
            stop_loss=sig.stop_loss,
            risk_multiplier=risk_multiplier,
        )
        if volume_plan.reason != DecisionReason.OK:
            self.storage.update_signal_status(sid, SignalStatus.REJECTED)
            return {
                "signal_id": sid,
                "symbol": sig.symbol,
                "event_type": "WAITING_SKIPPED",
                "status": SignalStatus.REJECTED.value,
                "reason": volume_plan.reason.value,
            }

        full_decision = TradeDecision(
            action=decision.action,
            reason=decision.reason,
            signal_fingerprint=decision.signal_fingerprint,
            executable_price=entry_price,
            effective_rr=decision.effective_rr,
            volume_plan=volume_plan,
            notes=decision.notes,
        )
        executions = self.execution.execute_entry(
            sig,
            full_decision,
            symbol_info,
            settings.position_rules,
            signal_id=sid,
        )
        succeeded = any(item.success for item in executions)
        return {
            "signal_id": sid,
            "symbol": sig.symbol,
            "event_type": "WAITING_EXECUTED" if succeeded else "WAITING_EXECUTION_FAILED",
            "status": SignalStatus.OPEN.value if succeeded else SignalStatus.EXECUTION_FAILED.value,
            "executions": jsonable(executions),
        }

    def process_tick(self, tick: MarketTick, *, now: datetime | None = None) -> dict[str, Any]:
        """Update live/paper quotes, expire/re-evaluate waiting signals, and manage open positions."""
        if tick.bid <= 0 or tick.ask <= 0 or tick.ask < tick.bid:
            raise ValueError("Bid and ask prices are invalid.")

        with self._lock:
            eval_now = to_utc(now) if now is not None else datetime.now(timezone.utc)
            self.paper_gateway.update_tick(tick)
            expired_ids = self.expire_waiting_signals(now=eval_now)

            settings = self.storage.load_settings()
            mapper = self.storage.build_symbol_mapper()
            tick_sym = tick.symbol.upper().strip()
            waiting_events: list[dict[str, Any]] = []

            for row in self.storage.list_waiting_signals():
                canonical = str(row.get("canonical_symbol") or "").upper()
                broker = str(row.get("broker_symbol") or "").upper()
                if tick_sym not in {canonical, broker}:
                    continue
                event = self._evaluate_waiting_signal(
                    row,
                    tick,
                    eval_now=eval_now,
                    settings=settings,
                    mapper=mapper,
                )
                if event is not None:
                    waiting_events.append(event)

            position_events = self.position_manager().process_tick(tick)
            if position_events or any(ev["event_type"] == "WAITING_EXECUTED" for ev in waiting_events):
                self._record_equity_snapshot()

            payload = {
                "tick": jsonable(tick),
                "expired_signal_ids": expired_ids,
                "waiting_events": waiting_events,
                "position_events": position_events,
            }
            self.event_bus.publish("tick", {"symbol": tick.symbol, "bid": tick.bid, "ask": tick.ask})
            if position_events:
                self.event_bus.publish("position", {"events": position_events})
            if waiting_events or expired_ids:
                self.event_bus.publish("waiting", {"expired_ids": expired_ids, "events": waiting_events})
            return payload

    def set_mode(self, mode: HubMode | str, confirm_phrase: str | None = None) -> HubMode:
        with self._lock:
            resolved = self.execution.set_mode(mode, confirm_phrase=confirm_phrase)
            self.event_bus.publish("status", {"mode": resolved.value})
            return resolved

    def update_settings(self, payload: dict[str, Any]) -> HubSettings:
        with self._lock:
            current = self.storage.load_settings()
            trade_patch = _require_dict(payload, "trade_rules")
            risk_patch = _require_dict(payload, "risk_rules")
            pos_patch = _require_dict(payload, "position_rules")
            session_patch = _require_dict(payload, "session_rules")
            if "tp_close_percentages" in pos_patch and not isinstance(pos_patch["tp_close_percentages"], (list, tuple)):
                raise ValueError("tp_close_percentages must be a list of numbers")
            try:
                trade_rules = TradeRules.from_dict({**current.trade_rules.to_dict(), **trade_patch})
                risk_rules = RiskRules.from_dict({**current.risk_rules.to_dict(), **risk_patch})
                position_rules = PositionManagementRules.from_dict({**current.position_rules.to_dict(), **pos_patch})
                session_rules = SessionRules.from_dict({**current.session_rules.to_dict(), **session_patch})
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid settings payload: {exc}") from exc
            _validate_trade_rules(trade_rules)
            _validate_risk_rules(risk_rules)
            _validate_position_rules(position_rules)
            updated = replace(
                current,
                broker_suffix=str(payload["broker_suffix"]).strip()
                if "broker_suffix" in payload
                else current.broker_suffix,
                persist_live_mode=bool(payload["persist_live_mode"])
                if "persist_live_mode" in payload
                else current.persist_live_mode,
                trade_rules=trade_rules,
                risk_rules=risk_rules,
                position_rules=position_rules,
                session_rules=session_rules,
            )
            self.storage.save_settings(updated)
            if "broker_suffix" in payload:
                self.storage.apply_broker_suffix(updated.broker_suffix)
            self.storage.add_audit("INFO", "settings", "Updated hub settings.")
            self.event_bus.publish("status", {"settings_updated": True})
            return updated

    def upsert_provider(self, provider: ProviderProfile) -> ProviderProfile:
        multiplier = _require_finite("risk_multiplier", provider.risk_multiplier)
        if multiplier <= 0:
            raise ValueError("risk_multiplier must be positive")
        allowed = normalize_allowed_symbols(provider.allowed_symbols)
        cleaned = replace(provider, risk_multiplier=multiplier, allowed_symbols=allowed)
        with self._lock:
            saved = self.storage.upsert_provider(cleaned)
            self.storage.add_audit("INFO", "provider", f"Upserted provider '{saved.id}'.", saved.to_dict())
            self.event_bus.publish("status", {"provider_id": saved.id})
            return saved

    def update_provider(self, provider_id: str, payload: dict[str, Any]) -> ProviderProfile:
        with self._lock:
            existing = self.storage.get_provider(provider_id)
            if existing is None:
                raise LookupError(f"Provider '{provider_id}' not found")
            if "risk_multiplier" in payload and payload["risk_multiplier"] is not None and payload["risk_multiplier"] != "":
                try:
                    raw_mult = float(payload["risk_multiplier"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("risk_multiplier must be a number") from exc
                multiplier = _require_finite("risk_multiplier", raw_mult)
                if isinstance(payload["risk_multiplier"], bool):
                    raise ValueError("risk_multiplier must be a finite number")
            else:
                multiplier = existing.risk_multiplier
            if multiplier <= 0:
                raise ValueError("risk_multiplier must be positive")
            allowed = (
                normalize_allowed_symbols(payload.get("allowed_symbols"))
                if "allowed_symbols" in payload
                else existing.allowed_symbols
            )
            updated = replace(
                existing,
                name=str(payload["name"]).strip() if "name" in payload else existing.name,
                chat_ref=str(payload["chat_ref"]).strip() if "chat_ref" in payload else existing.chat_ref,
                enabled=bool(payload["enabled"]) if "enabled" in payload else existing.enabled,
                risk_multiplier=multiplier,
                allowed_symbols=allowed,
            )
            return self.upsert_provider(updated)

    def delete_provider(self, provider_id: str) -> bool:
        with self._lock:
            deleted = self.storage.delete_provider(provider_id)
            if deleted:
                self.storage.add_audit("INFO", "provider", f"Deleted provider '{provider_id}'.")
                self.event_bus.publish("status", {"deleted_provider_id": provider_id})
            return deleted

    def upsert_symbol(self, spec: SymbolSpec) -> SymbolSpec:
        _validate_symbol_spec(spec)
        with self._lock:
            saved = self.storage.upsert_symbol(spec)
            self.storage.add_audit("INFO", "symbol", f"Updated symbol mapping for {saved.canonical_symbol}.", saved.to_dict())
            self.event_bus.publish("status", {"symbol": saved.canonical_symbol})
            return saved

    def update_symbol(self, canonical: str, payload: dict[str, Any]) -> SymbolSpec:
        key = canonical.upper().strip()
        with self._lock:
            existing = self.storage.get_symbol(key)
            merged = existing.to_dict() if existing is not None else {"canonical_symbol": key}
            merged.update(payload)
            merged["canonical_symbol"] = key
            try:
                spec = SymbolSpec.from_dict(merged)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid symbol specification: {exc}") from exc
            return self.upsert_symbol(spec)

    def apply_broker_suffix(self, suffix: str) -> list[SymbolSpec]:
        cleaned = str(suffix or "").strip()
        with self._lock:
            symbols = self.storage.apply_broker_suffix(cleaned)
            self.storage.add_audit("INFO", "symbol", f"Applied global broker suffix '{cleaned}'.")
            self.event_bus.publish("status", {"broker_suffix": cleaned})
            return symbols

    def trip_kill_switch(
        self,
        reason: str,
        *,
        close_all: bool = False,
        cancel_waiting: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            summary = self.execution.trip_kill_switch(
                reason,
                close_all=close_all,
                cancel_waiting=cancel_waiting,
            )
            if close_all:
                self._record_equity_snapshot()
            self.event_bus.publish("kill_switch", summary)
            self.event_bus.publish("status", {"kill_switch_active": True})
            return summary

    def reset_kill_switch(self) -> dict[str, Any]:
        with self._lock:
            self.execution.reset_kill_switch()
            summary = {"active": False, "reason": ""}
            self.event_bus.publish("kill_switch", summary)
            self.event_bus.publish("status", {"kill_switch_active": False})
            return summary

    def manual_position_action(
        self,
        position_id: int,
        action: ManagementAction | str,
        *,
        close_percent: float | None = None,
        price: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            res = self.position_manager().manual_action(
                position_id,
                action,
                close_percent=close_percent,
                price=price,
            )
            if res.get("applied"):
                self._record_equity_snapshot()
                self.event_bus.publish("position", res)
            return res

    def cancel_waiting_signal(self, signal_id: int) -> dict[str, Any]:
        with self._lock:
            sig = self.storage.get_signal(signal_id)
            if sig is None:
                raise LookupError(f"Waiting signal {signal_id} not found")
            if sig["status"] != SignalStatus.WAITING_ENTRY.value:
                raise ValueError(f"Signal {signal_id} is in status {sig['status']}, not WAITING_ENTRY")
            self.storage.update_signal_status(signal_id, SignalStatus.CANCELLED)
            self.storage.add_audit("INFO", "waiting", f"Manually cancelled waiting signal {signal_id}.")
            self.event_bus.publish("waiting", {"cancelled_id": signal_id})
            return {"cancelled": True, "id": signal_id}

    def reset_paper_account(
        self,
        balance: float = 10_000.0,
        *,
        clear_history: bool = False,
    ) -> dict[str, Any]:
        bal = round(float(balance), 2)
        if bal <= 0:
            raise ValueError("Paper account balance must be positive.")

        with self._lock:
            for pos in self.storage.list_positions(open_only=True):
                if pos.mode == HubMode.SIMULATION:
                    self.storage.update_position(
                        replace(
                            pos,
                            remaining_volume=0.0,
                            unrealized_pnl=0.0,
                            status=PositionStatus.CLOSED,
                            closed_at=datetime.now(timezone.utc),
                        )
                    )
            if clear_history:
                self.storage.dedupe_clear()

            acct = {
                "balance": bal,
                "equity": bal,
                "peak_equity": bal,
                "daily_starting_equity": bal,
                "daily_realized_pnl": 0.0,
            }
            self.storage.set_setting_raw("paper_account", acct)
            self.storage.add_audit("INFO", "paper", f"Paper account reset to ${bal:,.2f}.", acct)
            self._record_equity_snapshot()
            self.event_bus.publish("status", {"paper_account": acct})
            return acct

    def status_payload(self) -> dict[str, Any]:
        settings = self.storage.load_settings()
        snap = self.account_snapshot()
        daily_baseline = (
            snap.daily_starting_equity
            if snap.daily_starting_equity is not None and snap.daily_starting_equity > 0
            else snap.balance
        )
        floating_loss = min(0.0, snap.floating_pnl) if settings.risk_rules.include_floating_in_daily_dd else 0.0
        effective_daily_pnl = snap.daily_realized_pnl + floating_loss
        daily_dd_pct = round(max(0.0, -effective_daily_pnl) / daily_baseline * 100.0, 2) if daily_baseline > 0 else 0.0
        peak = snap.peak_equity if snap.peak_equity is not None and snap.peak_equity > 0 else max(snap.balance, snap.equity)
        overall_dd_pct = round(max(0.0, peak - snap.equity) / peak * 100.0, 2) if peak > 0 else 0.0

        session_value = os.environ.get("MTC_TELEGRAM_SESSION", "").strip()
        session_path = Path(session_value) if session_value else default_data_dir() / "telegram" / "master_trade_copier"
        session_file = telegram_session_file(session_path)
        telegram_configured = bool(
            os.environ.get("MTC_TELEGRAM_API_ID", "").strip()
            and os.environ.get("MTC_TELEGRAM_API_HASH", "").strip()
        )

        return {
            "version": __version__,
            "mode": settings.mode.value,
            "platform": platform.system(),
            "kill_switch_active": self.execution.is_kill_switch_active(),
            "kill_switch_reason": self.execution.kill_switch_reason(),
            "account": jsonable(snap),
            "drawdown": {
                "daily_drawdown_percent": daily_dd_pct,
                "daily_limit_percent": settings.risk_rules.daily_loss_limit_percent,
                "overall_drawdown_percent": overall_dd_pct,
                "overall_limit_percent": settings.risk_rules.max_overall_drawdown_percent,
            },
            "open_positions": snap.open_positions,
            "waiting_count": len(self.storage.list_waiting_signals()),
            "pin_enabled": self.auth.is_pin_enabled(),
            "telegram": {
                "configured": telegram_configured,
                "connected": telegram_configured and session_file.is_file(),
                "adapter_installed": importlib.util.find_spec("telethon") is not None,
            },
            "mt5": {
                "connected": self.mt5_gateway.is_connected,
                "adapter_installed": importlib.util.find_spec("MetaTrader5") is not None,
                "supported_host": platform.system() == "Windows",
            },
            "analytics": self.storage.compute_analytics(),
            "pwa": {"installable": True},
        }

    def start_background_loop(self, interval_seconds: float = 2.0) -> None:
        with self._lock:
            if self._bg_thread is not None and self._bg_thread.is_alive():
                return
            self._stop_event.clear()
            interval = max(0.25, float(interval_seconds))

            def _loop() -> None:
                while not self._stop_event.wait(interval):
                    try:
                        self.expire_waiting_signals()
                        mode = self.execution.current_mode()
                        open_count = sum(
                            1 for pos in self.storage.list_positions(open_only=True) if pos.mode == mode
                        )
                        self.event_bus.publish(
                            "heartbeat",
                            {
                                "mode": mode.value,
                                "open_positions": open_count,
                                "waiting_count": len(self.storage.list_waiting_signals()),
                                "kill_switch_active": self.execution.is_kill_switch_active(),
                            },
                        )
                    except Exception:
                        continue

            self._bg_thread = threading.Thread(target=_loop, name="mtc-hub-loop", daemon=True)
            self._bg_thread.start()

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop_event.set()
            thread = self._bg_thread
            self._bg_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self.storage.close()
