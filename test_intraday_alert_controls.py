import unittest
from intraday_alert_controls import is_alert_ready


def candidate(**overrides):
    item = {
        "symbol": "MSFT", "signal": "STRONG BUY", "direction": "BUY",
        "entry_ready": True, "execution_ready": True,
        "risk_check": {"approved": True},
        "trade_levels": {"valid": True, "direction": "BUY", "entry": 100, "target": 105, "stop_loss": 98},
        "data_quality": {"1m": {"valid": True}, "5m": {"valid": True}, "15m": {"valid": True}},
    }
    item.update(overrides)
    return item


class AlertGateTests(unittest.TestCase):
    def test_ready_candidate_passes(self):
        self.assertTrue(is_alert_ready(candidate()))

    def test_not_entry_ready_is_suppressed(self):
        self.assertFalse(is_alert_ready(candidate(entry_ready=False)))

    def test_risk_gate_must_pass(self):
        self.assertFalse(is_alert_ready(candidate(risk_check={"approved": False})))

    def test_execution_must_be_ready(self):
        self.assertFalse(is_alert_ready(candidate(execution_ready=False)))

    def test_missing_levels_fail_closed(self):
        self.assertFalse(is_alert_ready(candidate(trade_levels={})))

    def test_stale_or_invalid_data_fails_closed(self):
        self.assertFalse(is_alert_ready(candidate(data_quality={"1m": {"valid": False}})))

    def test_signal_logic_is_not_broadened(self):
        self.assertFalse(is_alert_ready(candidate(signal="WAIT")))


if __name__ == "__main__":
    unittest.main()
