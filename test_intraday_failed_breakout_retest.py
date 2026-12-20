import unittest
import pandas as pd

import intraday_backtest as bt
from intraday_failed_breakout_retest import (
    _lower_wick_rejection,
    _positive_volume_pressure,
    summarize,
)


class FailedBreakoutRetestTests(unittest.TestCase):
    def test_lower_wick_rejection_requires_real_lower_tail_and_recovery(self):
        good = pd.Series({"Open": 101.0, "High": 102.0, "Low": 98.0, "Close": 101.5})
        bad = pd.Series({"Open": 101.0, "High": 102.0, "Low": 101.0, "Close": 101.5})
        self.assertTrue(_lower_wick_rejection(good))
        self.assertFalse(_lower_wick_rejection(bad))

    def test_signed_volume_proxy_requires_positive_pressure(self):
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=4, freq="5min")
        good = pd.DataFrame(
            {"Open": [10, 10, 10, 10], "Close": [10, 11, 11, 12], "Volume": [100, 100, 100, 100]},
            index=idx,
        )
        bad = good.copy()
        bad["Close"] = [10, 9, 9, 8]
        self.assertTrue(_positive_volume_pressure(good, 3))
        self.assertFalse(_positive_volume_pressure(bad, 3))

    def test_summary_metrics_are_correct(self):
        trades = [
            {"r_multiple": 2.0, "holding_minutes": 10},
            {"r_multiple": -1.0, "holding_minutes": 15},
            {"r_multiple": 1.0, "holding_minutes": 20},
        ]
        result = summarize(trades)
        self.assertEqual(result["trades"], 3)
        self.assertAlmostEqual(result["win_rate_pct"], 66.67, places=2)
        self.assertEqual(result["profit_factor"], 3.0)
        self.assertAlmostEqual(result["expectancy_r"], 2 / 3, places=4)

    def test_empty_summary_does_not_fabricate_zero_win_rate(self):
        result = summarize([])
        self.assertEqual(result["trades"], 0)
        self.assertIsNone(result["win_rate_pct"])


    def test_prepared_five_minute_cache_matches_internal_resample(self):
        from intraday_failed_breakout_retest import detect_failed_breakout_retests
        idx = pd.date_range("2026-12-01T14:30:00Z", periods=240, freq="min")
        close = pd.Series([100 + i * 0.01 for i in range(len(idx))], index=idx)
        raw = pd.DataFrame({
            "Open": close - 0.01,
            "High": close + 0.03,
            "Low": close - 0.03,
            "Close": close,
            "Volume": [1000] * len(idx),
        }, index=idx)
        prepared = bt._resample_session(bt._regular_session_only(raw), 5)
        prepared["ATR"] = bt._atr(prepared, 14)
        raw_result = detect_failed_breakout_retests(raw, "TEST")
        prepared_result = detect_failed_breakout_retests(raw, "TEST", prepared_five=prepared)
        self.assertEqual(raw_result, prepared_result)

if __name__ == "__main__":
    unittest.main()
