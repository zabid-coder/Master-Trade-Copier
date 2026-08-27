import unittest

from trade_copier.entry_engine import EntryEngine
from trade_copier.models import DecisionAction, DecisionReason, Direction, Entry, MarketTick, NormalizedSignal


def signal() -> NormalizedSignal:
    return NormalizedSignal(
        provider_id="provider_01",
        telegram_chat_id=None,
        telegram_message_id=None,
        raw_text="gold buy",
        symbol="XAUUSD",
        direction=Direction.BUY,
        entry=Entry.zone(3372, 3375),
        stop_loss=3365,
        take_profits=(3385, 3395, 3410),
        parser_confidence=0.99,
    )


def wide_target_signal() -> NormalizedSignal:
    return NormalizedSignal(
        provider_id="provider_01",
        telegram_chat_id=None,
        telegram_message_id=None,
        raw_text="gold buy",
        symbol="XAUUSD",
        direction=Direction.BUY,
        entry=Entry.zone(3372, 3375),
        stop_loss=3365,
        take_profits=(3400, 3410),
        parser_confidence=0.99,
    )


class EntryEngineTests(unittest.TestCase):
    def test_enters_inside_zone(self) -> None:
        decision = EntryEngine().decide(signal(), MarketTick("XAUUSD", bid=3373.8, ask=3374.0))

        self.assertEqual(decision.action, DecisionAction.ENTER)
        self.assertEqual(decision.reason, DecisionReason.OK)
        self.assertGreaterEqual(decision.effective_rr, 1.20)

    def test_skips_degraded_rr(self) -> None:
        decision = EntryEngine().decide(signal(), MarketTick("XAUUSD", bid=3381.8, ask=3382.0))

        self.assertEqual(decision.action, DecisionAction.SKIP)
        self.assertEqual(decision.reason, DecisionReason.DEGRADED_RR)

    def test_waits_for_retrace_when_price_beyond_zone(self) -> None:
        decision = EntryEngine().decide(wide_target_signal(), MarketTick("XAUUSD", bid=3377.0, ask=3377.2))

        self.assertEqual(decision.action, DecisionAction.WAIT)
        self.assertEqual(decision.reason, DecisionReason.WAITING_FOR_ENTRY)


if __name__ == "__main__":
    unittest.main()
