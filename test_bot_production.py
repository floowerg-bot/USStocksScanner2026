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

    def test_legacy_record_without_structural_levels_gets_no_synthetic_prices(self):
        record = bot.normalize_record({
            "id": "legacy-no-levels",
            "symbol": "TEST",
            "entry_price": 100.0,
            "status": "EXPIRED",
        })
        self.assertEqual(record["target_price"], 0.0)
        self.assertEqual(record["stop_price"], 0.0)

    def test_legacy_active_record_without_levels_is_not_synced_as_virtual_position(self):
        legacy = {
            "id": "legacy-active",
            "symbol": "XYZ",
            "status": "ACTIVE",
            "entry_price": 100.0,
            "target_price": 0.0,
            "stop_price": 0.0,
        }
        with patch.object(bot, "load_recommendations", return_value=[legacy]), \
             patch.object(bot, "positions", {"XYZ": {"entry": 100}}), \
             patch.object(bot, "save_json") as save_json:
            bot.sync_virtual_positions()
            self.assertEqual(bot.positions, {})
            save_json.assert_called_once()

    def test_lifecycle_updater_skips_legacy_active_record_before_fetching_market_data(self):
        legacy = {
            "id": "legacy-active",
            "symbol": "XYZ",
            "status": "ACTIVE",
            "entry_price": 100.0,
            "target_price": 0.0,
            "stop_price": 0.0,
            "created_at": "2026-12-01T15:00:00+00:00",
        }
        with patch.object(bot, "load_recommendations", return_value=[legacy]), \
             patch.object(bot, "download_history") as download, \
             patch.object(bot, "sync_virtual_positions"):
            result = bot.update_recommendation_prices()
        self.assertFalse(result)
        download.assert_not_called()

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
                "target_price": 110.0,
                "stop_price": 95.0,
            })

        self.assertEqual(status, "CREATED")
        self.assertEqual(record["target_price"], 110.0)
        self.assertEqual(record["stop_price"], 95.0)
        self.assertEqual(len(database.records), 1)

    def test_invalid_legacy_active_record_does_not_block_new_structural_recommendation(self):
        database = FakeRecommendationDatabase()
        legacy = {
            "id": "legacy-aapl-no-levels",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "entry_price": 90.0,
            "target_price": 0.0,
            "stop_price": 0.0,
        }
        database.records.append({
            "id": "legacy-aapl-no-levels",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "record_data": legacy,
        })

        with patch.object(bot, "db_connect", side_effect=database.connect):
            record, status = bot.create_recommendation({
                "symbol": "AAPL",
                "price": 100.0,
                "signal": "STRONG BUY",
                "sharia": "HALAL",
                "score": 90,
                "markets": ["NASDAQ-100"],
                "target_price": 112.0,
                "stop_price": 94.0,
            })

        self.assertEqual(status, "CREATED")
        self.assertEqual(record["target_price"], 112.0)
        self.assertEqual(len(database.records), 2)
        self.assertEqual(database.records[0]["status"], "ACTIVE")
        self.assertEqual(database.records[0]["record_data"]["target_price"], 0.0)

    def test_production_analysis_blocks_buy_when_structural_levels_are_missing(self):
        dates = pd.bdate_range(end=pd.Timestamp.now().normalize(), periods=90)
        close = pd.Series([100 + i * 0.25 for i in range(90)], index=dates)
        frame = pd.DataFrame({
            "Close": close,
            "High": close + 1.0,
            "Low": close - 1.0,
            "Volume": [1_000_000] * 90,
        }, index=dates)

        with patch.object(bot, "download_history", return_value=frame):
            result = bot.analyze_stock("TEST")

        self.assertIsNotNone(result)
        self.assertIsNone(result["structural_levels"])
        self.assertFalse(result["entry_allowed"])
        self.assertNotEqual(result["signal"], "STRONG BUY")

    def test_production_recommendation_creation_rejects_missing_structural_levels(self):
        database = FakeRecommendationDatabase()
        with patch.object(bot, "db_connect", side_effect=database.connect):
            record, status = bot.create_recommendation({
                "symbol": "MSFT",
                "price": 100.0,
                "signal": "STRONG BUY",
                "sharia": "HALAL",
                "score": 90,
                "markets": ["NASDAQ-100"],
            })
        self.assertIsNone(record)
        self.assertEqual(status, "NO_VALID_STRUCTURAL_LEVELS")
        self.assertEqual(len(database.records), 0)

    def test_production_recommendation_creation_rejects_structural_rr_below_two(self):
        database = FakeRecommendationDatabase()
        with patch.object(bot, "db_connect", side_effect=database.connect):
            record, status = bot.create_recommendation({
                "symbol": "NVDA",
                "price": 100.0,
                "signal": "STRONG BUY",
                "sharia": "HALAL",
                "score": 90,
                "markets": ["NASDAQ-100"],
                "target_price": 108.0,
                "stop_price": 95.0,
            })
        self.assertIsNone(record)
        self.assertEqual(status, "STRUCTURAL_REWARD_RISK_BELOW_2R")
        self.assertEqual(len(database.records), 0)

    def test_production_recommendation_creation_rejects_non_halal_statuses(self):
        for status in ("HARAM", "UNKNOWN", "NOT_CHECKED"):
            with self.subTest(sharia=status):
                record, result = bot.create_recommendation({
                    "symbol": "AAPL",
                    "price": 100.0,
                    "signal": "STRONG BUY",
                    "sharia": status,
                    "score": 88,
                    "markets": ["NASDAQ-100"],
                })
                self.assertIsNone(record)
                self.assertEqual(result, "SHARIA_NOT_ELIGIBLE")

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
                "target_price": 110.0,
                "stop_price": 95.0,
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
            bot.handle_recommendation_history("test-chat")

        message = send.call_args[0][1]
        self.assertIn("0/6", message)
        self.assertIn("🎯", message)
        self.assertIn("BUY", message)
        self.assertNotIn("/extend", message)
        self.assertIn("NOW/TARGET", message)


    def test_active_recommendations_view_excludes_closed_records(self):
        records = [
            {
                "symbol": "AAPL", "status": "ACTIVE", "signal": "STRONG BUY",
                "current_price": 250.0, "target_price": 275.0,
                "days_remaining": 4, "valid_trading_days": 6,
                "created_at": "2026-12-02T15:00:00+00:00",
            },
            {
                "symbol": "IBM", "status": "TARGET_HIT", "signal": "STRONG BUY",
                "current_price": 269.76, "target_price": 269.76,
                "days_remaining": 0, "valid_trading_days": 6,
                "created_at": "2026-12-01T15:00:00+00:00",
            },
        ]

        with (
            patch.object(bot, "load_recommendations", return_value=records),
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_recommendations("test-chat")

        message = send.call_args[0][1]
        self.assertIn("AAPL", message)
        self.assertIn("ACTIVE", message)
        self.assertNotIn("IBM", message)
        self.assertNotIn("TARGET_HIT", message)

    def test_active_recommendations_view_includes_sixteenth_active_record(self):
        records = [
            {
                "symbol": f"T{i:02d}", "status": "ACTIVE", "signal": "STRONG BUY",
                "current_price": 100.0, "target_price": 110.0,
                "days_remaining": 4, "valid_trading_days": 6,
                "created_at": f"2026-12-{(i % 28) + 1:02d}T15:00:00+00:00",
            }
            for i in range(1, 17)
        ]

        with (
            patch.object(bot, "load_recommendations", return_value=records),
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_recommendations("test-chat")

        message = send.call_args[0][1]
        self.assertIn("T16", message)
        self.assertIn("T01", message)

    def _extension_frame(self, falling_macd=False, low_volume=False):
        rising = [50 + (50 * i / 59) for i in range(60)]
        if falling_macd:
            closes = rising + [100 - (5 * i / 7) for i in range(8)]
        else:
            closes = rising
        volumes = [1_000_000.0] * len(closes)
        if low_volume:
            volumes[-1] = 500_000.0
        return pd.DataFrame({
            "Close": closes,
            "High": [value + 1 for value in closes],
            "Low": [value - 1 for value in closes],
            "Volume": volumes,
        }, index=pd.bdate_range("2025-01-01", periods=len(closes)))

    def _run_extension(self, frame, rsi_value=60, elapsed=2, validity=6):
        record = {
            "id": "extension-test",
            "symbol": "AAPL",
            "status": "ACTIVE",
            "created_at": "2025-01-01T15:00:00+00:00",
            "entry_session": "2025-01-01",
            "extension_count": 0,
            "extended": False,
            "trading_days_elapsed": elapsed,
            "valid_trading_days": validity,
            "days_remaining": max(0, validity - elapsed),
        }
        rsi_series = pd.Series([rsi_value] * len(frame), index=frame.index)
        with (
            patch.object(bot, "active_recommendation", return_value=record),
            patch.object(bot, "download_history", return_value=frame),
            patch.object(bot, "normalize_data", side_effect=lambda value: value),
            patch.object(bot, "get_completed_data", side_effect=lambda value: value),
            patch.object(bot, "calculate_rsi", return_value=rsi_series),
            patch.object(bot, "trading_days_between", return_value=elapsed),
            patch.object(bot, "save_recommendation") as save,
        ):
            result = bot.extend_recommendation("AAPL")
        return result, record, save

    def test_extension_requires_all_four_technical_conditions(self):
        frame = self._extension_frame()
        low_volume = self._extension_frame(low_volume=True)
        bearish_macd = self._extension_frame(falling_macd=True)

        with patch.object(
            bot,
            "calculate_rsi",
            side_effect=lambda close: pd.Series(60.0, index=close.index),
        ):
            self.assertTrue(bot.recommendation_extension_conditions(frame))
            self.assertFalse(bot.recommendation_extension_conditions(low_volume))
            self.assertFalse(bot.recommendation_extension_conditions(bearish_macd))

    def test_production_extension_uses_six_to_ten_session_window(self):
        result, record, save = self._run_extension(self._extension_frame())
        self.assertTrue(result[0])
        self.assertEqual(record["valid_trading_days"], 10)
        self.assertEqual(record["days_remaining"], 8)
        self.assertEqual(record["extension_count"], 1)
        save.assert_called_once_with(record)

    def test_production_extension_rejects_rsi_outside_50_to_68(self):
        result, record, save = self._run_extension(
            self._extension_frame(), rsi_value=49
        )
        self.assertFalse(result[0])
        self.assertEqual(record["valid_trading_days"], 6)
        save.assert_not_called()

    def test_production_extension_rejects_expired_recommendation(self):
        result, record, save = self._run_extension(
            self._extension_frame(), elapsed=6, validity=6
        )
        self.assertFalse(result[0])
        self.assertIn("انتهت صلاحية", result[1])
        save.assert_not_called()


    def test_save_json_does_not_update_cache_when_neon_write_fails(self):
        cache = {}
        with (
            patch.object(bot, "STATE_CACHE", cache),
            patch.object(bot, "db_connect", side_effect=RuntimeError("database unavailable")),
        ):
            result = bot.save_json(bot.WATCHLIST_FILE, {"12345": ["AAPL"]})

        self.assertFalse(result)
        self.assertEqual(cache, {})

    def test_watchlist_addition_confirms_success_only_after_persistence(self):
        watchlists = {}
        with (
            patch.object(bot, "watchlists", watchlists),
            patch.object(bot, "save_json", return_value=True) as save,
        ):
            result = bot.add_to_watchlist(12345, "aapl")

        self.assertTrue(result)
        self.assertEqual(watchlists, {"12345": ["AAPL"]})
        save.assert_called_once_with(bot.WATCHLIST_FILE, watchlists)

    def test_watchlist_addition_rolls_back_when_persistence_fails(self):
        watchlists = {}
        with (
            patch.object(bot, "watchlists", watchlists),
            patch.object(bot, "save_json", return_value=False),
        ):
            result = bot.add_to_watchlist(12345, "AAPL")

        self.assertIsNone(result)
        self.assertEqual(watchlists, {})

    def test_watchlist_duplicate_does_not_write_again(self):
        watchlists = {"12345": ["AAPL"]}
        with (
            patch.object(bot, "watchlists", watchlists),
            patch.object(bot, "save_json") as save,
        ):
            result = bot.add_to_watchlist(12345, "AAPL")

        self.assertFalse(result)
        save.assert_not_called()

    def test_watchlist_callback_reports_persistence_failure(self):
        callback = {
            "id": "callback-test",
            "message": {"chat": {"id": 12345}},
            "data": "watch:AAPL",
        }
        with (
            patch.object(bot, "add_to_watchlist", return_value=None),
            patch.object(bot, "answer_callback") as answer,
        ):
            bot.handle_callback(callback)

        answer.assert_called_once_with(
            "callback-test",
            "Could not save AAPL; try again",
        )

    def test_watch_command_adds_valid_ticker_only_after_persistence_confirmation(self):
        with (
            patch.object(bot, "add_to_watchlist", return_value=True) as add,
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_update({
                "message": {"chat": {"id": 12345}, "text": "/watch AAPL"}
            })

        add.assert_called_once_with(12345, "AAPL")
        self.assertIn("تمت إضافة AAPL", send.call_args.args[1])

    def test_watch_command_rejects_invalid_ticker_without_writing(self):
        with (
            patch.object(bot, "add_to_watchlist") as add,
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_update({
                "message": {"chat": {"id": 12345}, "text": "/watch AAPL/XYZ"}
            })

        add.assert_not_called()
        self.assertIn("غير صحيح", send.call_args.args[1])

    def test_watch_command_does_not_claim_success_when_neon_save_fails(self):
        with (
            patch.object(bot, "add_to_watchlist", return_value=None) as add,
            patch.object(bot, "send_message") as send,
        ):
            bot.handle_update({
                "message": {"chat": {"id": 12345}, "text": "/watch NVDA"}
            })

        add.assert_called_once_with(12345, "NVDA")
        self.assertIn("لم يتم تأكيد الإضافة", send.call_args.args[1])

    def test_scan_delivery_excludes_candidates_without_persisted_records(self):
        candidates = [
            {"symbol": "AAA", "entry_allowed": True, "entry_from_record": True},
            {"symbol": "BBB", "entry_allowed": True},  # e.g. MEDIUM, not persisted
            {"symbol": "CCC", "entry_allowed": False, "entry_from_record": True},
            {"symbol": "DDD", "entry_allowed": True, "entry_from_record": True},
        ]
        result = bot.filter_persisted_scan_recommendations(candidates)
        self.assertEqual([item["symbol"] for item in result], ["AAA", "DDD"])

    def test_mizan_timeout_caches_unknown_and_fails_closed(self):
        original = bot.sharia_cache.copy()
        bot.sharia_cache.pop("TEST_TIMEOUT", None)
        try:
            with (
                patch.object(bot.requests, "get", side_effect=bot.requests.Timeout("read timeout")),
                patch.object(bot, "save_json", return_value=True) as save,
            ):
                self.assertEqual(bot.check_sharia("TEST_TIMEOUT"), "UNKNOWN")
            self.assertEqual(bot.sharia_cache["TEST_TIMEOUT"]["status"], "UNKNOWN")
            save.assert_called_once_with(bot.SHARIA_CACHE_FILE, bot.sharia_cache)
        finally:
            bot.sharia_cache.clear()
            bot.sharia_cache.update(original)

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


    def test_role_resolution_protects_owner_and_admin(self):
        with patch.object(bot, "TELEGRAM_OWNER_ID", "111"):
            bot.admin_chat_ids[:] = ["222"]
            self.assertEqual(bot.role_of("111"), "OWNER")
            self.assertEqual(bot.role_of("222"), "ADMIN")
            self.assertEqual(bot.role_of("333"), "USER")

    def test_owner_cannot_be_added_or_removed_as_admin(self):
        with patch.object(bot, "TELEGRAM_OWNER_ID", "111"), patch.object(bot, "save_json"):
            bot.admin_chat_ids[:] = []
            self.assertFalse(bot.add_admin("111"))
            self.assertFalse(bot.remove_admin("111"))
            self.assertEqual(bot.role_of("111"), "OWNER")

    def test_admin_list_can_be_added_and_removed(self):
        with patch.object(bot, "TELEGRAM_OWNER_ID", "111"), patch.object(bot, "save_json"):
            bot.admin_chat_ids[:] = []
            self.assertTrue(bot.add_admin("222"))
            self.assertEqual(bot.role_of("222"), "ADMIN")
            self.assertTrue(bot.remove_admin("222"))
            self.assertEqual(bot.role_of("222"), "USER")

    def test_swing_daily_image_is_generated_without_database_writes(self):
        summary = {
            "total": 1, "active": 1, "target_hit": 0,
            "stop_hit": 0, "expired": 0, "ambiguous": 0,
            "success_rate": 0.0,
        }
        records = [{
            "symbol": "AAPL", "signal": "STRONG BUY",
            "status": "ACTIVE", "entry_price": 100.0,
            "current_price": 102.0, "highest_price": 103.0,
            "target_price": 110.0, "stop_price": 95.0,
            "days_remaining": 4,
        }]
        photo = bot.create_swing_daily_report_image(records, summary, "2026-12-05")
        self.assertEqual(photo.read(8), bytes([137, 80, 78, 71, 13, 10, 26, 10]))

    def test_testphoto_is_denied_to_ordinary_users(self):
        with (
            patch.object(bot, "TELEGRAM_OWNER_ID", "111"),
            patch.object(bot, "admin_chat_ids", []),
            patch.object(bot, "send_message") as send,
            patch.object(bot, "send_telegram_photo") as send_photo,
        ):
            bot.handle_update({
                "message": {
                    "chat": {"id": 333},
                    "text": "/testphoto",
                }
            })
        send.assert_called_once()
        self.assertIn("متاح للمالك والمدير", send.call_args[0][1])
        send_photo.assert_not_called()

    def test_testphoto_uses_sample_data_for_admin(self):
        with (
            patch.object(bot, "TELEGRAM_OWNER_ID", "111"),
            patch.object(bot, "admin_chat_ids", ["222"]),
            patch.object(bot, "create_swing_daily_report_image", return_value=__import__("io").BytesIO(b"png")) as create_image,
            patch.object(bot, "send_telegram_photo", return_value=True) as send_photo,
            patch.object(bot, "load_recommendations", side_effect=AssertionError("sample command must not read records")),
            patch.object(bot, "send_message"),
        ):
            bot.handle_update({
                "message": {
                    "chat": {"id": 222},
                    "text": "/testphoto",
                }
            })
        create_image.assert_called_once()
        send_photo.assert_called_once()


    def test_scheduled_market_scan_sends_report_and_recommendations(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        today = pd.Timestamp.now(tz=bot.NY).date().isoformat()
        recommendations = [{"symbol": "NVDA", "signal": "STRONG BUY"}]
        try:
            with (
                patch.object(bot, "save_json", return_value=True),
                patch.object(bot, "scan_market", return_value=("market scan report", recommendations)) as scan,
                patch.object(bot, "send_scan_results", return_value=True) as deliver,
            ):
                self.assertTrue(bot.run_scheduled_market_scan(today))
            scan.assert_called_once()
            deliver.assert_called_once_with("market scan report", recommendations)
            self.assertIn("market_scan_last_attempt_at", bot.watch_schedule)
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)

    def test_scheduler_retries_watchlist_when_scan_returns_false(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        try:
            with (
                patch.object(bot, "save_json", return_value=True),
                patch.object(bot, "run_scheduled_market_scan", return_value=True) as market_scan,
                patch.object(bot, "update_recommendation_prices") as update,
                patch.object(bot, "check_watchlist_alerts", side_effect=[False, True]) as watch,
                patch.object(bot, "send_daily_performance_report", return_value=True) as report,
            ):
                first = bot.run_scheduled_tasks("2026-12-07")
                self.assertFalse(first)
                self.assertNotIn("watchlist_scan_date", bot.watch_schedule)
                self.assertEqual(bot.watch_schedule.get("recommendation_update_date"), "2026-12-07")
                self.assertEqual(bot.watch_schedule.get("daily_report_date"), "2026-12-07")

                second = bot.run_scheduled_tasks("2026-12-07")
                self.assertTrue(second)

            market_scan.assert_called_once_with("2026-12-07")
            update.assert_called_once()
            self.assertEqual(watch.call_count, 2)
            report.assert_called_once()
            self.assertEqual(bot.watch_schedule.get("watchlist_scan_date"), "2026-12-07")
            self.assertEqual(bot.watch_schedule.get("last_run_date"), "2026-12-07")
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)

    def test_watchlist_scan_retries_when_alert_delivery_fails(self):
        class AvailableScanLock:
            def acquire(self, blocking=False):
                return True

            def release(self):
                return None

        eligible = {
            "symbol": "AAPL", "price": 100.0, "signal": "STRONG BUY",
            "entry_allowed": True, "score": 90, "rsi": 60.0,
            "volume_ratio": 1.5, "rsi_label": "READY",
        }
        with (
            patch.object(bot, "scan_lock", AvailableScanLock()),
            patch.object(bot, "watchlists", {"chat-1": ["AAPL"]}),
            patch.object(bot, "watch_alert_state", {}),
            patch.object(bot, "analyze_stock", return_value=eligible),
            patch.object(bot, "check_sharia", return_value="HALAL"),
            patch.object(bot, "send_recommendation_card", return_value=False),
            patch.object(bot, "save_json") as save,
        ):
            self.assertFalse(bot.check_watchlist_alerts())
            self.assertNotIn("chat-1:AAPL", bot.watch_alert_state)
            save.assert_not_called()

    def test_recommendation_updater_reports_partial_symbol_failure(self):
        record = {
            "id": "failed-update", "symbol": "AAPL", "status": "ACTIVE",
            "entry_price": 100.0, "target_price": 110.0, "stop_price": 95.0,
            "created_at": "2026-12-01T15:00:00+00:00",
        }
        with (
            patch.object(bot, "load_recommendations", return_value=[record]),
            patch.object(bot, "download_history", side_effect=RuntimeError("provider unavailable")),
            patch.object(bot, "sync_virtual_positions"),
        ):
            self.assertIs(bot.update_recommendation_prices(), False)

    def test_watchlist_scan_fails_when_alert_state_persistence_fails(self):
        class AvailableScanLock:
            def acquire(self, blocking=False):
                return True

            def release(self):
                return None

        with (
            patch.object(bot, "scan_lock", AvailableScanLock()),
            patch.object(bot, "watchlists", {}),
            patch.object(bot, "save_json", return_value=False),
        ):
            self.assertFalse(bot.check_watchlist_alerts())

    def test_daily_report_does_not_resend_to_chat_already_recorded(self):
        original_schedule = bot.watch_schedule.copy()
        original_chats = list(bot.chat_ids)
        bot.watch_schedule.clear()
        bot.chat_ids[:] = ["chat-1"]
        try:
            with (
                patch.object(bot, "load_recommendations", return_value=[]),
                patch.object(bot, "get_recommendation_summary", return_value={
                    "total": 0, "active": 0, "target_hit": 0,
                    "stop_hit": 0, "expired": 0, "ambiguous": 0,
                    "success_rate": 0.0,
                }),
                patch.object(bot, "create_swing_daily_report_image", return_value=None),
                patch.object(bot, "send_message", return_value={"ok": True}) as send,
                patch.object(bot, "save_json", return_value=True),
            ):
                self.assertTrue(bot.send_daily_performance_report())
                self.assertTrue(bot.send_daily_performance_report())
            send.assert_called_once()
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original_schedule)
            bot.chat_ids[:] = original_chats

    def test_scheduler_retries_task_after_exception(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        try:
            with (
                patch.object(bot, "save_json", return_value=True),
                patch.object(bot, "run_scheduled_market_scan", return_value=True) as market_scan,
                patch.object(bot, "update_recommendation_prices", side_effect=[RuntimeError("temporary"), 0]) as update,
                patch.object(bot, "check_watchlist_alerts", return_value=True),
                patch.object(bot, "send_daily_performance_report", return_value=True),
            ):
                self.assertFalse(bot.run_scheduled_tasks("2026-12-08"))
                self.assertNotIn("recommendation_update_date", bot.watch_schedule)
                self.assertTrue(bot.run_scheduled_tasks("2026-12-08"))
                self.assertEqual(update.call_count, 2)
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)

    def test_scheduler_does_not_mark_task_complete_when_state_save_fails(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        try:
            with (
                patch.object(bot, "save_json", return_value=False),
                patch.object(bot, "run_scheduled_market_scan", return_value=True),
                patch.object(bot, "update_recommendation_prices", return_value=1),
                patch.object(bot, "check_watchlist_alerts", return_value=False),
                patch.object(bot, "send_daily_performance_report", return_value=False),
            ):
                self.assertFalse(bot.run_scheduled_tasks("2026-12-09"))
                self.assertNotIn("recommendation_update_date", bot.watch_schedule)
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)

    def test_scheduler_skips_tasks_already_completed_for_the_day(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        try:
            with (
                patch.object(bot, "save_json", return_value=True),
                patch.object(bot, "run_scheduled_market_scan", return_value=True) as market_scan,
                patch.object(bot, "update_recommendation_prices", return_value=1) as update,
                patch.object(bot, "check_watchlist_alerts", return_value=True) as watch,
                patch.object(bot, "send_daily_performance_report", return_value=True) as report,
            ):
                self.assertTrue(bot.run_scheduled_tasks("2026-12-10"))
                self.assertTrue(bot.run_scheduled_tasks("2026-12-10"))
            market_scan.assert_called_once_with("2026-12-10")
            update.assert_called_once()
            watch.assert_called_once()
            report.assert_called_once()
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)

    def test_webhook_rejects_requests_when_secret_is_not_configured(self):
        client = bot.app.test_client()
        with patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", ""):
            response = client.post("/webhook", json={"update_id": 1})
        self.assertEqual(response.status_code, 503)

    def test_webhook_rejects_invalid_secret(self):
        client = bot.app.test_client()
        with patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", "expected-secret"):
            response = client.post(
                "/webhook",
                json={"update_id": 1},
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
            )
        self.assertEqual(response.status_code, 403)

    def test_webhook_accepts_valid_secret_and_processes_update(self):
        client = bot.app.test_client()
        update = {"update_id": 1, "message": {"text": "/start"}}
        with (
            patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", "expected-secret"),
            patch.object(bot, "handle_update") as handle,
        ):
            response = client.post(
                "/webhook",
                json=update,
                headers={"X-Telegram-Bot-Api-Secret-Token": "expected-secret"},
            )
        self.assertEqual(response.status_code, 200)
        handle.assert_called_once_with(update)

    def test_webhook_setup_refuses_to_register_without_secret(self):
        with (
            patch.object(bot, "TELEGRAM_TOKEN", "test-token"),
            patch.object(bot, "RENDER_EXTERNAL_URL", "https://example.onrender.com"),
            patch.object(bot, "TELEGRAM_WEBHOOK_SECRET", ""),
            patch.object(bot.requests, "post") as post,
        ):
            bot.setup_webhook()
        post.assert_not_called()


    def test_register_chat_rolls_back_when_neon_persistence_fails(self):
        chats = []
        with (
            patch.object(bot, "chat_ids", chats),
            patch.object(bot, "save_json", return_value=False),
        ):
            self.assertFalse(bot.register_chat("chat-1"))
        self.assertEqual(chats, [])

    def test_admin_addition_rolls_back_when_persistence_fails(self):
        admins = []
        with (
            patch.object(bot, "admin_chat_ids", admins),
            patch.object(bot, "TELEGRAM_OWNER_ID", "owner"),
            patch.object(bot, "save_json", return_value=False),
        ):
            self.assertFalse(bot.add_admin("admin-1"))
        self.assertEqual(admins, [])

    def test_admin_removal_rolls_back_when_persistence_fails(self):
        admins = ["admin-1", "admin-2"]
        with (
            patch.object(bot, "admin_chat_ids", admins),
            patch.object(bot, "TELEGRAM_OWNER_ID", "owner"),
            patch.object(bot, "save_json", return_value=False),
        ):
            self.assertFalse(bot.remove_admin("admin-1"))
        self.assertEqual(admins, ["admin-1", "admin-2"])

    def test_legacy_language_callback_keeps_arabic_without_persisting(self):
        languages = {"chat-1": "en"}
        callback = {
            "id": "language-test",
            "message": {"chat": {"id": "chat-1"}},
            "data": "lang:en",
        }
        with (
            patch.object(bot, "user_languages", languages),
            patch.object(bot, "save_json") as save,
            patch.object(bot, "answer_callback") as answer,
            patch.object(bot, "show_main_menu") as menu,
        ):
            bot.handle_callback(callback)
        self.assertEqual(languages, {"chat-1": "en"})
        save.assert_not_called()
        answer.assert_called_once_with(
            "language-test", "تم إلغاء تغيير اللغة؛ الواجهة بالعربية."
        )
        menu.assert_called_once_with("chat-1")

    def test_daily_report_does_not_mark_delivered_when_only_photo_succeeds(self):
        original_schedule = bot.watch_schedule.copy()
        original_chats = list(bot.chat_ids)
        bot.watch_schedule.clear()
        bot.chat_ids[:] = ["chat-1"]
        fixed_now = pd.Timestamp("2026-12-07 18:00", tz=bot.NY).to_pydatetime()
        try:
            with (
                patch.object(bot, "datetime") as clock,
                patch.object(bot, "load_recommendations", return_value=[]),
                patch.object(bot, "get_recommendation_summary", return_value={
                    "total": 0, "active": 0, "target_hit": 0,
                    "stop_hit": 0, "expired": 0, "ambiguous": 0,
                    "success_rate": 0.0,
                }),
                patch.object(bot, "create_swing_daily_report_image", return_value=object()),
                patch.object(bot, "send_telegram_photo", return_value=True),
                patch.object(bot, "send_message", return_value={"ok": False}),
                patch.object(bot, "save_json", return_value=True) as save,
            ):
                clock.now.return_value = fixed_now
                self.assertFalse(bot.send_daily_performance_report())
            self.assertNotIn("daily_report_delivery", bot.watch_schedule)
            save.assert_not_called()
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original_schedule)
            bot.chat_ids[:] = original_chats

    def test_daily_report_marks_delivered_when_text_succeeds_even_if_photo_fails(self):
        original_schedule = bot.watch_schedule.copy()
        original_chats = list(bot.chat_ids)
        bot.watch_schedule.clear()
        bot.chat_ids[:] = ["chat-1"]
        fixed_now = pd.Timestamp("2026-12-07 18:00", tz=bot.NY).to_pydatetime()
        try:
            with (
                patch.object(bot, "datetime") as clock,
                patch.object(bot, "load_recommendations", return_value=[]),
                patch.object(bot, "get_recommendation_summary", return_value={
                    "total": 0, "active": 0, "target_hit": 0,
                    "stop_hit": 0, "expired": 0, "ambiguous": 0,
                    "success_rate": 0.0,
                }),
                patch.object(bot, "create_swing_daily_report_image", return_value=object()),
                patch.object(bot, "send_telegram_photo", return_value=False),
                patch.object(bot, "send_message", return_value={"ok": True}),
                patch.object(bot, "save_json", return_value=True) as save,
            ):
                clock.now.return_value = fixed_now
                self.assertTrue(bot.send_daily_performance_report())
            self.assertEqual(
                bot.watch_schedule["daily_report_delivery"]["2026-12-07"],
                ["chat-1"],
            )
            save.assert_called_once()
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original_schedule)
            bot.chat_ids[:] = original_chats



    def test_stock_analysis_request_is_not_claimed_when_neon_save_fails(self):
        pending = {}
        with (
            patch.object(bot, "pending_analysis", pending),
            patch.object(bot, "save_json", return_value=False),
            patch.object(bot, "send_message") as send,
        ):
            self.assertFalse(bot.request_stock_analysis("chat-1"))
        self.assertEqual(pending, {})
        self.assertIn("تعذر حفظ طلب التحليل", send.call_args.args[1])

    def test_pending_analysis_is_restored_when_clear_cannot_be_persisted(self):
        pending = {"12345": True}
        with (
            patch.object(bot, "pending_analysis", pending),
            patch.object(bot, "save_json", return_value=False),
            patch.object(bot, "send_message") as send,
            patch.object(bot, "send_individual_analysis") as analyze,
        ):
            bot.handle_update({
                "message": {"chat": {"id": 12345}, "text": "AAPL"}
            })
        self.assertEqual(pending, {"12345": True})
        self.assertIn("تعذر حفظ حالة الطلب", send.call_args.args[1])
        analyze.assert_not_called()



    def test_nyse_calendar_handles_early_close_and_holidays(self):
        bot._NYSE_SESSION_CACHE.clear()
        try:
            early_close = bot.get_nyse_market_session("2026-11-27")
            thanksgiving = bot.get_nyse_market_session("2026-11-26")
            self.assertIsNotNone(early_close)
            self.assertEqual(early_close["open"].strftime("%H:%M"), "09:30")
            self.assertEqual(early_close["close"].strftime("%H:%M"), "13:00")
            self.assertIsNone(thanksgiving)
        finally:
            bot._NYSE_SESSION_CACHE.clear()

    def test_scheduler_uses_relative_session_offsets(self):
        import inspect
        source = inspect.getsource(bot.scheduler_loop)
        self.assertIn("get_nyse_market_session", source)
        self.assertIn("timedelta(minutes=30)", source)
        self.assertIn("timedelta(minutes=15)", source)
        self.assertIn("market_close", source)
        self.assertNotIn("WATCH_SCAN_HOUR", source)
        self.assertNotIn("MARKET_SCAN_HOUR", source)

    def test_after_close_maintenance_does_not_repeat_market_scan(self):
        original = bot.watch_schedule.copy()
        bot.watch_schedule.clear()
        try:
            with (
                patch.object(bot, "save_json", return_value=True),
                patch.object(bot, "run_scheduled_market_scan") as market_scan,
                patch.object(bot, "update_recommendation_prices", return_value=1),
                patch.object(bot, "check_watchlist_alerts", return_value=True),
                patch.object(bot, "send_daily_performance_report", return_value=True),
            ):
                self.assertTrue(bot.run_scheduled_tasks("2026-12-10", include_market_scan=False))
            market_scan.assert_not_called()
        finally:
            bot.watch_schedule.clear()
            bot.watch_schedule.update(original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
