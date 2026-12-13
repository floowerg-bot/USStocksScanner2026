import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from swing_closeout_monitor import (
    classify_bar,
    completed_regular_session_bars,
)


class SwingCloseoutMonitorTests(unittest.TestCase):
    def test_excludes_forming_bar(self):
        idx = pd.DatetimeIndex([
            pd.Timestamp("2026-12-14 14:30:00", tz="UTC"),
            pd.Timestamp("2026-12-14 14:35:00", tz="UTC"),
        ])
        frame = pd.DataFrame(
            {"High": [101, 102], "Low": [99, 100], "Close": [100, 101]},
            index=idx,
        )
        # NY 09:37 means 09:30 bar closed, 09:35 bar still forming.
        bars = completed_regular_session_bars(
            frame, datetime(2026, 12, 14, 14, 37, tzinfo=timezone.utc)
        )
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0][0], datetime(2026, 12, 14, 14, 30, tzinfo=timezone.utc))

    def test_excludes_premarket_and_after_hours(self):
        idx = pd.DatetimeIndex([
            pd.Timestamp("2026-12-14 14:25:00", tz="UTC"),
            pd.Timestamp("2026-12-14 20:00:00", tz="UTC"),
        ])
        frame = pd.DataFrame(
            {"High": [101, 102], "Low": [99, 100], "Close": [100, 101]},
            index=idx,
        )
        bars = completed_regular_session_bars(
            frame, datetime(2026, 12, 14, 21, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(bars, [])

    def test_rejects_naive_bar_timestamp(self):
        frame = pd.DataFrame(
            {"High": [101], "Low": [99], "Close": [100]},
            index=pd.DatetimeIndex(["2026-12-14 14:30:00"]),
        )
        with self.assertRaises(ValueError):
            completed_regular_session_bars(
                frame, datetime(2026, 12, 14, 14, 40, tzinfo=timezone.utc)
            )

    def test_same_bar_touch_is_ambiguous(self):
        row = {"High": 106, "Low": 94}
        self.assertEqual(classify_bar(row, target=105, stop=95), "AMBIGUOUS")

    def test_target_and_stop_are_distinct(self):
        self.assertEqual(classify_bar({"High": 106, "Low": 99}, 105, 95), "TARGET")
        self.assertEqual(classify_bar({"High": 101, "Low": 94}, 105, 95), "STOP")
        self.assertIsNone(classify_bar({"High": 103, "Low": 97}, 105, 95))


if __name__ == "__main__":
    unittest.main()
