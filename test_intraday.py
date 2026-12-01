
"""
INTRADAY V1.4 - FULL TEST SUITE

Tests:
1. Module compatibility
2. Read-only engine protection
3. Signal data validation
4. Timezone validation
5. Regular-session filtering
6. VWAP calculations and future-data protection
7. EMA / RSI / ATR / volume indicators
8. Candle confirmation
9. 1-minute entry timing
10. Timeframe synchronization
11. Risk management
12. Position sizing
13. Trade levels
14. Daily loss protection
15. Breakeven and trailing stop
16. Market close protection

No live API calls.
No orders are submitted.
"""

import ast
import inspect
import unittest

import pandas as pd

from unittest.mock import patch

import intraday_signals as signals
import intraday_risk as risk
import intraday_engine as engine


# ==========================================================
# TEST DATA HELPERS
# ==========================================================

def make_bars(
    count=40,
    timeframe="1min",
    start="2026-11-30 14:30:00",
    trend="up",
    volume=1000,
):
    """
    Create timezone-aware synthetic OHLCV data.
    """

    index = pd.date_range(
        start=start,
        periods=count,
        freq=timeframe,
        tz="UTC",
    )

    rows = []

    price = 100.0

    for i in range(count):

        if trend == "up":
            price += 0.10

        elif trend == "down":
            price -= 0.10

        elif trend == "flat":
            price += 0.001 if i % 2 else -0.001

        open_price = price - 0.04
        close_price = price

        high_price = max(
            open_price,
            close_price,
        ) + 0.03

        low_price = min(
            open_price,
            close_price,
        ) - 0.03

        rows.append({
            "Open": open_price,
            "High": high_price,
            "Low": low_price,
            "Close": close_price,
            "Volume": volume,
        })

    return pd.DataFrame(
        rows,
        index=index,
    )


def make_bullish_entry_bars():
    """
    Create 1m candles with a bullish final breakout.
    """

    df = make_bars(
        count=40,
        timeframe="1min",
        trend="up",
    )

    previous = df.iloc[-2]
    last_index = df.index[-1]

    previous_close = float(previous["Close"])

    df.loc[last_index, "Open"] = previous_close + 0.01
    df.loc[last_index, "Close"] = previous_close + 0.15
    df.loc[last_index, "High"] = previous_close + 0.17
    df.loc[last_index, "Low"] = previous_close - 0.01

    return df


def make_bearish_entry_bars():
    """
    Create 1m candles with a bearish final breakdown.
    """

    df = make_bars(
        count=40,
        timeframe="1min",
        trend="down",
    )

    previous = df.iloc[-2]
    last_index = df.index[-1]

    previous_close = float(previous["Close"])

    df.loc[last_index, "Open"] = previous_close - 0.01
    df.loc[last_index, "Close"] = previous_close - 0.15
    df.loc[last_index, "Low"] = previous_close - 0.17
    df.loc[last_index, "High"] = previous_close + 0.01

    return df


# ==========================================================
# MODULE COMPATIBILITY
# ==========================================================

class TestModuleCompatibility(unittest.TestCase):

    def test_signal_function_exists(self):
        self.assertTrue(
            callable(
                signals.analyze_intraday_signal
            )
        )

    def test_vwap_function_exists(self):
        self.assertTrue(
            callable(
                signals.calculate_session_vwap
            )
        )

    def test_risk_functions_exist(self):

        required = [
            "calculate_trade_levels",
            "calculate_position_size",
            "validate_trade",
            "check_daily_loss_guard",
            "should_move_to_breakeven",
            "move_stop_to_breakeven",
            "is_stop_triggered",
            "calculate_trailing_stop",
            "should_close_before_market_close",
        ]

        for name in required:
            self.assertTrue(
                callable(
                    getattr(risk, name, None)
                ),
                f"Missing risk function: {name}",
            )

    def test_engine_imports(self):
        self.assertIsNotNone(engine)

    def test_signal_signature(self):

        parameters = inspect.signature(
            signals.analyze_intraday_signal
        ).parameters

        expected = [
            "bars_1m",
            "bars_5m",
            "bars_15m",
            "session_bars_5m",
        ]

        for name in expected:
            self.assertIn(name, parameters)

    def test_signal_never_claims_order_submission(self):

        result = signals._failure(
            "Test failure"
        )

        self.assertFalse(
            result["order_submitted"]
        )


# ==========================================================
# ENGINE READ-ONLY PROTECTION
# ==========================================================

class TestEngineReadOnly(unittest.TestCase):

    def test_engine_source_has_no_order_submission_calls(self):

        source = inspect.getsource(engine)

        tree = ast.parse(source)

        forbidden = {
            "submit_order",
            "place_order",
            "create_order",
        }

        found = []

        for node in ast.walk(tree):

            if isinstance(node, ast.Call):

                function = node.func

                if isinstance(function, ast.Attribute):
                    name = function.attr

                elif isinstance(function, ast.Name):
                    name = function.id

                else:
                    continue

                if name in forbidden:
                    found.append(name)

        self.assertEqual(
            found,
            [],
            f"Order submission calls found: {found}",
        )

    def test_engine_has_no_requests_post_calls(self):

        source = inspect.getsource(engine)

        tree = ast.parse(source)

        post_calls = []

        for node in ast.walk(tree):

            if not isinstance(node, ast.Call):
                continue

            function = node.func

            if (
                isinstance(function, ast.Attribute)
                and function.attr.lower() == "post"
            ):
                post_calls.append(function.attr)

        self.assertEqual(
            post_calls,
            [],
            "Engine must remain GET-only",
        )


# ==========================================================
# DATA PREPARATION
# ==========================================================

class TestSignalDataPreparation(unittest.TestCase):

    def test_valid_timezone_aware_data(self):

        df = make_bars()

        result = signals._prepare_bars(df)

        self.assertIsNotNone(result)

        self.assertIsInstance(
            result.index,
            pd.DatetimeIndex,
        )

        self.assertEqual(
            str(result.index.tz),
            "UTC",
        )

    def test_reject_timezone_naive_data(self):

        df = make_bars()

        df.index = df.index.tz_localize(None)

        result = signals._prepare_bars(df)

        self.assertIsNone(result)

    def test_reject_range_index(self):

        df = make_bars()

        df = df.reset_index(drop=True)

        result = signals._prepare_bars(df)

        self.assertIsNone(result)

    def test_reject_missing_ohlcv_columns(self):

        df = make_bars()

        df = df.drop(
            columns=["Volume"]
        )

        result = signals._prepare_bars(df)

        self.assertIsNone(result)

    def test_reject_impossible_ohlc(self):

        df = make_bars()

        df.iloc[-1, df.columns.get_loc("High")] = 1

        result = signals._prepare_bars(df)

        self.assertIsNone(result)

    def test_remove_duplicate_timestamps(self):

        df = make_bars()

        duplicated = pd.concat([
            df,
            df.iloc[[-1]],
        ])

        result = signals._prepare_bars(
            duplicated
        )

        self.assertIsNotNone(result)

        self.assertFalse(
            result.index.has_duplicates
        )

    def test_sorted_timestamps(self):

        df = make_bars()

        df = df.iloc[::-1]

        result = signals._prepare_bars(df)

        self.assertTrue(
            result.index.is_monotonic_increasing
        )


# ==========================================================
# REGULAR SESSION FILTERING
# ==========================================================

class TestRegularSession(unittest.TestCase):

    def test_excludes_premarket(self):

        index = pd.date_range(
            "2026-11-30 13:00:00",
            periods=10,
            freq="30min",
            tz="UTC",
        )

        df = pd.DataFrame(
            {
                "Open": [100] * 10,
                "High": [101] * 10,
                "Low": [99] * 10,
                "Close": [100] * 10,
                "Volume": [1000] * 10,
            },
            index=index,
        )

        result = signals._regular_session_bars(df)

        self.assertIsNotNone(result)

        ny = result.index.tz_convert(
            "America/New_York"
        )

        self.assertTrue(
            all(ny.hour >= 9)
        )

    def test_excludes_after_hours(self):

        index = pd.date_range(
            "2026-11-30 20:00:00",
            periods=5,
            freq="30min",
            tz="UTC",
        )

        df = pd.DataFrame(
            {
                "Open": [100] * 5,
                "High": [101] * 5,
                "Low": [99] * 5,
                "Close": [100] * 5,
                "Volume": [1000] * 5,
            },
            index=index,
        )

        result = signals._regular_session_bars(df)

        self.assertIsNone(result)


# ==========================================================
# VWAP TESTS
# ==========================================================

class TestSessionVWAP(unittest.TestCase):

    def test_vwap_calculation(self):

        index = pd.date_range(
            "2026-11-30 14:30:00",
            periods=2,
            freq="5min",
            tz="UTC",
        )

        df = pd.DataFrame(
            {
                "Open": [100, 102],
                "High": [102, 104],
                "Low": [99, 101],
                "Close": [101, 103],
                "Volume": [100, 300],
            },
            index=index,
        )

        result = signals.calculate_session_vwap(df)

        typical_1 = (102 + 99 + 101) / 3
        typical_2 = (104 + 101 + 103) / 3

        expected = (
            typical_1 * 100
            + typical_2 * 300
        ) / 400

        self.assertAlmostEqual(
            result,
            expected,
            places=6,
        )

    def test_vwap_rejects_multiple_dates(self):

        first = make_bars(
            count=2,
            timeframe="5min",
            start="2026-11-30 14:30:00",
        )

        second = make_bars(
            count=2,
            timeframe="5min",
            start="2026-12-01 14:30:00",
        )

        df = pd.concat([
            first,
            second,
        ])

        result = signals.calculate_session_vwap(df)

        self.assertIsNone(result)

    def test_vwap_rejects_zero_volume(self):

        df = make_bars(
            count=5,
            timeframe="5min",
        )

        df["Volume"] = 0

        result = signals.calculate_session_vwap(df)

        self.assertIsNone(result)

    def test_vwap_rejects_timezone_naive_data(self):

        df = make_bars(
            count=5,
            timeframe="5min",
        )

        df.index = df.index.tz_localize(None)

        result = signals.calculate_session_vwap(df)

        self.assertIsNone(result)

    def test_main_analysis_rejects_future_vwap_data(self):

        df1 = make_bars(
            count=40,
            timeframe="1min",
        )

        df5 = make_bars(
            count=40,
            timeframe="5min",
        )

        df15 = make_bars(
            count=40,
            timeframe="15min",
        )

        # VWAP data deliberately ends after the latest 5m signal.
        future_session = make_bars(
            count=5,
            timeframe="5min",
            start="2026-11-30 18:00:00",
        )

        result = signals.analyze_intraday_signal(
            df1,
            df5,
            df15,
            future_session,
        )

        self.assertEqual(
            result["signal"],
            "AVOID",
        )

        self.assertIn(
            "VWAP",
            result["reason"],
        )

        self.assertFalse(
            result["order_submitted"]
        )


# ==========================================================
# INDICATOR TESTS
# ==========================================================

class TestIndicators(unittest.TestCase):

    def test_ema_values_exist(self):

        df = make_bars(
            count=40,
            timeframe="5min",
        )

        result = signals._add_indicators(df)

        self.assertIn("EMA9", result.columns)
        self.assertIn("EMA20", result.columns)

        self.assertTrue(
            pd.notna(result["EMA9"].iloc[-1])
        )

        self.assertTrue(
            pd.notna(result["EMA20"].iloc[-1])
        )

    def test_rsi_range(self):

        df = make_bars(
            count=50,
            timeframe="5min",
            trend="up",
        )

        result = signals._add_indicators(df)

        value = result["RSI"].iloc[-1]

        self.assertGreaterEqual(
            value,
            0,
        )

        self.assertLessEqual(
            value,
            100,
        )

    def test_atr_positive(self):

        df = make_bars(
            count=50,
            timeframe="5min",
        )

        result = signals._add_indicators(df)

        self.assertGreater(
            result["ATR"].iloc[-1],
            0,
        )

    def test_volume_baseline_excludes_current_candle(self):

        df = make_bars(
            count=30,
            timeframe="5min",
            volume=1000,
        )

        df.iloc[
            -1,
            df.columns.get_loc("Volume")
        ] = 5000

        result = signals._add_indicators(df)

        # Baseline must remain based on previous candles.
        self.assertAlmostEqual(
            result["AVG_VOLUME"].iloc[-1],
            1000,
            places=6,
        )

        self.assertAlmostEqual(
            result["VOLUME_RATIO"].iloc[-1],
            5.0,
            places=6,
        )


# ==========================================================
# HISTORY VALIDATION
# ==========================================================

class TestHistoryValidation(unittest.TestCase):

    def test_reject_insufficient_history(self):

        df = make_bars(
            count=10,
            timeframe="5min",
        )

        result = signals._validate_history(
            df,
            "test",
        )

        self.assertFalse(result[0])

    def test_accept_sufficient_history(self):

        df = make_bars(
            count=40,
            timeframe="5min",
        )

        result = signals._validate_history(
            df,
            "test",
        )

        self.assertTrue(result[0])


# ==========================================================
# CANDLE CONFIRMATION
# ==========================================================

class TestCandleConfirmation(unittest.TestCase):

    def test_bullish_confirmation(self):

        df = make_bars(
            count=3,
            timeframe="5min",
        )

        df.iloc[-2, df.columns.get_loc("High")] = 100.50

        df.iloc[-1, df.columns.get_loc("Open")] = 100.40
        df.iloc[-1, df.columns.get_loc("Close")] = 100.70
        df.iloc[-1, df.columns.get_loc("High")] = 100.80
        df.iloc[-1, df.columns.get_loc("Low")] = 100.30

        result = signals._candle_confirmation(df)

        self.assertTrue(
            result["bullish"]
        )

        self.assertFalse(
            result["bearish"]
        )

    def test_bearish_confirmation(self):

        df = make_bars(
            count=3,
            timeframe="5min",
        )

        df.iloc[-2, df.columns.get_loc("Low")] = 99.50

        df.iloc[-1, df.columns.get_loc("Open")] = 99.60
        df.iloc[-1, df.columns.get_loc("Close")] = 99.30
        df.iloc[-1, df.columns.get_loc("Low")] = 99.20
        df.iloc[-1, df.columns.get_loc("High")] = 99.70

        result = signals._candle_confirmation(df)

        self.assertTrue(
            result["bearish"]
        )

        self.assertFalse(
            result["bullish"]
        )

    def test_insufficient_candles_rejected(self):

        df = make_bars(
            count=1,
            timeframe="5min",
        )

        result = signals._candle_confirmation(df)

        self.assertFalse(result["bullish"])
        self.assertFalse(result["bearish"])


# ==========================================================
# 1-MINUTE ENTRY TIMING
# ==========================================================

class TestEntryTiming(unittest.TestCase):

    def test_bullish_entry_timing(self):

        df = make_bullish_entry_bars()

        result = signals._entry_timing(
            df,
            "BUY",
        )

        self.assertTrue(
            result["ready"],
            result["reason"],
        )

        self.assertIsNotNone(
            result["price"]
        )

        self.assertIsNotNone(
            result["timestamp"]
        )

    def test_bearish_entry_timing(self):

        df = make_bearish_entry_bars()

        result = signals._entry_timing(
            df,
            "SELL",
        )

        self.assertTrue(
            result["ready"],
            result["reason"],
        )

        self.assertIsNotNone(
            result["price"]
        )

    def test_invalid_direction_rejected(self):

        df = make_bars(
            count=40,
            timeframe="1min",
        )

        result = signals._entry_timing(
            df,
            "INVALID",
        )

        self.assertFalse(
            result["ready"]
        )

    def test_insufficient_entry_history_rejected(self):

        df = make_bars(
            count=10,
            timeframe="1min",
        )

        result = signals._entry_timing(
            df,
            "BUY",
        )

        self.assertFalse(
            result["ready"]
        )


# ==========================================================
# TIMEFRAME SYNCHRONIZATION
# ==========================================================

class TestTimeframeSynchronization(unittest.TestCase):

    def make_frame(self, start, count, frequency):

        index = pd.date_range(
            start=start,
            periods=count,
            freq=frequency,
            tz="UTC",
        )

        return pd.DataFrame(
            {
                "Open": [100] * count,
                "High": [101] * count,
                "Low": [99] * count,
                "Close": [100] * count,
                "Volume": [1000] * count,
            },
            index=index,
        )

    def test_synchronized_frames(self):

        df1 = self.make_frame(
            "2026-11-30 15:00:00",
            30,
            "1min",
        )

        df5 = self.make_frame(
            "2026-11-30 14:55:00",
            10,
            "5min",
        )

        df15 = self.make_frame(
            "2026-11-30 14:45:00",
            5,
            "15min",
        )

        valid, reason = signals._validate_timeframe_sync(
            df1,
            df5,
            df15,
        )

        self.assertTrue(
            valid,
            reason,
        )

    def test_reject_1m_before_5m_close(self):

        df1 = self.make_frame(
            "2026-11-30 14:55:00",
            30,
            "1min",
        )

        df5 = self.make_frame(
            "2026-11-30 15:00:00",
            10,
            "5min",
        )

        df15 = self.make_frame(
            "2026-11-30 14:45:00",
            5,
            "15min",
        )

        valid, reason = signals._validate_timeframe_sync(
            df1,
            df5,
            df15,
        )

        self.assertFalse(valid)

    def test_reject_15m_newer_than_1m(self):

        df1 = self.make_frame(
            "2026-11-30 15:00:00",
            30,
            "1min",
        )

        df5 = self.make_frame(
            "2026-11-30 14:55:00",
            10,
            "5min",
        )

        df15 = self.make_frame(
            "2026-11-30 15:15:00",
            5,
            "15min",
        )

        valid, reason = signals._validate_timeframe_sync(
            df1,
            df5,
            df15,
        )

        self.assertFalse(valid)

    def test_reject_stale_15m_data(self):

        df1 = self.make_frame(
            "2026-11-30 15:30:00",
            30,
            "1min",
        )

        df5 = self.make_frame(
            "2026-11-30 15:25:00",
            10,
            "5min",
        )

        df15 = self.make_frame(
            "2026-11-30 14:30:00",
            5,
            "15min",
        )

        valid, reason = signals._validate_timeframe_sync(
            df1,
            df5,
            df15,
        )

        self.assertFalse(valid)


# ==========================================================
# MAIN SIGNAL FAILURE SAFETY
# ==========================================================

class TestSignalFailureSafety(unittest.TestCase):

    def test_missing_vwap_data_returns_avoid(self):

        df1 = make_bars(
            count=40,
            timeframe="1min",
        )

        df5 = make_bars(
            count=40,
            timeframe="5min",
        )

        df15 = make_bars(
            count=40,
            timeframe="15min",
        )

        result = signals.analyze_intraday_signal(
            df1,
            df5,
            df15,
            None,
        )

        self.assertEqual(
            result["signal"],
            "AVOID",
        )

        self.assertFalse(
            result["entry_ready"]
        )

        self.assertFalse(
            result["order_submitted"]
        )

    def test_invalid_timezone_returns_avoid(self):

        df1 = make_bars(
            count=40,
            timeframe="1min",
        )

        df1.index = df1.index.tz_localize(None)

        df5 = make_bars(
            count=40,
            timeframe="5min",
        )

        df15 = make_bars(
            count=40,
            timeframe="15min",
        )

        session = make_bars(
            count=5,
            timeframe="5min",
        )

        result = signals.analyze_intraday_signal(
            df1,
            df5,
            df15,
            session,
        )

        self.assertEqual(
            result["signal"],
            "AVOID",
        )

        self.assertFalse(
            result["entry_ready"]
        )

    def test_failure_never_submits_order(self):

        result = signals._failure(
            "Synthetic test"
        )

        self.assertFalse(
            result["order_submitted"]
        )

        self.assertFalse(
            result["entry_ready"]
        )


# ==========================================================
# RISK: POSITION SIZING
# ==========================================================

class TestPositionSizing(unittest.TestCase):

    def test_buy_position_size(self):

        result = risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=98,
            direction="BUY",
        )

        self.assertEqual(
            result["shares"],
            25,
        )

        self.assertLessEqual(
            result["actual_risk"],
            50,
        )

    def test_sell_position_size(self):

        result = risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=102,
            direction="SELL",
        )

        self.assertEqual(
            result["shares"],
            25,
        )

        self.assertLessEqual(
            result["actual_risk"],
            50,
        )

    def test_reject_excessive_risk_fraction(self):

        with self.assertRaises(
            (ValueError, RuntimeError)
        ):

            risk.calculate_position_size(
                account_equity=10000,
                entry_price=100,
                stop_price=98,
                risk_fraction=0.01,
                direction="BUY",
            )

    def test_reject_wrong_buy_stop(self):

        with self.assertRaises(
            (ValueError, RuntimeError)
        ):

            risk.calculate_position_size(
                account_equity=10000,
                entry_price=100,
                stop_price=101,
                direction="BUY",
            )

    def test_reject_wrong_sell_stop(self):

        with self.assertRaises(
            (ValueError, RuntimeError)
        ):

            risk.calculate_position_size(
                account_equity=10000,
                entry_price=100,
                stop_price=99,
                direction="SELL",
            )


# ==========================================================
# RISK: TRADE LEVELS
# ==========================================================

class TestTradeLevels(unittest.TestCase):

    def test_buy_trade_levels(self):

        result = risk.calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=2,
        )

        self.assertIsInstance(
            result,
            dict,
        )

        self.assertGreater(
            result["target_price"],
            result["entry_price"],
        )

        self.assertLess(
            result["stop_price"],
            result["entry_price"],
        )

        self.assertGreaterEqual(
            result["risk_reward"],
            2.0,
        )

    def test_sell_trade_levels(self):

        result = risk.calculate_trade_levels(
            direction="SELL",
            entry_price=100,
            atr=2,
        )

        self.assertIsInstance(
            result,
            dict,
        )

        self.assertLess(
            result["target_price"],
            result["entry_price"],
        )

        self.assertGreater(
            result["stop_price"],
            result["entry_price"],
        )

        self.assertGreaterEqual(
            result["risk_reward"],
            2.0,
        )


# ==========================================================
# RISK: DAILY LOSS GUARD
# ==========================================================

class TestDailyLossGuard(unittest.TestCase):

    def test_daily_loss_within_limit(self):

        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-100,
        )

        self.assertTrue(result)

    def test_daily_loss_at_limit_blocks(self):

        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-150,
        )

        self.assertFalse(result)

    def test_missing_daily_pnl_blocks(self):

        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=None,
        )

        self.assertFalse(result)

    def test_missing_session_equity_blocks(self):

        result = risk.check_daily_loss_guard(
            session_start_equity=None,
            current_daily_pnl=-10,
        )

        self.assertFalse(result)


# ==========================================================
# RISK: FINAL TRADE VALIDATION
# ==========================================================

class TestTradeValidation(unittest.TestCase):

    def validate(self, **overrides):

        args = {
            "signal": "BUY",
            "account_equity": 10000,
            "open_positions": 0,
            "daily_pnl": 0,
            "entry_price": 100,
            "stop_price": 98,
            "target_price": 104,
            "session_start_equity": 10000,
        }

        args.update(overrides)

        return risk.validate_trade(**args)

    def test_valid_trade_accepted(self):

        result = self.validate()

        self.assertTrue(result)

    def test_max_open_positions_blocks(self):

        result = self.validate(
            open_positions=3,
        )

        self.assertFalse(result)

    def test_daily_loss_blocks(self):

        result = self.validate(
            daily_pnl=-150,
        )

        self.assertFalse(result)

    def test_missing_daily_pnl_blocks(self):

        result = self.validate(
            daily_pnl=None,
        )

        self.assertFalse(result)

    def test_wrong_buy_stop_blocks(self):

        result = self.validate(
            stop_price=101,
        )

        self.assertFalse(result)

    def test_wrong_buy_target_blocks(self):

        result = self.validate(
            target_price=99,
        )

        self.assertFalse(result)

    def test_low_risk_reward_blocks(self):

        result = self.validate(
            target_price=103,
        )

        self.assertFalse(result)


# ==========================================================
# RISK: BREAKEVEN
# ==========================================================

class TestBreakeven(unittest.TestCase):

    def test_buy_breakeven_trigger(self):

        result = risk.should_move_to_breakeven(
            direction="BUY",
            entry_price=100,
            current_price=102,
            stop_price=98,
        )

        self.assertTrue(result)

    def test_sell_breakeven_trigger(self):

        result = risk.should_move_to_breakeven(
            direction="SELL",
            entry_price=100,
            current_price=98,
            stop_price=102,
        )

        self.assertTrue(result)

    def test_buy_move_stop_to_breakeven(self):

        result = risk.move_stop_to_breakeven(
            direction="BUY",
            entry_price=100,
            current_stop=98,
        )

        self.assertEqual(
            result,
            100,
        )

    def test_sell_move_stop_to_breakeven(self):

        result = risk.move_stop_to_breakeven(
            direction="SELL",
            entry_price=100,
            current_stop=102,
        )

        self.assertEqual(
            result,
            100,
        )


# ==========================================================
# RISK: STOP TRIGGER
# ==========================================================

class TestStopTrigger(unittest.TestCase):

    def test_buy_stop_triggered(self):

        result = risk.is_stop_triggered(
            direction="BUY",
            current_price=97,
            stop_price=98,
        )

        self.assertTrue(result)

    def test_buy_stop_not_triggered(self):

        result = risk.is_stop_triggered(
            direction="BUY",
            current_price=101,
            stop_price=98,
        )

        self.assertFalse(result)

    def test_sell_stop_triggered(self):

        result = risk.is_stop_triggered(
            direction="SELL",
            current_price=103,
            stop_price=102,
        )

        self.assertTrue(result)

    def test_sell_stop_not_triggered(self):

        result = risk.is_stop_triggered(
            direction="SELL",
            current_price=99,
            stop_price=102,
        )

        self.assertFalse(result)


# ==========================================================
# RISK: TRAILING STOP
# ==========================================================

class TestTrailingStop(unittest.TestCase):

    def test_buy_trailing_stop(self):

        result = risk.calculate_trailing_stop(
            direction="BUY",
            current_price=110,
            atr=2,
            previous_stop=102,
            entry_price=100,
        )

        self.assertEqual(
            result,
            107,
        )

    def test_sell_trailing_stop(self):

        result = risk.calculate_trailing_stop(
            direction="SELL",
            current_price=90,
            atr=2,
            previous_stop=98,
            entry_price=100,
        )

        self.assertEqual(
            result,
            93,
        )

    def test_buy_trailing_stop_never_widens_risk(self):

        result = risk.calculate_trailing_stop(
            direction="BUY",
            current_price=105,
            atr=2,
            previous_stop=103,
            entry_price=100,
        )

        self.assertGreaterEqual(
            result,
            103,
        )

    def test_sell_trailing_stop_never_widens_risk(self):

        result = risk.calculate_trailing_stop(
            direction="SELL",
            current_price=95,
            atr=2,
            previous_stop=97,
            entry_price=100,
        )

        self.assertLessEqual(
            result,
            97,
        )


# ==========================================================
# RISK: MARKET CLOSE PROTECTION
# ==========================================================

class TestMarketCloseProtection(unittest.TestCase):

    def test_close_at_buffer_boundary(self):

        result = risk.should_close_before_market_close(
            current_minutes=950,
            market_close_minutes=960,
            buffer_minutes=10,
        )

        self.assertTrue(result)

    def test_no_close_before_buffer(self):

        result = risk.should_close_before_market_close(
            current_minutes=940,
            market_close_minutes=960,
            buffer_minutes=10,
        )

        self.assertFalse(result)


# ==========================================================
# RUN TESTS
# ==========================================================

if __name__ == "__main__":
    unittest.main(verbosity=2)
