import unittest
import pandas as pd
from zoneinfo import ZoneInfo

import research.odr_indicator_ablation_v1 as ablation


class ODRIndicatorAblationTests(unittest.TestCase):
    def make_frame(self, days=7, bars=30):
        rows, stamps = [], []
        start = pd.Timestamp("2026-11-02 09:30", tz=ZoneInfo("America/New_York"))
        for d in range(days):
            day = start + pd.Timedelta(days=d)
            for i in range(bars):
                price = 100 + i * 0.02
                stamps.append(day + pd.Timedelta(minutes=i))
                rows.append({"Open": price, "High": price + 0.05, "Low": price - 0.05,
                             "Close": price + 0.02, "Volume": 1000 + i * 10})
        return pd.DataFrame(rows, index=pd.DatetimeIndex(stamps).tz_convert("UTC"))

    def test_profiles_use_cumulative_volume_by_minute_slot(self):
        frame = self.make_frame(days=6, bars=20)
        profiles = ablation._cumulative_volume_profiles(frame)
        self.assertEqual(len(profiles), 6)
        first_day = sorted(profiles)[0]
        self.assertEqual(float(profiles[first_day].loc[0]), 1000.0)
        self.assertGreater(float(profiles[first_day].loc[5]), 1000.0)

    def test_relative_volume_fails_closed_without_five_prior_sessions(self):
        frame = self.make_frame(days=2, bars=20)
        profiles = ablation._cumulative_volume_profiles(frame)
        dates = sorted(profiles)
        ok, ratio = ablation._relative_volume_ok(
            frame.loc[frame.index.tz_convert("America/New_York").date == dates[-1]],
            10, profiles, dates[:-1], minimum=5
        )
        self.assertFalse(ok)
        self.assertIsNone(ratio)

    def test_vwap_hold_requires_three_closes_above_vwap(self):
        frame = self.make_frame(days=1, bars=10)
        day = frame
        self.assertTrue(ablation._vwap_hold(day, 9, bars=3))

    def test_metrics_include_costed_returns_and_drawdown(self):
        trades = [
            {"status": "TARGET_HIT", "return_pct": 1.0},
            {"status": "STOP_HIT", "return_pct": -0.5},
            {"status": "EXPIRED", "return_pct": 0.1},
        ]
        metrics = ablation._metrics(trades)
        self.assertEqual(metrics["trades"], 3)
        self.assertEqual(metrics["resolved"], 2)
        self.assertEqual(metrics["win_rate_pct"], 50.0)
        self.assertAlmostEqual(metrics["average_net_return_pct"], 0.2)
        self.assertEqual(metrics["profit_factor"], 2.0)


if __name__ == "__main__":
    unittest.main()
