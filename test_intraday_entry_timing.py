"""
Focused opening-session timing tests for Intraday.

No network calls, database writes, or order submission.
"""
import inspect
import unittest
from datetime import datetime, timezone

import pandas as pd
from unittest.mock import patch

import intraday_engine as engine
import intraday_signals as signals


class TestOpeningSessionEntryTiming(unittest.TestCase):
    def setUp(self):
        self.calendar_patch = patch.object(
            engine,
            "get_market_session",
            return_value={
                "date": "2026-12-08",
                "open": datetime(2026, 12, 8, 9, 30, tzinfo=engine.NY),
                "close": datetime(2026, 12, 8, 16, 0, tzinfo=engine.NY),
                "source": "test_calendar",
            },
        )
        self.calendar_patch.start()
        self.addCleanup(self.calendar_patch.stop)
        self.now = datetime(2026, 12, 8, 14, 35, 5, tzinfo=timezone.utc)
        self.one_minute = pd.DataFrame(
            {"Close": [100.0]},
            index=pd.DatetimeIndex(["2026-12-08T14:34:00Z"]),
        )
        self.five_minute = pd.DataFrame(
            {"Close": [100.0]},
            index=pd.DatetimeIndex(["2026-12-08T14:30:00Z"]),
        )
        self.prior_session_fifteen_minute = pd.DataFrame(
            {"Close": [99.0]},
            index=pd.DatetimeIndex(["2026-12-07T20:45:00Z"]),
        )

    def test_first_completed_five_minute_bar_is_enough_for_session_vwap(self):
        self.assertEqual(engine.MIN_SESSION_BARS, 1)

    def test_prior_session_15m_is_allowed_only_with_explicit_opening_context(self):
        valid, reason = engine.validate_candle_freshness(
            self.prior_session_fifteen_minute,
            "15Min",
            self.now,
            allow_prior_session_15m=True,
        )
        self.assertTrue(valid, reason)

        valid, reason = engine.validate_candle_freshness(
            self.prior_session_fifteen_minute,
            "15Min",
            self.now,
            allow_prior_session_15m=False,
        )
        self.assertFalse(valid)
        self.assertIn("Stale 15Min", reason)

    def test_prior_session_15m_context_expires_after_five_days(self):
        old = pd.DataFrame(
            {"Close": [99.0]},
            index=pd.DatetimeIndex(["2026-12-02T20:45:00Z"]),
        )
        valid, reason = engine.validate_candle_freshness(
            old,
            "15Min",
            self.now,
            allow_prior_session_15m=True,
        )
        self.assertFalse(valid)
        self.assertIn("Stale 15Min", reason)

    def test_engine_timeframe_sync_allows_prior_session_trend_only_when_enabled(self):
        valid, reason = engine.validate_timeframe_synchronization(
            self.one_minute,
            self.five_minute,
            self.prior_session_fifteen_minute,
            allow_prior_session_15m=True,
        )
        self.assertTrue(valid, reason)

        valid, reason = engine.validate_timeframe_synchronization(
            self.one_minute,
            self.five_minute,
            self.prior_session_fifteen_minute,
        )
        self.assertFalse(valid)
        self.assertEqual(reason, "15m trend data is too old")

    def test_signal_timeframe_sync_respects_prior_session_flag(self):
        valid, reason = signals._validate_timeframe_sync(
            self.one_minute,
            self.five_minute,
            self.prior_session_fifteen_minute,
            allow_prior_session_15m=True,
        )
        self.assertTrue(valid, reason)

        valid, reason = signals._validate_timeframe_sync(
            self.one_minute,
            self.five_minute,
            self.prior_session_fifteen_minute,
        )
        self.assertFalse(valid)
        self.assertEqual(reason, "15-minute trend data is too old")

    def test_fixed_fifteen_minute_opening_gate_is_removed_from_analysis(self):
        source = inspect.getsource(engine.analyze_stock)
        self.assertNotIn("if is_opening_range_period(now):", source)

    def test_render_rollout_delays_scheduler_and_legacy_constraint_removal(self):
        from pathlib import Path

        app_source = Path(__file__).with_name("intraday_app.py").read_text()
        recommendation_source = Path(__file__).with_name(
            "intraday_recommendations.py"
        ).read_text()

        self.assertIn("new_scheduler.start(paused=True)", app_source)
        self.assertIn("ROLLOUT_WARMUP_SECONDS = 75", app_source)
        self.assertIn("if not EVENT_MIGRATION_READY:", app_source)
        self.assertIn(
            "def finalize_intraday_recommendation_event_migration",
            recommendation_source,
        )
        self.assertNotIn(
            "DROP CONSTRAINT IF EXISTS",
            recommendation_source.split(
                "def initialize_intraday_recommendations", 1
            )[1].split(
                "def finalize_intraday_recommendation_event_migration", 1
            )[0],
        )

    def test_orders_remain_read_only(self):
        source = inspect.getsource(engine)
        self.assertNotIn("requests.post(", source)
        self.assertNotIn("submit_order(", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
