# Swing durable jobs — integration notes

## Scope and isolation
This package owns only the `swing_jobs`, `swing_job_events`, and `swing_notification_outbox` tables. It must use the Swing Render service's existing `DATABASE_URL` and Swing Telegram bot credentials. Never point it at Intraday's database or bot token.

## Current delivery boundary
The PR provides queue primitives, schema, tests, and examples. It deliberately does **not**:
- start a worker or create the schema during `bot.py` startup;
- run schema creation during Flask startup;
- create a worker process or Render service;
- apply the SQL migration;
- send Telegram messages.

The migration must be reviewed and applied to the Swing database only after a deployment plan and backup/rollback plan are approved.

## Enqueue a task
```python
import os
from psycopg import connect
from durable_jobs import enqueue_job

def swing_db_connect():
    return connect(os.environ["DATABASE_URL"])

job = enqueue_job(
    swing_db_connect,
    job_type="daily_maintenance",
    payload={"scope": "swing"},
    idempotency_key="daily-maintenance:2026-12-07",
)
print(job["reference_code"])  # SWG-XXXXXXXXXX
```

Never print or include the connection string or Telegram token in a report.

## Worker integration
Use a separate worker process (not a Flask request and not the market-scan scheduler). Register a handler for each allowed job type and call `run_one_job`. Handlers receive a JSON payload and a progress callback. Report progress periodically so the lease is renewed. Handlers must be idempotent: jobs are delivered at least once, not exactly once.

For a worker that sends completion messages, pass the configured owner/chat ID as `notification_recipient`. A separate outbox sender should call `send_claimed_telegram_notification` with the Swing token supplied at runtime. Tokens are never stored in queue tables. Telegram delivery is at-least-once: a crash after Telegram accepts a message but before the outbox is marked sent can produce a duplicate message.

## Tracking and references
The owner-only Telegram command `/job SWG-XXXXXXXXXX` is implemented in the isolated PR branch. It calls `get_job_by_reference` and displays a safe summary without raw payloads or errors. It will report that the queue is inactive until the matching migration is applied. Use `list_job_events` for persisted progress/error history. Share the reference code, not raw payloads or secrets.

## Before production integration
1. Confirm the Swing database identity without printing the URL.
2. Review and apply `migrations/001_swing_durable_jobs.sql` only to Swing.
3. Add a dedicated worker/cron process with a concurrency limit and graceful shutdown.
4. Register allow-listed task handlers and enforce owner authorization at the enqueue endpoint.
5. The owner-only `/job SWG-XXXXXXXXXX` status lookup is implemented in this branch; verify it after migration. Add authorized enqueue commands separately.
6. Test retry, worker crash/lease recovery, duplicate enqueue, concurrent workers, and Telegram outbox delivery against a disposable Postgres database.
7. Deploy separately from Intraday and verify no extra market scans are triggered.
