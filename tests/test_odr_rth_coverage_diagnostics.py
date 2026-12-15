import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

import intraday_odr


class OdrRthCoverageDiagnosticsTests(unittest.TestCase):
    def test_diagnostics_count_only_rth_bars(self):
        ny = ZoneInfo("America/New_York")
        stamps = pd.DatetimeIndex([
            datetime(2026, 12, 9, 8, 0, tzinfo=ny),
            datetime(2026, 12, 9, 9, 30, tzinfo=ny),
            datetime(2026, 12, 9, 9, 31, tzinfo=ny),
            datetime(2026, 12, 9, 16, 0, tzinfo=ny),
        ]).tz_convert("UTC")
        frame = pd.DataFrame(
            {
                "Open": [100.0, 101.0, 101.5, 102.0],
                "High": [100.5, 101.5, 102.0, 102.5],
                "Low": [99.5, 100.5, 101.0, 101.5],
                "Close": [100.0, 101.2, 101.8, 102.0],
                "Volume": [10, 20, 30, 40],
            },
            index=stamps,
        )
        raw_diag = {
            "symbol": "TEST",
            "feed": "sip",
            "pages": 1,
            "bars": 4,
            "first_bar": stamps[0].isoformat(),
            "last_bar": stamps[-1].isoformat(),
        }
        with patch.object(intraday_odr, "fetch_alpaca_bars", return_value=(frame, raw_diag)):
            filtered, diag = intraday_odr.fetch_alpaca_1m_history(
                "TEST",
                now=datetime(2026, 12, 9, 16, 30, tzinfo=ny),
                days=183,
                feed="sip",
            )

        self.assertEqual(len(filtered), 2)
        self.assertEqual(diag["bars"], 2)
        self.assertEqual(diag["first_bar"], stamps[1].isoformat())
        self.assertEqual(diag["last_bar"], stamps[2].isoformat())
        self.assertEqual(diag["sessions_found"], 1)
        self.assertFalse(diag["coverage_complete"])


if __name__ == "__main__":
    unittest.main()
