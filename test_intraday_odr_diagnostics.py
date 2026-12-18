import unittest
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import intraday_odr_diagnostics as diagnostics


class FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))


class FakeConnection:
    def __init__(self, cursor):
        self.cursor_value = cursor

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    @contextmanager
    def cursor(self):
        yield self.cursor_value


class ODRDiagnosticsTests(unittest.TestCase):
    def test_persists_no_setup_and_scan_errors(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        scan_time = datetime(2026, 12, 18, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        result = {
            "results": [
                {"symbol": "NVDA", "status": "NO_SETUP",
                 "reason": "Opening dip below 0.35%", "data_bars": 12,
                 "failed_conditions": ["opening_dip"]},
            ],
            "errors": [{"symbol": "AAPL", "error": "ALPACA_TIMEOUT"}],
        }
        with patch.object(diagnostics.state, "_connect", return_value=connection), \
             patch.object(diagnostics.state, "_account_scope", return_value="test_scope"):
            saved = diagnostics.persist_odr_scan_diagnostics(result, scanned_at=scan_time)

        self.assertTrue(saved["success"])
        self.assertEqual(saved["saved"], 2)
        self.assertEqual(len(cursor.calls), 2)
        self.assertEqual(cursor.calls[0][1][4], "NVDA")
        self.assertEqual(cursor.calls[0][1][5], "NO_SETUP")
        self.assertEqual(cursor.calls[1][1][4], "AAPL")
        self.assertEqual(cursor.calls[1][1][5], "SCAN_ERROR")

    def test_empty_scan_persists_zero_rows(self):
        result = diagnostics.persist_odr_scan_diagnostics(
            {"results": [], "errors": []},
            scanned_at=datetime(2026, 12, 18, 10, 0, tzinfo=ZoneInfo("America/New_York")),
        )
        self.assertEqual(result["saved"], 0)


if __name__ == "__main__":
    unittest.main()
