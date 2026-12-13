import unittest
from datetime import datetime, timedelta, timezone

from swing_closeout import completed_bar_close, alert_event_key, INTERVAL


class CompletedBarTests(unittest.TestCase):
    def test_bar_is_not_complete_before_close(self):
        opened = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)
        now = opened + timedelta(minutes=4, seconds=59)
        self.assertIsNone(completed_bar_close(opened, now))

    def test_bar_completes_at_exact_close(self):
        opened = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)
        self.assertEqual(completed_bar_close(opened, opened + INTERVAL), opened + INTERVAL)

    def test_naive_timestamps_rejected(self):
        with self.assertRaises(ValueError):
            completed_bar_close(datetime(2026, 12, 14, 14, 30),
                                datetime(2026, 12, 14, 14, 35, tzinfo=timezone.utc))

    def test_timezone_equivalence_produces_same_event_key(self):
        opened = datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc)
        close = opened + INTERVAL
        same_close = close.astimezone(timezone(timedelta(hours=-5)))
        self.assertEqual(alert_event_key("r-1", "aapl", "STOP", close),
                         alert_event_key("r-1", "AAPL", "STOP", same_close))

    def test_different_event_or_bar_has_different_key(self):
        close = datetime(2026, 12, 14, 14, 35, tzinfo=timezone.utc)
        self.assertNotEqual(alert_event_key("r-1", "AAPL", "STOP", close),
                            alert_event_key("r-1", "AAPL", "TARGET", close))
        self.assertNotEqual(alert_event_key("r-1", "AAPL", "STOP", close),
                            alert_event_key("r-1", "AAPL", "STOP", close + INTERVAL))

    def test_invalid_event_type_rejected(self):
        with self.assertRaises(ValueError):
            alert_event_key("r-1", "AAPL", "WATCH", datetime.now(timezone.utc))


if __name__ == "__main__":
    unittest.main()
