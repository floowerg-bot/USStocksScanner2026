
"""
INTRADAY V1.4 - COMPATIBILITY TESTS

Local tests only.
No Alpaca API calls.
No orders submitted.
"""

import ast
import inspect
import unittest
from pathlib import Path

import pandas as pd

import intraday_signals
import intraday_risk
import intraday_engine


class TestModuleCompatibility(unittest.TestCase):

    def test_required_signal_function(self):
        self.assertTrue(
            callable(
                intraday_signals.analyze_intraday_signal
            )
        )

    def test_required_risk_functions(self):
        required = [
            "calculate_trade_levels",
            "calculate_position_size",
            "validate_trade",
            "check_daily_loss_guard",
            "should_close_before_market_close",
        ]

        for name in required:
            with self.subTest(function=name):
                self.assertTrue(
                    callable(
                        getattr(intraday_risk, name, None)
                    )
                )

    def test_engine_imports_signal_and_risk_functions(self):
        self.assertTrue(
            callable(intraday_engine.analyze_stock)
        )

        self.assertTrue(
            callable(intraday_engine.scan_watchlist)
        )

    def test_engine_is_read_only(self):
        source = Path(
            intraday_engine.__file__
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        forbidden_methods = {
            "post",
            "put",
            "patch",
            "delete",
        }

        found = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func

                if (
                    isinstance(function, ast.Attribute)
                    and function.attr.lower() in forbidden_methods
                ):
                    found.append(function.attr)

        self.assertEqual(
            found,
            [],
            f"Non-read-only HTTP methods found: {found}",
        )

    def test_short_execution_disabled(self):
        self.assertFalse(
            intraday_engine.SHORT_EXECUTION_ENABLED
        )


class TestTimeframeSynchronization(unittest.TestCase):

    def make_bars(self, timestamp, count=30):
        index = pd.date_range(
            end=pd.Timestamp(timestamp),
            periods=count,
            freq="1min",
            tz="UTC",
        )

        return pd.DataFrame(
            {
                "Open": [100.0] * count,
                "High": [101.0] * count,
                "Low": [99.0] * count,
                "Close": [100.5] * count,
                "Volume": [1000] * count,
            },
            index=index,
        )

    def test_synchronized_timeframes(self):
        bars_1m = self.make_bars(
            "2026-12-01 15:09:00"
        )

        bars_5m = self.make_bars(
            "2026-12-01 15:05:00"
        )

        bars_15m = self.make_bars(
            "2026-12-01 14:55:00"
        )

        valid, message = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m,
                bars_5m,
                bars_15m,
            )
        )

        self.assertTrue(
            valid,
            message,
        )

    def test_rejects_old_one_minute_data(self):
        bars_1m = self.make_bars(
            "2026-12-01 15:05:00"
        )

        bars_5m = self.make_bars(
            "2026-12-01 15:05:00"
        )

        bars_15m = self.make_bars(
            "2026-12-01 14:55:00"
        )

        valid, _ = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m,
                bars_5m,
                bars_15m,
            )
        )

        self.assertFalse(valid)

    def test_rejects_stale_fifteen_minute_data(self):
        bars_1m = self.make_bars(
            "2026-12-01 15:09:00"
        )

        bars_5m = self.make_bars(
            "2026-12-01 15:05:00"
        )

        bars_15m = self.make_bars(
            "2026-12-01 14:30:00"
        )

        valid, _ = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m,
                bars_5m,
                bars_15m,
            )
        )

        self.assertFalse(valid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
