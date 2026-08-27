import unittest

from trade_copier.models import Direction, Entry, NormalizedSignal
from trade_copier.validation import SignalValidator


class ValidationTests(unittest.TestCase):
    def test_rejects_buy_sl_above_entry(self) -> None:
        signal = NormalizedSignal(
            provider_id="provider_01",
            telegram_chat_id=None,
            telegram_message_id=None,
            raw_text="bad",
            symbol="XAUUSD",
            direction=Direction.BUY,
            entry=Entry.market(3375),
            stop_loss=3380,
            take_profits=(3390,),
            parser_confidence=0.99,
        )

        result = SignalValidator().validate(signal)

        self.assertFalse(result.valid)
        self.assertIn("INVALID_SL", result.reasons)

    def test_accepts_valid_sell_zone(self) -> None:
        signal = NormalizedSignal(
            provider_id="provider_01",
            telegram_chat_id=None,
            telegram_message_id=None,
            raw_text="sell",
            symbol="XAUUSD",
            direction=Direction.SELL,
            entry=Entry.zone(3375, 3372),
            stop_loss=3382,
            take_profits=(3365, 3355),
            parser_confidence=0.99,
        )

        result = SignalValidator().validate(signal)

        self.assertTrue(result.valid)


if __name__ == "__main__":
    unittest.main()

