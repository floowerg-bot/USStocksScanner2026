import unittest
from datetime import datetime, timezone, timedelta

from swing_intraday_monitor import evaluate_intraday_bars, evaluate_intraday_bars_with_change


class IntradayLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.created = datetime(2026, 12, 14, 14, 0, tzinfo=timezone.utc)
        self.now = self.created + timedelta(minutes=30)
        self.record = {
            "status": "ACTIVE",
            "created_at": self.created.isoformat(),
            "entry_price": 100.0,
            "target_price": 110.0,
            "stop_price": 95.0,
            "highest_price": 100.0,
            "lowest_price": 100.0,
        }

    def bar(self, minute, high, low, close):
        return (self.created + timedelta(minutes=minute), high, low, close)

    def test_target_hit(self):
        result, event = evaluate_intraday_bars(
            self.record.copy(), [self.bar(5, 110.2, 108.0, 109.8)], self.now
        )
        self.assertEqual(event, "TARGET_HIT")
        self.assertEqual(result["status"], "TARGET_HIT")
        self.assertEqual(result["result_price"], 110.0)

    def test_stop_hit(self):
        result, event = evaluate_intraday_bars(
            self.record.copy(), [self.bar(5, 99.0, 94.8, 95.1)], self.now
        )
        self.assertEqual(event, "STOP_HIT")
        self.assertEqual(result["status"], "STOP_HIT")
        self.assertEqual(result["result_price"], 95.0)

    def test_same_minute_target_and_stop_is_ambiguous(self):
        result, event = evaluate_intraday_bars(
            self.record.copy(), [self.bar(5, 111.0, 94.0, 102.0)], self.now
        )
        self.assertEqual(event, "AMBIGUOUS")
        self.assertEqual(result["result"], "AMBIGUOUS")

    def test_old_and_already_processed_bars_are_ignored(self):
        record = self.record.copy()
        record["last_intraday_bar_at"] = self.bar(5, 101, 99, 100)[0].isoformat()
        result, event = evaluate_intraday_bars(
            record, [self.bar(4, 111, 99, 110), self.bar(5, 111, 99, 110)], self.now
        )
        self.assertIsNone(event)
        self.assertEqual(result["status"], "ACTIVE")

    def test_watermark_change_is_detected_after_in_place_mutation(self):
        record = self.record.copy()
        bar = self.bar(5, 102.0, 99.0, 101.0)

        updated, event, watermark_changed = evaluate_intraday_bars_with_change(
            record, [bar], self.now
        )

        self.assertIsNone(event)
        self.assertTrue(watermark_changed)
        self.assertEqual(updated["last_intraday_bar_at"], bar[0].isoformat())

    def test_replayed_bar_does_not_report_a_watermark_change(self):
        record = self.record.copy()
        bar = self.bar(5, 102.0, 99.0, 101.0)
        record["last_intraday_bar_at"] = bar[0].isoformat()

        updated, event, watermark_changed = evaluate_intraday_bars_with_change(
            record, [bar], self.now
        )

        self.assertIsNone(event)
        self.assertFalse(watermark_changed)
        self.assertEqual(updated["last_intraday_bar_at"], bar[0].isoformat())

    def test_invalid_levels_fail_closed(self):
        record = self.record.copy()
        record["stop_price"] = 0
        with self.assertRaises(ValueError):
            evaluate_intraday_bars(record, [self.bar(5, 101, 99, 100)], self.now)


if __name__ == "__main__":
    unittest.main()
