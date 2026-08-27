from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from trade_copier.models import AccountSnapshot, BrokerSymbolInfo, MarketTick
from trade_copier.orchestrator import TradeCopierEngine


def main() -> None:
    raw = """
    GOLD BUY
    3375 - 3372
    SL 3365
    TP1 3385
    TP2 3395
    TP3 3410
    """
    tick = MarketTick(symbol="XAUUSD", bid=3373.80, ask=3374.00)
    account = AccountSnapshot(balance=10_000, equity=10_000)
    symbol = BrokerSymbolInfo(
        canonical_symbol="XAUUSD",
        broker_symbol="XAUUSD",
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        digits=2,
    )
    result = TradeCopierEngine().analyze_message(
        raw_text=raw,
        provider_id="provider_01",
        telegram_chat_id=-100123,
        telegram_message_id=8453,
        tick=tick,
        account=account,
        symbol_info=symbol,
    )

    print("Signal:", result.signal.as_dict())
    print("Validation:", result.validation)
    print("Decision:", result.decision)


if __name__ == "__main__":
    main()

