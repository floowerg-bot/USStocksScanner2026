import unittest
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import intraday_diagnostics as diagnostics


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


class IntradayDiagnosticsTests(unittest.TestCase):
    def test_persists_every_symbol_including_rejected_symbols(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        scan_time = datetime(2026, 12, 18, 10, 0, tzinfo=ZoneInfo("America/New_York"))
        result = {
            "timestamp": "2026-12-18T10:00:00-05:00",
            "results": [
                {"symbol": "NVDA", "status": "BLOCKED", "signal": "WAIT",
                 "reason": "STALE_1M", "data_quality": {"1Min": {"valid": False}}},
                {"symbol": "AAPL", "status": "ANALYZED", "signal": "BUY",
                 "score": 82, "history_quality": {"5Min": {"valid": True}}},
            ],
        }
        with patch.object(diagnostics.state, "_connect", return_value=connection), \
             patch.object(diagnostics.state, "_account_scope", return_value="test_scope"):
            saved = diagnostics.persist_intraday_scan_diagnostics(
                result, source="test", scanned_at=scan_time
            )

        self.assertTrue(saved["success"])
        self.assertEqual(saved["saved"], 2)
        self.assertEqual(saved["errors"], 0)
        self.assertEqual(len(cursor.calls), 2)
        self.assertEqual(cursor.calls[0][1][5], "NVDA")
        self.assertEqual(cursor.calls[1][1][5], "AAPL")
        self.assertIn("ON CONFLICT", cursor.calls[0][0])

    def test_empty_scan_persists_zero_rows(self):
        result = diagnostics.persist_intraday_scan_diagnostics(
            {"results": []},
            scanned_at=datetime(2026, 12, 18, 10, 0, tzinfo=ZoneInfo("America/New_York")),
        )
        self.assertEqual(result["saved"], 0)


if __name__ == "__main__":
    unittest.main()
