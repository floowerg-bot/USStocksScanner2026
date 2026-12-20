import unittest

import pandas as pd

from intraday_volume_profile import calculate_session_volume_profile


class VolumeProfileTests(unittest.TestCase):
    def make_bars(self):
        index = pd.date_range("2026-12-04T14:30:00Z", periods=5, freq="min")
        return pd.DataFrame(
            {
                "Open": [100.0, 100.0, 100.1, 100.0, 100.2],
                "High": [100.1, 100.2, 100.2, 100.1, 100.3],
                "Low": [99.9, 99.9, 100.0, 99.8, 100.1],
                "Close": [100.0, 100.1, 100.1, 99.9, 100.2],
                "Volume": [100, 300, 100, 50, 200],
            },
            index=index,
        )

    def test_returns_valid_cumulative_profile_levels(self):
        result = calculate_session_volume_profile(self.make_bars())
        self.assertEqual(list(result.columns), ["POC", "VAH", "VAL"])
        self.assertTrue((result["VAH"] >= result["POC"]).all())
        self.assertTrue((result["VAL"] <= result["POC"]).all())

    def test_no_future_leakage(self):
        bars = self.make_bars()
        full = calculate_session_volume_profile(bars)
        prefix = calculate_session_volume_profile(bars.iloc[:3])
        pd.testing.assert_frame_equal(full.iloc[:3], prefix)

    def test_profile_resets_at_new_ny_session(self):
        bars = self.make_bars()
        next_day = bars.iloc[:2].copy()
        next_day.index = next_day.index + pd.Timedelta(days=1)
        combined = pd.concat([bars, next_day])
        result = calculate_session_volume_profile(combined)
        isolated = calculate_session_volume_profile(next_day)
        pd.testing.assert_frame_equal(result.iloc[-2:], isolated, check_freq=False)

    def test_value_area_expands_across_empty_price_buckets(self):
        index = pd.date_range("2026-12-04T14:30:00Z", periods=3, freq="min")
        bars = pd.DataFrame(
            {
                "Open": [100.0, 100.4, 99.6],
                "High": [100.0, 100.4, 99.6],
                "Low": [100.0, 100.4, 99.6],
                "Close": [100.0, 100.4, 99.6],
                "Volume": [50, 30, 20],
            },
            index=index,
        )
        result = calculate_session_volume_profile(bars)
        self.assertGreaterEqual(result.iloc[-1]["VAH"], 100.4)
        self.assertLessEqual(result.iloc[-1]["VAL"], 100.0)

    def test_rejects_naive_timestamps_and_bad_value_area(self):
        bars = self.make_bars()
        bars.index = bars.index.tz_localize(None)
        with self.assertRaises(ValueError):
            calculate_session_volume_profile(bars)
        with self.assertRaises(ValueError):
            calculate_session_volume_profile(self.make_bars(), 0)


if __name__ == "__main__":
    unittest.main()
