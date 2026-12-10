import unittest

import pandas as pd

from swing_strategy import build_trade_plan, validate_trade_plan


class StructuralSwingStrategyTests(unittest.TestCase):
    def test_rejects_missing_resistance_without_inventing_target(self):
        # Monotonic data has no confirmed overhead pivot.
        close = [100 + i * 0.5 for i in range(80)]
        frame = pd.DataFrame({
            "Close": close,
            "High": [x + 0.05 for x in close],
            "Low": [x - 0.05 for x in close],
            "Volume": [1_000_000] * len(close),
        })
        plan = build_trade_plan(frame)
        self.assertFalse(plan["entry_allowed"])
        self.assertEqual(plan["plan_reason"], "NO_CONFIRMED_RESISTANCE")
        self.assertIsNone(plan["target_price"])

    def test_rejects_incomplete_or_invalid_data(self):
        self.assertEqual(build_trade_plan(pd.DataFrame())["plan_reason"], "INSUFFICIENT_DATA")

    def test_trade_plan_requires_structural_two_to_one_levels(self):
        self.assertTrue(validate_trade_plan(100, 110, 95))
        self.assertFalse(validate_trade_plan(100, 108, 95))
        self.assertFalse(validate_trade_plan(100, 110, 101))
        self.assertFalse(validate_trade_plan(100, 99, 95))
        self.assertFalse(validate_trade_plan(100, 130, 90))
        self.assertFalse(validate_trade_plan(100, 102, 99.5))
        self.assertFalse(validate_trade_plan(100, float("nan"), 95))


if __name__ == "__main__":
    unittest.main(verbosity=2)
