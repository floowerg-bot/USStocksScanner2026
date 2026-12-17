
import unittest
from datetime import datetime, date, time, timezone
from unittest.mock import patch

import pandas as pd
import recommendations as rec


class FakeDatabase:
    def __init__(self):
        self.records = {}


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def __init__(self, database):
        self.database = database
        self.result = None
        self.results = []

    def execute(self, query, params=None):
        sql = " ".join(query.split())
        params = params or ()

        if "pg_advisory_xact_lock" in sql:
            self.result = None
            return

        if sql.startswith(
            "SELECT record_data FROM recommendations"
        ):
            symbol = params[0]

            matches = [
                record
                for record in self.database.records.values()
                if record["symbol"] == symbol
                and record["status"] == "ACTIVE"
            ]

            self.result = (
                (matches[-1],) if matches else None
            )
            return

        if sql.startswith(
            "SELECT id, record_data, created_at FROM recommendations"
        ):
            self.results = []

            for record_id, record in self.database.records.items():
                created = datetime.fromisoformat(
                    record["created_at"]
                )

                self.results.append(
                    (record_id, record, created)
                )

            self.result = None
            return

        if sql.startswith("INSERT INTO recommendations"):
            record_id, symbol, status, json_data = params

            record = (
                json_data.obj
                if hasattr(json_data, "obj")
                else json_data
            )

            self.database.records[str(record_id)] = dict(record)
            self.result = None
            return

        raise AssertionError(
            f"Unexpected SQL in test: {sql}"
        )

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.results


class FakeConnection:
    def __init__(self, database):
        self.database = database

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self):
        return FakeCursor(self.database)


class RecommendationTests(unittest.TestCase):

    def setUp(self):
        self.database = FakeDatabase()

        self.db_patch = patch.object(
            rec,
            "_connect",
            side_effect=lambda: FakeConnection(self.database),
        )
        self.db_patch.start()

        self.init_patch = patch.object(
            rec,
            "_ensure_database",
            return_value=None,
        )
        self.init_patch.start()

        rec.RECOMMENDATION_LOCK = rec.threading.RLock()

        self.created_now = datetime(
            2025, 1, 2, 15, 0,
            tzinfo=timezone.utc,
        )

        self.now_patch = patch.object(
            rec,
            "_now",
            return_value=self.created_now,
        )
        self.now_patch.start()

        self.now_ny_patch = patch.object(
            rec,
            "_now_ny",
            return_value=self.created_now.astimezone(rec.NY),
        )
        self.now_ny_patch.start()

        self.item = {
            "symbol": "TEST",
            "price": 100,
            "signal": "STRONG BUY",
            "sharia": "HALAL",
            "score": 90,
            "markets": ["Nasdaq"],
            "target_price": 110,
            "stop_price": 95,
        }

    def tearDown(self):
        self.now_ny_patch.stop()
        self.now_patch.stop()
        self.init_patch.stop()
        self.db_patch.stop()

    def create(self):
        record, result = rec.create_recommendation(self.item)

        self.assertEqual(result, "CREATED")
        return record

    def history(self, rows):
        dates = pd.bdate_range(
            start="2025-01-02",
            periods=len(rows),
        )

        return pd.DataFrame(
            rows,
            index=dates,
            columns=["High", "Low", "Close"],
        )

    def run_update(self, data, today, now_time=time(16, 20)):
        market_date = datetime.combine(
            date.fromisoformat(today),
            now_time,
            tzinfo=rec.NY,
        )

        utc_now = market_date.astimezone(timezone.utc)

        with (
            patch.object(
                rec,
                "_get_market_data",
                return_value=data,
            ),
            patch.object(
                rec,
                "_now_ny",
                return_value=market_date,
            ),
            patch.object(
                rec,
                "_now",
                return_value=utc_now,
            ),
        ):
            return rec.update_recommendation_prices()

    def get_record(self):
        records = rec.load_recommendations()
        return next(iter(records.values()))

    # ------------------------------------------------------
    # CREATION
    # ------------------------------------------------------

    def test_create_recommendation(self):
        record = self.create()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertEqual(record["entry_price"], 100)
        self.assertEqual(record["target_price"], 110)
        self.assertEqual(record["stop_price"], 95)
        self.assertEqual(record["validity_days"], 6)
        self.assertEqual(record["max_validity_days"], 10)
        self.assertFalse(record["extended"])

    def test_create_early_opportunity_preserves_structural_levels(self):
        item = dict(self.item)
        item.update({
            "signal": "EARLY OPPORTUNITY",
            "recommendation_type": "EARLY",
            "target_price": 110,
            "stop_price": 95,
        })
        record, result = rec.create_recommendation(item)
        self.assertEqual(result, "CREATED")
        self.assertEqual(record["signal"], "EARLY OPPORTUNITY")
        self.assertEqual(record["recommendation_type"], "EARLY")
        self.assertEqual(record["entry_price"], 100)
        self.assertEqual(record["target_price"], 110)
        self.assertEqual(record["stop_price"], 95)
        self.assertEqual(record["target_pct"], 0.1)
        self.assertEqual(record["stop_pct"], 0.05)

    def test_reject_early_opportunity_with_invalid_structural_levels(self):
        item = dict(self.item)
        item.update({
            "signal": "EARLY OPPORTUNITY",
            "recommendation_type": "EARLY",
            "target_price": 105,
            "stop_price": 95,
        })
        record, result = rec.create_recommendation(item)
        self.assertIsNone(record)
        self.assertEqual(result, "EARLY_RR_BELOW_2")

    def test_duplicate_active_recommendation(self):
        self.create()

        record, result = rec.create_recommendation(self.item)

        self.assertEqual(result, "ALREADY_ACTIVE")
        self.assertEqual(record["symbol"], "TEST")
        self.assertEqual(len(rec.load_recommendations()), 1)

    def test_reject_non_qualified_signal(self):
        item = dict(self.item)
        item["signal"] = "MEDIUM"

        record, result = rec.create_recommendation(item)

        self.assertIsNone(record)
        self.assertEqual(result, "NOT_STRONG_BUY")

    def test_reject_non_halal(self):
        item = dict(self.item)
        item["sharia"] = "HARAM"

        record, result = rec.create_recommendation(item)

        self.assertIsNone(record)
        self.assertEqual(result, "NOT_HALAL")

    def test_reject_standard_recommendation_without_structural_levels(self):
        item = dict(self.item)
        item.pop("target_price")
        item.pop("stop_price")
        record, status = rec.create_recommendation(item)
        self.assertIsNone(record)
        self.assertEqual(status, "INVALID_STRUCTURAL_LEVELS")

    def test_reject_invalid_price(self):
        item = dict(self.item)
        item["price"] = 0

        record, result = rec.create_recommendation(item)

        self.assertIsNone(record)
        self.assertEqual(result, "INVALID_PRICE")

    # ------------------------------------------------------
    # TARGET / STOP / AMBIGUOUS
    # ------------------------------------------------------

    def test_target_hit(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [111, 99, 108],
        ])

        self.run_update(data, "2025-01-03")
        record = self.get_record()

        self.assertEqual(record["status"], "TARGET_HIT")
        self.assertEqual(record["result"], "TARGET_HIT")
        self.assertEqual(record["result_price"], 108)

    def test_stop_hit(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [103, 94, 96],
        ])

        self.run_update(data, "2025-01-03")
        record = self.get_record()

        self.assertEqual(record["status"], "STOP_HIT")
        self.assertEqual(record["result"], "STOP_HIT")
        self.assertEqual(record["result_price"], 96)

    def test_ambiguous_same_candle(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [112, 94, 100],
        ])

        self.run_update(data, "2025-01-03")
        record = self.get_record()

        self.assertEqual(record["status"], "AMBIGUOUS")
        self.assertEqual(record["result"], "AMBIGUOUS")
        self.assertIsNone(record.get("exit_price"))

    # ------------------------------------------------------
    # TRADING SESSION COUNT
    # ------------------------------------------------------

    def test_creation_day_is_not_counted(self):
        self.create()

        data = self.history([
            [120, 80, 100],
            [105, 99, 102],
        ])

        self.run_update(data, "2025-01-03")
        record = self.get_record()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertEqual(record["last_checked_date"], "2025-01-03")
        self.assertEqual(record["days_remaining"], 5)

    def test_current_session_bar_is_ignored_before_market_close(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [111, 99, 108],
        ])

        self.run_update(data, "2025-01-03", now_time=time(16, 14))
        record = self.get_record()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertIsNone(record.get("last_checked_date"))
        self.assertEqual(record["days_remaining"], 5)

    def test_current_session_bar_is_processed_after_market_close(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [111, 99, 108],
        ])

        self.run_update(data, "2025-01-03", now_time=time(16, 15))
        record = self.get_record()

        self.assertEqual(record["status"], "TARGET_HIT")
        self.assertEqual(record["result_date"], "2025-01-03")

    def test_sixth_session_remains_active_before_market_close(self):
        self.create()

        rows = [
            [105, 96, 100],
            [105, 96, 101],
            [106, 96, 102],
            [105, 96, 101],
            [106, 96, 100],
            [105, 96, 100],
            [105, 96, 100],
        ]

        data = self.history(rows)

        self.run_update(data, "2025-01-10", now_time=time(16, 14))
        record = self.get_record()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertEqual(record["days_remaining"], 1)
        self.assertNotEqual(record.get("result"), "EXPIRED")

    def test_expiry_after_six_sessions(self):
        self.create()

        rows = [
            [105, 96, 100],
            [105, 96, 101],
            [106, 96, 102],
            [105, 96, 101],
            [106, 96, 100],
            [105, 96, 100],
            [105, 96, 100],
        ]

        data = self.history(rows)

        self.run_update(data, "2025-01-10")
        record = self.get_record()

        self.assertEqual(record["status"], "EXPIRED")
        self.assertEqual(record["result"], "EXPIRED")
        self.assertEqual(record["days_remaining"], 0)
        self.assertEqual(record["result_date"], "2025-01-10")

    def test_expiry_after_missed_run_uses_actual_last_session_date(self):
        self.create()

        rows = [
            [105, 96, 100],
            [105, 96, 101],
            [106, 96, 102],
            [105, 96, 101],
            [106, 96, 100],
            [105, 96, 100],
            [105, 96, 100],
        ]

        data = self.history(rows)

        # The updater next runs on Saturday after Friday's sixth session.
        self.run_update(data, "2025-01-11", now_time=time(16, 20))
        record = self.get_record()

        self.assertEqual(record["status"], "EXPIRED")
        self.assertEqual(record["result_date"], "2025-01-10")
        self.assertEqual(record["days_remaining"], 0)

    def test_repeated_update_does_not_double_count(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [105, 99, 103],
        ])

        self.run_update(data, "2025-01-03")
        first = self.get_record()["last_checked_date"]

        self.run_update(data, "2025-01-03")
        second = self.get_record()["last_checked_date"]

        self.assertEqual(first, "2025-01-03")
        self.assertEqual(second, "2025-01-03")
        self.assertEqual(
            self.get_record()["days_remaining"],
            5,
        )

    # ------------------------------------------------------
    # CONDITIONAL EXTENSION
    # ------------------------------------------------------

    def test_successful_extension_to_ten_sessions(self):
        self.create()

        with patch.object(
            rec,
            "_extension_conditions",
            return_value=(True, "الشروط إيجابية"),
        ):
            success, message = rec.extend_recommendation("TEST")

        self.assertTrue(success)

        record = self.get_record()

        self.assertEqual(record["validity_days"], 10)
        self.assertTrue(record["extended"])
        self.assertEqual(record["extension_count"], 1)
        self.assertEqual(record["expires_at"], "2025-01-16")

    def test_extension_rejected_when_conditions_fail(self):
        self.create()

        with patch.object(
            rec,
            "_extension_conditions",
            return_value=(False, "الشروط غير مناسبة"),
        ):
            success, message = rec.extend_recommendation("TEST")

        self.assertFalse(success)

        record = self.get_record()

        self.assertEqual(record["validity_days"], 6)
        self.assertFalse(record["extended"])
        self.assertEqual(record["extension_count"], 0)

    def test_extension_cannot_be_repeated(self):
        self.create()

        with patch.object(
            rec,
            "_extension_conditions",
            return_value=(True, "الشروط إيجابية"),
        ):
            first_success, _ = rec.extend_recommendation("TEST")
            second_success, _ = rec.extend_recommendation("TEST")

        self.assertTrue(first_success)
        self.assertFalse(second_success)

        record = self.get_record()

        self.assertEqual(record["validity_days"], 10)
        self.assertEqual(record["extension_count"], 1)

    def test_extension_is_allowed_during_sixth_session_before_finalization(self):
        self.create()

        with patch.object(
            rec,
            "_now_ny",
            return_value=datetime(
                2025, 1, 10, 16, 14,
                tzinfo=rec.NY,
            ),
        ):
            with patch.object(
                rec,
                "_extension_conditions",
                return_value=(True, "الشروط إيجابية"),
            ):
                success, message = rec.extend_recommendation("TEST")

        self.assertTrue(success)
        record = self.get_record()
        self.assertEqual(record["validity_days"], 10)
        self.assertTrue(record["extended"])

    def test_expired_recommendation_cannot_be_extended(self):
        self.create()

        with patch.object(
            rec,
            "_now_ny",
            return_value=datetime(
                2025, 1, 10, 16, 15,
                tzinfo=rec.NY,
            ),
        ):
            with patch.object(
                rec,
                "_extension_conditions",
                return_value=(True, "الشروط إيجابية"),
            ):
                success, message = rec.extend_recommendation("TEST")

        self.assertFalse(success)
        self.assertIn("انتهت صلاحية", message)

    # ------------------------------------------------------
    # ACTIVE VIEW VS CLOSED HISTORY
    # ------------------------------------------------------

    def test_active_view_excludes_all_closed_records(self):
        records = [
            {"symbol": "AAPL", "status": "ACTIVE", "created_at": "2025-01-03"},
            {"symbol": "IBM", "status": "TARGET_HIT", "created_at": "2025-01-04"},
            {"symbol": "TSLA", "status": "STOP_HIT", "created_at": "2025-01-02"},
            {"symbol": "NVDA", "status": "ACTIVE", "created_at": "2025-01-05"},
        ]
        selected = rec.filter_recommendation_view(records, "active")
        self.assertEqual([item["symbol"] for item in selected], ["NVDA", "AAPL"])
        self.assertTrue(all(item["status"] == "ACTIVE" for item in selected))

    def test_history_view_contains_closed_records_only_and_keeps_target_hit(self):
        records = [
            {"symbol": "AAPL", "status": "ACTIVE", "created_at": "2025-01-03"},
            {"symbol": "IBM", "status": "TARGET_HIT", "created_at": "2025-01-04"},
            {"symbol": "TSLA", "status": "STOP_HIT", "created_at": "2025-01-02"},
            {"symbol": "CSX", "status": "EXPIRED", "created_at": "2025-01-01"},
            {"symbol": "AMD", "status": "AMBIGUOUS", "created_at": "2024-12-31"},
        ]
        selected = rec.filter_recommendation_view(records, "history")
        self.assertEqual([item["symbol"] for item in selected], ["IBM", "TSLA", "CSX", "AMD"])
        self.assertTrue(all(item["status"] in rec.CLOSED_STATUSES for item in selected))

    def test_recommendation_view_rejects_unknown_view(self):
        with self.assertRaises(ValueError):
            rec.filter_recommendation_view([], "everything")

    # ------------------------------------------------------
    # STATISTICS
    # ------------------------------------------------------

    def test_ambiguous_not_in_success_rate(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [112, 94, 100],
        ])

        self.run_update(data, "2025-01-03")

        summary = rec.get_recommendation_summary()

        self.assertEqual(summary["ambiguous"], 1)
        self.assertEqual(summary["target_hit"], 0)
        self.assertEqual(summary["stop_hit"], 0)
        self.assertEqual(summary["success_rate"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
