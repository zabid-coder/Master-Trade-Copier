import unittest

from trade_copier.dedupe import DuplicateGuard
from trade_copier.models import DecisionAction, DecisionReason, MarketTick
from trade_copier.orchestrator import TradeCopierEngine


class OrchestratorTests(unittest.TestCase):
    def test_duplicate_signal_is_skipped(self) -> None:
        engine = TradeCopierEngine(duplicate_guard=DuplicateGuard())
        raw = "GOLD BUY\n3375-3372\nSL 3365\nTP 3385"
        tick = MarketTick("XAUUSD", bid=3373.8, ask=3374.0)

        first = engine.analyze_message(raw, "provider_01", tick)
        second = engine.analyze_message(raw, "provider_01", tick)

        self.assertEqual(first.decision.action, DecisionAction.ENTER)
        self.assertEqual(second.decision.action, DecisionAction.SKIP)
        self.assertEqual(second.decision.reason, DecisionReason.DUPLICATE)


if __name__ == "__main__":
    unittest.main()

