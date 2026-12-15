
"""
INTRADAY RECOMMENDATIONS TESTS V1.0

Unit tests for the independent Intraday recommendation store.

No real Neon connection is used.
No trading orders are submitted.
"""

import unittest

from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import intraday_recommendations as recommendations


class FakeDatabase:
    def __init__(self):
        self.inserted = set()
        self.rows = []
        self.current_row = None
        self.summary_rows = []
        self.last_query = ""
        self.last_params = ()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self):
        return FakeCursor(self)


class FakeCursor:
    def __init__(self, database):
        self.database = database
        self.last_query = ""
        self.last_params = ()
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        self.last_query = query
        self.last_params = params or ()
        self.database.last_query = query
        self.database.last_params = params or ()

        normalized = " ".join(query.split())
        self.rowcount = 0

        if normalized.startswith("INSERT INTO intraday_recommendations"):
            (
                account_scope,
                session_date,
                symbol,
                signal,
                signal_at,
            ) = self.last_params[:5]

            key = (
                account_scope,
                session_date,
                symbol,
                signal,
                signal_at,
            )

            if key in self.database.inserted:
                self.database.current_row = None
            else:
                self.database.inserted.add(key)

                row = {
                    "id": len(self.database.rows) + 1,
                    "account_scope": account_scope,
                    "session_date": session_date,
                    "symbol": symbol,
                    "signal": signal,
                    "signal_at": signal_at,
                    "status": "ACTIVE",
                    "signal": signal,
                    "signal_at": signal_at,
                    "session_date": session_date,
                    "event_type": self.last_params[19],
                    "parent_recommendation_id": self.last_params[20],
                }

                self.database.rows.append(row)
                self.database.current_row = row

        elif normalized.startswith("SELECT pg_advisory_xact_lock"):
            self.database.current_row = None

        elif normalized.startswith("SELECT id, signal, status, signal_at, event_type FROM intraday_recommendations"):
            account_scope, session_date, symbol = self.last_params
            matches = [
                row for row in self.database.rows
                if row.get("account_scope") == account_scope
                and row.get("session_date") == session_date
                and row.get("symbol") == symbol
            ]
            self.database.current_row = matches[-1] if matches else None

        elif normalized.startswith("SELECT * FROM intraday_recommendations"):
            account_scope = self.last_params[0]
            self.database.current_row = [
                row for row in self.database.rows
                if row["account_scope"] == account_scope
            ]

        elif normalized.startswith("SELECT signal, status, COUNT(*)") or normalized.startswith("WITH recent_sessions AS"):
            self.database.current_row = (
                self.database.summary_rows
            )
        elif normalized.startswith("UPDATE intraday_recommendations"):
            self.rowcount = 1
            if "exit_price = COALESCE" in normalized:
                self.rowcount = 1

    def fetchone(self):
        return self.database.current_row

    def fetchall(self):
        if isinstance(self.database.current_row, list):
            return self.database.current_row

        return []


class TestIntradayRecommendations(unittest.TestCase):

    def setUp(self):
        self.database = FakeDatabase()

        self.db_patch = patch.object(
            recommendations.state,
            "_connect",
            return_value=self.database,
        )

        self.scope_patch = patch.object(
            recommendations.state,
            "_account_scope",
            return_value="TEST_INTRADAY_ACCOUNT",
        )

        self.db_patch.start()
        self.scope_patch.start()

        self.timestamp = datetime.fromisoformat(
            "2026-12-03T11:00:00-05:00"
        )

    def tearDown(self):
        self.db_patch.stop()
        self.scope_patch.stop()

    # ------------------------------------------------------
    # TEST DATA
    # ------------------------------------------------------

    def valid_recommendation(
        self,
        symbol="AAPL",
        signal="BUY",
    ):
        return {
            "symbol": symbol,
            "signal": signal,
            "direction": "BUY",
            "entry_ready": True,
            "score": 88,
            "price": 250.0,
            "atr": 2.5,
            "vwap": 249.0,

            "trade_levels": {
                "valid": True,
                "direction": "BUY",
                "entry": 250.0,
                "target": 255.0,
                "stop_loss": 247.5,
            },

            "risk_check": {
                "approved": False,
                "reasons": [
                    "Daily P/L is not verified"
                ],
            },
        }

    # ------------------------------------------------------
    # SIGNAL VALIDATION
    # ------------------------------------------------------

    def test_accepts_buy(self):
        item = self.valid_recommendation(
            signal="BUY"
        )

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNotNone(prepared)
        self.assertEqual(prepared["signal"], "BUY")

    def test_accepts_strong_buy(self):
        item = self.valid_recommendation(
            signal="STRONG BUY"
        )

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNotNone(prepared)
        self.assertEqual(
            prepared["signal"],
            "STRONG BUY",
        )

    def test_normalizes_strong_buy_underscore(self):
        self.assertEqual(
            recommendations._normalize_signal("STRONG_BUY"),
            "STRONG BUY",
        )

    def test_rejects_wait(self):
        item = self.valid_recommendation(
            signal="WAIT"
        )

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_avoid(self):
        item = self.valid_recommendation(
            signal="AVOID"
        )

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_sell_direction(self):
        item = self.valid_recommendation()
        item["direction"] = "SELL"

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    # ------------------------------------------------------
    # ENTRY VALIDATION
    # ------------------------------------------------------

    def test_rejects_entry_not_ready(self):
        item = self.valid_recommendation()
        item["entry_ready"] = False

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_missing_trade_levels(self):
        item = self.valid_recommendation()
        item["trade_levels"] = None

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_invalid_trade_levels(self):
        item = self.valid_recommendation()
        item["trade_levels"]["valid"] = False

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_wrong_trade_direction(self):
        item = self.valid_recommendation()
        item["trade_levels"]["direction"] = "SELL"

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_invalid_price_order(self):
        item = self.valid_recommendation()

        item["trade_levels"]["stop_loss"] = 251.0

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_rejects_zero_entry(self):
        item = self.valid_recommendation()
        item["trade_levels"]["entry"] = 0

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    # ------------------------------------------------------
    # RISK APPROVAL SEPARATION
    # ------------------------------------------------------

    def test_saves_recommendation_without_risk_approval(self):
        item = self.valid_recommendation()

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNotNone(prepared)
        self.assertFalse(prepared["risk_approved"])

    def test_persists_signal_reasons_and_context_for_audit(self):
        item = self.valid_recommendation()
        item["reasons"] = ["15m bullish trend", "Price above session VWAP"]
        item["breakout"] = True
        item["trend_aligned"] = True
        item["trade_levels"]["target_method"] = "NEAREST_15M_SWING_RESISTANCE"
        item["trade_levels"]["target_resistance"] = 256.0
        prepared = recommendations._prepare_recommendation(item, self.timestamp)

        self.assertIn("15m bullish trend", prepared["signal_reasons"])
        self.assertIn('"breakout": true', prepared["signal_context"])
        self.assertIn("NEAREST_15M_SWING_RESISTANCE", prepared["signal_context"])

    def test_preserves_risk_approval(self):
        item = self.valid_recommendation()

        item["risk_check"]["approved"] = True
        item["risk_check"]["reasons"] = []

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertTrue(prepared["risk_approved"])

    # ------------------------------------------------------
    # DATABASE SAVE
    # ------------------------------------------------------

    def test_finalize_migration_drops_legacy_daily_unique_constraint(self):
        result = recommendations.finalize_intraday_recommendation_event_migration()

        self.assertTrue(result["success"])
        self.assertTrue(result["legacy_unique_constraint_removed"])
        self.assertIn(
            "DROP CONSTRAINT IF EXISTS",
            self.database.last_query,
        )
        self.assertIn(
            "intraday_recommendations_account_scope_session_date_symbol__key",
            self.database.last_query,
        )

    def test_save_buy_recommendation(self):
        item = self.valid_recommendation()

        result = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["duplicates"], 0)
        self.assertEqual(len(self.database.rows), 1)

    def test_save_strong_buy_recommendation(self):
        item = self.valid_recommendation(
            signal="STRONG BUY"
        )

        result = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp,
        )

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(
            self.database.rows[0]["signal"],
            "STRONG BUY",
        )

    def test_prevents_duplicate_recommendation(self):
        item = self.valid_recommendation()

        first = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp,
        )

        second = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp,
        )

        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["duplicates"], 1)
        self.assertEqual(len(self.database.rows), 1)

    def test_later_alert_same_symbol_and_signal_is_a_distinct_event(self):
        item = self.valid_recommendation()

        first = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp,
        )
        later = recommendations.save_intraday_recommendations(
            [item],
            scan_timestamp=self.timestamp + timedelta(minutes=1),
        )

        self.assertEqual(first["inserted"], 1)
        self.assertEqual(later["inserted"], 0)
        self.assertEqual(later["suppressed_same_symbol_session"], 1)
        self.assertEqual(later["recommendation_ids"], [])
        self.assertEqual(len(self.database.rows), 1)

    def test_signal_at_uses_confirmed_entry_candle_close(self):
        item = self.valid_recommendation()
        item["entry_timing"] = {
            "timestamp": "2026-12-03T14:59:00+00:00"
        }

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertEqual(
            prepared["signal_at"],
            datetime.fromisoformat("2026-12-03T10:00:00-05:00"),
        )
        self.assertEqual(
            prepared["session_date"],
            date(2026, 12, 3),
        )

    def test_invalid_entry_candle_timestamp_is_rejected(self):
        item = self.valid_recommendation()
        item["entry_timing"] = {"timestamp": "not-a-time"}

        prepared = recommendations._prepare_recommendation(
            item,
            self.timestamp,
        )

        self.assertIsNone(prepared)

    def test_buy_to_strong_buy_is_a_linked_promotion_not_a_second_entry(self):
        buy = self.valid_recommendation(signal="BUY")
        strong = self.valid_recommendation(signal="STRONG BUY")

        result = recommendations.save_intraday_recommendations(
            [buy, strong],
            scan_timestamp=self.timestamp,
        )

        self.assertEqual(result["inserted"], 2)
        self.assertEqual(result["suppressed_same_symbol_session"], 0)
        self.assertEqual(self.database.rows[0]["event_type"], "ENTRY")
        self.assertEqual(self.database.rows[1]["event_type"], "PROMOTION")
        self.assertEqual(self.database.rows[1]["parent_recommendation_id"], 1)

    def test_rejects_invalid_results_container(self):
        with self.assertRaises(ValueError):
            recommendations.save_intraday_recommendations(
                None,
                scan_timestamp=self.timestamp,
            )

    def test_reports_rejected_results(self):
        valid = self.valid_recommendation()
        invalid = self.valid_recommendation(
            symbol="MSFT",
            signal="WAIT",
        )

        result = recommendations.save_intraday_recommendations(
            [valid, invalid],
            scan_timestamp=self.timestamp,
        )

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["rejected"], 1)

    # ------------------------------------------------------
    # RETRIEVAL VALIDATION
    # ------------------------------------------------------

    def test_rejects_invalid_signal_filter(self):
        with self.assertRaises(ValueError):
            recommendations.get_intraday_recommendations(
                signal="WAIT"
            )

    def test_rejects_invalid_status_filter(self):
        with self.assertRaises(ValueError):
            recommendations.get_intraday_recommendations(
                status="UNKNOWN"
            )

    def test_rejects_invalid_limit(self):
        with self.assertRaises(ValueError):
            recommendations.get_intraday_recommendations(
                limit=0
            )

    def test_rejects_naive_timestamp(self):
        naive = datetime(2026, 12, 3, 11, 0)

        with self.assertRaises(ValueError):
            recommendations.save_intraday_recommendations(
                [],
                scan_timestamp=naive,
            )


class TestOutcomeMetricBackfill(unittest.TestCase):

    @patch.object(recommendations.state, "_account_scope", return_value="TEST_INTRADAY_ACCOUNT")
    @patch.object(recommendations.state, "_connect")
    def test_backfill_uses_exact_target_or_stop_trigger_levels(self, mock_connect, _scope):
        database = FakeDatabase()
        mock_connect.return_value = database
        result = recommendations.backfill_missing_intraday_outcome_metrics()

        self.assertTrue(result["success"])
        self.assertEqual(result["backfilled"], 1)
        sql = database.last_query
        self.assertIn("exit_price = COALESCE", sql)
        self.assertIn("realized_return_pct = COALESCE", sql)
        self.assertIn("'TARGET_HIT'", sql)
        self.assertIn("'STOP_HIT'", sql)
        self.assertIn("status IN ('TARGET_HIT', 'STOP_HIT')", sql)
        self.assertEqual(database.last_params, ("TEST_INTRADAY_ACCOUNT",))


class TestIntradayRecommendationOutcomes(unittest.TestCase):

    def setUp(self):
        self.database = FakeDatabase()
        self.db_patch = patch.object(
            recommendations.state,
            "_connect",
            return_value=self.database,
        )
        self.scope_patch = patch.object(
            recommendations.state,
            "_account_scope",
            return_value="TEST_INTRADAY_ACCOUNT",
        )
        self.db_patch.start()
        self.scope_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.addCleanup(self.scope_patch.stop)

        self.signal_at = datetime.fromisoformat(
            "2026-12-03T11:00:00-05:00"
        )
        self.row = {
            "id": 77,
            "symbol": "AAPL",
            "signal_at": self.signal_at,
            "entry_price": 250.0,
            "target_price": 255.0,
            "stop_loss": 247.5,
            "highest_price": 250.0,
            "lowest_price": 250.0,
            "last_price": 250.0,
        }

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_target_hit_is_recorded(self, mock_get):
        mock_get.return_value = [self.row]
        result = recommendations.update_intraday_recommendation_outcomes({
            "AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-03T11:01:00-05:00"),
                "high": 256.0,
                "low": 249.0,
                "close": 255.5,
            }]
        }, session_date=date(2026, 12, 3))

        self.assertEqual(result["TARGET_HIT"], 1)
        self.assertEqual(result["STOP_HIT"], 0)

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_stop_wins_if_both_levels_hit_in_same_minute(self, mock_get):
        mock_get.return_value = [self.row]
        result = recommendations.update_intraday_recommendation_outcomes({
            "AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-03T11:01:00-05:00"),
                "high": 256.0,
                "low": 247.0,
                "close": 250.0,
            }]
        })

        self.assertEqual(result["STOP_HIT"], 1)
        self.assertEqual(result["TARGET_HIT"], 0)

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_stop_gap_uses_worse_opening_price_not_stop_trigger(self, mock_get):
        mock_get.return_value = [self.row]
        recommendations.update_intraday_recommendation_outcomes({
            "AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-03T11:01:00-05:00"),
                "open": 246.0,
                "high": 248.0,
                "low": 245.5,
                "close": 246.5,
            }]
        }, session_date=date(2026, 12, 3))

        update_params = self.database.last_params
        self.assertEqual(update_params[4], 246.0)
        self.assertLess(update_params[4], self.row["stop_loss"])

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_expire_only_symbols_that_were_successfully_checked(self, mock_get):
        mock_get.return_value = [self.row]
        result = recommendations.update_intraday_recommendation_outcomes(
            {"AAPL": []},
            expire_symbols=["AAPL"],
            session_date=date(2026, 12, 3),
        )

        self.assertEqual(result["EXPIRED"], 1)

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_outcome_loader_includes_active_rows_from_prior_sessions(self, mock_get):
        old_row = {**self.row, "session_date": date(2026, 12, 3)}
        mock_get.return_value = [old_row]

        result = recommendations.update_intraday_recommendation_outcomes(
            {"AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-04T14:31:00+00:00"),
                "open": 250.0, "high": 256.0, "low": 249.0, "close": 255.5,
            }]},
            session_date=date(2026, 12, 4),
            expire_current_session=False,
        )

        self.assertNotIn("session_date", mock_get.call_args.kwargs)
        self.assertEqual(result["TARGET_HIT"], 1)

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_prior_session_unresolved_row_expires_after_successful_check(self, mock_get):
        old_row = {**self.row, "session_date": date(2026, 12, 3)}
        mock_get.return_value = [old_row]

        result = recommendations.update_intraday_recommendation_outcomes(
            {"AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-04T14:31:00+00:00"),
                "open": 250.0, "high": 251.0, "low": 249.0, "close": 250.5,
            }]},
            expire_symbols=["AAPL"],
            session_date=date(2026, 12, 4),
            expire_current_session=False,
        )

        self.assertEqual(result["EXPIRED"], 1)

    @patch.object(recommendations, "get_intraday_recommendations")
    def test_current_session_unresolved_row_waits_until_close(self, mock_get):
        current_row = {**self.row, "session_date": date(2026, 12, 4)}
        mock_get.return_value = [current_row]

        result = recommendations.update_intraday_recommendation_outcomes(
            {"AAPL": [{
                "timestamp": datetime.fromisoformat("2026-12-04T14:31:00+00:00"),
                "open": 250.0, "high": 251.0, "low": 249.0, "close": 250.5,
            }]},
            expire_symbols=["AAPL"],
            session_date=date(2026, 12, 4),
            expire_current_session=False,
        )

        self.assertEqual(result["EXPIRED"], 0)



class TestIntradayRollingSummary(unittest.TestCase):

    def setUp(self):
        self.database = FakeDatabase()
        self.db_patch = patch.object(
            recommendations.state,
            "_connect",
            return_value=self.database,
        )
        self.scope_patch = patch.object(
            recommendations.state,
            "_account_scope",
            return_value="TEST_INTRADAY_ACCOUNT",
        )
        self.db_patch.start()
        self.scope_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.addCleanup(self.scope_patch.stop)

    def test_rolling_summary_uses_distinct_sessions_metadata(self):
        self.database.summary_rows = [{
            "signal": "BUY",
            "status": "TARGET_HIT",
            "risk_approved": True,
            "total": 3,
            "from_date": date(2026, 11, 27),
            "to_date": date(2026, 12, 4),
            "sessions_count": 5,
        }]

        result = recommendations.get_intraday_recommendation_rolling_summary(
            5,
            through_date=date(2026, 12, 4),
        )

        self.assertEqual(result["sessions_count"], 5)
        self.assertEqual(result["from_date"], "2026-11-27")
        self.assertEqual(result["to_date"], "2026-12-04")
        self.assertEqual(result["BUY"]["TARGET_HIT"], 3)
        self.assertEqual(result["BUY"]["total"], 3)

    def test_rolling_summary_separates_risk_blocked_signals(self):
        common = {
            "signal": "BUY",
            "from_date": date(2026, 12, 3),
            "to_date": date(2026, 12, 4),
            "sessions_count": 2,
        }
        self.database.summary_rows = [
            {**common, "status": "TARGET_HIT", "risk_approved": True, "total": 2},
            {**common, "status": "STOP_HIT", "risk_approved": False, "total": 1},
        ]
        result = recommendations.get_intraday_recommendation_rolling_summary(
            5,
            through_date=date(2026, 12, 4),
        )
        self.assertEqual(result["BUY"]["total"], 2)
        self.assertEqual(result["BUY"]["TARGET_HIT"], 2)
        self.assertEqual(result["BUY"]["blocked_total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
