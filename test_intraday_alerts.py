import unittest

from intraday_alerts import execution_blocker_summary, execution_label


class IntradayAlertDiagnosticsTests(unittest.TestCase):
    def test_reports_actual_risk_check_blocker(self):
        item = {
            "entry_ready": True,
            "direction": "BUY",
            "execution_candidate": False,
            "risk_check": {
                "approved": False,
                "reasons": ["Daily loss guard blocked"],
            },
        }
        self.assertIn("BLOCKED", execution_label(item))
        self.assertEqual(
            execution_blocker_summary(item),
            "Daily loss guard blocked",
        )

    def test_entry_not_ready_fallback_is_explicit(self):
        item = {"entry_ready": False, "direction": "BUY"}
        self.assertIn(
            "Entry timing is not confirmed",
            execution_blocker_summary(item),
        )

    def test_empty_reasons_do_not_claim_approval(self):
        item = {
            "entry_ready": True,
            "direction": "BUY",
            "execution_candidate": False,
            "risk_check": {"approved": False, "reasons": []},
        }
        self.assertIn(
            "Risk-gate result was not supplied",
            execution_blocker_summary(item),
        )

    def test_read_only_is_explicit_even_when_gate_passes(self):
        item = {"execution_candidate": True}
        self.assertIn("READ_ONLY", execution_label(item))
        self.assertIn("prevents order submission", execution_blocker_summary(item))


if __name__ == "__main__":
    unittest.main()
