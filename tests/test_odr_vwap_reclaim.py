import unittest

from intraday_odr import _is_vwap_reclaim


class TestODRVWAPReclaim(unittest.TestCase):
    def test_requires_prior_close_at_or_below_vwap(self):
        self.assertTrue(_is_vwap_reclaim(99.9, 100.1, 100.0))
        self.assertTrue(_is_vwap_reclaim(100.0, 100.1, 100.0))

    def test_above_vwap_without_cross_is_not_reclaim(self):
        self.assertFalse(_is_vwap_reclaim(100.2, 100.3, 100.0))

    def test_latest_close_must_be_above_vwap(self):
        self.assertFalse(_is_vwap_reclaim(99.9, 100.0, 100.0))
        self.assertFalse(_is_vwap_reclaim(99.9, 99.8, 100.0))

    def test_invalid_values_fail_closed(self):
        self.assertFalse(_is_vwap_reclaim(None, 100.1, 100.0))
        self.assertFalse(_is_vwap_reclaim(float("nan"), 100.1, 100.0))
        self.assertFalse(_is_vwap_reclaim(99.9, float("inf"), 100.0))


if __name__ == "__main__":
    unittest.main()
