import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch

import intraday_engine as engine


NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 1, 11, 0, tzinfo=NY)
BASELINE = {
    "available": True,
    "baseline_valid": True,
    "session_start_equity": 10000.0,
    "captured_at": datetime(2026, 12, 1, 9, 25, tzinfo=NY).isoformat(),
    "reason": "Baseline captured before market open",
}


class IntradayDailyPnLIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.patches = [
            patch.object(engine, "_ensure_state", return_value={
                "available": True, "message": "ready"
            }),
            patch.object(engine, "get_session_start", return_value=BASELINE),
            patch.object(engine, "record_cash_flow_verification", return_value={
                "saved": True, "checked_at": NOW.isoformat()
            }),
            patch.object(engine, "calculate_daily_pnl", return_value={
                "available": True,
                "daily_pnl": 125.50,
                "daily_pnl_verified": False,
                "risk_usable": False,
                "reason": "Estimated P/L only: cash flows are not verified",
            }),
        ]
        self.mocks = [p.start() for p in self.patches]
        self.addCleanup(self.stop_patches)

    def stop_patches(self):
        for p in reversed(self.patches):
            p.stop()

    def assert_estimate_is_display_only(self, result):
        self.assertTrue(result["session_equity_available"])
        self.assertTrue(result["daily_pnl_available"])
        self.assertEqual(result["daily_pnl"], 125.50)
        self.assertFalse(result["daily_pnl_verified"])
        self.assertFalse(result["daily_pnl_risk_usable"])
        self.assertFalse(result["risk_inputs_available"])
        self.assertIn("Estimated P/L only", result["daily_pnl_message"])

        pnl_call = self.mocks[3].call_args.kwargs
        self.assertFalse(pnl_call["cash_flows_verified"])
        self.assertIsNone(pnl_call["net_cash_flows"])

    def test_alpaca_exception_keeps_estimated_pnl_visible_but_unusable(self):
        with patch.object(
            engine,
            "get_verified_net_cash_flows",
            side_effect=RuntimeError("Alpaca unavailable"),
        ):
            result = engine.get_intraday_session_state(10125.50, now=NOW)

        self.assert_estimate_is_display_only(result)
        self.assertTrue(result["cash_flow_verification_saved"])

    def test_unverified_response_keeps_estimated_pnl_visible_but_unusable(self):
        with patch.object(
            engine,
            "get_verified_net_cash_flows",
            return_value={
                "verified": False,
                "reason": "Unknown account activity",
                "activity_count": 1,
                "page_count": 1,
            },
        ):
            result = engine.get_intraday_session_state(10125.50, now=NOW)

        self.assert_estimate_is_display_only(result)
        self.assertTrue(result["cash_flow_verification_saved"])

    def test_audit_persistence_failure_keeps_estimate_display_only(self):
        self.mocks[2].return_value = {"saved": False}
        with patch.object(
            engine,
            "get_verified_net_cash_flows",
            return_value={
                "verified": True,
                "net_cash_flows": 0.0,
                "activity_count": 0,
                "page_count": 0,
            },
        ):
            result = engine.get_intraday_session_state(10125.50, now=NOW)

        self.assert_estimate_is_display_only(result)
        self.assertFalse(result["cash_flow_verification_saved"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
