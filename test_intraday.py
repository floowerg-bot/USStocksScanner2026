"""
INTRADAY V1.4 - RISK & COMPATIBILITY TESTS

Local tests only.
No Alpaca API calls.
No orders submitted.
"""

import ast
import unittest
from pathlib import Path

import pandas as pd

import intraday_signals
import intraday_risk
import intraday_engine


# ==========================================================
# MODULE COMPATIBILITY
# ==========================================================

class TestModuleCompatibility(unittest.TestCase):

    def test_required_signal_function(self):
        self.assertTrue(
            callable(intraday_signals.analyze_intraday_signal)
        )

    def test_required_risk_functions(self):
        required = [
            "calculate_trade_levels",
            "calculate_position_size",
            "validate_trade",
            "check_daily_loss_guard",
            "should_close_before_market_close",
            "should_move_to_breakeven",
            "move_stop_to_breakeven",
            "calculate_trailing_stop",
            "is_stop_triggered",
        ]

        for name in required:
            with self.subTest(function=name):
                self.assertTrue(
                    callable(getattr(intraday_risk, name, None))
                )

    def test_engine_imports(self):
        self.assertTrue(callable(intraday_engine.analyze_stock))
        self.assertTrue(callable(intraday_engine.scan_watchlist))

    def test_engine_is_read_only(self):
        source = Path(
            intraday_engine.__file__
        ).read_text(encoding="utf-8")

        tree = ast.parse(source)

        forbidden_methods = {
            "post", "put", "patch", "delete"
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


# ==========================================================
# TIMEFRAME SYNCHRONIZATION
# ==========================================================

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
        bars_1m = self.make_bars("2026-12-01 15:09:00")
        bars_5m = self.make_bars("2026-12-01 15:05:00")
        bars_15m = self.make_bars("2026-12-01 14:55:00")

        valid, message = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m, bars_5m, bars_15m
            )
        )

        self.assertTrue(valid, message)

    def test_rejects_old_one_minute_data(self):
        bars_1m = self.make_bars("2026-12-01 15:05:00")
        bars_5m = self.make_bars("2026-12-01 15:05:00")
        bars_15m = self.make_bars("2026-12-01 14:55:00")

        valid, _ = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m, bars_5m, bars_15m
            )
        )

        self.assertFalse(valid)

    def test_rejects_stale_fifteen_minute_data(self):
        bars_1m = self.make_bars("2026-12-01 15:09:00")
        bars_5m = self.make_bars("2026-12-01 15:05:00")
        bars_15m = self.make_bars("2026-12-01 14:30:00")

        valid, _ = (
            intraday_engine.validate_timeframe_synchronization(
                bars_1m, bars_5m, bars_15m
            )
        )

        self.assertFalse(valid)


# ==========================================================
# POSITION SIZING
# ==========================================================

class TestPositionSizing(unittest.TestCase):

    def test_buy_position_size(self):
        result = intraday_risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=98,
            direction="BUY",
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["shares"], 25)
        self.assertLessEqual(result["actual_risk"], 50)

    def test_sell_position_size(self):
        result = intraday_risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=102,
            direction="SELL",
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["shares"], 25)
        self.assertLessEqual(result["actual_risk"], 50)

    def test_buy_rejects_wrong_stop_direction(self):
        result = intraday_risk.calculate_position_size(
            10000, 100, 102, direction="BUY"
        )

        self.assertFalse(result["valid"])

    def test_sell_rejects_wrong_stop_direction(self):
        result = intraday_risk.calculate_position_size(
            10000, 100, 98, direction="SELL"
        )

        self.assertFalse(result["valid"])

    def test_rejects_risk_above_limit(self):
        result = intraday_risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=98,
            risk_fraction=0.01,
            direction="BUY",
        )

        self.assertFalse(result["valid"])

    def test_actual_risk_never_exceeds_budget(self):
        result = intraday_risk.calculate_position_size(
            25000, 50, 48, direction="BUY"
        )

        self.assertTrue(result["valid"])
        self.assertLessEqual(
            result["actual_risk"],
            25000 * intraday_risk.RISK_PER_TRADE,
        )

    def test_rejects_invalid_equity(self):
        result = intraday_risk.calculate_position_size(
            0, 100, 98, direction="BUY"
        )

        self.assertFalse(result["valid"])


# ==========================================================
# STOP LOSS AND TARGET
# ==========================================================

class TestTradeLevels(unittest.TestCase):

    def test_buy_levels_minimum_two_to_one(self):
        result = intraday_risk.calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=2,
            risk_reward=2,
        )

        self.assertTrue(result["valid"])
        self.assertLess(result["stop_loss"], result["entry"])
        self.assertGreater(result["target"], result["entry"])
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_sell_levels_minimum_two_to_one(self):
        result = intraday_risk.calculate_trade_levels(
            direction="SELL",
            entry_price=100,
            atr=2,
            risk_reward=2,
        )

        self.assertTrue(result["valid"])
        self.assertGreater(result["stop_loss"], result["entry"])
        self.assertLess(result["target"], result["entry"])
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_rejects_reward_risk_below_two(self):
        result = intraday_risk.calculate_trade_levels(
            "BUY", 100, 2, risk_reward=1.5
        )

        self.assertFalse(result["valid"])

    def test_rejects_invalid_direction(self):
        result = intraday_risk.calculate_trade_levels(
            "HOLD", 100, 2
        )

        self.assertFalse(result["valid"])


# ==========================================================
# DAILY LOSS GUARD
# ==========================================================

class TestDailyLossGuard(unittest.TestCase):

    def test_allows_trade_below_daily_loss_limit(self):
        result = intraday_risk.check_daily_loss_guard(
            10000, -100
        )

        self.assertFalse(result["blocked"])

    def test_blocks_at_exact_daily_loss_limit(self):
        result = intraday_risk.check_daily_loss_guard(
            10000, -150
        )

        self.assertTrue(result["blocked"])

    def test_blocks_above_daily_loss_limit(self):
        result = intraday_risk.check_daily_loss_guard(
            10000, -200
        )

        self.assertTrue(result["blocked"])

    def test_missing_daily_pnl_blocks(self):
        result = intraday_risk.check_daily_loss_guard(
            10000, None
        )

        self.assertTrue(result["blocked"])

    def test_missing_session_equity_blocks(self):
        result = intraday_risk.check_daily_loss_guard(
            None, -10
        )

        self.assertTrue(result["blocked"])


# ==========================================================
# FINAL TRADE VALIDATION
# ==========================================================

class TestTradeValidation(unittest.TestCase):

    def valid_trade(self, **overrides):
        params = {
            "signal": "BUY",
            "account_equity": 10000,
            "open_positions": 0,
            "daily_pnl": 0,
            "entry_price": 100,
            "stop_price": 98,
            "target_price": 104,
            "session_start_equity": 10000,
        }

        params.update(overrides)

        return intraday_risk.validate_trade(**params)

    def test_valid_trade_is_approved(self):
        result = self.valid_trade()

        self.assertTrue(
            result["approved"],
            result["reasons"],
        )

    def test_blocks_fourth_position(self):
        result = self.valid_trade(open_positions=3)

        self.assertFalse(result["approved"])

    def test_blocks_daily_loss_limit(self):
        result = self.valid_trade(daily_pnl=-150)

        self.assertFalse(result["approved"])

    def test_blocks_missing_daily_pnl(self):
        result = self.valid_trade(daily_pnl=None)

        self.assertFalse(result["approved"])

    def test_rejects_buy_stop_above_entry(self):
        result = self.valid_trade(stop_price=101)

        self.assertFalse(result["approved"])

    def test_rejects_buy_target_below_entry(self):
        result = self.valid_trade(target_price=99)

        self.assertFalse(result["approved"])

    def test_rejects_reward_risk_below_two(self):
        result = self.valid_trade(target_price=103)

        self.assertFalse(result["approved"])


# ==========================================================
# BREAKEVEN
# ==========================================================

class TestBreakeven(unittest.TestCase):

    def test_buy_reaches_one_r(self):
        self.assertTrue(
            intraday_risk.should_move_to_breakeven(
                "BUY", 100, 102, 98
            )
        )

    def test_sell_reaches_one_r(self):
        self.assertTrue(
            intraday_risk.should_move_to_breakeven(
                "SELL", 100, 98, 102
            )
        )

    def test_buy_moves_stop_to_entry(self):
        result = intraday_risk.move_stop_to_breakeven(
            "BUY", 100, 98
        )

        self.assertEqual(result, 100)

    def test_sell_moves_stop_to_entry(self):
        result = intraday_risk.move_stop_to_breakeven(
            "SELL", 100, 102
        )

        self.assertEqual(result, 100)

    def test_does_not_worsen_existing_buy_stop(self):
        result = intraday_risk.move_stop_to_breakeven(
            "BUY", 100, 101
        )

        self.assertEqual(result, 101)


# ==========================================================
# STOP TRIGGER
# ==========================================================

class TestStopTrigger(unittest.TestCase):

    def test_buy_stop_triggered(self):
        self.assertTrue(
            intraday_risk.is_stop_triggered(
                "BUY", 97, 98
            )
        )

    def test_sell_stop_triggered(self):
        self.assertTrue(
            intraday_risk.is_stop_triggered(
                "SELL", 103, 102
            )
        )

    def test_buy_stop_not_triggered(self):
        self.assertFalse(
            intraday_risk.is_stop_triggered(
                "BUY", 99, 98
            )
        )


# ==========================================================
# TRAILING STOP
# ==========================================================

class TestTrailingStop(unittest.TestCase):

    def test_buy_trailing_stop_tightens(self):
        result = intraday_risk.calculate_trailing_stop(
            "BUY",
            current_price=110,
            atr=2,
            previous_stop=102,
            entry_price=100,
        )

        self.assertEqual(result, 107)

    def test_buy_trailing_stop_never_widens(self):
        result = intraday_risk.calculate_trailing_stop(
            "BUY",
            current_price=103,
            atr=2,
            previous_stop=102,
            entry_price=100,
        )

        self.assertGreaterEqual(result, 102)

    def test_sell_trailing_stop_tightens(self):
        result = intraday_risk.calculate_trailing_stop(
            "SELL",
            current_price=90,
            atr=2,
            previous_stop=98,
            entry_price=100,
        )

        self.assertEqual(result, 93)

    def test_sell_trailing_stop_never_widens(self):
        result = intraday_risk.calculate_trailing_stop(
            "SELL",
            current_price=99,
            atr=2,
            previous_stop=98,
            entry_price=100,
        )

        self.assertLessEqual(result, 98)


# ==========================================================
# MARKET CLOSE PROTECTION
# ==========================================================

class TestMarketCloseProtection(unittest.TestCase):

    def test_closes_at_ten_minutes_before_close(self):
        self.assertTrue(
            intraday_risk.should_close_before_market_close(
                current_minutes=950
            )
        )

    def test_does_not_close_early(self):
        self.assertFalse(
            intraday_risk.should_close_before_market_close(
                current_minutes=949
            )
        )

    def test_rejects_invalid_time(self):
        self.assertFalse(
            intraday_risk.should_close_before_market_close(
                current_minutes=-1
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
