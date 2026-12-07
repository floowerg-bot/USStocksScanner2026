import unittest

from intraday_alert_images import is_ready_buy_image_candidate


def ready_item(**overrides):
    item = {
        "signal": "BUY",
        "direction": "BUY",
        "entry_ready": True,
        "execution_candidate": True,
        "execution_mode": "READ_ONLY",
        "order_submitted": False,
        "trade_levels_execution_approved": True,
        "trade_levels": {"valid": True, "entry": 100.0, "target": 104.0, "stop_loss": 98.0},
        "risk_check": {"approved": True, "reasons": []},
        "risk_inputs_available": True,
        "daily_pnl_verified": True,
        "session_equity_available": True,
        "daily_loss_guard": {"blocked": False},
        "asset_eligibility": {"valid": True},
        "position_size": {"shares": 2},
        "data_quality": {
            "1Min": {"valid": True},
            "5Min": {"valid": True},
            "15Min": {"valid": True},
        },
    }
    item.update(overrides)
    return item


class ReadyBuyImageEligibilityTests(unittest.TestCase):
    def test_fully_approved_buy_is_eligible(self):
        self.assertTrue(is_ready_buy_image_candidate(ready_item()))

    def test_strong_buy_is_eligible(self):
        self.assertTrue(is_ready_buy_image_candidate(ready_item(signal="STRONG BUY")))

    def test_entry_ready_alone_is_not_enough(self):
        item = ready_item(execution_candidate=False, risk_check={"approved": False})
        self.assertFalse(is_ready_buy_image_candidate(item))

    def test_risk_gate_must_pass(self):
        self.assertFalse(is_ready_buy_image_candidate(
            ready_item(risk_check={"approved": False, "reasons": ["blocked"]})
        ))

    def test_missing_or_stale_timeframe_fails_closed(self):
        self.assertFalse(is_ready_buy_image_candidate(
            ready_item(data_quality={"1Min": {"valid": True}, "5Min": {"valid": True}})
        ))
        self.assertFalse(is_ready_buy_image_candidate(
            ready_item(data_quality={
                "1Min": {"valid": True}, "5Min": {"valid": True},
                "15Min": {"valid": False},
            })
        ))

    def test_daily_loss_guard_and_asset_gate_must_pass(self):
        self.assertFalse(is_ready_buy_image_candidate(
            ready_item(daily_loss_guard={"blocked": True})
        ))
        self.assertFalse(is_ready_buy_image_candidate(
            ready_item(asset_eligibility={"valid": False})
        ))

    def test_missing_position_size_or_invalid_levels_fails_closed(self):
        self.assertFalse(is_ready_buy_image_candidate(ready_item(position_size={"shares": 0})))
        self.assertFalse(is_ready_buy_image_candidate(ready_item(trade_levels={"valid": False})))

    def test_contradictory_execution_ready_fails_closed(self):
        self.assertFalse(is_ready_buy_image_candidate(ready_item(execution_ready=False)))

    def test_wait_and_sell_never_get_buy_images(self):
        self.assertFalse(is_ready_buy_image_candidate(ready_item(signal="WAIT")))
        self.assertFalse(is_ready_buy_image_candidate(ready_item(direction="SELL")))


if __name__ == "__main__":
    unittest.main()
