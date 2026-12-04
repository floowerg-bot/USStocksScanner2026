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
