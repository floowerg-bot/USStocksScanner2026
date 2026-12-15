"""Intraday Alpaca cash-flow reconciliation tests."""

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch

import requests

import intraday_engine as engine


NY = ZoneInfo("America/New_York")


class TestVerifiedNetCashFlows(unittest.TestCase):

    def setUp(self):
        self.baseline = "2026-12-01T14:25:00+00:00"
        self.now = datetime(2026, 12, 1, 10, 0, tzinfo=NY)

    def test_verified_activity_returns_counts_and_net_cash_flow(self):
        payload = [
            {"id": "a1", "activity_type": "DIV", "net_amount": "4.25"},
            {"id": "a2", "activity_type": "CSD", "net_amount": "100.00"},
            {"id": "a3", "activity_type": "FEE", "net_amount": "-1.25"},
        ]

        with patch.object(engine, "_get", return_value=payload):
            result = engine.get_verified_net_cash_flows(
                self.baseline,
                now=self.now,
            )

        self.assertTrue(result["verified"])
        self.assertEqual(result["net_cash_flows"], 100.0)
        self.assertEqual(result["activity_count"], 3)
        self.assertEqual(result["page_count"], 1)
        self.assertEqual(
            result["activity_type_counts"],
            {"DIV": 1, "CSD": 1, "FEE": 1},
        )

    def test_confirmed_jnlc_paper_starting_balance_is_excluded(self):
        payload = [
            {"id": "jnlc-start", "activity_type": "JNLC", "net_amount": "100000.00"},
            {"id": "a2", "activity_type": "DIV", "net_amount": "2.50"},
        ]

        with patch.object(engine, "_get", return_value=payload):
            result = engine.get_verified_net_cash_flows(
                self.baseline,
                now=self.now,
            )

        self.assertTrue(result["verified"])
        self.assertEqual(result["net_cash_flows"], 0.0)
        self.assertEqual(result["excluded_simulated_adjustment_count"], 1)
        self.assertIn("$100,000 JNLC simulated paper-balance adjustment", result["reason"])
        self.assertEqual(result["activity_type_counts"]["JNLC"], 1)

    def test_unrecognized_jnlc_amount_fails_closed(self):
        payload = [
            {"id": "jnlc-other", "activity_type": "JNLC", "net_amount": "250.00"},
        ]

        with patch.object(engine, "_get", return_value=payload):
            with self.assertRaises(engine.CashFlowVerificationError) as caught:
                engine.get_verified_net_cash_flows(
                    self.baseline,
                    now=self.now,
                )

        self.assertEqual(
            caught.exception.error_type,
            "UnclassifiedCashJournal",
        )

    def test_unknown_activity_returns_partial_diagnostics(self):
        payload = [
            {"id": "a1", "activity_type": "DIV", "net_amount": "4.25"},
            {"id": "a2", "activity_type": "NEW_TYPE", "net_amount": "0"},
        ]

        with patch.object(engine, "_get", return_value=payload):
            with self.assertRaises(engine.CashFlowVerificationError) as caught:
                engine.get_verified_net_cash_flows(
                    self.baseline,
                    now=self.now,
                )

        error = caught.exception
        self.assertEqual(error.error_type, "UnknownActivityType")
        self.assertEqual(error.activity_count, 2)
        self.assertEqual(error.page_count, 1)
        self.assertEqual(error.activity_type_counts["NEW_TYPE"], 1)

    def test_unsupported_transfer_returns_partial_diagnostics(self):
        payload = [
            {"id": "a1", "activity_type": "DIV", "net_amount": "4.25"},
            {"id": "a2", "activity_type": "ACATS", "net_amount": "0"},
        ]

        with patch.object(engine, "_get", return_value=payload):
            with self.assertRaises(engine.CashFlowVerificationError) as caught:
                engine.get_verified_net_cash_flows(
                    self.baseline,
                    now=self.now,
                )

        error = caught.exception
        self.assertEqual(error.error_type, "UnsupportedAssetTransfer")
        self.assertEqual(error.activity_count, 2)
        self.assertEqual(error.page_count, 1)
        self.assertEqual(error.activity_type_counts["ACATS"], 1)

    def test_http_failure_on_later_page_preserves_prior_page_counts(self):
        first_page = [
            {
                "id": f"activity-{index}",
                "activity_type": "DIV",
                "net_amount": "0",
            }
            for index in range(100)
        ]

        with patch.object(
            engine,
            "_get",
            side_effect=[first_page, requests.HTTPError("429 Too Many Requests")],
        ):
            with self.assertRaises(engine.CashFlowVerificationError) as caught:
                engine.get_verified_net_cash_flows(
                    self.baseline,
                    now=self.now,
                )

        error = caught.exception
        self.assertEqual(error.error_type, "HTTPError")
        self.assertEqual(error.activity_count, 100)
        self.assertEqual(error.page_count, 1)
        self.assertEqual(error.activity_type_counts, {"DIV": 100})


if __name__ == "__main__":
    unittest.main(verbosity=2)
