import concurrent.futures
import os
from pathlib import Path
import unittest
import uuid

try:
    import psycopg
except ImportError:  # pragma: no cover - CI installs psycopg
    psycopg = None

import intraday_durable_jobs as jobs


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
ENABLED = bool(DATABASE_URL and psycopg)


@unittest.skipUnless(ENABLED, "requires isolated TEST_DATABASE_URL Postgres service")
class DurableJobsPostgresIntegrationTests(unittest.TestCase):
    @staticmethod
    def connect():
        return psycopg.connect(DATABASE_URL)

    def setUp(self):
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {jobs.OUTBOX_TABLE} CASCADE")
            cur.execute(f"DROP TABLE IF EXISTS {jobs.EVENTS_TABLE} CASCADE")
            cur.execute(f"DROP TABLE IF EXISTS {jobs.TABLE} CASCADE")
        migration = (Path(__file__).parent / "migrations" / "001_intraday_durable_jobs.sql").read_text(encoding="utf-8")
        with self.connect() as conn, conn.cursor() as cur:
            for statement in migration.split(";"):
                if statement.strip():
                    cur.execute(statement)
        # The Python schema helper must be idempotent with the explicit SQL migration.
        jobs.initialize_schema(self.connect)
        jobs.initialize_schema(self.connect)

    def test_enqueue_idempotency_progress_completion_and_outbox(self):
        key = "test:" + str(uuid.uuid4())
        first = jobs.enqueue_job(self.connect, "unit_test", {"scope": "integration"}, key)
        duplicate = jobs.enqueue_job(self.connect, "unit_test", {"scope": "integration"}, key)
        self.assertTrue(first["created"])
        self.assertFalse(duplicate["created"])
        self.assertEqual(first["id"], duplicate["id"])
        self.assertTrue(first["reference_code"].startswith(jobs.REFERENCE_PREFIX + "-"))

        claimed = jobs.claim_next_job(self.connect, "worker-a", lease_seconds=600)
        self.assertEqual(claimed["id"], first["id"])
        self.assertTrue(jobs.record_progress(
            self.connect, claimed["id"], claimed["lease_token"], 1, 2, "processed symbol A", lease_seconds=600
        ))
        self.assertTrue(jobs.complete_job(
            self.connect, claimed["id"], claimed["lease_token"],
            {"summary": "integration complete", "symbols": 2},
            {"recipient_id": "12345", "kind": "completed", "message": "finished"},
        ))
        saved = jobs.get_job_by_reference(self.connect, first["reference_code"])
        self.assertEqual(saved["status"], "succeeded")
        self.assertEqual(saved["result"]["symbols"], 2)
        events = jobs.list_job_events(self.connect, first["reference_code"])
        self.assertEqual({event["event_type"] for event in events}, {"progress", "completed"})

        notification = jobs.claim_notification(self.connect)
        self.assertEqual(notification["recipient_id"], "12345")
        self.assertTrue(jobs.mark_notification_sent(
            self.connect, notification["id"], notification["lease_token"]
        ))

    def test_expired_worker_lease_is_reclaimed_with_new_token(self):
        job = jobs.enqueue_job(self.connect, "lease_test", {"x": 1})
        first = jobs.claim_next_job(self.connect, "worker-a")
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE {jobs.TABLE} SET lease_expires_at=NOW()-INTERVAL '1 second' WHERE id=%s::uuid",
                (job["id"],),
            )
        second = jobs.claim_next_job(self.connect, "worker-b")
        self.assertEqual(first["id"], second["id"])
        self.assertNotEqual(first["lease_token"], second["lease_token"])
        self.assertEqual(second["attempts"], 2)

    def test_retry_then_reclaim(self):
        job = jobs.enqueue_job(self.connect, "retry_test", {"x": 1}, max_attempts=2)
        claimed = jobs.claim_next_job(self.connect, "worker-a")
        self.assertEqual(jobs.fail_job(
            self.connect, claimed["id"], claimed["lease_token"], "temporary failure",
            retryable=True, retry_delay_seconds=1,
        ), "retry")
        with self.connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"UPDATE {jobs.TABLE} SET available_at=NOW()-INTERVAL '1 second' WHERE id=%s::uuid",
                (job["id"],),
            )
        reclaimed = jobs.claim_next_job(self.connect, "worker-b")
        self.assertEqual(reclaimed["attempts"], 2)

    def test_parallel_workers_claim_distinct_jobs(self):
        jobs.enqueue_job(self.connect, "parallel", {"n": 1})
        jobs.enqueue_job(self.connect, "parallel", {"n": 2})
        def claim(worker):
            item = jobs.claim_next_job(self.connect, worker)
            return item["id"] if item else None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            claimed_ids = list(pool.map(claim, ("worker-1", "worker-2")))
        self.assertEqual(len(set(claimed_ids)), 2)
        self.assertNotIn(None, claimed_ids)


if __name__ == "__main__":
    unittest.main()
