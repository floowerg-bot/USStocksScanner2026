import unittest
from datetime import datetime, timezone

import pandas as pd

from intraday_odr import _odr_signal_start


class ODRSignalTimestampTests(unittest.TestCase):
    def test_parses_iso_timestamp_string(self):
        result = _odr_signal_start("2026-12-08T14:10:00-05:00")
        self.assertEqual(result, pd.Timestamp("2026-12-08T19:11:00Z"))

    def test_accepts_aware_datetime(self):
        signal_at = datetime(2026, 12, 8, 19, 10, tzinfo=timezone.utc)
        self.assertEqual(_odr_signal_start(signal_at), pd.Timestamp("2026-12-08T19:11:00Z"))

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            _odr_signal_start(datetime(2026, 12, 8, 19, 10))


if __name__ == "__main__":
    unittest.main()
