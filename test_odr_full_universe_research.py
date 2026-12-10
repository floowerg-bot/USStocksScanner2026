"""Unit tests for resumable full-universe ODR research checkpoints."""
import os
import tempfile
import unittest
from unittest.mock import patch

import requests

_original_get = requests.get
from tools import odr_full_universe_structural_research as research
# Importing the research runner installs its process-wide request throttle.
# Restore requests.get so importing this module cannot affect unrelated tests.
requests.get = _original_get


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.start = "2026-06-10T00:00:00+00:00"
        self.end = "2026-12-10T00:00:00+00:00"
        self.item = {
            "coverage": {"symbol": "AAPL", "coverage_complete": True, "bars": 30000},
            "baseline_trades": [{"symbol": "AAPL", "session_date": "2026-12-09"}],
            "structural_trades": [],
        }

    def test_checkpoint_round_trip(self):
        with patch.dict(os.environ, {"GITHUB_SHA": "test-commit"}):
            research._write_checkpoint(
                self.temp.name, "AAPL", self.item, self._ts(self.start), self._ts(self.end)
            )
            loaded = research._load_checkpoint(
                self.temp.name, "AAPL", self._ts(self.start), self._ts(self.end)
            )
        self.assertEqual(loaded, self.item)

    def test_checkpoint_rejects_different_commit(self):
        research._write_checkpoint(
            self.temp.name, "AAPL", self.item, self._ts(self.start), self._ts(self.end)
        )
        with patch.dict(os.environ, {"GITHUB_SHA": "different-commit"}):
            loaded = research._load_checkpoint(
                self.temp.name, "AAPL", self._ts(self.start), self._ts(self.end)
            )
        self.assertIsNone(loaded)

    def test_checkpoint_accepts_compatible_legacy_logic_commit(self):
        legacy_sha = "ca9ab91d195116e9ec6259baa3f0fe810d770ea7"
        with patch.dict(os.environ, {"GITHUB_SHA": legacy_sha}):
            research._write_checkpoint(
                self.temp.name, "AAPL", self.item, self._ts(self.start), self._ts(self.end)
            )
        with patch.dict(os.environ, {"GITHUB_SHA": "new-workflow-only-commit"}):
            loaded = research._load_checkpoint(
                self.temp.name, "AAPL", self._ts(self.start), self._ts(self.end)
            )
        self.assertEqual(loaded, self.item)

    def test_checkpoint_rejects_different_window(self):
        research._write_checkpoint(
            self.temp.name, "AAPL", self.item, self._ts(self.start), self._ts(self.end)
        )
        loaded = research._load_checkpoint(
            self.temp.name, "AAPL", self._ts(self.start), self._ts("2026-12-11T00:00:00+00:00")
        )
        self.assertIsNone(loaded)

    @staticmethod
    def _ts(value):
        import pandas as pd
        return pd.Timestamp(value)


if __name__ == "__main__":
    unittest.main()
