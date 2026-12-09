import unittest

from odr_alert_delivery import odr_user_alert_signal


class ODRUserAlertSignalTests(unittest.TestCase):
    def valid_setup(self):
        return {
            "status": "CONFIRMED",
            "higher_low": True,
            "vwap_reclaimed": True,
            "breakout": True,
            "momentum_up": True,
            "entry_price": 100,
            "target_price": 103,
            "stop_loss": 98,
            "risk_reward": 1.5,
            "score": 85,
            "trend_bullish_5m": False,
            "ifvg_reclaimed": False,
        }

    def test_watch_is_never_user_alerted(self):
        setup = self.valid_setup()
        setup["status"] = "WATCH"
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_confirmed_setup_returns_buy(self):
        self.assertEqual(odr_user_alert_signal(self.valid_setup()), "BUY")

    def test_strong_buy_requires_stricter_confirmation(self):
        setup = self.valid_setup()
        setup.update(score=90, trend_bullish_5m=True, ifvg_reclaimed=True)
        self.assertEqual(odr_user_alert_signal(setup), "STRONG BUY")

    def test_missing_confirmation_gate_is_suppressed(self):
        setup = self.valid_setup()
        setup["breakout"] = False
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_invalid_risk_reward_is_suppressed(self):
        setup = self.valid_setup()
        setup["risk_reward"] = 1.49
        self.assertIsNone(odr_user_alert_signal(setup))

    def test_invalid_price_geometry_is_suppressed(self):
        setup = self.valid_setup()
        setup["stop_loss"] = 101
        self.assertIsNone(odr_user_alert_signal(setup))


if __name__ == "__main__":
    unittest.main()
