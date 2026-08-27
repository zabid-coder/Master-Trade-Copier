from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import BrokerSymbolInfo, Direction, MarketTick


class MT5ConnectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class MarketOrderRequest:
    broker_symbol: str
    direction: Direction
    volume: float
    stop_loss: float
    take_profit: float | None
    deviation_points: int = 20
    magic: int = 260827
    comment: str = "master-trade-copier"


class MetaTrader5Gateway:
    """Thin optional wrapper around the MetaTrader5 Python package."""

    def __init__(self) -> None:
        self._mt5: Any | None = None

    def connect(self) -> None:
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

    def symbol_info(self, canonical_symbol: str, broker_symbol: str) -> BrokerSymbolInfo:
        mt5 = self._require()
        info = mt5.symbol_info(broker_symbol)
        if info is None:
            raise MT5ConnectionError(f"Broker symbol not found: {broker_symbol}")
        if not info.visible and not mt5.symbol_select(broker_symbol, True):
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
        )

    def tick(self, symbol: str) -> MarketTick:
        mt5 = self._require()
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {symbol}")
        return MarketTick(symbol=symbol, bid=float(tick.bid), ask=float(tick.ask))

    def order_check(self, request: MarketOrderRequest) -> Any:
        mt5 = self._require()
        return mt5.order_check(self._request_dict(request))

    def order_send(self, request: MarketOrderRequest) -> Any:
        mt5 = self._require()
        return mt5.order_send(self._request_dict(request))

    def _request_dict(self, request: MarketOrderRequest) -> dict[str, Any]:
        mt5 = self._require()
        tick = mt5.symbol_info_tick(request.broker_symbol)
        if tick is None:
            raise MT5ConnectionError(f"No live tick for symbol: {request.broker_symbol}")
        order_type = mt5.ORDER_TYPE_BUY if request.direction == Direction.BUY else mt5.ORDER_TYPE_SELL
        price = float(tick.ask if request.direction == Direction.BUY else tick.bid)
        body: dict[str, Any] = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": request.broker_symbol,
            "volume": request.volume,
            "type": order_type,
            "price": price,
            "sl": request.stop_loss,
            "deviation": request.deviation_points,
            "magic": request.magic,
            "comment": request.comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_RETURN,
        }
        if request.take_profit is not None:
            body["tp"] = request.take_profit
        return body

    def _require(self) -> Any:
        if self._mt5 is None:
            raise MT5ConnectionError("Call connect() before using the MT5 gateway.")
        return self._mt5

