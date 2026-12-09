import unittest
import pandas as pd

from odr_structural_targets import select_structural_target


class StructuralTargetTests(unittest.TestCase):
    def _bars(self, highs):
        idx = pd.date_range("2026-06-01 14:00:00", periods=len(highs), freq="15min", tz="UTC")
        return pd.DataFrame({"high": highs, "low": [h-1 for h in highs],
                             "open": [h-0.5 for h in highs], "close": [h-0.2 for h in highs]}, index=idx)

    def test_uses_nearest_confirmed_pivot_above_entry(self):
        bars = self._bars([100, 101, 104, 102, 103, 101, 106, 103, 102, 100])
        # Signal after all bars complete; nearest confirmed pivot above 100 is 104.
        result = select_structural_target(bars, "2026-06-01T16:45:00Z", 100, 97, min_rr=1.0)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["target"], 103.8)
        self.assertEqual(result["source"], "confirmed_15m_resistance_zone")

    def test_does_not_use_incomplete_future_bar(self):
        bars = self._bars([101, 104, 102, 103, 101, 120, 119, 118])
        result = select_structural_target(bars, "2026-06-01T15:30:00Z", 100, 97, min_rr=1.0)
        self.assertNotEqual(result.get("target"), 120.0)

    def test_rejects_when_nearest_resistance_is_too_close(self):
        bars = self._bars([99.8, 100.0, 100.8, 100.3, 100.4, 100.1, 100.2])
        result = select_structural_target(bars, "2026-06-01T16:00:00Z", 100, 99, min_rr=1.5)
        self.assertFalse(result["accepted"])
        self.assertIsNotNone(result["target"])

    def test_never_falls_back_to_fixed_percentage_or_entry_open(self):
        bars = self._bars([98, 97, 96, 97, 98, 97])
        result = select_structural_target(bars, "2026-06-01T16:30:00Z", 100, 99, min_rr=1.5)
        self.assertFalse(result["accepted"])
        self.assertIsNone(result["target"])

    def test_requires_timezone_aware_signal(self):
        bars = self._bars([101, 104, 102, 103, 101, 106, 103])
        with self.assertRaises(ValueError):
            select_structural_target(bars, "2026-06-01 17:00:00", 100, 97)


if __name__ == "__main__":
    unittest.main()
