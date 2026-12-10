"""Regression tests for point-in-time structural target selection.

Research-only: no network, database writes, or order execution.
"""
import unittest

import pandas as pd

from intraday_engine import _target_resistance_candidates
from intraday_risk import calculate_trade_levels


class TestStructuralTargetSelection(unittest.TestCase):
    def test_only_confirmed_overhead_pivots_are_returned_nearest_first(self):
        bars = pd.DataFrame(
            {"High": [100, 102, 105, 103, 104, 106, 107, 106, 105]},
        )
        self.assertEqual(
            _target_resistance_candidates(bars, entry_price=101),
            [105.0],
        )

    def test_candidate_picker_ignores_levels_at_or_below_entry(self):
        bars = pd.DataFrame(
            {"High": [102, 103, 101, 100, 99, 104, 103, 102, 101]},
        )
        self.assertEqual(
            _target_resistance_candidates(bars, entry_price=102),
            [],
        )

    def test_dynamic_target_uses_nearest_resistance_that_is_in_range(self):
        result = calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=1,
            target_candidates=[109, 107],
            dynamic_target=True,
            risk_reward=2,
        )
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["target_method"], "NEAREST_15M_SWING_RESISTANCE")
        self.assertEqual(result["target_resistance"], 107.0)
        self.assertLess(result["target"], result["target_resistance"])
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_nearest_resistance_inside_minimum_2r_rejects_trade(self):
        result = calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=1,
            target_candidates=[103, 107],
            dynamic_target=True,
            risk_reward=2,
        )
        self.assertFalse(result["valid"])
        self.assertIn("inside the minimum 2:1", result["reason"])

    def test_no_confirmed_resistance_uses_variable_momentum_projection(self):
        result = calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=1,
            target_candidates=[],
            dynamic_target=True,
            trend_aligned=True,
            volume_ratio=1.5,
            breakout=True,
            rsi=60,
        )
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["target_method"], "ATR_MOMENTUM_PROJECTION")
        self.assertGreater(result["risk_reward"], 2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
