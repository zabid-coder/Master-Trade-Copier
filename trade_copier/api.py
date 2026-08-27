from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

from .models import BrokerSymbolInfo, MarketTick
from .orchestrator import TradeCopierEngine


engine = TradeCopierEngine()


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return {key: _jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if hasattr(value, "value"):
        return value.value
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


app = FastAPI(title="Master Trade Copier", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/signals/analyze")
def analyze(payload: AnalyzeRequest, symbol_info: SymbolInfoRequest | None = None) -> dict[str, Any]:
    tick = MarketTick(symbol="XAUUSD", bid=payload.bid, ask=payload.ask)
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

