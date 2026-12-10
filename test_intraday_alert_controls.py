import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from intraday_alert_controls import is_alert_ready, should_emit_alert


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


class AlertTransitionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 15, 30, tzinfo=ZoneInfo("America/New_York"))

    def test_first_qualified_entry_is_sent(self):
        self.assertTrue(should_emit_alert(None, "BUY", self.now))

    def test_same_active_signal_is_suppressed(self):
        previous = {"signal": "BUY", "is_active": True, "last_alert_at": self.now - timedelta(minutes=5)}
        self.assertFalse(should_emit_alert(previous, "BUY", self.now))

    def test_buy_to_strong_buy_promotion_is_sent_once(self):
        previous = {"signal": "BUY", "is_active": True, "last_alert_at": self.now - timedelta(minutes=5)}
        self.assertTrue(should_emit_alert(previous, "STRONG BUY", self.now))

    def test_strong_buy_downgrade_does_not_send(self):
        previous = {"signal": "STRONG BUY", "is_active": True, "last_alert_at": self.now - timedelta(minutes=5)}
        self.assertFalse(should_emit_alert(previous, "BUY", self.now))

    def test_inactive_signal_does_not_rearm_within_same_session(self):
        previous = {"signal": "BUY", "is_active": False, "last_alert_at": self.now - timedelta(minutes=30)}
        self.assertFalse(should_emit_alert(previous, "BUY", self.now))

    def test_inactive_signal_can_rearm_on_next_session(self):
        previous = {"signal": "BUY", "is_active": False, "last_alert_at": self.now}
        self.assertTrue(should_emit_alert(previous, "BUY", self.now + timedelta(days=1)))


if __name__ == "__main__":
    unittest.main()
