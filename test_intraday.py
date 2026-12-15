
"""
INTRADAY TEST SUITE V1.6

Tests the actual public interfaces of:
- intraday_signals.py
- intraday_risk.py
- intraday_engine.py

No network calls.
No API credentials required.
No orders submitted.
"""

import inspect
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch

import pandas as pd

import intraday_signals
import intraday_risk as risk
import intraday_engine


# ==========================================================
# OPENING ENTRY TIMING
# ==========================================================

class TestOpeningEntryTiming(unittest.TestCase):

    NY = ZoneInfo("America/New_York")

    def setUp(self):
        def session_for(day):
            return {
                "date": day.isoformat(),
                "open": datetime.combine(day, datetime.strptime("09:30", "%H:%M").time(), tzinfo=self.NY),
                "close": datetime.combine(day, datetime.strptime("16:00", "%H:%M").time(), tzinfo=self.NY),
                "source": "test_calendar",
            }
        self.calendar_patch = patch.object(
            intraday_engine, "get_market_session", side_effect=session_for
        )
        self.calendar_patch.start()
        self.addCleanup(self.calendar_patch.stop)

    def make_bars(self, start, periods, freq):
        index = pd.date_range(start, periods=periods, freq=freq, tz="UTC")
        return pd.DataFrame(
            {
                "Open": [100.0] * periods,
                "High": [101.0] * periods,
                "Low": [99.0] * periods,
                "Close": [100.0] * periods,
                "Volume": [1000.0] * periods,
            },
            index=index,
        )

    def test_prior_session_15m_context_is_allowed_during_opening_window(self):
        now = datetime(2026, 12, 8, 9, 36, tzinfo=self.NY)
        prior_15m = self.make_bars("2026-12-07 20:45:00", 1, "15min")
        valid, reason = intraday_engine.validate_candle_freshness(
            prior_15m,
            "15Min",
            now,
            allow_prior_session_15m=True,
        )
        self.assertTrue(valid, reason)

    def test_prior_session_15m_context_is_not_allowed_after_opening_window(self):
        now = datetime(2026, 12, 8, 9, 46, tzinfo=self.NY)
        prior_15m = self.make_bars("2026-12-07 20:45:00", 1, "15min")
        valid, reason = intraday_engine.validate_candle_freshness(
            prior_15m,
            "15Min",
            now,
            allow_prior_session_15m=True,
        )
        self.assertFalse(valid)
        self.assertIn("Stale", reason)

    def test_opening_context_does_not_bypass_stale_one_minute_data(self):
        now = datetime(2026, 12, 8, 9, 36, tzinfo=self.NY)
        stale_1m = self.make_bars("2026-12-08 14:20:00", 1, "1min")
        valid, reason = intraday_engine.validate_candle_freshness(
            stale_1m,
            "1Min",
            now,
            allow_prior_session_15m=True,
        )
        self.assertFalse(valid)
        self.assertIn("Stale", reason)

    def test_opening_timeframes_sync_with_prior_session_15m_context(self):
        one_minute = self.make_bars("2026-12-08 14:35:00", 1, "1min")
        five_minute = self.make_bars("2026-12-08 14:30:00", 1, "5min")
        prior_fifteen = self.make_bars("2026-12-07 20:45:00", 1, "15min")

        valid, reason = intraday_engine.validate_timeframe_synchronization(
            one_minute,
            five_minute,
            prior_fifteen,
            allow_prior_session_15m=True,
        )
        self.assertTrue(valid, reason)

    def test_prior_session_15m_is_rejected_without_opening_context_flag(self):
        one_minute = self.make_bars("2026-12-08 14:35:00", 1, "1min")
        five_minute = self.make_bars("2026-12-08 14:30:00", 1, "5min")
        prior_fifteen = self.make_bars("2026-12-07 20:45:00", 1, "15min")

        valid, reason = intraday_engine.validate_timeframe_synchronization(
            one_minute,
            five_minute,
            prior_fifteen,
            allow_prior_session_15m=False,
        )
        self.assertFalse(valid)
        self.assertIn("too old", reason)

    def test_only_one_completed_current_session_five_minute_bar_is_required(self):
        self.assertEqual(intraday_engine.MIN_SESSION_BARS, 1)


# ==========================================================
# SIGNAL DATA QUALITY
# ==========================================================

class TestSignalDataQuality(unittest.TestCase):

    def create_valid_bars(self):
        index = pd.date_range(
            "2026-12-01 15:00:00",
            periods=30,
            freq="1min",
            tz="UTC",
        )

        return pd.DataFrame(
            {
                "Open": [100.0] * 30,
                "High": [101.0] * 30,
                "Low": [99.0] * 30,
                "Close": [100.0] * 30,
                "Volume": [1000.0] * 30,
            },
            index=index,
        )

    def test_positive_infinity_candle_is_removed(self):
        bars = self.create_valid_bars()
        bars.iloc[10, bars.columns.get_loc("High")] = float("inf")

        result = intraday_signals._prepare_bars(bars)

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 29)
        self.assertTrue(
            all(
                __import__("math").isfinite(float(value))
                for value in result[
                    ["Open", "High", "Low", "Close", "Volume"]
                ].to_numpy().flatten()
            )
        )

    def test_negative_infinity_candle_is_removed(self):
        bars = self.create_valid_bars()
        bars.iloc[10, bars.columns.get_loc("Low")] = float("-inf")

        result = intraday_signals._prepare_bars(bars)

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 29)
        self.assertTrue(
            all(
                __import__("math").isfinite(float(value))
                for value in result[
                    ["Open", "High", "Low", "Close", "Volume"]
                ].to_numpy().flatten()
            )
        )

    def test_valid_candles_are_preserved(self):
        bars = self.create_valid_bars()

        result = intraday_signals._prepare_bars(bars)

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 30)

    def test_all_non_finite_candles_return_none(self):
        bars = self.create_valid_bars()
        bars["Close"] = float("inf")

        result = intraday_signals._prepare_bars(bars)

        self.assertIsNone(result)


# ==========================================================
# RISK CONFIGURATION
# ==========================================================

class TestRiskConfiguration(unittest.TestCase):

    def test_risk_constants(self):
        self.assertEqual(risk.RISK_PER_TRADE, 0.005)
        self.assertEqual(risk.MAX_OPEN_POSITIONS, 3)
        self.assertEqual(risk.MAX_DAILY_LOSS, 0.015)

    def test_reward_risk_limits(self):
        self.assertEqual(risk.MIN_RISK_REWARD, 2.0)
        self.assertEqual(risk.MAX_RISK_REWARD, 10.0)

    def test_atr_configuration(self):
        self.assertEqual(risk.ATR_STOP_MULTIPLIER, 1.5)
        self.assertEqual(risk.ATR_TRAILING_MULTIPLIER, 1.5)

    def test_breakeven_configuration(self):
        self.assertEqual(risk.BREAKEVEN_TRIGGER_R, 1.0)


# ==========================================================
# POSITION SIZING
# ==========================================================

class TestPositionSizing(unittest.TestCase):

    def test_valid_buy_position(self):
        result = risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=98,
            direction="BUY",
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["direction"], "BUY")
        self.assertEqual(result["shares"], 25)
        self.assertLessEqual(
            result["actual_risk"],
            result["risk_amount"],
        )

    def test_valid_sell_position(self):
        result = risk.calculate_position_size(
            account_equity=10000,
            entry_price=100,
            stop_price=102,
            direction="SELL",
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["direction"], "SELL")
        self.assertEqual(result["shares"], 25)

    def test_direction_can_be_inferred(self):
        buy = risk.calculate_position_size(
            10000, 100, 98
        )

        sell = risk.calculate_position_size(
            10000, 100, 102
        )

        self.assertEqual(buy["direction"], "BUY")
        self.assertEqual(sell["direction"], "SELL")

    def test_reject_excessive_risk_fraction(self):
        result = risk.calculate_position_size(
            10000,
            100,
            98,
            risk_fraction=0.01,
            direction="BUY",
        )

        self.assertFalse(result["valid"])
        self.assertEqual(result["shares"], 0)

    def test_reject_zero_risk_fraction(self):
        result = risk.calculate_position_size(
            10000,
            100,
            98,
            risk_fraction=0,
        )

        self.assertFalse(result["valid"])

    def test_reject_negative_risk_fraction(self):
        result = risk.calculate_position_size(
            10000,
            100,
            98,
            risk_fraction=-0.001,
        )

        self.assertFalse(result["valid"])

    def test_reject_buy_stop_above_entry(self):
        result = risk.calculate_position_size(
            10000,
            100,
            102,
            direction="BUY",
        )

        self.assertFalse(result["valid"])

    def test_reject_sell_stop_below_entry(self):
        result = risk.calculate_position_size(
            10000,
            100,
            98,
            direction="SELL",
        )

        self.assertFalse(result["valid"])

    def test_reject_invalid_direction(self):
        result = risk.calculate_position_size(
            10000,
            100,
            98,
            direction="HOLD",
        )

        self.assertFalse(result["valid"])

    def test_reject_invalid_equity(self):
        result = risk.calculate_position_size(
            0,
            100,
            98,
            direction="BUY",
        )

        self.assertFalse(result["valid"])

    def test_reject_invalid_prices(self):
        result = risk.calculate_position_size(
            10000,
            0,
            98,
            direction="BUY",
        )

        self.assertFalse(result["valid"])

    def test_position_risk_never_exceeds_limit(self):
        result = risk.calculate_position_size(
            25000,
            50,
            48.5,
            direction="BUY",
        )

        self.assertTrue(result["valid"])
        self.assertLessEqual(
            result["actual_risk"],
            result["risk_amount"] + risk.EPSILON,
        )

    def test_position_size_uses_whole_shares(self):
        result = risk.calculate_position_size(
            10000,
            100,
            99.9,
            direction="BUY",
        )

        self.assertTrue(result["valid"])
        self.assertIsInstance(result["shares"], int)


# ==========================================================
# TRADE LEVELS
# ==========================================================

class TestTradeLevels(unittest.TestCase):

    def test_confirmed_15m_swing_highs_are_extracted_nearest_first(self):
        highs = [100, 101, 105, 102, 101, 107, 103, 102, 101]
        bars = pd.DataFrame({"High": highs})

        candidates = intraday_engine._target_resistance_candidates(
            bars,
            entry_price=104,
        )

        self.assertEqual(candidates, [105.0, 107.0])

    def test_pivot_extraction_rejects_invalid_inputs(self):
        self.assertEqual(
            intraday_engine._target_resistance_candidates(
                pd.DataFrame({"Close": [100, 101, 102, 103, 104]}),
                entry_price=100,
            ),
            [],
        )
        self.assertEqual(
            intraday_engine._target_resistance_candidates(
                pd.DataFrame({"High": [100, 101, 102]}),
                entry_price=100,
            ),
            [],
        )

    def test_valid_buy_levels(self):
        result = risk.calculate_trade_levels(
            direction="BUY",
            entry_price=100,
            atr=2,
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["direction"], "BUY")
        self.assertLess(result["stop_loss"], result["entry"])
        self.assertGreater(result["target"], result["entry"])
        self.assertGreaterEqual(
            result["risk_reward"],
            2.0,
        )

    def test_valid_sell_levels(self):
        result = risk.calculate_trade_levels(
            direction="SELL",
            entry_price=100,
            atr=2,
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["direction"], "SELL")
        self.assertGreater(result["stop_loss"], result["entry"])
        self.assertLess(result["target"], result["entry"])
        self.assertGreaterEqual(
            result["risk_reward"],
            2.0,
        )

    def test_buy_stop_uses_atr_multiplier(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
        )

        self.assertAlmostEqual(
            result["stop_loss"],
            97,
            places=4,
        )

    def test_sell_stop_uses_atr_multiplier(self):
        result = risk.calculate_trade_levels(
            "SELL",
            100,
            2,
        )

        self.assertAlmostEqual(
            result["stop_loss"],
            103,
            places=4,
        )

    def test_minimum_reward_risk(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            risk_reward=2,
        )

        self.assertTrue(result["valid"])
        self.assertGreaterEqual(
            result["risk_reward"],
            2.0,
        )

    def test_dynamic_target_rejects_no_structural_level_even_with_strong_momentum(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[],
            dynamic_target=True,
            trend_aligned=True,
            volume_ratio=2.0,
            breakout=True,
            rsi=62,
        )
        self.assertFalse(result["valid"])
        self.assertEqual(result["target_method"], "NO_STRUCTURAL_TARGET")

    def test_dynamic_target_rejects_structural_level_beyond_max_rr(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[140],
            dynamic_target=True,
        )
        self.assertFalse(result["valid"])
        self.assertEqual(result["target_method"], "NO_STRUCTURAL_TARGET")

    def test_dynamic_target_uses_nearest_overhead_resistance(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[112, 118],
            dynamic_target=True,
            trend_aligned=True,
            volume_ratio=1.5,
            breakout=True,
            rsi=62,
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(
            result["target_method"],
            "NEAREST_15M_SWING_RESISTANCE",
        )
        self.assertAlmostEqual(result["target_resistance"], 112.0)
        self.assertGreaterEqual(result["risk_reward"], 2.0)
        self.assertLess(result["target"], result["target_resistance"])

    def test_dynamic_sell_target_uses_nearest_underlying_support(self):
        result = risk.calculate_trade_levels(
            "SELL",
            100,
            2,
            target_candidates=[88, 90],
            dynamic_target=True,
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(
            result["target_method"],
            "NEAREST_15M_SWING_SUPPORT",
        )
        self.assertLess(result["target"], 95)
        self.assertLess(result["target"], result["entry"])
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_dynamic_target_blocks_resistance_inside_two_r(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[105, 112],
            dynamic_target=True,
        )

        self.assertFalse(result["valid"])
        self.assertIn("inside the minimum 2:1", result["reason"])

    def test_dynamic_target_requires_real_structural_resistance(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[],
            dynamic_target=True,
            trend_aligned=True,
            volume_ratio=1.5,
            breakout=True,
            rsi=62,
        )

        self.assertFalse(result["valid"])
        self.assertEqual(result["target_method"], "NO_STRUCTURAL_TARGET")
        self.assertIn("No valid structural 15m target", result["reason"])

    def test_dynamic_target_blocks_resistance_beyond_maximum_risk_reward(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            target_candidates=[140],
            dynamic_target=True,
        )

        self.assertFalse(result["valid"])
        self.assertIn("No valid structural 15m target", result["reason"])

    def test_real_csco_rounding_regression(self):
        result = risk.calculate_trade_levels(
            "BUY",
            119.57,
            0.4872,
            risk_reward=2.0,
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(result["entry"], 119.57)
        self.assertEqual(result["stop_loss"], 118.8392)
        self.assertEqual(result["target"], 121.0316)
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_real_msft_rounding_regression(self):
        result = risk.calculate_trade_levels(
            "BUY",
            474.02,
            1.8359,
            risk_reward=2.0,
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(result["stop_loss"], 471.2661)
        self.assertEqual(result["target"], 479.5278)
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_real_isrg_rounding_regression(self):
        result = risk.calculate_trade_levels(
            "BUY",
            423.56,
            0.9064,
            risk_reward=2.0,
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(result["stop_loss"], 422.2004)
        self.assertEqual(result["target"], 426.2792)
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_reject_reward_risk_below_minimum(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            risk_reward=1.5,
        )

        self.assertFalse(result["valid"])

    def test_reject_reward_risk_above_maximum(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            risk_reward=11,
        )

        self.assertFalse(result["valid"])

    def test_reject_invalid_direction(self):
        result = risk.calculate_trade_levels(
            "HOLD",
            100,
            2,
        )

        self.assertFalse(result["valid"])

    def test_reject_invalid_atr(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            0,
        )

        self.assertFalse(result["valid"])

    def test_buy_support_can_tighten_stop(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            support=99,
        )

        self.assertTrue(result["valid"])
        self.assertGreater(result["stop_loss"], 97)
        self.assertLess(result["stop_loss"], 100)

    def test_sell_resistance_can_tighten_stop(self):
        result = risk.calculate_trade_levels(
            "SELL",
            100,
            2,
            resistance=101,
        )

        self.assertTrue(result["valid"])
        self.assertLess(result["stop_loss"], 103)
        self.assertGreater(result["stop_loss"], 100)

    def test_buy_structure_does_not_reverse_stop(self):
        result = risk.calculate_trade_levels(
            "BUY",
            100,
            2,
            support=105,
        )

        self.assertTrue(result["valid"])
        self.assertLess(result["stop_loss"], 100)

    def test_sell_structure_does_not_reverse_stop(self):
        result = risk.calculate_trade_levels(
            "SELL",
            100,
            2,
            resistance=95,
        )

        self.assertTrue(result["valid"])
        self.assertGreater(result["stop_loss"], 100)


class TestDynamicTargetEngineIntegration(unittest.TestCase):

    def test_scan_path_uses_dynamic_target_before_final_risk_gate(self):
        ny = ZoneInfo("America/New_York")
        now = datetime(2026, 12, 9, 10, 0, tzinfo=ny)

        index_1m = pd.date_range(
            "2026-12-09T14:00:00Z", periods=40, freq="1min"
        )
        index_5m = pd.date_range(
            "2026-12-09T13:00:00Z", periods=40, freq="5min"
        )
        index_15m = pd.date_range(
            "2026-12-08T14:00:00Z", periods=40, freq="15min"
        )

        def bars(index, highs=None):
            count = len(index)
            values = highs or [102.0] * count
            return pd.DataFrame(
                {
                    "Open": [100.0] * count,
                    "High": values,
                    "Low": [98.0] * count,
                    "Close": [100.0] * count,
                    "Volume": [10000.0] * count,
                },
                index=index,
            )

        frame_15m = bars(
            index_15m,
            [102, 103, 108, 104, 103, 112, 105, 104, 103]
            + [104] * 31,
        )
        frames = {
            "1Min": bars(index_1m),
            "5Min": bars(index_5m),
            "15Min": frame_15m,
        }
        signal = {
            "signal": "STRONG BUY",
            "direction": "BUY",
            "score": 90,
            "entry_ready": True,
            "entry_price": 100.0,
            "price": 100.0,
            "atr": 2.0,
            "support": 95.0,
            "resistance": 99.0,
            "vwap": 99.0,
            "rsi": 62.0,
            "volume_ratio": 1.5,
            "trend_aligned": True,
            "trend_15m": "BULLISH",
            "breakout": True,
        }

        with (
            patch.object(intraday_engine, "is_regular_session", return_value=True),
            patch.object(intraday_engine, "is_closing_window", return_value=False),
            patch.object(
                intraday_engine,
                "get_market_session",
                return_value={
                    "date": "2026-12-09",
                    "open": datetime(2026, 12, 9, 9, 30, tzinfo=ny),
                    "close": datetime(2026, 12, 9, 16, 0, tzinfo=ny),
                    "source": "test_calendar",
                },
            ),
            patch.object(
                intraday_engine,
                "get_historical_bars",
                side_effect=lambda symbol, timeframe, now: frames[timeframe],
            ),
            patch.object(
                intraday_engine,
                "get_session_bars",
                return_value=bars(index_5m),
            ),
            patch.object(
                intraday_engine,
                "remove_unclosed_candle",
                side_effect=lambda frame, *args, **kwargs: frame,
            ),
            patch.object(
                intraday_engine,
                "get_market_close_time",
                return_value=datetime(2026, 12, 9, 16, 0, tzinfo=ny),
            ),
            patch.object(
                intraday_engine,
                "filter_current_session_bars",
                return_value=bars(index_5m),
            ),
            patch.object(
                intraday_engine,
                "validate_candle_freshness",
                return_value=(True, "Fresh data"),
            ),
            patch.object(
                intraday_engine,
                "validate_timeframe_synchronization",
                return_value=(True, "Synchronized"),
            ),
            patch.object(
                intraday_engine,
                "analyze_intraday_signal",
                return_value=signal,
            ),
            patch.object(
                intraday_engine,
                "get_asset_details",
                return_value={"tradable": True},
            ),
            patch.object(
                intraday_engine,
                "validate_asset_for_direction",
                return_value=(True, "Asset eligible"),
            ),
        ):
            result = intraday_engine.analyze_stock(
                "AAPL",
                session_start_equity=100000,
                daily_pnl=0,
                now=now,
                account={
                    "equity": 100000,
                    "buying_power": 100000,
                    "trading_blocked": False,
                },
                positions=[],
                market_clock={},
                daily_pnl_verified=True,
                risk_usable=True,
            )

        self.assertIn("trade_levels", result, f"Unexpected early block: {result}")
        self.assertTrue(result["trade_levels"]["valid"], result)
        self.assertEqual(
            result["trade_levels"]["target_method"],
            "NEAREST_15M_SWING_RESISTANCE",
        )
        self.assertEqual(result["trade_levels"]["target_resistance"], 108.0)
        self.assertLess(result["trade_levels"]["target"], 108.0)
        self.assertGreaterEqual(result["trade_levels"]["risk_reward"], 2.0)
        self.assertTrue(result["risk_check"]["approved"], result)
        self.assertTrue(result["execution_candidate"])
        self.assertFalse(result["order_submitted"])
        self.assertEqual(result["execution_mode"], "READ_ONLY")


# ==========================================================
# DAILY LOSS GUARD
# ==========================================================

class TestDailyLossGuard(unittest.TestCase):

    def test_daily_loss_guard_passes(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-50,
        )

        self.assertFalse(result["blocked"])

    def test_daily_loss_guard_blocks_at_limit(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-150,
        )

        self.assertTrue(result["blocked"])

    def test_daily_loss_guard_blocks_beyond_limit(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-200,
        )

        self.assertTrue(result["blocked"])

    def test_daily_loss_guard_allows_positive_pnl(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=250,
        )

        self.assertFalse(result["blocked"])

    def test_missing_session_equity_blocks(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=None,
            current_daily_pnl=-10,
        )

        self.assertTrue(result["blocked"])

    def test_missing_daily_pnl_blocks(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=None,
        )

        self.assertTrue(result["blocked"])

    def test_invalid_session_equity_blocks(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=0,
            current_daily_pnl=100,
        )

        self.assertTrue(result["blocked"])

    def test_daily_loss_fraction(self):
        result = risk.check_daily_loss_guard(
            session_start_equity=10000,
            current_daily_pnl=-100,
        )

        self.assertAlmostEqual(
            result["daily_loss_fraction"],
            0.01,
            places=6,
        )


# ==========================================================
# FINAL TRADE VALIDATION
# ==========================================================

class TestTradeValidation(unittest.TestCase):

    def valid_buy(self, **overrides):
        params = {
            "signal": "BUY",
            "account_equity": 10000,
            "open_positions": 1,
            "daily_pnl": 0,
            "entry_price": 100,
            "stop_price": 98,
            "target_price": 104,
            "session_start_equity": 10000,
        }

        params.update(overrides)

        return risk.validate_trade(**params)

    def valid_sell(self, **overrides):
        params = {
            "signal": "SELL",
            "account_equity": 10000,
            "open_positions": 1,
            "daily_pnl": 0,
            "entry_price": 100,
            "stop_price": 102,
            "target_price": 96,
            "session_start_equity": 10000,
        }

        params.update(overrides)

        return risk.validate_trade(**params)

    def test_valid_buy_is_approved(self):
        result = self.valid_buy()

        self.assertTrue(result["approved"])
        self.assertEqual(result["reasons"], [])

    def test_valid_sell_is_approved(self):
        result = self.valid_sell()

        self.assertTrue(result["approved"])

    def test_maximum_positions_blocks_trade(self):
        result = self.valid_buy(
            open_positions=3,
        )

        self.assertFalse(result["approved"])
        self.assertIn(
            "Maximum open positions reached",
            result["reasons"],
        )

    def test_position_count_above_limit_blocks(self):
        result = self.valid_buy(
            open_positions=4,
        )

        self.assertFalse(result["approved"])

    def test_daily_loss_blocks_trade(self):
        result = self.valid_buy(
            daily_pnl=-150,
        )

        self.assertFalse(result["approved"])

    def test_missing_daily_pnl_blocks_trade(self):
        result = self.valid_buy(
            daily_pnl=None,
        )

        self.assertFalse(result["approved"])

    def test_missing_session_equity_blocks_trade(self):
        result = self.valid_buy(
            session_start_equity=None,
        )

        self.assertFalse(result["approved"])

        self.assertTrue(
            result["daily_loss_guard"]["blocked"]
        )

        self.assertIsNone(
            result["daily_loss_guard"]["session_start_equity"]
        )

    def test_invalid_session_equity_blocks_trade(self):
        result = self.valid_buy(
            session_start_equity=0,
        )

        self.assertFalse(result["approved"])

        self.assertTrue(
            result["daily_loss_guard"]["blocked"]
        )

    def test_account_equity_does_not_replace_missing_baseline(self):
        result = self.valid_buy(
            account_equity=25000,
            session_start_equity=None,
        )

        self.assertFalse(result["approved"])

        self.assertIsNone(
            result["daily_loss_guard"]["session_start_equity"]
        )

    def test_buy_wrong_stop_blocks_trade(self):
        result = self.valid_buy(
            stop_price=101,
        )

        self.assertFalse(result["approved"])

    def test_sell_wrong_stop_blocks_trade(self):
        result = self.valid_sell(
            stop_price=99,
        )

        self.assertFalse(result["approved"])

    def test_buy_wrong_target_blocks_trade(self):
        result = self.valid_buy(
            target_price=99,
        )

        self.assertFalse(result["approved"])

    def test_sell_wrong_target_blocks_trade(self):
        result = self.valid_sell(
            target_price=101,
        )

        self.assertFalse(result["approved"])

    def test_real_csco_published_levels_pass_final_validation(self):
        result = self.valid_buy(
            account_equity=100000,
            session_start_equity=100000,
            entry_price=119.57,
            stop_price=118.8392,
            target_price=121.0316,
        )
        self.assertTrue(result["approved"], result)
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_real_isrg_levels_with_float_noise_pass_final_validation(self):
        result = self.valid_buy(
            account_equity=100000,
            session_start_equity=100000,
            entry_price=420.72,
            stop_price=419.4831,
            target_price=423.1938,
        )
        self.assertTrue(result["approved"], result)
        self.assertGreaterEqual(result["risk_reward"], 2.0)

    def test_csco_target_one_tick_inside_two_r_is_rejected(self):
        result = self.valid_buy(
            account_equity=100000,
            session_start_equity=100000,
            entry_price=119.57,
            stop_price=118.8392,
            target_price=121.0315,
        )
        self.assertFalse(result["approved"])
        self.assertIn(
            "Risk/reward below minimum 2:1",
            result["reasons"],
        )

    def test_reward_risk_below_minimum_blocks(self):
        result = self.valid_buy(
            target_price=101,
        )

        self.assertFalse(result["approved"])

    def test_reward_risk_above_maximum_blocks(self):
        result = self.valid_buy(
            target_price=130,
        )

        self.assertFalse(result["approved"])

    def test_invalid_signal_blocks(self):
        result = self.valid_buy(
            signal="HOLD",
        )

        self.assertFalse(result["approved"])

    def test_invalid_equity_blocks(self):
        result = self.valid_buy(
            account_equity=0,
        )

        self.assertFalse(result["approved"])

    def test_invalid_position_count_blocks(self):
        result = self.valid_buy(
            open_positions=-1,
        )

        self.assertFalse(result["approved"])

    def test_validation_returns_risk_limits(self):
        result = self.valid_buy()

        self.assertEqual(
            result["max_open_positions"],
            risk.MAX_OPEN_POSITIONS,
        )

        self.assertEqual(
            result["risk_per_trade"],
            risk.RISK_PER_TRADE,
        )

        self.assertEqual(
            result["max_daily_loss"],
            risk.MAX_DAILY_LOSS,
        )

    def test_validation_returns_daily_guard(self):
        result = self.valid_buy()

        self.assertIn(
            "daily_loss_guard",
            result,
        )

        self.assertFalse(
            result["daily_loss_guard"]["blocked"]
        )


# ==========================================================
# BREAKEVEN MANAGEMENT
# ==========================================================

class TestBreakevenManagement(unittest.TestCase):

    def test_buy_reaches_breakeven_trigger(self):
        result = risk.should_move_to_breakeven(
            "BUY",
            100,
            102,
            98,
        )

        self.assertTrue(result)

    def test_buy_below_trigger_does_not_move(self):
        result = risk.should_move_to_breakeven(
            "BUY",
            100,
            101.9,
            98,
        )

        self.assertFalse(result)

    def test_sell_reaches_breakeven_trigger(self):
        result = risk.should_move_to_breakeven(
            "SELL",
            100,
            98,
            102,
        )

        self.assertTrue(result)

    def test_sell_above_trigger_does_not_move(self):
        result = risk.should_move_to_breakeven(
            "SELL",
            100,
            98.1,
            102,
        )

        self.assertFalse(result)

    def test_buy_stop_moves_to_entry(self):
        result = risk.move_stop_to_breakeven(
            "BUY",
            100,
            98,
        )

        self.assertEqual(result, 100)

    def test_sell_stop_moves_to_entry(self):
        result = risk.move_stop_to_breakeven(
            "SELL",
            100,
            102,
        )

        self.assertEqual(result, 100)

    def test_buy_breakeven_never_widens_stop(self):
        result = risk.move_stop_to_breakeven(
            "BUY",
            100,
            101,
        )

        self.assertEqual(result, 101)

    def test_sell_breakeven_never_widens_stop(self):
        result = risk.move_stop_to_breakeven(
            "SELL",
            100,
            99,
        )

        self.assertEqual(result, 99)

    def test_invalid_breakeven_direction(self):
        result = risk.move_stop_to_breakeven(
            "HOLD",
            100,
            98,
        )

        self.assertIsNone(result)


# ==========================================================
# STOP TRIGGER
# ==========================================================

class TestStopTrigger(unittest.TestCase):

    def test_buy_stop_triggered(self):
        self.assertTrue(
            risk.is_stop_triggered(
                "BUY",
                97,
                98,
            )
        )

    def test_buy_stop_not_triggered(self):
        self.assertFalse(
            risk.is_stop_triggered(
                "BUY",
                99,
                98,
            )
        )

    def test_sell_stop_triggered(self):
        self.assertTrue(
            risk.is_stop_triggered(
                "SELL",
                103,
                102,
            )
        )

    def test_sell_stop_not_triggered(self):
        self.assertFalse(
            risk.is_stop_triggered(
                "SELL",
                101,
                102,
            )
        )

    def test_invalid_stop_direction(self):
        self.assertFalse(
            risk.is_stop_triggered(
                "HOLD",
                100,
                98,
            )
        )


# ==========================================================
# ATR TRAILING STOP
# ==========================================================

class TestTrailingStop(unittest.TestCase):

    def test_buy_trailing_stop_tightens(self):
        result = risk.calculate_trailing_stop(
            direction="BUY",
            current_price=110,
            atr=2,
            previous_stop=100,
            entry_price=100,
        )

        self.assertEqual(result, 107)

    def test_sell_trailing_stop_tightens(self):
        result = risk.calculate_trailing_stop(
            direction="SELL",
            current_price=90,
            atr=2,
            previous_stop=100,
            entry_price=100,
        )

        self.assertEqual(result, 93)

    def test_buy_trailing_stop_never_widens(self):
        result = risk.calculate_trailing_stop(
            "BUY",
            105,
            5,
            100,
            100,
        )

        self.assertGreaterEqual(result, 100)

    def test_sell_trailing_stop_never_widens(self):
        result = risk.calculate_trailing_stop(
            "SELL",
            95,
            5,
            100,
            100,
        )

        self.assertLessEqual(result, 100)

    def test_buy_stop_does_not_cross_current_price(self):
        result = risk.calculate_trailing_stop(
            "BUY",
            100,
            2,
            99,
            95,
        )

        self.assertLess(result, 100)

    def test_sell_stop_does_not_cross_current_price(self):
        result = risk.calculate_trailing_stop(
            "SELL",
            100,
            2,
            101,
            105,
        )

        self.assertGreater(result, 100)

    def test_invalid_trailing_data_returns_none(self):
        result = risk.calculate_trailing_stop(
            "BUY",
            100,
            0,
            98,
            100,
        )

        self.assertIsNone(result)

    def test_invalid_trailing_direction_returns_none(self):
        result = risk.calculate_trailing_stop(
            "HOLD",
            100,
            2,
            98,
            100,
        )

        self.assertIsNone(result)


# ==========================================================
# MARKET CLOSE PROTECTION
# ==========================================================

class TestMarketCloseProtection(unittest.TestCase):

    def test_close_at_configured_buffer(self):
        result = risk.should_close_before_market_close(
            current_minutes=950,
            market_close_minutes=960,
            minutes_before_close=10,
        )

        self.assertTrue(result)

    def test_close_after_buffer_start(self):
        result = risk.should_close_before_market_close(
            current_minutes=955,
            market_close_minutes=960,
            minutes_before_close=10,
        )

        self.assertTrue(result)

    def test_no_close_before_buffer(self):
        result = risk.should_close_before_market_close(
            current_minutes=949,
            market_close_minutes=960,
            minutes_before_close=10,
        )

        self.assertFalse(result)

    def test_invalid_negative_buffer(self):
        result = risk.should_close_before_market_close(
            current_minutes=950,
            minutes_before_close=-1,
        )

        self.assertFalse(result)

    def test_invalid_current_minutes(self):
        result = risk.should_close_before_market_close(
            current_minutes=2000,
        )

        self.assertFalse(result)

    def test_missing_current_minutes(self):
        result = risk.should_close_before_market_close(
            current_minutes=None,
        )

        self.assertFalse(result)


# ==========================================================
# MODULE COMPATIBILITY
# ==========================================================

class TestModuleCompatibility(unittest.TestCase):

    def test_signal_module_imports(self):
        self.assertIsNotNone(intraday_signals)

    def test_public_signal_function_exists(self):
        self.assertTrue(
            callable(
                getattr(
                    intraday_signals,
                    "analyze_intraday_signal",
                    None,
                )
            )
        )

    def test_risk_public_functions_exist(self):
        required = [
            "calculate_position_size",
            "calculate_trade_levels",
            "check_daily_loss_guard",
            "validate_trade",
            "should_move_to_breakeven",
            "move_stop_to_breakeven",
            "is_stop_triggered",
            "calculate_trailing_stop",
            "should_close_before_market_close",
        ]

        for name in required:
            with self.subTest(function=name):
                self.assertTrue(
                    callable(getattr(risk, name, None))
                )

    def test_engine_imports(self):
        self.assertIsNotNone(intraday_engine)

    def test_engine_signal_dependency(self):
        self.assertTrue(
            callable(
                getattr(
                    intraday_engine,
                    "analyze_stock",
                    None,
                )
            )
        )

    def test_engine_watchlist_function_exists(self):
        self.assertTrue(
            callable(
                getattr(
                    intraday_engine,
                    "scan_watchlist",
                    None,
                )
            )
        )

    def test_engine_does_not_submit_orders(self):
        source = inspect.getsource(intraday_engine)

        forbidden = [
            "requests.post(",
            "requests.put(",
            "requests.patch(",
            "submit_order(",
            "place_order(",
        ]

        for pattern in forbidden:
            with self.subTest(pattern=pattern):
                self.assertNotIn(pattern, source)

    def test_engine_uses_read_only_get_helper(self):
        self.assertTrue(
            callable(
                getattr(
                    intraday_engine,
                    "_get",
                    None,
                )
            )
        )


# ==========================================================
# ALPACA CASH-FLOW RECONCILIATION
# ==========================================================

class TestVerifiedCashFlows(unittest.TestCase):

    BASELINE = "2026-12-04T14:25:00+00:00"
    NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)

    @patch("intraday_engine._get")
    def test_complete_empty_activity_window_verifies_zero(self, mock_get):
        mock_get.return_value = []

        result = intraday_engine.get_verified_net_cash_flows(
            self.BASELINE,
            now=self.NOW,
        )

        self.assertTrue(result["verified"])
        self.assertEqual(result["net_cash_flows"], 0.0)
        self.assertEqual(result["activity_count"], 0)
        self.assertEqual(
            mock_get.call_args.kwargs["params"]["category"],
            "non_trade_activity",
        )

    @patch("intraday_engine._get")
    def test_cash_deposits_and_withdrawals_are_net_cash_flows(self, mock_get):
        mock_get.return_value = [
            {"id": "1", "activity_type": "CSD", "net_amount": "1000.00"},
            {"id": "2", "activity_type": "CSW", "net_amount": "-250.00"},
            {"id": "3", "activity_type": "DIV", "net_amount": "4.00"},
        ]

        result = intraday_engine.get_verified_net_cash_flows(
            self.BASELINE,
            now=self.NOW,
        )

        self.assertTrue(result["verified"])
        self.assertEqual(result["net_cash_flows"], 750.0)
        self.assertEqual(result["activity_count"], 3)

    @patch("intraday_engine._get")
    def test_unknown_activity_type_fails_closed(self, mock_get):
        mock_get.return_value = [
            {"id": "1", "activity_type": "NEW_UNKNOWN_CODE", "net_amount": "10"},
        ]

        with self.assertRaisesRegex(ValueError, "Unrecognized account activity"):
            intraday_engine.get_verified_net_cash_flows(
                self.BASELINE,
                now=self.NOW,
            )

    @patch("intraday_engine._get")
    def test_securities_transfer_fails_closed(self, mock_get):
        mock_get.return_value = [
            {"id": "1", "activity_type": "ACATS", "net_amount": "100"},
        ]

        with self.assertRaisesRegex(ValueError, "requires manual reconciliation"):
            intraday_engine.get_verified_net_cash_flows(
                self.BASELINE,
                now=self.NOW,
            )

    @patch("intraday_engine._get")
    def test_activity_pagination_uses_last_activity_id(self, mock_get):
        first_page = [
            {"id": f"activity-{i}", "activity_type": "DIV", "net_amount": "1"}
            for i in range(100)
        ]
        second_page = [
            {"id": "activity-100", "activity_type": "CSD", "net_amount": "25"}
        ]
        mock_get.side_effect = [first_page, second_page]

        result = intraday_engine.get_verified_net_cash_flows(
            self.BASELINE,
            now=self.NOW,
        )

        self.assertTrue(result["verified"])
        self.assertEqual(result["net_cash_flows"], 25.0)
        self.assertEqual(result["activity_count"], 101)
        self.assertEqual(
            mock_get.call_args_list[1].kwargs["params"]["page_token"],
            "activity-99",
        )

    @patch("intraday_engine._get")
    def test_invalid_cash_activity_amount_fails_closed(self, mock_get):
        mock_get.return_value = [
            {"id": "1", "activity_type": "CSD", "net_amount": None},
        ]

        with self.assertRaisesRegex(ValueError, "no valid net_amount"):
            intraday_engine.get_verified_net_cash_flows(
                self.BASELINE,
                now=self.NOW,
            )


class TestStockBarsPagination(unittest.TestCase):

    @patch("intraday_engine._get")
    def test_get_stock_bars_follows_all_pages(self, mock_get):
        first_page = {
            "bars": [{
                "t": "2026-12-04T14:30:00Z",
                "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 1000,
            }],
            "next_page_token": "next-page",
        }
        second_page = {
            "bars": [{
                "t": "2026-12-04T14:31:00Z",
                "o": 100.5, "h": 102.0, "l": 100.0, "c": 101.5, "v": 1200,
            }],
            "next_page_token": None,
        }
        mock_get.side_effect = [first_page, second_page]

        result = intraday_engine.get_stock_bars(
            "AAPL",
            timeframe="1Min",
            limit=1000,
            start="2026-12-04T14:30:00Z",
            end="2026-12-04T14:32:00Z",
        )

        self.assertEqual(len(result), 2)
        self.assertEqual(float(result.iloc[0]["Close"]), 100.5)
        self.assertEqual(float(result.iloc[1]["Close"]), 101.5)
        self.assertEqual(
            mock_get.call_args_list[1].kwargs["params"]["page_token"],
            "next-page",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
