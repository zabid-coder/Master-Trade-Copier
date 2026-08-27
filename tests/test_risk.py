import unittest

from trade_copier.models import AccountSnapshot, BrokerSymbolInfo, Direction
from trade_copier.risk import RiskEngine, floor_to_step


class RiskEngineTests(unittest.TestCase):
    def test_floor_to_step(self) -> None:
        self.assertEqual(floor_to_step(0.137, 0.01), 0.13)

    def test_calculates_volume_from_risk(self) -> None:
        symbol = BrokerSymbolInfo(
            canonical_symbol="XAUUSD",
            broker_symbol="XAUUSD",
            point=0.01,
            tick_size=0.01,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=100,
            volume_step=0.01,
            digits=2,
        )
        plan = RiskEngine().calculate_volume(
            AccountSnapshot(balance=10_000, equity=10_000),
            symbol,
            Direction.BUY,
            entry_price=3375,
            stop_loss=3365,
        )

        self.assertEqual(plan.requested_risk_amount, 50)
        self.assertEqual(plan.loss_per_lot, 1000)
        self.assertEqual(plan.volume, 0.05)
        self.assertEqual(plan.actual_risk_amount, 50)


if __name__ == "__main__":
    unittest.main()

