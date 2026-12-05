import importlib.util
import inspect
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).with_name("intraday_durable_jobs.py")
SPEC = importlib.util.spec_from_file_location("durable_jobs_module", MODULE_PATH)
jobs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(jobs)


class DurableJobsTests(unittest.TestCase):
    def test_project_namespace_is_isolated(self):
        self.assertTrue(jobs.TABLE.startswith("intraday_"))
        self.assertTrue(jobs.EVENTS_TABLE.startswith("intraday_"))
        self.assertTrue(jobs.OUTBOX_TABLE.startswith("intraday_"))

    def test_schema_has_leases_idempotency_and_skip_locked(self):
        schema = "\n".join(jobs.SCHEMA_STATEMENTS).lower()
        self.assertIn("idempotency_key text unique", schema)
        self.assertIn("lease_token uuid", schema)
        self.assertIn("for update skip locked", inspect.getsource(jobs.claim_next_job).lower())
        self.assertIn("on conflict (idempotency_key)", inspect.getsource(jobs.enqueue_job).lower())
        self.assertIn("jsonb", schema)
        self.assertIn("references " + jobs.TABLE, schema)

    def test_payload_must_be_json_object(self):
        with self.assertRaises(ValueError):
            jobs._validate_job("backtest", ["not", "an", "object"], 3)

    def test_attempt_limit_is_bounded(self):
        for value in (0, 21, -1):
            with self.assertRaises(ValueError):
                jobs._validate_job("backtest", {}, value)

    def test_job_type_validation(self):
        with self.assertRaises(ValueError):
            jobs._validate_job("", {}, 3)
        with self.assertRaises(ValueError):
            jobs._validate_job("x" * 121, {}, 3)

    def test_completion_message_contains_reference(self):
        message = jobs.format_completion_message("REF-123", "odr_backtest", "completed", "Done")
        self.assertIn("REF-123", message)
        self.assertIn("ODR_BACKTEST", message)

    def test_outbox_unique_delivery_identity(self):
        schema = "\n".join(jobs.SCHEMA_STATEMENTS)
        self.assertIn("UNIQUE (job_id, recipient_id, notification_kind)", schema)

    def test_no_secret_is_part_of_persisted_schema(self):
        schema = "\n".join(jobs.SCHEMA_STATEMENTS).lower()
        self.assertNotIn("bot_token", schema)
        self.assertNotIn("api_key", schema)
        self.assertNotIn("secret", schema)

    def test_progress_event_table_is_durable(self):
        schema = "\n".join(jobs.SCHEMA_STATEMENTS).lower()
        self.assertIn("progress_current integer", schema)
        self.assertIn("created_at timestamptz", schema)
        self.assertIn(jobs.EVENTS_TABLE.lower(), schema)

    def test_outbox_has_bounded_expired_lease_recovery(self):
        source = inspect.getsource(jobs.claim_notification).lower()
        self.assertIn("attempts >= 5", source)
        self.assertIn("state='failed'", source)

    def test_worker_lease_heartbeat_is_supported(self):
        source = inspect.getsource(jobs.renew_job_lease).lower()
        self.assertIn("lease_expires_at=now()", source)
        self.assertIn("lease_token=%s::uuid", source)
        progress_source = inspect.getsource(jobs.record_progress).lower()
        self.assertIn("lease_expires_at=now()", progress_source)

    def test_secret_field_names_are_rejected(self):
        with self.assertRaises(ValueError):
            jobs._validate_job("maintenance", {"nested": {"TELEGRAM_BOT_TOKEN": "x"}}, 3)
        with self.assertRaises(ValueError):
            jobs._assert_no_sensitive_keys({"DATABASE_URL": "postgres://example"}, "result")

    def test_notification_retry_limits_are_bounded(self):
        with self.assertRaises(ValueError):
            jobs.mark_notification_failed(None, "id", "lease", "error", max_attempts=0)
        with self.assertRaises(ValueError):
            jobs.mark_notification_failed(None, "id", "lease", "error", retry_delay_seconds=90000)

    def test_job_status_formatter_hides_payload_and_error(self):
        formatted = jobs.format_job_status({
            "reference_code": jobs.REFERENCE_PREFIX + "-ABC123",
            "job_type": "report", "status": "succeeded",
            "progress_current": 3, "progress_total": 3,
            "attempts": 1, "max_attempts": 3,
            "payload": {"secret_data": "do-not-show"},
            "error": "private-error",
            "result": {"summary": "finished", "private": "do-not-show"},
        })
        self.assertIn("3/3 (100%)", formatted)
        self.assertIn("finished", formatted)
        self.assertNotIn("do-not-show", formatted)
        self.assertNotIn("private-error", formatted)

    def test_job_lookup_requires_owner_and_project_reference(self):
        self.assertEqual(jobs.validate_job_lookup(1, 2, jobs.REFERENCE_PREFIX + "-ABCDEF1234"), "FORBIDDEN")
        self.assertEqual(jobs.validate_job_lookup(1, 1, "BAD-REF"), "INVALID_REFERENCE")
        self.assertEqual(jobs.validate_job_lookup(1, 1, jobs.REFERENCE_PREFIX.lower() + "-abcdef1234"), jobs.REFERENCE_PREFIX + "-ABCDEF1234")


if __name__ == "__main__":
    unittest.main()
