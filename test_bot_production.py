import os
import unittest
from unittest.mock import patch

import pandas as pd

os.environ["DISABLE_STARTUP_FOR_TESTS"] = "1"
import bot


class FakeRecommendationDatabase:
    def __init__(self):
        self.records = []

    def connect(self):
        return FakeRecommendationConnection(self)


class FakeRecommendationConnection:
    def __init__(self, database):
        self.database = database

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self):
        return FakeRecommendationCursor(self.database)


class FakeRecommendationCursor:
    def __init__(self, database):
        self.database = database
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        sql = " ".join(query.split())
        params = params or ()

        if "pg_advisory_xact_lock" in sql:
            return

        if sql.startswith("SELECT record_data FROM recommendations"):
            symbol = params[0]
            matches = [
                row["record_data"]
                for row in self.database.records
                if row["symbol"] == symbol and row["status"] == "ACTIVE"
            ]
            self.result = (matches[-1],) if matches else None
            return

        if sql.startswith("INSERT INTO recommendations"):
            record_id, symbol, status, payload = params
            record = payload.obj if hasattr(payload, "obj") else payload
            self.database.records.append({
                "id": record_id,
                "symbol": symbol,
                "status": status,
                "record_data": dict(record),
            })
            self.result = None
            return

        raise AssertionError(f"Unexpected SQL: {sql}")

    def fetchone(self):
        return self.result


class ProductionScannerTests(unittest.TestCase):
    def test_production_analysis_uses_shared_data_provider(self):
        dates = pd.bdate_range(end=pd.Timestamp.now().normalize(), periods=90)
        close = pd.Series([100 + i * 0.25 for i in range(90)], index=dates)
        frame = pd.DataFrame({
            "Close": close,
            "High": close + 1.0,
            "Low": close - 1.0,
            "Volume": [1_000_000] * 90,
        }, index=dates)

        with patch.object(bot, "download_history", return_value=frame) as fetch:
            result = bot.analyze_stock("TEST")

        fetch.assert_called_once()
        self.assertIsNotNone(result)
        self.assertEqual(result["symbol"], "TEST")
        self.assertIn("score", result)
        self.assertIn("entry_allowed", result)

    def test_production_recommendation_creation_persists_only_strong_buy_halal(self):
        database = FakeRecommendationDatabase()
        with patch.object(bot, "db_connect", side_effect=database.connect):
            record, status = bot.create_recommendation({
                "symbol": "AAPL",
                "price": 100.0,
                "signal": "STRONG BUY",
                "sharia": "HALAL",
                "score": 88,
                "markets": ["NASDAQ-100"],
            })

        self.assertEqual(status, "CREATED")
        self.assertEqual(record["target_price"], 110.0)
        self.assertEqual(record["stop_price"], 95.0)
        self.assertEqual(len(database.records), 1)

    def test_production_creation_blocks_duplicate_active_symbol_atomically(self):
        database = FakeRecommendationDatabase()
        existing = {
            "id": "existing-aapl",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "entry_price": 90.0,
            "target_price": 99.0,
            "stop_price": 85.5,
        }
        database.records.append({
            "id": "existing-aapl",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "record_data": existing,
        })

        with patch.object(bot, "db_connect", side_effect=database.connect):
            record, status = bot.create_recommendation({
                "symbol": "AAPL",
                "price": 100.0,
                "signal": "STRONG BUY",
                "sharia": "HALAL",
                "score": 88,
                "markets": ["NASDAQ-100"],
            })

        self.assertEqual(status, "ALREADY_ACTIVE")
        self.assertEqual(record["id"], "existing-aapl")
        self.assertEqual(len(database.records), 1)

    def _run_production_outcome(self, high, low, expected_status):
        today = pd.Timestamp.now(tz=bot.NY).date()
        entry_day = (pd.Timestamp(today) - pd.offsets.BDay(1)).date()
        created = pd.Timestamp(entry_day).tz_localize(bot.NY) + pd.Timedelta(hours=10)
        record = {
            "id": "test-record",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "entry_price": 100.0,
            "target_price": 110.0,
            "stop_price": 95.0,
            "created_at": created.isoformat(),
            "entry_session": entry_day.isoformat(),
            "last_checked_session": entry_day.isoformat(),
            "valid_trading_days": 6,
            "trading_days_elapsed": 0,
            "days_remaining": 6,
            "alert_flags": {},
        }
        dates = pd.DatetimeIndex([pd.Timestamp(entry_day), pd.Timestamp(today)])
        frame = pd.DataFrame({
            "High": [105.0, high],
            "Low": [99.0, low],
            "Close": [102.0, 100.0],
            "Volume": [1_000_000, 1_100_000],
        }, index=dates)
        saved = []

        with (
            patch.object(bot, "load_recommendations", return_value=[record]),
            patch.object(bot, "normalize_data", return_value=frame),
            patch.object(bot, "get_completed_data", return_value=frame),
            patch.object(bot, "save_recommendation", side_effect=lambda item: saved.append(dict(item))),
            patch.object(bot, "send_once", return_value=True),
            patch.object(bot, "close_virtual_position"),
            patch.object(bot, "sync_virtual_positions"),
            patch.object(bot, "trading_days_between", return_value=1),
        ):
            bot.update_recommendation_prices()

        self.assertTrue(saved)
        self.assertEqual(saved[-1]["status"], expected_status)
        return saved[-1]

    def test_production_lifecycle_marks_target_hit_and_closes_duration(self):
        record = self._run_production_outcome(111.0, 99.0, "TARGET_HIT")
        self.assertEqual(record["days_remaining"], 0)
        self.assertEqual(record["result_price"], 110.0)
        self.assertTrue(record.get("closed_at"))
        self.assertTrue(record.get("result_date"))

    def test_production_lifecycle_marks_stop_hit_and_closes_duration(self):
        record = self._run_production_outcome(103.0, 94.0, "STOP_HIT")
        self.assertEqual(record["days_remaining"], 0)
        self.assertEqual(record["result_price"], 95.0)
        self.assertTrue(record.get("closed_at"))
        self.assertTrue(record.get("result_date"))

    def test_production_lifecycle_marks_same_day_double_touch_ambiguous(self):
        record = self._run_production_outcome(111.0, 94.0, "AMBIGUOUS")
        self.assertEqual(record["days_remaining"], 0)
        self.assertEqual(record["result"], "AMBIGUOUS")
        self.assertTrue(record.get("closed_at"))
        self.assertTrue(record.get("result_date"))

    def test_history_shows_zero_remaining_for_previously_closed_recommendation(self):
        closed_record = {
            "symbol": "IBM",
            "status": "TARGET_HIT",
            "entry_price": 245.24,
            "current_price": 269.76,
            "target_price": 269.76,
            "stop_price": 232.98,
            "profit_loss_pct": 10.0,
            "trading_days_elapsed": 2,
            "valid_trading_days": 6,
            "days_remaining": 4,
            "created_at": "2026-12-01T15:00:00+00:00",
        }

        with (
            patch.object(bot, "load_recommendations", return_value=[closed_record]),
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_recommendations("test-chat")

        message = send.call_args[0][1]
        self.assertIn("المتبقي: 0", message)
        self.assertNotIn("/extend", message)

    def test_incomplete_universe_scan_does_not_issue_recommendations(self):
        universe = {symbol: ["NASDAQ-100"] for symbol in ["AAA", "BBB", "CCC", "DDD", "EEE"]}
        analyzed = {
            "AAA": {"symbol": "AAA"},
            "BBB": {"symbol": "BBB"},
            "CCC": {"symbol": "CCC"},
        }

        with (
            patch.object(bot, "get_market_universe", return_value=universe),
            patch.object(bot, "analyze_stock", side_effect=lambda symbol: analyzed.get(symbol)),
            patch.object(bot, "check_open_positions", return_value=[]),
        ):
            report, recommendations = bot.scan_market()

        self.assertIn("غير مكتمل", report)
        self.assertIn("60.0%", report)
        self.assertEqual(recommendations, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
