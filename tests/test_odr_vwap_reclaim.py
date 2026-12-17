import unittest

from intraday_odr import _is_vwap_reclaim


class TestODRVWAPReclaim(unittest.TestCase):
    def test_requires_prior_close_at_or_below_its_own_vwap(self):
        self.assertTrue(_is_vwap_reclaim(99.9, 100.1, 100.0, 100.05))
        self.assertTrue(_is_vwap_reclaim(100.0, 100.1, 100.0, 100.05))

    def test_prior_close_above_prior_vwap_is_not_a_new_reclaim(self):
        self.assertFalse(_is_vwap_reclaim(100.2, 100.3, 100.0, 100.1))

    def test_prior_reclaim_remains_valid_while_price_holds_above_vwap(self):
        self.assertTrue(_is_vwap_reclaim(100.2, 100.3, 100.0, 100.1, prior_reclaim=True))

    def test_prior_reclaim_is_invalidated_when_price_falls_below_vwap(self):
        self.assertFalse(_is_vwap_reclaim(100.2, 99.9, 100.0, 100.0, prior_reclaim=True))

    def test_latest_close_must_be_above_current_vwap(self):
        self.assertFalse(_is_vwap_reclaim(99.9, 100.0, 100.0, 100.0))
        self.assertFalse(_is_vwap_reclaim(99.9, 99.8, 100.0, 100.0))

    def test_dynamic_vwap_is_compared_per_bar(self):
        # The prior close is below its own VWAP, even though the current VWAP
        # has moved below that prior close. This is still a valid cross only
        # when the current close is above the current bar's VWAP.
        self.assertTrue(_is_vwap_reclaim(100.05, 100.2, 100.1, 100.15))
        self.assertFalse(_is_vwap_reclaim(100.12, 100.2, 100.1, 100.15))

    def test_invalid_values_fail_closed(self):
        self.assertFalse(_is_vwap_reclaim(None, 100.1, 100.0, 100.05))
        self.assertFalse(_is_vwap_reclaim(float("nan"), 100.1, 100.0, 100.05))
        self.assertFalse(_is_vwap_reclaim(99.9, float("inf"), 100.0, 100.05))
        self.assertFalse(_is_vwap_reclaim(99.9, 100.1, None, 100.05))
        self.assertFalse(_is_vwap_reclaim(99.9, 100.1, 100.0, float("nan")))


if __name__ == "__main__":
    unittest.main()
