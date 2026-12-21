"""Regression tests for the experimental Swing signal-quality gates."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from swing_signal_quality import (
    price_action_confirmation,
    reject_sharp_selloff_rebound,
    location_score,
    validate_entry_quote,
    recommendation_card_levels,
    standard_entry_allowed,
    structural_trade_levels,
    early_structural_trade_levels,
)

NY = ZoneInfo("America/New_York")


class SwingSignalQualityTests(unittest.TestCase):
    def test_requires_higher_low_and_breakout(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 11.2],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 11.3],
            low=[9.8, 9.9, 9.7, 10.0, 10.1, 10.2, 10.8],
        )
        self.assertTrue(result["higher_low"])
        self.assertTrue(result["breakout"])
        self.assertTrue(result["confirmed"])

    def test_rejects_rebound_without_higher_low(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 11.2],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 11.3],
            low=[9.8, 9.9, 9.7, 9.5, 9.6, 9.4, 10.8],
        )
        self.assertFalse(result["higher_low"])
        self.assertFalse(result["confirmed"])

    def test_rejects_higher_low_without_breakout(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 10.6],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 10.8],
            low=[9.8, 9.9, 9.7, 10.0, 10.1, 10.2, 10.3],
        )
        self.assertTrue(result["higher_low"])
        self.assertFalse(result["breakout"])
        self.assertFalse(result["confirmed"])

    def test_rejects_insufficient_history(self):
        self.assertFalse(price_action_confirmation([1] * 6, [1] * 6, [1] * 6)["confirmed"])


    def test_blocks_crwd_sharp_selloff_then_one_day_bounce(self):
        result = reject_sharp_selloff_rebound([267.31, 245.47, 257.23])
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "SHARP_SELLOFF_ONE_DAY_REBOUND")
        self.assertAlmostEqual(result["prior_day_return"], -0.0817, places=3)
        self.assertAlmostEqual(result["rebound_return"], 0.0479, places=3)

    def test_does_not_block_ibm_without_sharp_selloff_bounce(self):
        result = reject_sharp_selloff_rebound([243.47, 248.08, 245.24])
        self.assertFalse(result["blocked"])
        self.assertEqual(result["reason"], "OK")

    def test_no_location_points_for_empty_room_below_resistance(self):
        self.assertEqual(location_score(257.23, 278.37, 0.04), 0)

    def test_card_levels_never_fabricate_percentage_fallbacks(self):
        with self.assertRaises(ValueError):
            recommendation_card_levels({"entry_price": 100}, 100)
        levels = recommendation_card_levels({
            "entry_price": 100, "target_price": 120, "stop_price": 90
        })
        self.assertEqual(levels, {
            "entry_price": 100.0, "target_price": 120.0, "stop_price": 90.0
        })

    def test_early_levels_use_confirmed_overhead_pivot_and_support(self):
        close = [110.0] * 20
        high = [112.0] * 20
        low = [108.0] * 20
        high[5] = 125.0
        high[4] = 113.0
        high[6] = 113.0
        low[12] = 105.0
        low[11] = 107.0
        low[13] = 107.0
        levels = early_structural_trade_levels(110, high, low, close)
        self.assertIsNotNone(levels)
        self.assertEqual(levels["target_price"], 125.0)
        self.assertLess(levels["stop_price"], 105.0)
        self.assertGreaterEqual(levels["reward_risk"], 2.0)
        self.assertEqual(levels["target_basis"], "nearest_confirmed_daily_pivot_high")

    def test_early_levels_reject_unconfirmed_last_pivot(self):
        close = [110.0] * 20
        high = [112.0] * 20
        low = [108.0] * 20
        # This apparent resistance has not had its two right-hand bars complete.
        high[18] = 130.0
        low[12] = 105.0
        low[11] = 107.0
        low[13] = 107.0
        self.assertIsNone(early_structural_trade_levels(110, high, low, close))

    def test_early_levels_fail_closed_when_no_confirmed_resistance(self):
        close = [110.0] * 20
        high = [112.0] * 20
        low = [108.0] * 20
        low[12] = 105.0
        low[11] = 107.0
        low[13] = 107.0
        self.assertIsNone(early_structural_trade_levels(110, high, low, close))

    def test_structural_levels_use_overhead_resistance_and_recent_support(self):
        close = [100 + index * 0.1 for index in range(70)]
        high = [value + 1 for value in close]
        low = [value - 1 for value in close]
        high[-20] = 125
        low[-10:-1] = [108, 108.2, 108.1, 108.3, 108.0, 108.4, 108.2, 108.1, 108.3]
        levels = structural_trade_levels(110, high, low, close)
        self.assertIsNotNone(levels)
        self.assertEqual(levels["target_price"], 125)
        self.assertLess(levels["stop_price"], 108)
        self.assertGreaterEqual(levels["reward_risk"], 2.0)
        self.assertEqual(levels["target_basis"], "nearest_confirmed_daily_pivot_high")
        self.assertEqual(levels["pivot_confirmation"], {"left": 2, "right": 2})
        self.assertLessEqual(levels["resistance_pivot_index"], len(high) - 4)

    def test_structural_levels_reject_unconfirmed_last_high_spike(self):
        close = [100 + index * 0.1 for index in range(70)]
        high = [value + 1 for value in close]
        low = [value - 1 for value in close]
        # A single extreme in the penultimate bar has not had two right bars
        # complete, so it must not be used as overhead resistance.
        high[-2] = 140.0
        low[-6] = 108.0
        low[-7] = 108.2
        low[-5] = 108.3
        self.assertIsNone(structural_trade_levels(110, high, low, close))

    def test_structural_levels_fail_closed_without_overhead_resistance(self):
        close = [100 + index * 0.1 for index in range(70)]
        high = [value + 1 for value in close]
        low = [value - 1 for value in close]
        self.assertIsNone(structural_trade_levels(120, high, low, close))

    def test_location_points_require_real_resistance_breakout(self):
        self.assertEqual(location_score(250, 248, 0.05), 15)
        self.assertEqual(location_score(250, 248, 0.10), 0)

    def test_accepts_fresh_quote_with_small_gap(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, gap = validate_entry_quote(
            100, 100.8, datetime(2026, 12, 11, 9, 58, tzinfo=NY), now
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")
        self.assertAlmostEqual(gap, 0.008)

    def test_rejects_material_gap(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 102, datetime(2026, 12, 11, 9, 59, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OPENING_GAP_TOO_LARGE")

    def test_rejects_stale_quote(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 9, 40, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "STALE_QUOTE")


    def test_rejects_premarket_quote_even_after_open(self):
        now = datetime(2026, 12, 11, 9, 30, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 9, 29, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "QUOTE_OUTSIDE_REGULAR_SESSION")

    def test_accepts_quote_from_regular_session_at_open(self):
        now = datetime(2026, 12, 11, 9, 31, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100.5, datetime(2026, 12, 11, 9, 30, tzinfo=NY), now
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")


    def test_ibm_opening_price_is_within_entry_gap_limit(self):
        now = datetime(2026, 12, 1, 9, 31, tzinfo=NY)
        ok, reason, gap = validate_entry_quote(
            245.24, 244.11, datetime(2026, 12, 1, 9, 30, tzinfo=NY), now
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")
        self.assertAlmostEqual(gap, 1.13 / 245.24)

    def test_crwd_opening_gap_is_rejected(self):
        now = datetime(2026, 12, 9, 9, 31, tzinfo=NY)
        ok, reason, gap = validate_entry_quote(
            257.23, 247.88, datetime(2026, 12, 9, 9, 30, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OPENING_GAP_TOO_LARGE")
        self.assertAlmostEqual(gap, 9.35 / 257.23)

    def test_rejects_after_hours_manual_scan_clock(self):
        now = datetime(2026, 12, 8, 16, 16, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            257.23, 257.23, datetime(2026, 12, 8, 16, 0, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OUTSIDE_REGULAR_SESSION")

    def test_rejects_quote_outside_regular_session(self):
        now = datetime(2026, 12, 11, 8, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 7, 59, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OUTSIDE_REGULAR_SESSION")



    def test_standard_entry_requires_confirmed_higher_low_and_breakout(self):
        common = dict(
            score=85, trend=True, bullish=True, rsi=58, volume_ratio=1.1,
            near_resistance=False, extended=False, rebound_blocked=False,
        )
        self.assertFalse(standard_entry_allowed(
            **common, price_action={"confirmed": False, "higher_low": True, "breakout": False}
        ))
        self.assertFalse(standard_entry_allowed(
            **common, price_action={"confirmed": False, "higher_low": False, "breakout": True}
        ))
        self.assertTrue(standard_entry_allowed(
            **common, price_action={"confirmed": True, "higher_low": True, "breakout": True}
        ))

    def test_standard_entry_still_enforces_existing_core_gates(self):
        common = dict(
            score=85, trend=True, bullish=True, rsi=58, volume_ratio=1.1,
            near_resistance=False, extended=False, rebound_blocked=False,
            price_action={"confirmed": True},
        )
        for key, value in (
            ("score", 74), ("trend", False), ("bullish", False),
            ("rsi", 72), ("volume_ratio", 0.79),
            ("near_resistance", True), ("extended", True),
            ("rebound_blocked", True),
        ):
            candidate = dict(common)
            candidate[key] = value
            self.assertFalse(standard_entry_allowed(**candidate), msg=key)


if __name__ == "__main__":
    unittest.main(verbosity=2)
