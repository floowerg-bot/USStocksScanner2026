"""Tests for the authenticated, read-only Intraday ODR API."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("ENABLE_INTRADAY_SCHEDULER", "false")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
os.environ.setdefault("DATABASE_URL", "")

import intraday_app as app_module


class TestIntradayReadOnlyOdrApi(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        self.secret_patch = patch.object(
            app_module, "INTRADAY_READ_API_SECRET", "test-only-secret"
        )
        self.secret_patch.start()
        self.jobs_patch = patch.dict(
            app_module.ODR_BACKTEST_JOBS, {}, clear=True
        )
        self.jobs_patch.start()

    def tearDown(self):
        self.jobs_patch.stop()
        self.secret_patch.stop()

    def headers(self):
        return {"X-Intraday-Secret": "test-only-secret"}

    def test_jobs_endpoint_rejects_missing_secret(self):
        response = self.client.get("/api/v1/intraday/odr/jobs")
        self.assertEqual(response.status_code, 401)

    def test_read_api_does_not_accept_existing_shared_secret(self):
        with patch.object(app_module, "INTRADAY_SHARED_SECRET", "write-secret"):
            response = self.client.get(
                "/api/v1/intraday/odr/jobs",
                headers={"X-Intraday-Secret": "write-secret"},
            )
        self.assertEqual(response.status_code, 401)

    def test_openapi_contract_is_available_without_secret(self):
        response = self.client.get("/api/v1/openapi.json")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["openapi"], "3.0.3")
        self.assertIn(
            "IntradaySecret",
            body["components"]["securitySchemes"],
        )

    def test_job_endpoint_rejects_invalid_job_id(self):
        response = self.client.get(
            "/api/v1/intraday/odr/jobs/not-a-job",
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 400)

    def test_job_endpoint_includes_persisted_read_only_results(self):
        job_id = "a" * 32
        rows = [{
            "job_id": job_id,
            "symbol": "AAPL",
            "status": "completed",
            "coverage": {"coverage_complete": True},
            "result": {
                "sessions": 150,
                "bars": 32000,
                "trades": [
                    {"status": "TARGET_HIT", "return_pct": 2.1}
                ],
            },
            "updated_at": "2026-12-05T00:00:00+00:00",
        }]

        with patch.object(
            app_module, "_odr_api_read_symbol_rows", return_value=rows
        ):
            response = self.client.get(
                f"/api/v1/intraday/odr/jobs/{job_id}",
                headers=self.headers(),
            )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["status"], "persisted_results_available")
        self.assertEqual(body["symbols_persisted"], 1)
        self.assertEqual(body["symbols"][0]["trades_count"], 1)
        self.assertEqual(body["execution_mode"], "READ_ONLY")
        self.assertEqual(body["orders_submitted"], 0)

    def test_symbol_endpoint_returns_only_requested_symbol(self):
        job_id = "b" * 32
        rows = [{
            "job_id": job_id,
            "symbol": "MSFT",
            "status": "completed",
            "coverage": {"coverage_complete": True},
            "result": {"trades": []},
            "updated_at": "2026-12-05T00:00:00+00:00",
        }]

        with patch.object(
            app_module, "_odr_api_read_symbol_rows", return_value=rows
        ) as read_rows:
            response = self.client.get(
                f"/api/v1/intraday/odr/jobs/{job_id}/symbols/MSFT",
                headers=self.headers(),
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["symbol"], "MSFT")
        self.assertEqual(read_rows.call_args.kwargs["symbol"], "MSFT")
        self.assertEqual(
            response.get_json()["execution_mode"], "READ_ONLY"
        )


if __name__ == "__main__":
    unittest.main()
