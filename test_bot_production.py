import os
import unittest
from unittest.mock import patch

import pandas as pd

os.environ["DISABLE_STARTUP_FOR_TESTS"] = "1"
import bot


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
        saved = []
        with (
            patch.object(bot, "load_recommendations", return_value=[]),
            patch.object(bot, "save_recommendation", side_effect=lambda record: saved.append(record)),
        ):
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
        self.assertEqual(len(saved), 1)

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

    def test_production_lifecycle_marks_target_hit(self):
        self._run_production_outcome(111.0, 99.0, "TARGET_HIT")

    def test_production_lifecycle_marks_stop_hit(self):
        self._run_production_outcome(103.0, 94.0, "STOP_HIT")

    def test_production_lifecycle_marks_same_day_double_touch_ambiguous(self):
        self._run_production_outcome(111.0, 94.0, "AMBIGUOUS")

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
