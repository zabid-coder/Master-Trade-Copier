from __future__ import annotations

from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from . import __version__
from .models import BrokerSymbolInfo, MarketTick
from .orchestrator import TradeCopierEngine


engine = TradeCopierEngine()


def _jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value


try:
    from fastapi import FastAPI
    from pydantic import BaseModel
except ImportError as exc:  # pragma: no cover
    raise RuntimeError("Install the api optional dependency to run trade_copier.api.") from exc


class AnalyzeRequest(BaseModel):
    provider_id: str
    raw_text: str
    bid: float
    ask: float
    symbol: str = "XAUUSD"
    telegram_chat_id: int | str | None = None
    telegram_message_id: int | None = None


class SymbolInfoRequest(BaseModel):
    canonical_symbol: str = "XAUUSD"
    broker_symbol: str = "XAUUSD"
    point: float = 0.01
    tick_size: float = 0.01
    tick_value: float = 1.0
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01
    digits: int = 2
    stops_level: int = 0
    filling_mode: int = 0


app = FastAPI(title="Master Trade Copier", version=__version__)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.post("/signals/analyze")
def analyze(payload: AnalyzeRequest, symbol_info: SymbolInfoRequest | None = None) -> dict[str, Any]:
    resolved_symbol = (symbol_info.canonical_symbol if symbol_info is not None else payload.symbol).upper().strip()
    tick = MarketTick(symbol=resolved_symbol, bid=payload.bid, ask=payload.ask)
    info = None
    if symbol_info is not None:
        info = BrokerSymbolInfo(**symbol_info.model_dump())
    result = engine.analyze_message(
        raw_text=payload.raw_text,
        provider_id=payload.provider_id,
        tick=tick,
        telegram_chat_id=payload.telegram_chat_id,
        telegram_message_id=payload.telegram_message_id,
        symbol_info=info,
    )
    return _jsonable(result)
