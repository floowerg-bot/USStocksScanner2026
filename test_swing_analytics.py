import unittest
import pandas as pd

from swing_analytics import summarize_bars, calculate_validity


class SwingAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.created = "2026-12-03T08:44:10Z"

    def test_high_low_returns_and_target_stop_touches(self):
        index = pd.DatetimeIndex([
            "2026-12-03 09:30:00-05:00",
            "2026-12-03 10:00:00-05:00",
            "2026-12-03 11:00:00-05:00",
        ])
        bars = pd.DataFrame({
            "High": [101.0, 112.0, 108.0],
            "Low": [98.0, 100.0, 94.0],
            "Close": [100.0, 110.0, 107.0],
        }, index=index)

        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE", bars, "5m",
            stop_price=95.0,
        )

        self.assertEqual(result["data_status"], "OK")
        self.assertEqual(result["highest_price"], 112.0)
        self.assertEqual(result["lowest_price"], 94.0)
        self.assertEqual(result["max_gain_pct"], 12.0)
        self.assertEqual(result["max_drawdown_pct"], -6.0)
        self.assertTrue(result["target_touched_by_high"])
        self.assertTrue(result["active_but_target_touched"])
        self.assertTrue(result["stop_touched_by_low"])
        self.assertTrue(result["active_but_stop_touched"])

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
            "TEST", self.created, 100.0, 110.0, "ACTIVE", bars, "5m",
            stop_price=95.0,
        )

        self.assertEqual(result["highest_price"], 105.0)
        self.assertEqual(result["lowest_price"], 99.0)
        self.assertFalse(result["target_touched_by_high"])
        self.assertFalse(result["stop_touched_by_low"])

    def test_daily_fallback_includes_signal_day_for_premarket_signal(self):
        index = pd.DatetimeIndex([
            "2026-12-03 00:00:00-05:00",
            "2026-12-04 00:00:00-05:00",
        ])
        bars = pd.DataFrame({
            "High": [105.0, 108.0],
            "Low": [99.0, 101.0],
            "Close": [104.0, 107.0],
        }, index=index)

        result = summarize_bars(
            "CRWD", self.created, 100.0, 110.0, "ACTIVE",
            bars, "1d-fallback", stop_price=95.0,
        )

        self.assertEqual(result["data_status"], "OK")
        self.assertEqual(result["highest_price"], 108.0)
        self.assertEqual(result["lowest_price"], 99.0)

    def test_daily_fallback_excludes_signal_day_for_intraday_signal(self):
        created = "2026-12-03T15:00:00Z"  # 10:00 AM New York
        index = pd.DatetimeIndex([
            "2026-12-03 00:00:00-05:00",
            "2026-12-04 00:00:00-05:00",
        ])
        bars = pd.DataFrame({
            "High": [120.0, 108.0],
            "Low": [90.0, 101.0],
            "Close": [110.0, 107.0],
        }, index=index)

        result = summarize_bars(
            "CRWD", created, 100.0, 110.0, "ACTIVE",
            bars, "1d-fallback", stop_price=95.0,
        )

        self.assertEqual(result["data_status"], "OK")
        self.assertEqual(result["highest_price"], 108.0)
        self.assertEqual(result["lowest_price"], 101.0)

    def test_validity_counts_exchange_sessions_not_calendar_days(self):
        result = calculate_validity("2026-12-01T10:11:08Z", as_of="2026-12-04")
        self.assertEqual(result["trading_sessions_elapsed"], 4)
        self.assertEqual(result["trading_sessions_remaining"], 2)
        self.assertEqual(result["validity_state"], "VALID")
        self.assertEqual(result["extension_sessions_available"], 0)

    def test_after_six_sessions_requires_review_without_auto_extension(self):
        result = calculate_validity("2026-12-01T10:11:08Z", as_of="2026-12-11")
        self.assertEqual(result["trading_sessions_elapsed"], 9)
        self.assertEqual(result["trading_sessions_remaining"], 0)
        self.assertEqual(result["extension_sessions_available"], 1)
        self.assertEqual(result["validity_state"], "EXTENSION_REVIEW_REQUIRED")

    def test_after_ten_sessions_reaches_extension_limit(self):
        result = calculate_validity("2026-12-01T10:11:08Z", as_of="2026-12-14")
        self.assertEqual(result["trading_sessions_elapsed"], 10)
        self.assertEqual(result["extension_sessions_available"], 0)
        self.assertEqual(result["validity_state"], "EXTENSION_REVIEW_REQUIRED")

    def test_empty_data_is_not_reported_as_success(self):
        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE",
            pd.DataFrame(), "5m", stop_price=95.0,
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
            "TEST", self.created, 100.0, 110.0, "TARGET_HIT", bars, "5m",
            stop_price=95.0,
        )
        self.assertTrue(result["target_touched_by_high"])
        self.assertFalse(result["active_but_target_touched"])
        self.assertFalse(result["stop_touched_by_low"])
        self.assertFalse(result["active_but_stop_touched"])

    def test_missing_stop_is_reported_as_unknown(self):
        index = pd.DatetimeIndex(["2026-12-03 09:30:00-05:00"])
        bars = pd.DataFrame({
            "High": [105.0],
            "Low": [99.0],
            "Close": [104.0],
        }, index=index)

        result = summarize_bars(
            "TEST", self.created, 100.0, 110.0, "ACTIVE", bars, "5m"
        )
        self.assertIsNone(result["stop_touched_by_low"])
        self.assertFalse(result["active_but_stop_touched"])


if __name__ == "__main__":
    unittest.main()
