"""Regression tests for gap-stop accounting and the daily loss entry guard.

These tests exercise the standalone READ_ONLY simulator only. They do not
change the live Intraday engine or submit any orders.
"""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import intraday_backtest as bt


class StopGapDailyLossRegressionTests(unittest.TestCase):
    def test_gap_stop_fills_at_open_and_blocks_later_entries_at_daily_limit(self):
        t0 = pd.Timestamp("2026-12-04T14:30:00Z")
        index = pd.date_range(t0, periods=5, freq="min")

        # First signal enters at t1. At t2 the market gaps far below the
        # protective stop; the simulator must fill at the bar open, not at
        # the stop price. A second signal at t2 would enter at t3, but the
        # realized gap loss must trip the 1.5% daily entry guard first.
        frame = pd.DataFrame(
            {
                "Open":   [100.0, 100.0, 90.0, 90.0, 90.0],
                "High":   [100.5, 101.0, 91.0, 91.0, 91.0],
                "Low":    [99.5, 99.0, 89.0, 89.0, 89.0],
                "Close":  [100.0, 100.0, 90.0, 90.0, 90.0],
                "Volume": [1000.0] * 5,
                "SIGNAL": ["BUY", "", "BUY", "", ""],
                "SETUP":  ["ORB", "", "ORB", "", ""],
                "SIGNAL_ATR": [1.0, np.nan, 1.0, np.nan, np.nan],
            },
            index=index,
        )

        config = bt.BacktestConfig(
            starting_equity=100_000.0,
            risk_per_trade=0.005,
            max_open_positions=3,
            max_daily_loss=0.015,
            max_position_notional_fraction=1.0,
            atr_stop_multiple=1.5,
            reward_risk=2.0,
            slippage_bps=0.0,
            commission_per_share=0.0,
        )

        with patch.object(bt, "_build_signal_frame", return_value=frame):
            report = bt.run_backtest({"AAPL": frame}, config, "hold")

        self.assertEqual(len(report["trades"]), 1)
        trade = report["trades"][0]
        self.assertEqual(trade["exit_reason"], "STOP_GAP")
        self.assertEqual(trade["exit_price"], 90.0)
        self.assertLess(trade["net_pnl"], -1_500.0)

        # The second signal must not open after the realized gap loss has
        # breached the session-start-equity daily loss threshold.
        self.assertEqual(report["open_positions"], [])
        self.assertEqual(report["metrics"]["trades"], 1)


if __name__ == "__main__":
    unittest.main()
