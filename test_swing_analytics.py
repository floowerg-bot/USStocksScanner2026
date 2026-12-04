import unittest
import pandas as pd

from swing_analytics import summarize_bars


class SwingAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.created = "2026-12-03T08:44:10Z"

    def test_high_low_and_returns_after_signal(self):
        index = pd.DatetimeIndex([
            "2026-12-03 09:30:00-05:00",
            "2026-12-03 10:00:00-05:00",
            "2026-12-03 11:00:00-05:00",
        ])
        bars = pd.DataFrame({
            "High": [101.0, 112.0, 108.0],
            "Low": [98.0, 100.0, 102.0],
            "Close": [100.0, 110.0, 107.0],
        }, index=index)

        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE", bars, "5m"
        )

        self.assertEqual(result["data_status"], "OK")
        self.assertEqual(result["highest_price"], 112.0)
        self.assertEqual(result["lowest_price"], 98.0)
        self.assertEqual(result["max_gain_pct"], 12.0)
        self.assertEqual(result["max_drawdown_pct"], -2.0)
        self.assertTrue(result["target_touched_by_high"])
        self.assertTrue(result["active_but_target_touched"])

    def test_bars_before_signal_are_excluded(self):
        index = pd.DatetimeIndex([
            "2026-12-03 02:00:00-05:00",
            "2026-12-03 09:30:00-05:00",
        ])
        bars = pd.DataFrame({
            "High": [150.0, 105.0],
            "Low": [90.0, 99.0],
            "Close": [120.0, 104.0],
        }, index=index)

        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE", bars, "5m"
        )

        self.assertEqual(result["highest_price"], 105.0)
        self.assertEqual(result["lowest_price"], 99.0)
        self.assertFalse(result["target_touched_by_high"])

    def test_empty_data_is_not_reported_as_success(self):
        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE",
            pd.DataFrame(), "5m"
        )
        self.assertEqual(result["data_status"], "NO_MARKET_DATA")

    def test_closed_target_hit_does_not_flag_active_mismatch(self):
        index = pd.DatetimeIndex(["2026-12-03 09:30:00-05:00"])
        bars = pd.DataFrame({
            "High": [111.0],
            "Low": [100.0],
            "Close": [110.0],
        }, index=index)

        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "TARGET_HIT", bars, "5m"
        )
        self.assertTrue(result["target_touched_by_high"])
        self.assertFalse(result["active_but_target_touched"])


if __name__ == "__main__":
    unittest.main()
