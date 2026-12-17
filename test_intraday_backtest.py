
"""Unit tests for the standalone Intraday Precision historical backtester."""

import unittest
from unittest.mock import patch

import pandas as pd

import intraday_backtest as bt


class BacktestHelpersTests(unittest.TestCase):
    def test_valid_symbol_normalizes_and_rejects_invalid(self):
        self.assertEqual(bt._valid_symbol(" aapl "), "AAPL")
        for value in ("", "TOO-LONG-TICKER", "AAPL/XYZ", "AAPL!"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    bt._valid_symbol(value)

    def test_normalize_bars_sorts_deduplicates_and_drops_invalid(self):
        payload = [
            {"t": "2026-12-04T14:31:00Z", "o": 101, "h": 103, "l": 100, "c": 102, "v": 20},
            {"t": "2026-12-04T14:30:00Z", "o": 99, "h": 101, "l": 98, "c": 100, "v": 10},
            {"t": "2026-12-04T14:31:00Z", "o": 102, "h": 104, "l": 101, "c": 103, "v": 25},
            {"t": "2026-12-04T14:32:00Z", "o": -1, "h": 1, "l": 0, "c": 1, "v": 5},
        ]
        result = bt._normalize_bars(payload)
        self.assertEqual(len(result), 2)
        self.assertEqual(result.index[0], pd.Timestamp("2026-12-04T14:30:00Z"))
        self.assertEqual(result.iloc[-1]["Close"], 103)
        self.assertEqual(result.iloc[-1]["Volume"], 25)

    def test_regular_session_filter_excludes_premarket_and_afterhours(self):
        index = pd.to_datetime([
            "2026-12-04T14:29:00Z",
            "2026-12-04T14:30:00Z",
            "2026-12-04T20:59:00Z",
            "2026-12-04T21:00:00Z",
        ], utc=True)
        frame = pd.DataFrame(
            {
                "Open": [1, 2, 3, 4],
                "High": [1, 2, 3, 4],
                "Low": [1, 2, 3, 4],
                "Close": [1, 2, 3, 4],
                "Volume": [1, 1, 1, 1],
            },
            index=index,
        )
        result = bt._regular_session_only(frame)
        self.assertEqual(list(result["Open"]), [2, 3])

    def test_regular_session_filter_respects_early_close(self):
        # Friday after Thanksgiving 2026: NYSE closes at 13:00 New York time.
        index = pd.to_datetime([
            "2026-11-27T17:59:00Z",  # 12:59 ET, in session
            "2026-11-27T18:00:00Z",  # 13:00 ET, market closed
            "2026-11-27T20:59:00Z",  # 15:59 ET, market closed
        ], utc=True)
        frame = pd.DataFrame(
            {
                "Open": [1, 2, 3],
                "High": [1, 2, 3],
                "Low": [1, 2, 3],
                "Close": [1, 2, 3],
                "Volume": [1, 1, 1],
            },
            index=index,
        )
        result = bt._regular_session_only(frame)
        self.assertEqual(list(result["Open"]), [1])

    def test_regular_session_requires_timezone_aware_index(self):
        frame = pd.DataFrame(
            {
                "Open": [1],
                "High": [1],
                "Low": [1],
                "Close": [1],
                "Volume": [1],
            },
            index=pd.DatetimeIndex(["2026-12-04 09:30"]),
        )
        with self.assertRaises(ValueError):
            bt._regular_session_only(frame)

    def test_resample_session_starts_each_day_at_open(self):
        pieces = []
        for day in ("2026-12-03", "2026-12-04"):
            idx = pd.date_range(
                f"{day} 14:30:00+00:00",
                periods=10,
                freq="min",
            )
            pieces.append(pd.DataFrame(
                {
                    "Open": range(100, 110),
                    "High": range(101, 111),
                    "Low": range(99, 109),
                    "Close": range(100, 110),
                    "Volume": [10] * 10,
                },
                index=idx,
            ))
        frame = pd.concat(pieces)
        result = bt._resample_session(frame, 5)
        starts = list(result.index)
        self.assertEqual(len(starts), 4)
        self.assertEqual(starts[0], pd.Timestamp("2026-12-03T14:30:00Z"))
        self.assertEqual(starts[2], pd.Timestamp("2026-12-04T14:30:00Z"))

    def test_slippage_is_adverse_on_both_sides(self):
        self.assertAlmostEqual(bt._slipped_buy(100, 10), 100.1)
        self.assertAlmostEqual(bt._slipped_sell(100, 10), 99.9)


class BacktestExecutionTests(unittest.TestCase):
    def setUp(self):
        self.config = bt.BacktestConfig(
            starting_equity=100_000,
            risk_per_trade=0.005,
            max_open_positions=2,
            max_daily_loss=0.015,
            atr_stop_multiple=1.5,
            reward_risk=2.0,
            slippage_bps=0,
            commission_per_share=0,
        )
        self.t0 = pd.Timestamp("2026-12-04T14:30:00Z")
        self.t1 = self.t0 + pd.Timedelta(minutes=1)
        self.t2 = self.t0 + pd.Timedelta(minutes=2)

    def make_signal_frame(self, entry_high=101, entry_low=99):
        return pd.DataFrame(
            {
                "Open": [100.0, 100.0, 100.0],
                "High": [100.5, float(entry_high), 100.5],
                "Low": [99.5, float(entry_low), 99.5],
                "Close": [100.0, 100.0, 100.0],
                "Volume": [1000, 1000, 1000],
                "SIGNAL": ["BUY", "", ""],
                "SETUP": ["ORB", "", ""],
                "SIGNAL_ATR": [1.0, float("nan"), float("nan")],
            },
            index=pd.DatetimeIndex([self.t0, self.t1, self.t2]),
        )

    def run_with_frame(self, frame, policy="hold"):
        with patch.object(bt, "_build_signal_frame", return_value=frame):
            return bt.run_backtest({"AAPL": frame}, self.config, policy)

    def test_entry_occurs_on_next_available_bar_not_signal_bar(self):
        report = self.run_with_frame(self.make_signal_frame(), "hold")
        self.assertEqual(len(report["open_positions"]), 1)
        self.assertEqual(
            report["open_positions"][0]["entry_time"],
            self.t1.isoformat(),
        )

    def test_same_entry_bar_touching_stop_and_target_uses_stop_first(self):
        report = self.run_with_frame(
            self.make_signal_frame(entry_high=104, entry_low=97),
            "hold",
        )
        self.assertEqual(len(report["trades"]), 1)
        self.assertEqual(
            report["trades"][0]["exit_reason"],
            "STOP_AND_TARGET_ENTRY_BAR_STOP_FIRST",
        )

    def test_hold_policy_does_not_force_close_open_position_at_test_end(self):
        report = self.run_with_frame(self.make_signal_frame(), "hold")
        self.assertEqual(report["trades"], [])
        self.assertEqual(len(report["open_positions"]), 1)
        self.assertEqual(report["metrics"]["open_positions_at_test_end"], 1)

    def test_close_policy_closes_at_last_available_session_bar(self):
        report = self.run_with_frame(self.make_signal_frame(), "close")
        self.assertEqual(len(report["trades"]), 1)
        self.assertEqual(
            report["trades"][0]["exit_reason"],
            "SESSION_CLOSE_USER_POLICY",
        )
        self.assertEqual(report["open_positions"], [])
        self.assertEqual(
            report["trades"][0]["exit_time"],
            (self.t2 + pd.Timedelta(minutes=1)).isoformat(),
        )

    def test_invalid_session_policy_is_rejected(self):
        frame = self.make_signal_frame()
        with patch.object(bt, "_build_signal_frame", return_value=frame):
            with self.assertRaises(ValueError):
                bt.run_backtest({"AAPL": frame}, self.config, "short")


if __name__ == "__main__":
    unittest.main()
