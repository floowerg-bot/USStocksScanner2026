"""Research-only tests for point-in-time structural target discovery."""
import unittest
import pandas as pd
from research.compare_intraday_targets import _confirmed_levels, _pivot_levels, _target


class TestResearchStructuralTargets(unittest.TestCase):
    def test_pivot_waits_for_two_closed_right_bars(self):
        idx = pd.date_range("2026-12-10 14:30", periods=5, freq="5min", tz="UTC")
        bars = pd.DataFrame({"High": [100, 102, 108, 103, 104]}, index=idx)
        before = _pivot_levels(bars, idx[4] + pd.Timedelta(minutes=4), 99, 5,
                               "CONFIRMED_5M_PIVOT", 100, 2)
        after = _pivot_levels(bars, idx[4] + pd.Timedelta(minutes=5), 99, 5,
                              "CONFIRMED_5M_PIVOT", 100, 2)
        self.assertEqual(before, [])
        self.assertEqual(after[0]["price"], 108.0)

    def test_prior_session_high_excludes_current_session(self):
        idx = pd.to_datetime([
            "2026-12-09 15:00:00+00:00", "2026-12-09 15:01:00+00:00",
            "2026-12-10 14:30:00+00:00", "2026-12-10 14:31:00+00:00",
        ], utc=True)
        raw = pd.DataFrame({"High": [110.0, 109.0, 120.0, 121.0]}, index=idx)
        empty = pd.DataFrame(columns=["High"], index=pd.DatetimeIndex([], tz="UTC"))
        levels = _confirmed_levels(empty, empty, raw,
            pd.Timestamp("2026-12-10 14:32:00+00:00"), 100.0, 1.0)
        self.assertIn(110.0, [x["price"] for x in levels])
        self.assertNotIn(121.0, [x["price"] for x in levels])

    def test_nearest_resistance_below_two_r_rejects_even_if_farther_level_exists(self):
        target, reason, level = _target(100.0, 98.5, 1.0, [
            {"price": 103.0, "source": "CONFIRMED_15M_PIVOT"},
            {"price": 108.0, "source": "PRIOR_SESSION_HIGH"},
        ])
        self.assertIsNone(target)
        self.assertEqual(reason, "REJECTED_NEAR_RESISTANCE")
        self.assertEqual(level["price"], 103.0)

    def test_no_resistance_never_falls_back_to_synthetic_target(self):
        target, reason, level = _target(100.0, 98.5, 1.0, [])
        self.assertIsNone(target)
        self.assertEqual(reason, "REJECTED_NO_CONFIRMED_RESISTANCE")
        self.assertIsNone(level)

    def test_valid_target_is_front_run_below_confirmed_resistance(self):
        target, source, level = _target(
            100.0, 98.5, 1.0,
            [{"price": 108.0, "source": "PRIOR_SESSION_HIGH"}],
        )
        self.assertIsNotNone(target)
        self.assertEqual(source, "PRIOR_SESSION_HIGH")
        self.assertLess(target, level["price"])
        self.assertGreaterEqual((target - 100.0) / 1.5, 2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
