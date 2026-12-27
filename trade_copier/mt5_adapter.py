from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Protocol, runtime_checkable

from .models import (
    BrokerAccountInfo,
    BrokerSymbolInfo,
    Direction,
    HubMode,
    MarketTick,
    OrderExecutionResult,
    PositionRecord,
    PositionStatus,
)
from .storage import Storage
from .symbols import SymbolMapper

DEFAULT_MAGIC = 260827


class MT5ConnectionError(RuntimeError):
    pass


def round_price(value: float, digits: int) -> float:
    """Round a price to broker symbol digits."""
    return round(float(value), max(0, int(digits)))


def decimal_sub(left: float, right: float) -> float:
    """Subtract two quantities via Decimal to eliminate IEEE-754 drift."""
    result = Decimal(str(left)) - Decimal(str(right))
    return float(result) if result > 0 else 0.0


def calculate_pnl(
    symbol: BrokerSymbolInfo,
    direction: Direction,
    open_price: float,
    close_price: float,
    volume: float,
) -> float:
    """Compute realized or unrealized USD P&L from symbol tick_size and tick_value."""
    if symbol.tick_size <= 0 or symbol.tick_value <= 0 or volume <= 0:
        return 0.0
    diff = (close_price - open_price) if direction == Direction.BUY else (open_price - close_price)
    ticks = diff / symbol.tick_size
    return round(ticks * symbol.tick_value * volume, 2)


def select_filling_mode(filling_mode_flags: int, mt5_module: Any) -> int:
    """Select broker-supported order filling mode: IOC (bit 2) -> FOK (bit 1) -> RETURN."""
    flags = int(filling_mode_flags or 0)
    if flags & 2:
        return int(mt5_module.ORDER_FILLING_IOC)
    if flags & 1:
        return int(mt5_module.ORDER_FILLING_FOK)
    return int(mt5_module.ORDER_FILLING_RETURN)


@dataclass(frozen=True)
class MarketOrderRequest:
    broker_symbol: str
    direction: Direction
    volume: float
    stop_loss: float
    take_profit: float | None
    deviation_points: int = 20
    magic: int = DEFAULT_MAGIC
    comment: str = "master-trade-copier"
    requested_price: float | None = None


@runtime_checkable
class BrokerGateway(Protocol):
    def connect(self) -> None: ...
    def shutdown(self) -> None: ...
    def account_info(self) -> BrokerAccountInfo: ...
    def symbol_info(self, canonical_symbol: str, broker_symbol: str) -> BrokerSymbolInfo: ...
    def tick(self, symbol: str) -> MarketTick: ...
    def positions_get(self, magic: int | None = None) -> list[dict[str, Any]]: ...
    def order_check(self, request: MarketOrderRequest) -> Any: ...
    def order_send(self, request: MarketOrderRequest) -> OrderExecutionResult: ...
    def modify_position(
        self,
        ticket: int,
        stop_loss: float | None,
        take_profit: float | None,
    ) -> OrderExecutionResult: ...
    def close_position(
        self,
        ticket: int,
        volume: float | None = None,
        exit_price: float | None = None,
    ) -> OrderExecutionResult: ...


def _attr_or_key(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_mt5_position(item: Any, mt5_module: Any) -> dict[str, Any]:
    buy_type = int(getattr(mt5_module, "ORDER_TYPE_BUY", 0))
    raw_type = int(_attr_or_key(item, "type", 0))
    return {
        "ticket": int(_attr_or_key(item, "ticket", 0)),
        "symbol": str(_attr_or_key(item, "symbol", "")),
        "type": raw_type,
        "direction": Direction.BUY.value if raw_type == buy_type else Direction.SELL.value,
        "volume": float(_attr_or_key(item, "volume", 0.0)),
        "price_open": float(_attr_or_key(item, "price_open", 0.0)),
        "price_current": float(_attr_or_key(item, "price_current", 0.0)),
        "sl": float(_attr_or_key(item, "sl", 0.0)),
        "tp": float(_attr_or_key(item, "tp", 0.0)),
        "profit": float(_attr_or_key(item, "profit", 0.0)),
        "magic": int(_attr_or_key(item, "magic", 0)),
        "comment": str(_attr_or_key(item, "comment", "")),
    }


def _stops_level_of(info: Any) -> int:
    raw = getattr(info, "trade_stops_level", None)
    if raw is None:
        raw = getattr(info, "stops_level", 0)
    return int(raw or 0)


def _validate_stops_level(
    price: float,
    sl: float | None,
    tp: float | None,
    info: Any,
    direction: Direction,
) -> None:
    stops_level = _stops_level_of(info)
    point = float(getattr(info, "point", 0.0) or 0.0)
    if stops_level <= 0 or point <= 0:
        return
    min_dist = stops_level * point
    if sl is not None and sl > 0:
        sl_dist = (price - sl) if direction == Direction.BUY else (sl - price)
        if sl_dist + 1e-9 < min_dist:
            raise MT5ConnectionError(
                f"SL {sl} violates broker stops_level ({stops_level} pts, min distance {min_dist:.6g} from {price})."
            )
    if tp is not None and tp > 0:
        tp_dist = (tp - price) if direction == Direction.BUY else (price - tp)
        if tp_dist + 1e-9 < min_dist:
            raise MT5ConnectionError(
                f"TP {tp} violates broker stops_level ({stops_level} pts, min distance {min_dist:.6g} from {price})."
            )


class MetaTrader5Gateway:
    """Hardened wrapper around the MetaTrader5 Python package with DI mock support."""

    def __init__(self) -> None:
        self._mt5: Any | None = None

    @property
    def is_connected(self) -> bool:
        return self._mt5 is not None

    def connect(self, mt5_module: Any | None = None) -> None:
        if mt5_module is not None:
            mt5 = mt5_module
        else:
            try:
                import MetaTrader5 as mt5  # type: ignore[import-not-found]
            except ImportError as exc:
                raise MT5ConnectionError("Install the mt5 optional dependency on the Windows VPS.") from exc
        if not mt5.initialize():
            raise MT5ConnectionError(f"MT5 initialize failed: {mt5.last_error()}")
        self._mt5 = mt5

    def shutdown(self) -> None:
        if self._mt5 is not None:
            self._mt5.shutdown()
            self._mt5 = None

    def resolve_broker_symbol(
        self,
        canonical_symbol: str,
        preferred_broker_symbol: str | None = None,
        candidates: tuple[str, ...] = (),
    ) -> str:
        mt5 = self._require()
        ordered: list[str] = []
        for item in (preferred_broker_symbol, canonical_symbol, *candidates):
            if item and item not in ordered:
                ordered.append(item)
        for candidate in ordered:
            info = mt5.symbol_info(candidate)
            if info is None:
                continue
            if getattr(info, "visible", True) or mt5.symbol_select(candidate, True):
                return candidate
        raise MT5ConnectionError(
            f"Could not resolve broker symbol for {canonical_symbol} (tried: {', '.join(ordered)})"
        )

    def account_info(self) -> BrokerAccountInfo:
        mt5 = self._require()
        info = mt5.account_info()
        if info is None:
            raise MT5ConnectionError(f"MT5 account_info failed: {mt5.last_error()}")
        raw_mode = int(getattr(info, "trade_mode", 0))
        demo_code = int(getattr(mt5, "ACCOUNT_TRADE_MODE_DEMO", 0))
        contest_code = int(getattr(mt5, "ACCOUNT_TRADE_MODE_CONTEST", 1))
        real_code = int(getattr(mt5, "ACCOUNT_TRADE_MODE_REAL", 2))
        if raw_mode == demo_code:
            trade_mode = "DEMO"
        elif raw_mode == real_code:
            trade_mode = "LIVE"
        elif raw_mode == contest_code:
            trade_mode = "CONTEST"
        else:
            trade_mode = f"UNKNOWN_{raw_mode}"
        return BrokerAccountInfo(
            login=int(getattr(info, "login", 0)),
            server=str(getattr(info, "server", "")),
            currency=str(getattr(info, "currency", "USD")),
            trade_mode=trade_mode,
            balance=float(getattr(info, "balance", 0.0)),
            equity=float(getattr(info, "equity", 0.0)),
            profit=float(getattr(info, "profit", 0.0)),
            margin_free=float(getattr(info, "margin_free", 0.0)),
            leverage=int(getattr(info, "leverage", 100)),
            company=str(getattr(info, "company", "")),
        )

    def symbol_info(self, canonical_symbol: str, broker_symbol: str) -> BrokerSymbolInfo:
        mt5 = self._require()
        info = mt5.symbol_info(broker_symbol)
        if info is None:
            raise MT5ConnectionError(f"Broker symbol not found: {broker_symbol}")
        if not getattr(info, "visible", True) and not mt5.symbol_select(broker_symbol, True):
            raise MT5ConnectionError(f"Broker symbol is not visible: {broker_symbol}")
        return BrokerSymbolInfo(
            canonical_symbol=canonical_symbol,
            broker_symbol=broker_symbol,
            point=float(info.point),
            tick_size=float(info.trade_tick_size or info.point),
            tick_value=float(info.trade_tick_value),
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            digits=int(info.digits),
            stops_level=_stops_level_of(info),
            filling_mode=int(getattr(info, "filling_mode", 0) or 0),
        )

    def tick(self, symbol: str) -> MarketTick:
        mt5 = self._require()
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {symbol}")
        return MarketTick(symbol=symbol, bid=float(tick.bid), ask=float(tick.ask))

    def positions_get(self, magic: int | None = None) -> list[dict[str, Any]]:
        mt5 = self._require()
        raw = mt5.positions_get()
        if not raw:
            return []
        positions = [_normalize_mt5_position(item, mt5) for item in raw]
        if magic is not None:
            positions = [pos for pos in positions if pos["magic"] == int(magic)]
        return positions

    def order_check(self, request: MarketOrderRequest) -> Any:
        mt5 = self._require()
        return mt5.order_check(self._request_dict(request))

    def order_send(self, request: MarketOrderRequest) -> OrderExecutionResult:
        mt5 = self._require()
        body = self._request_dict(request)
        filling_mode = int(body["type_filling"])
        mode = self._account_hub_mode()

        check = mt5.order_check(body)
        done_code = int(getattr(mt5, "TRADE_RETCODE_DONE", 10009))
        check_retcode = int(getattr(check, "retcode", -1)) if check is not None else -1
        if check is None or check_retcode not in (0, done_code):
            comment = str(getattr(check, "comment", "order_check returned None")) if check is not None else "order_check returned None"
            return OrderExecutionResult(
                success=False,
                retcode=check_retcode,
                comment=f"order_check failed: {comment}",
                broker_symbol=request.broker_symbol,
                filling_mode=filling_mode,
                mode=mode,
            )

        res = mt5.order_send(body)
        if res is None:
            return OrderExecutionResult(
                success=False,
                retcode=-1,
                comment=f"order_send returned None: {mt5.last_error()}",
                broker_symbol=request.broker_symbol,
                filling_mode=filling_mode,
                mode=mode,
            )
        return self._normalize_order_result(
            res,
            mt5=mt5,
            broker_symbol=request.broker_symbol,
            fallback_price=float(body["price"]),
            fallback_volume=float(request.volume),
            filling_mode=filling_mode,
            mode=mode,
        )

    def modify_position(
        self,
        ticket: int,
        stop_loss: float | None,
        take_profit: float | None,
    ) -> OrderExecutionResult:
        mt5 = self._require()
        mode = self._account_hub_mode()
        pos = self._find_position(ticket)
        if pos is None:
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=-1,
                comment=f"Position ticket {ticket} not found.",
                mode=mode,
            )

        symbol = str(_attr_or_key(pos, "symbol", ""))
        info = mt5.symbol_info(symbol)
        if info is None:
            raise MT5ConnectionError(f"Broker symbol not found: {symbol}")
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {symbol}")

        digits = int(getattr(info, "digits", 5) or 0)
        buy_type = int(getattr(mt5, "ORDER_TYPE_BUY", 0))
        direction = Direction.BUY if int(_attr_or_key(pos, "type", 0)) == buy_type else Direction.SELL
        ref_price = round_price(tick.bid if direction == Direction.BUY else tick.ask, digits)

        existing_sl = float(_attr_or_key(pos, "sl", 0.0) or 0.0)
        existing_tp = float(_attr_or_key(pos, "tp", 0.0) or 0.0)
        new_sl = round_price(stop_loss, digits) if stop_loss is not None else round_price(existing_sl, digits)
        new_tp = round_price(take_profit, digits) if take_profit is not None else round_price(existing_tp, digits)

        _validate_stops_level(
            ref_price,
            new_sl if stop_loss is not None and new_sl > 0 else None,
            new_tp if take_profit is not None and new_tp > 0 else None,
            info,
            direction,
        )

        body: dict[str, Any] = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": int(ticket),
            "symbol": symbol,
            "sl": new_sl,
            "tp": new_tp,
        }
        check = mt5.order_check(body)
        done_code = int(getattr(mt5, "TRADE_RETCODE_DONE", 10009))
        check_retcode = int(getattr(check, "retcode", -1)) if check is not None else -1
        if check is None or check_retcode not in (0, done_code):
            comment = str(getattr(check, "comment", "order_check returned None")) if check is not None else "order_check returned None"
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=check_retcode,
                comment=f"order_check failed: {comment}",
                broker_symbol=symbol,
                mode=mode,
            )

        res = mt5.order_send(body)
        if res is None:
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=-1,
                comment=f"order_send returned None: {mt5.last_error()}",
                broker_symbol=symbol,
                mode=mode,
            )
        return self._normalize_order_result(
            res,
            mt5=mt5,
            broker_symbol=symbol,
            fallback_price=ref_price,
            fallback_volume=float(_attr_or_key(pos, "volume", 0.0)),
            filling_mode=0,
            mode=mode,
            fallback_ticket=ticket,
        )

    def close_position(
        self,
        ticket: int,
        volume: float | None = None,
        exit_price: float | None = None,
    ) -> OrderExecutionResult:
        mt5 = self._require()
        mode = self._account_hub_mode()
        pos = self._find_position(ticket)
        if pos is None:
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=-1,
                comment=f"Position ticket {ticket} not found.",
                mode=mode,
            )

        symbol = str(_attr_or_key(pos, "symbol", ""))
        info = mt5.symbol_info(symbol)
        if info is None:
            raise MT5ConnectionError(f"Broker symbol not found: {symbol}")
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {symbol}")

        digits = int(getattr(info, "digits", 5) or 0)
        filling_mode = select_filling_mode(int(getattr(info, "filling_mode", 0) or 0), mt5)
        buy_type = int(getattr(mt5, "ORDER_TYPE_BUY", 0))
        is_buy = int(_attr_or_key(pos, "type", 0)) == buy_type
        close_type = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
        pos_volume = float(_attr_or_key(pos, "volume", 0.0))
        close_volume = pos_volume if volume is None else min(float(volume), pos_volume)
        if close_volume <= 0:
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=-1,
                comment="Close volume must be positive.",
                broker_symbol=symbol,
                filling_mode=filling_mode,
                mode=mode,
            )

        raw_price = exit_price if exit_price is not None else (tick.bid if is_buy else tick.ask)
        price = round_price(raw_price, digits)
        body: dict[str, Any] = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": int(ticket),
            "symbol": symbol,
            "volume": close_volume,
            "type": close_type,
            "price": price,
            "deviation": 20,
            "magic": int(_attr_or_key(pos, "magic", DEFAULT_MAGIC)),
            "comment": "mtc-close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }
        check = mt5.order_check(body)
        done_code = int(getattr(mt5, "TRADE_RETCODE_DONE", 10009))
        check_retcode = int(getattr(check, "retcode", -1)) if check is not None else -1
        if check is None or check_retcode not in (0, done_code):
            comment = str(getattr(check, "comment", "order_check returned None")) if check is not None else "order_check returned None"
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=check_retcode,
                comment=f"order_check failed: {comment}",
                broker_symbol=symbol,
                filling_mode=filling_mode,
                mode=mode,
            )

        res = mt5.order_send(body)
        if res is None:
            return OrderExecutionResult(
                success=False,
                ticket=ticket,
                retcode=-1,
                comment=f"order_send returned None: {mt5.last_error()}",
                broker_symbol=symbol,
                filling_mode=filling_mode,
                mode=mode,
            )
        return self._normalize_order_result(
            res,
            mt5=mt5,
            broker_symbol=symbol,
            fallback_price=price,
            fallback_volume=close_volume,
            filling_mode=filling_mode,
            mode=mode,
            fallback_ticket=ticket,
        )

    def _request_dict(self, request: MarketOrderRequest) -> dict[str, Any]:
        mt5 = self._require()
        info = mt5.symbol_info(request.broker_symbol)
        if info is None:
            raise MT5ConnectionError(f"Broker symbol not found: {request.broker_symbol}")
        tick = mt5.symbol_info_tick(request.broker_symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {request.broker_symbol}")

        digits = int(getattr(info, "digits", 5) or 0)
        filling_mode = select_filling_mode(int(getattr(info, "filling_mode", 0) or 0), mt5)
        order_type = mt5.ORDER_TYPE_BUY if request.direction == Direction.BUY else mt5.ORDER_TYPE_SELL
        price = round_price(tick.ask if request.direction == Direction.BUY else tick.bid, digits)
        close_side_price = round_price(tick.bid if request.direction == Direction.BUY else tick.ask, digits)
        sl = round_price(request.stop_loss, digits) if request.stop_loss is not None else 0.0
        tp = round_price(request.take_profit, digits) if request.take_profit is not None else None

        _validate_stops_level(close_side_price, sl if sl > 0 else None, tp, info, request.direction)

        body: dict[str, Any] = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": request.broker_symbol,
            "volume": request.volume,
            "type": order_type,
            "price": price,
            "sl": sl,
            "deviation": request.deviation_points,
            "magic": request.magic,
            "comment": request.comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling_mode,
        }
        if tp is not None:
            body["tp"] = tp
        return body

    def _find_position(self, ticket: int) -> Any | None:
        mt5 = self._require()
        try:
            items = mt5.positions_get(ticket=int(ticket))
        except TypeError:
            items = mt5.positions_get()
        if not items:
            return None
        for item in items:
            if int(_attr_or_key(item, "ticket", -1)) == int(ticket):
                return item
        return None

    def _account_hub_mode(self) -> HubMode:
        try:
            info = self.account_info()
            return HubMode.DEMO if info.is_demo else HubMode.LIVE
        except MT5ConnectionError:
            return HubMode.DEMO

    @staticmethod
    def _normalize_order_result(
        res: Any,
        *,
        mt5: Any,
        broker_symbol: str,
        fallback_price: float,
        fallback_volume: float,
        filling_mode: int,
        mode: HubMode,
        fallback_ticket: int | None = None,
    ) -> OrderExecutionResult:
        done_code = int(getattr(mt5, "TRADE_RETCODE_DONE", 10009))
        partial_code = int(getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010))
        placed_code = int(getattr(mt5, "TRADE_RETCODE_PLACED", 10008))
        retcode = int(getattr(res, "retcode", -1))
        success = retcode in (done_code, partial_code, placed_code)
        ticket = int(getattr(res, "order", 0) or getattr(res, "deal", 0) or 0) or fallback_ticket
        price = float(getattr(res, "price", 0.0) or fallback_price)
        volume = float(getattr(res, "volume", 0.0) or fallback_volume)
        comment = str(getattr(res, "comment", "") or "")
        return OrderExecutionResult(
            success=success,
            ticket=ticket,
            price=price,
            volume=volume,
            retcode=retcode,
            comment=comment,
            broker_symbol=broker_symbol,
            filling_mode=filling_mode,
            mode=mode,
        )

    def _require(self) -> Any:
        if self._mt5 is None:
            raise MT5ConnectionError("Call connect() before using the MT5 gateway.")
        return self._mt5


class PaperBrokerGateway:
    """Pure-Python BrokerGateway simulator backed by SQLite Storage."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self._connected = True
        self._lock = threading.RLock()
        self._ticks: dict[str, MarketTick] = {}

    def connect(self) -> None:
        self._connected = True

    def shutdown(self) -> None:
        self._connected = False

    def update_tick(self, tick: MarketTick) -> None:
        key = tick.symbol.upper().strip()
        with self._lock:
            self._ticks[key] = tick
            spec = self._find_symbol_spec(key)
            if spec is not None:
                self._ticks[spec.canonical_symbol.upper()] = tick
                self._ticks[spec.broker_symbol.upper()] = tick

    def account_info(self) -> BrokerAccountInfo:
        acct = self._read_paper_account()
        balance = float(acct.get("balance", 10000.0))
        floating = self._compute_floating_pnl()
        equity = round(balance + floating, 2)
        return BrokerAccountInfo(
            login=9990001,
            server="Paper-Sim-Hub",
            currency="USD",
            trade_mode="DEMO",
            balance=round(balance, 2),
            equity=equity,
            profit=floating,
            margin_free=equity,
            leverage=100,
            company="Master Trade Copier Sim",
        )

    def sync_equity(self) -> BrokerAccountInfo:
        with self._lock:
            acct = self._read_paper_account()
            balance = round(float(acct.get("balance", 10000.0)), 2)
            floating = self._compute_floating_pnl()
            equity = round(balance + floating, 2)
            peak = round(max(float(acct.get("peak_equity", balance)), equity, balance), 2)
            acct["balance"] = balance
            acct["equity"] = equity
            acct["peak_equity"] = peak
            self.storage.set_setting_raw("paper_account", acct)
            return BrokerAccountInfo(
                login=9990001,
                server="Paper-Sim-Hub",
                currency="USD",
                trade_mode="DEMO",
                balance=balance,
                equity=equity,
                profit=floating,
                margin_free=equity,
                leverage=100,
                company="Master Trade Copier Sim",
            )

    def symbol_info(self, canonical_symbol: str, broker_symbol: str) -> BrokerSymbolInfo:
        spec = self._find_symbol_spec(canonical_symbol) or self._find_symbol_spec(broker_symbol)
        if spec is None:
            raise MT5ConnectionError(f"Unknown paper symbol: {canonical_symbol} / {broker_symbol}")
        return replace(spec.to_broker_info(), broker_symbol=broker_symbol or spec.broker_symbol)

    def tick(self, symbol: str) -> MarketTick:
        key = symbol.upper().strip()
        with self._lock:
            cached = self._ticks.get(key)
            if cached is not None:
                return cached
            spec = self._find_symbol_spec(key)
            if spec is not None:
                for alias_key in (spec.canonical_symbol.upper(), spec.broker_symbol.upper()):
                    if alias_key in self._ticks:
                        return self._ticks[alias_key]
        raise MT5ConnectionError(f"No live paper tick for symbol: {symbol}")

    def positions_get(self, magic: int | None = None) -> list[dict[str, Any]]:
        if magic is not None and int(magic) != DEFAULT_MAGIC:
            return []
        result: list[dict[str, Any]] = []
        for pos in self.storage.list_positions(open_only=True):
            if pos.mode != HubMode.SIMULATION:
                continue
            result.append(
                {
                    "ticket": pos.ticket,
                    "symbol": pos.broker_symbol,
                    "type": 0 if pos.direction == Direction.BUY else 1,
                    "direction": pos.direction.value,
                    "volume": pos.remaining_volume,
                    "price_open": pos.open_price,
                    "price_current": pos.current_price,
                    "sl": pos.stop_loss,
                    "tp": pos.take_profits[-1] if pos.take_profits else 0.0,
                    "profit": pos.unrealized_pnl,
                    "magic": DEFAULT_MAGIC,
                    "comment": "paper",
                }
            )
        return result

    def order_check(self, request: MarketOrderRequest) -> SimpleNamespace:
        sym = self._resolve_broker_info(request.broker_symbol)
        if sym is None:
            return SimpleNamespace(retcode=10013, comment=f"Unknown symbol: {request.broker_symbol}")
        if request.volume < sym.volume_min or request.volume > sym.volume_max:
            return SimpleNamespace(retcode=10014, comment=f"Invalid volume: {request.volume}")
        fill_price = self._resolve_entry_price(request, sym)
        if fill_price is None:
            return SimpleNamespace(retcode=10021, comment=f"No price available for {request.broker_symbol}")
        if request.stop_loss > 0:
            if request.direction == Direction.BUY and request.stop_loss >= fill_price:
                return SimpleNamespace(retcode=10016, comment="BUY stop_loss must be below entry price")
            if request.direction == Direction.SELL and request.stop_loss <= fill_price:
                return SimpleNamespace(retcode=10016, comment="SELL stop_loss must be above entry price")
        return SimpleNamespace(retcode=0, comment="OK")

    def order_send(self, request: MarketOrderRequest) -> OrderExecutionResult:
        with self._lock:
            check = self.order_check(request)
            if check.retcode != 0:
                return OrderExecutionResult(
                    success=False,
                    retcode=check.retcode,
                    comment=check.comment,
                    broker_symbol=request.broker_symbol,
                    mode=HubMode.SIMULATION,
                )
            sym = self._resolve_broker_info(request.broker_symbol)
            assert sym is not None
            fill_price = self._resolve_entry_price(request, sym)
            assert fill_price is not None

            ticket = self._next_ticket()
            rounded_sl = round_price(request.stop_loss, sym.digits) if request.stop_loss is not None else 0.0
            tps = (
                (round_price(request.take_profit, sym.digits),)
                if request.take_profit is not None and request.take_profit > 0
                else ()
            )
            pos = PositionRecord(
                ticket=ticket,
                canonical_symbol=sym.canonical_symbol,
                broker_symbol=request.broker_symbol,
                direction=request.direction,
                initial_volume=request.volume,
                remaining_volume=request.volume,
                open_price=fill_price,
                current_price=fill_price,
                stop_loss=rounded_sl,
                take_profits=tps,
                mode=HubMode.SIMULATION,
                status=PositionStatus.OPEN,
            )
            self.storage.create_position(pos)
            self.sync_equity()
            return OrderExecutionResult(
                success=True,
                ticket=ticket,
                price=fill_price,
                volume=request.volume,
                retcode=10009,
                comment="paper order executed",
                broker_symbol=request.broker_symbol,
                mode=HubMode.SIMULATION,
            )

    def modify_position(
        self,
        ticket: int,
        stop_loss: float | None,
        take_profit: float | None,
    ) -> OrderExecutionResult:
        with self._lock:
            pos = self.storage.get_position_by_ticket(ticket)
            if pos is None or pos.status == PositionStatus.CLOSED:
                return OrderExecutionResult(
                    success=False,
                    ticket=ticket,
                    retcode=-1,
                    comment=f"Open paper position {ticket} not found.",
                    mode=HubMode.SIMULATION,
                )
            sym = self._resolve_broker_info(pos.broker_symbol) or self._resolve_broker_info(pos.canonical_symbol)
            digits = sym.digits if sym is not None else 5
            new_sl = round_price(stop_loss, digits) if stop_loss is not None else pos.stop_loss
            if take_profit is not None:
                rounded_tp = round_price(take_profit, digits)
                if len(pos.take_profits) <= 1:
                    new_tps: tuple[float, ...] = (rounded_tp,) if rounded_tp > 0 else ()
                else:
                    new_tps = (*pos.take_profits[:-1], rounded_tp)
            else:
                new_tps = pos.take_profits

            updated = replace(pos, stop_loss=new_sl, take_profits=new_tps)
            self.storage.update_position(updated)
            return OrderExecutionResult(
                success=True,
                ticket=ticket,
                price=pos.current_price or pos.open_price,
                volume=pos.remaining_volume,
                retcode=10009,
                comment="paper position modified",
                broker_symbol=pos.broker_symbol,
                mode=HubMode.SIMULATION,
            )

    def close_position(
        self,
        ticket: int,
        volume: float | None = None,
        exit_price: float | None = None,
    ) -> OrderExecutionResult:
        with self._lock:
            pos = self.storage.get_position_by_ticket(ticket)
            if pos is None or pos.status == PositionStatus.CLOSED:
                return OrderExecutionResult(
                    success=False,
                    ticket=ticket,
                    retcode=-1,
                    comment=f"Open paper position {ticket} not found.",
                    mode=HubMode.SIMULATION,
                )
            close_vol = pos.remaining_volume if volume is None else min(float(volume), pos.remaining_volume)
            if close_vol <= 0:
                return OrderExecutionResult(
                    success=False,
                    ticket=ticket,
                    retcode=-1,
                    comment="Close volume must be positive.",
                    broker_symbol=pos.broker_symbol,
                    mode=HubMode.SIMULATION,
                )

            sym = self._resolve_broker_info(pos.broker_symbol) or self._resolve_broker_info(pos.canonical_symbol)
            if sym is None:
                sym = BrokerSymbolInfo(pos.canonical_symbol, pos.broker_symbol, 0.01, 0.01, 1.0, 0.01, 100.0, 0.01, 2)

            if exit_price is not None:
                raw_exit = float(exit_price)
            else:
                cached = self._lookup_tick(pos.broker_symbol, pos.canonical_symbol)
                if cached is not None:
                    raw_exit = cached.bid if pos.direction == Direction.BUY else cached.ask
                else:
                    raw_exit = pos.current_price or pos.open_price
            fill_price = round_price(raw_exit, sym.digits)

            pnl = calculate_pnl(sym, pos.direction, pos.open_price, fill_price, close_vol)
            remaining = decimal_sub(pos.remaining_volume, close_vol)
            if remaining <= 1e-9:
                remaining = 0.0
                new_status = PositionStatus.CLOSED
                unrealized = 0.0
                closed_at: datetime | None = datetime.now(timezone.utc)
            else:
                new_status = pos.status
                unrealized = calculate_pnl(sym, pos.direction, pos.open_price, fill_price, remaining)
                closed_at = None

            updated = replace(
                pos,
                remaining_volume=remaining,
                current_price=fill_price,
                realized_pnl=round(pos.realized_pnl + pnl, 2),
                unrealized_pnl=unrealized,
                status=new_status,
                closed_at=closed_at,
            )
            self.storage.update_position(updated)

            acct = self._read_paper_account()
            balance = round(float(acct.get("balance", 10000.0)) + pnl, 2)
            daily_realized = round(float(acct.get("daily_realized_pnl", 0.0)) + pnl, 2)
            floating = self._compute_floating_pnl()
            equity = round(balance + floating, 2)
            peak = round(max(float(acct.get("peak_equity", balance)), equity, balance), 2)
            acct["balance"] = balance
            acct["equity"] = equity
            acct["peak_equity"] = peak
            acct["daily_realized_pnl"] = daily_realized
            self.storage.set_setting_raw("paper_account", acct)

            return OrderExecutionResult(
                success=True,
                ticket=ticket,
                price=fill_price,
                volume=close_vol,
                retcode=10009,
                comment="paper position closed",
                broker_symbol=pos.broker_symbol,
                mode=HubMode.SIMULATION,
            )

    def _read_paper_account(self) -> dict[str, Any]:
        raw = self.storage.get_setting_raw("paper_account")
        if isinstance(raw, dict):
            return dict(raw)
        return {
            "balance": 10000.0,
            "equity": 10000.0,
            "peak_equity": 10000.0,
            "daily_starting_equity": 10000.0,
            "daily_realized_pnl": 0.0,
        }

    def _next_ticket(self) -> int:
        acct = self._read_paper_account()
        max_existing = max((pos.ticket for pos in self.storage.list_positions()), default=100000)
        ticket = max(int(acct.get("next_ticket", 100001)), max_existing + 1)
        acct["next_ticket"] = ticket + 1
        self.storage.set_setting_raw("paper_account", acct)
        return ticket

    def _compute_floating_pnl(self) -> float:
        total = 0.0
        for pos in self.storage.list_positions(open_only=True):
            if pos.mode == HubMode.SIMULATION:
                total += pos.unrealized_pnl
        return round(total, 2)

    def _find_symbol_spec(self, symbol: str) -> Any | None:
        key = symbol.upper().strip()
        spec = self.storage.get_symbol(key)
        if spec is not None:
            return spec
        for item in self.storage.list_symbols():
            if item.broker_symbol.upper() == key or key in item.aliases:
                return item
        defaults = SymbolMapper.default_catalog()
        if key in defaults:
            return defaults[key]
        for item in defaults.values():
            if key in item.aliases:
                return item
        return None

    def _resolve_broker_info(self, symbol: str) -> BrokerSymbolInfo | None:
        spec = self._find_symbol_spec(symbol)
        return spec.to_broker_info() if spec is not None else None

    def _lookup_tick(self, *symbols: str) -> MarketTick | None:
        for sym in symbols:
            cached = self._ticks.get(sym.upper().strip())
            if cached is not None:
                return cached
        return None

    def _resolve_entry_price(self, request: MarketOrderRequest, sym: BrokerSymbolInfo) -> float | None:
        cached = self._lookup_tick(request.broker_symbol, sym.canonical_symbol)
        if cached is not None:
            raw = cached.ask if request.direction == Direction.BUY else cached.bid
            return round_price(raw, sym.digits)
        if request.requested_price is not None and request.requested_price > 0:
            return round_price(request.requested_price, sym.digits)
        return None
