
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd
import recommendations as rec


class RecommendationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_file = os.path.join(
            self.temp_dir.name, "test_recommendations.json"
        )

        rec.RECOMMENDATIONS_FILE = self.test_file
        rec.RECOMMENDATION_LOCK = rec.threading.RLock()

        self.fixed_now = datetime(
            2025, 1, 2, 15, 0, tzinfo=timezone.utc
        )

        self.now_patch = patch.object(
            rec, "_now", return_value=self.fixed_now
        )
        self.now_patch.start()

        self.item = {
            "symbol": "TEST",
            "price": 100,
            "signal": "STRONG BUY",
            "sharia": "HALAL",
            "score": 90,
            "markets": ["Nasdaq"],
        }

    def tearDown(self):
        self.now_patch.stop()
        self.temp_dir.cleanup()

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

    def run_update(self, data):
        with patch.object(
            rec.yf,
            "download",
            return_value=data,
        ):
            return rec.update_recommendation_prices()

    def get_record(self):
        records = rec.load_recommendations()
        return next(iter(records.values()))

    def test_create_recommendation(self):
        record = self.create()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertEqual(record["entry"], 100)
        self.assertEqual(record["target"], 110)
        self.assertEqual(record["stop"], 95)
        self.assertEqual(record["valid_trading_days"], 6)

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
        self.assertEqual(result, "NOT_QUALIFIED")

    def test_target_hit(self):
        self.create()

        data = self.history([
            [105, 99, 102],    # Creation day: ignored
            [111, 99, 108],    # Target reached
        ])

        self.run_update(data)
        record = self.get_record()

        self.assertEqual(record["status"], "TP HIT")
        self.assertEqual(record["exit_price"], 110)
        self.assertEqual(record["exit_reason"], "TARGET")

    def test_stop_hit(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [103, 94, 96],
        ])

        self.run_update(data)
        record = self.get_record()

        self.assertEqual(record["status"], "SL HIT")
        self.assertEqual(record["exit_price"], 95)
        self.assertEqual(record["exit_reason"], "STOP")

    def test_ambiguous_same_candle(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [112, 94, 100],
        ])

        self.run_update(data)
        record = self.get_record()

        self.assertEqual(record["status"], "AMBIGUOUS")
        self.assertTrue(record["ambiguous_exit"])
        self.assertIsNone(record["exit_price"])

    def test_creation_day_is_not_counted(self):
        self.create()

        data = self.history([
            [120, 80, 100],  # Creation day: ignored
            [105, 99, 102],
        ])

        self.run_update(data)
        record = self.get_record()

        self.assertEqual(record["status"], "ACTIVE")
        self.assertEqual(record["trading_days_elapsed"], 1)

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

        self.run_update(data)
        record = self.get_record()

        self.assertEqual(record["status"], "EXPIRED")
        self.assertEqual(record["trading_days_elapsed"], 6)
        self.assertEqual(
            record["exit_reason"], "VALIDITY_EXPIRED"
        )

    def test_repeated_update_does_not_double_count(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [105, 99, 103],
        ])

        self.run_update(data)
        first = self.get_record()["trading_days_elapsed"]

        self.run_update(data)
        second = self.get_record()["trading_days_elapsed"]

        self.assertEqual(first, 1)
        self.assertEqual(second, 1)

    def test_ambiguous_not_in_success_rate(self):
        self.create()

        data = self.history([
            [105, 99, 102],
            [112, 94, 100],
        ])

        self.run_update(data)
        summary = rec.get_recommendation_summary()

        self.assertEqual(summary["ambiguous"], 1)
        self.assertEqual(summary["target_hit"], 0)
        self.assertEqual(summary["stop_hit"], 0)
        self.assertIsNone(summary["success_rate"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
