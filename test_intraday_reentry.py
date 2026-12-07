import unittest
from unittest import mock
from zoneinfo import ZoneInfo
import pandas as pd
import intraday_reentry as reentry

NY = ZoneInfo("America/New_York")


def bars(prices, volumes=None):
    idx = pd.date_range("2026-12-02 09:30", periods=len(prices), freq="1min", tz=NY)
    volumes = volumes or [2000] * len(prices)
    return pd.DataFrame({
        "Open": prices,
        "High": [p + 0.04 for p in prices],
        "Low": [p - 0.04 for p in prices],
        "Close": prices,
        "Volume": volumes,
    }, index=idx)


class ReentryTests(unittest.TestCase):
    def test_requires_timezone_aware_index(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.index = frame.index.tz_localize(None)
        result = reentry.evaluate_reentry(frame)
        self.assertEqual(result["event"], "NONE")
        self.assertFalse(result["order_submitted"])

    def test_requires_minimum_closed_bars(self):
        result = reentry.evaluate_reentry(bars([100 + i * 0.02 for i in range(20)]))
        self.assertEqual(result["event"], "NONE")
        self.assertIn("30", result["reason"])

    def test_now_excludes_unclosed_current_minute(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        now = frame.index[-1] + pd.Timedelta(seconds=30)
        result = reentry.evaluate_reentry(frame, now=now)
        self.assertNotEqual(result["bar_at"], frame.index[-1].isoformat())

    def test_signal_time_is_after_closed_bar_timestamp(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        result = reentry.evaluate_reentry(frame)
        self.assertEqual(
            pd.Timestamp(result["signal_at"]),
            pd.Timestamp(result["bar_at"]) + pd.Timedelta(minutes=1),
        )

    def test_all_results_are_read_only(self):
        result = reentry.evaluate_reentry(bars([100 + i * 0.02 for i in range(45)]))
        self.assertEqual(result["execution_mode"], "READ_ONLY")
        self.assertFalse(result["execution_candidate"])
        self.assertFalse(result["order_submitted"])

    def test_invalid_bar_ohlc_is_rejected(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("High")] = 1
        result = reentry.evaluate_reentry(frame)
        self.assertNotEqual(result["event"], "STRONG_STRONG_BUY")

    def test_strong_strong_buy_requires_previous_target_hit(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("Open")] = 101.15
        frame.iloc[-1, frame.columns.get_loc("High")] = 101.30
        frame.iloc[-1, frame.columns.get_loc("Low")] = 101.10
        frame.iloc[-1, frame.columns.get_loc("Close")] = 101.20
        n = len(frame)
        idx = frame.index
        atr = pd.Series([0.5] * n, index=idx)
        rsi = pd.Series([65.0] * (n - 1) + [66.0], index=idx)
        vwap = pd.Series([101.0] * n, index=idx)
        ema9 = pd.Series([101.10] * n, index=idx)
        ema20 = pd.Series([101.05] * n, index=idx)
        relvol = pd.Series([1.5] * n, index=idx)
        with unittest.mock.patch.object(
            reentry, "_indicators",
            return_value=(atr, rsi, vwap, ema9, ema20, relvol),
        ):
            without_target = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=False,
            )
            with_target = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=True,
            )
        self.assertNotEqual(without_target["event"], "STRONG_STRONG_BUY")
        self.assertEqual(with_target["event"], "STRONG_STRONG_BUY")
        self.assertEqual(with_target["execution_mode"], "READ_ONLY")
        self.assertFalse(with_target["order_submitted"])

    def test_reentry_confirmed_requires_previous_target_hit(self):
        frame = bars([100 + i * 0.02 for i in range(40)])
        frame.iloc[-1, frame.columns.get_loc("Open")] = 101.15
        frame.iloc[-1, frame.columns.get_loc("High")] = 101.30
        frame.iloc[-1, frame.columns.get_loc("Low")] = 101.10
        frame.iloc[-1, frame.columns.get_loc("Close")] = 101.20
        n = len(frame)
        idx = frame.index
        atr = pd.Series([0.5] * n, index=idx)
        rsi = pd.Series([65.0] * (n - 1) + [66.0], index=idx)
        vwap = pd.Series([101.0] * n, index=idx)
        ema9 = pd.Series([101.10] * n, index=idx)
        ema20 = pd.Series([101.05] * n, index=idx)
        relvol = pd.Series([1.5] * n, index=idx)
        with unittest.mock.patch.object(
            reentry, "_indicators",
            return_value=(atr, rsi, vwap, ema9, ema20, relvol),
        ):
            result = reentry.evaluate_reentry(
                frame, now=idx[-1] + pd.Timedelta(minutes=2),
                previous_target_hit=False,
            )
        self.assertNotIn(result["event"], {"REENTRY_CONFIRMED", "STRONG_STRONG_BUY"})


if __name__ == "__main__":
    unittest.main()
