import unittest
from collections import UserDict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from intraday_odr import (
    _odr_backtest_record,
    _odr_row_to_dict,
    _odr_signal_start,
    _odr_monitor_start,
    _previous_odr_status,
)


class ODRSignalTimestampTests(unittest.TestCase):
    def test_parses_iso_timestamp_string(self):
        self.assertEqual(
            _odr_signal_start("2026-12-08T14:10:00-05:00"),
            pd.Timestamp("2026-12-08T19:11:00Z"),
        )

    def test_accepts_aware_datetime(self):
        signal_at = datetime(2026, 12, 8, 19, 10, tzinfo=timezone.utc)
        self.assertEqual(
            _odr_signal_start(signal_at),
            pd.Timestamp("2026-12-08T19:11:00Z"),
        )

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            _odr_signal_start(datetime(2026, 12, 8, 19, 10))

    def test_monitor_waits_until_next_bar_window_opens(self):
        signal_at = datetime(2026, 12, 14, 9, 50, tzinfo=ZoneInfo("America/New_York"))
        now = datetime(2026, 12, 14, 9, 50, 37, tzinfo=ZoneInfo("America/New_York"))
        self.assertIsNone(_odr_monitor_start(signal_at, now))

    def test_monitor_returns_start_after_window_opens(self):
        signal_at = datetime(2026, 12, 14, 9, 50, tzinfo=ZoneInfo("America/New_York"))
        now = datetime(2026, 12, 14, 9, 51, 1, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(
            _odr_monitor_start(signal_at, now),
            pd.Timestamp("2026-12-14T14:51:00Z"),
        )


class ODRDatabaseRowMappingTests(unittest.TestCase):
    def test_previous_status_reads_mapping_subclass(self):
        self.assertEqual(_previous_odr_status(UserDict({"status": "WATCH"})), "WATCH")

    def test_previous_status_reads_tuple(self):
        self.assertEqual(_previous_odr_status(("CONFIRMED",)), "CONFIRMED")

    def test_previous_status_handles_missing_row(self):
        self.assertIsNone(_previous_odr_status(None))

    def test_row_to_dict_preserves_mapping_keys(self):
        row = UserDict({"symbol": "AAPL", "status": "WATCH"})
        self.assertEqual(_odr_row_to_dict(row, ("symbol", "status")), {"symbol": "AAPL", "status": "WATCH"})

    def test_row_to_dict_maps_tuple_positions(self):
        self.assertEqual(_odr_row_to_dict(("AAPL", "WATCH"), ("symbol", "status")), {"symbol": "AAPL", "status": "WATCH"})

    def test_outcome_row_mapping_keeps_timestamp_value(self):
        signal_at = datetime(2026, 12, 8, 19, 10, tzinfo=timezone.utc)
        columns = ("symbol", "entry_price", "target_price", "stop_loss", "signal_at", "highest_price", "lowest_price")
        row = UserDict({"symbol": "AAPL", "entry_price": 100, "target_price": 110, "stop_loss": 95, "signal_at": signal_at, "highest_price": 101, "lowest_price": 99})
        normalized = _odr_row_to_dict(row, columns)
        self.assertEqual(normalized["signal_at"], signal_at)
        self.assertEqual(_odr_signal_start(normalized["signal_at"]), pd.Timestamp("2026-12-08T19:11:00Z"))

    def test_backtest_record_reads_mapping_subclass(self):
        row = UserDict({"status": "DONE", "coverage": {"bars": 10}, "result": {"trades": 2}, "updated_at": "now"})
        self.assertEqual(_odr_backtest_record(row), {"status": "DONE", "coverage": {"bars": 10}, "result": {"trades": 2}, "updated_at": "now"})

    def test_backtest_record_reads_tuple(self):
        self.assertEqual(_odr_backtest_record(("DONE", {"bars": 10}, {"trades": 2}, "now"))["status"], "DONE")

    def test_backtest_record_handles_missing_row(self):
        self.assertIsNone(_odr_backtest_record(None))


if __name__ == "__main__":
    unittest.main()
