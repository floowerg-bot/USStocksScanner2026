"""Regression tests for rounded 2:1 reward/risk validation."""

import unittest

from intraday_risk import validate_trade


class RoundedRiskRewardTests(unittest.TestCase):
    def validate(self, entry, stop, target):
        return validate_trade(
            signal="BUY",
            account_equity=100_000,
            open_positions=0,
            daily_pnl=0,
            entry_price=entry,
            stop_price=stop,
            target_price=target,
            session_start_equity=100_000,
        )

    def test_rounded_two_to_one_trade_is_not_false_rejected(self):
        # Reproduces the production MSFT level ratio (about 1.999964)
        # after four-decimal price rounding.
        result = self.validate(
            entry=474.0200,
            stop=471.2661,
            target=479.5277,
        )
        self.assertTrue(result["approved"], result["reasons"])
        self.assertAlmostEqual(result["risk_reward"], 2.0, places=2)

    def test_small_rounding_shortfall_is_accepted(self):
        result = self.validate(entry=100.0, stop=99.0, target=101.9995)
        self.assertTrue(result["approved"], result["reasons"])

    def test_materially_below_two_to_one_is_still_rejected(self):
        result = self.validate(entry=100.0, stop=99.0, target=101.998)
        self.assertFalse(result["approved"])
        self.assertIn("Risk/reward below minimum 2:1", result["reasons"])


if __name__ == "__main__":
    unittest.main()
