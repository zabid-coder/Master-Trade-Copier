import unittest

from trade_copier.models import Direction, EntryType
from trade_copier.parser import ParseContext, SignalParser


class SignalParserTests(unittest.TestCase):
    def test_parses_gold_buy_zone(self) -> None:
        signal = SignalParser().parse(
            """
            GOLD BUY
            3375 - 3372
            SL 3365
            TP1 3380
            TP2 3390
            TP3 3400
            """,
            ParseContext(provider_id="provider_01", telegram_chat_id=-100, telegram_message_id=8453),
        )

        self.assertEqual(signal.symbol, "XAUUSD")
        self.assertEqual(signal.direction, Direction.BUY)
        self.assertEqual(signal.entry.type, EntryType.ZONE)
        self.assertEqual(signal.entry.low, 3372)
        self.assertEqual(signal.entry.high, 3375)
        self.assertEqual(signal.stop_loss, 3365)
        self.assertEqual(signal.take_profits, (3380, 3390, 3400))
        self.assertGreaterEqual(signal.parser_confidence, 0.95)

    def test_vague_idea_stays_low_confidence(self) -> None:
        signal = SignalParser().parse(
            "Gold looks bullish. Possible buy around 3375.",
            ParseContext(provider_id="provider_01"),
        )

        self.assertEqual(signal.symbol, "XAUUSD")
        self.assertEqual(signal.direction, Direction.BUY)
        self.assertLess(signal.parser_confidence, 0.95)


if __name__ == "__main__":
    unittest.main()

