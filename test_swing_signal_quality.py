"""Regression tests for the experimental Swing signal-quality gates."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from swing_signal_quality import price_action_confirmation, validate_entry_quote

NY = ZoneInfo("America/New_York")


class SwingSignalQualityTests(unittest.TestCase):
    def test_requires_higher_low_and_breakout(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 11.2],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 11.3],
            low=[9.8, 9.9, 9.7, 10.0, 10.1, 10.2, 10.8],
        )
        self.assertTrue(result["higher_low"])
        self.assertTrue(result["breakout"])
        self.assertTrue(result["confirmed"])

    def test_rejects_rebound_without_higher_low(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 11.2],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 11.3],
            low=[9.8, 9.9, 9.7, 9.5, 9.6, 9.4, 10.8],
        )
        self.assertFalse(result["higher_low"])
        self.assertFalse(result["confirmed"])

    def test_rejects_higher_low_without_breakout(self):
        result = price_action_confirmation(
            close=[10, 10.2, 10.1, 10.3, 10.4, 10.5, 10.6],
            high=[10.3, 10.4, 10.3, 10.5, 10.6, 10.7, 10.8],
            low=[9.8, 9.9, 9.7, 10.0, 10.1, 10.2, 10.3],
        )
        self.assertTrue(result["higher_low"])
        self.assertFalse(result["breakout"])
        self.assertFalse(result["confirmed"])

    def test_rejects_insufficient_history(self):
        self.assertFalse(price_action_confirmation([1] * 6, [1] * 6, [1] * 6)["confirmed"])

    def test_accepts_fresh_quote_with_small_gap(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, gap = validate_entry_quote(
            100, 100.8, datetime(2026, 12, 11, 9, 58, tzinfo=NY), now
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")
        self.assertAlmostEqual(gap, 0.008)

    def test_rejects_material_gap(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 102, datetime(2026, 12, 11, 9, 59, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OPENING_GAP_TOO_LARGE")

    def test_rejects_stale_quote(self):
        now = datetime(2026, 12, 11, 10, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 9, 40, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "STALE_QUOTE")


    def test_rejects_premarket_quote_even_after_open(self):
        now = datetime(2026, 12, 11, 9, 30, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 9, 29, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "QUOTE_OUTSIDE_REGULAR_SESSION")

    def test_accepts_quote_from_regular_session_at_open(self):
        now = datetime(2026, 12, 11, 9, 31, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100.5, datetime(2026, 12, 11, 9, 30, tzinfo=NY), now
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")

    def test_rejects_quote_outside_regular_session(self):
        now = datetime(2026, 12, 11, 8, 0, tzinfo=NY)
        ok, reason, _ = validate_entry_quote(
            100, 100, datetime(2026, 12, 11, 7, 59, tzinfo=NY), now
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "OUTSIDE_REGULAR_SESSION")


if __name__ == "__main__":
    unittest.main(verbosity=2)
