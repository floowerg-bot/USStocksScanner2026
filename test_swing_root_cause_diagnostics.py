import os
import unittest
from unittest.mock import patch

os.environ["DISABLE_STARTUP_FOR_TESTS"] = "1"
import bot


class FakeCursor:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def executemany(self, query, rows):
        self.db.rows.extend(rows)


class FakeConnection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def cursor(self):
        return FakeCursor(self.db)


class FakeDB:
    def __init__(self):
        self.rows = []

    def connect(self):
        return FakeConnection(self)


class SwingRootCauseDiagnosticsTests(unittest.TestCase):
    def test_persists_one_root_cause_for_each_universe_symbol(self):
        db = FakeDB()
        universe = {
            "AAPL": ["NASDAQ-100"],
            "BAD": ["NASDAQ-100"],
            "MSFT": ["DOW JONES"],
            "NVDA": ["NASDAQ-100"],
        }
        failures = {"BAD": "INSUFFICIENT_HISTORY_9_BARS_MIN_15"}
        analyses = {
            "AAPL": {
                "signal": "STRONG BUY",
                "entry_allowed": False,
                "entry_block_reason": "STALE_QUOTE",
                "sharia": "HALAL",
                "score": 81,
                "rsi": 61.0,
            },
            "MSFT": {
                "signal": "STRONG BUY",
                "entry_allowed": True,
                "entry_from_record": True,
                "sharia": "HALAL",
                "recommendation_id": "rec-msft",
            },
            "NVDA": {
                "signal": "STRONG BUY",
                "entry_allowed": True,
                "sharia": "UNKNOWN",
            },
        }

        with patch.object(bot, "db_connect", side_effect=db.connect):
            saved = bot.persist_scan_diagnostics("scan-1", universe, analyses, failures)

        self.assertEqual(saved, 4)
        self.assertEqual(len(db.rows), 4)
        rows = {row[1]: row for row in db.rows}
        self.assertEqual(rows["BAD"][2], "INSUFFICIENT_HISTORY_9_BARS_MIN_15")
        self.assertEqual(rows["BAD"][4].obj["analysis_failure_reason"], "INSUFFICIENT_HISTORY_9_BARS_MIN_15")
        self.assertEqual(rows["AAPL"][2], "STALE_QUOTE")
        self.assertEqual(rows["AAPL"][3], "ENTRY_VALIDATION")
        self.assertEqual(rows["MSFT"][2], "RECOMMENDATION_PERSISTED")
        self.assertEqual(rows["NVDA"][2], "SHARIA_UNKNOWN")

    def test_diagnostics_failure_does_not_raise_or_change_scan_flow(self):
        with patch.object(bot, "db_connect", side_effect=RuntimeError("db offline")):
            saved = bot.persist_scan_diagnostics(
                "scan-2", {"AAPL": ["NASDAQ-100"]}, {}
            )
        self.assertEqual(saved, 0)


if __name__ == "__main__":
    unittest.main()
