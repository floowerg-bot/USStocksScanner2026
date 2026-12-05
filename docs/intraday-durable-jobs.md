# Intraday durable jobs — integration notes

## Scope and isolation
This package owns only the `intraday_jobs`, `intraday_job_events`, and `intraday_notification_outbox` tables. It must use the Intraday Render service's existing `DATABASE_URL` and Intraday Telegram credentials. Never point it at Swing's database or bot token.

## Protected rollout boundary
This PR is isolated from `intraday-production`. It does **not**:
- start a worker, create schema during app startup, or change ODR behavior;
- create schema during app startup;
- run a worker or scheduler;
- apply SQL or query Neon;
- restart, deploy, or add load to the live Intraday service;
- send Telegram notifications.

Do not integrate, migrate, or deploy this queue until the protected ODR paired backtest is finished, its report is reviewed, and a separate rollout is approved.

## Enqueue an ODR backtest after approval
```python
import os
from psycopg import connect
from intraday_durable_jobs import enqueue_job

def intraday_db_connect():
    return connect(os.environ["DATABASE_URL"])

job = enqueue_job(
    intraday_db_connect,
    job_type="odr_paired_backtest",
    payload={"universe": "approved-test-universe", "period": "six_months"},
    idempotency_key="odr-paired-backtest:run-1",
)
print(job["reference_code"])  # INT-XXXXXXXXXX
```

The sample payload is illustrative only; production parameters must come from the approved backtest plan. Never print the connection string or Telegram token.

## Worker and notification integration
Use a dedicated worker process, separate from the live market scheduler. Handlers must be idempotent and periodically report progress so the lease is renewed. The queue is at-least-once: a worker can reclaim a task after its lease expires. Do not submit broker orders from any job handler.

Pass the Intraday owner/chat ID as `notification_recipient` only after authorization is checked. Deliver outbox messages with the Intraday token supplied at runtime. Telegram outbox delivery is at-least-once; duplicate notifications are possible if a process crashes after Telegram accepts a message but before the database marks it sent.

## Tracking and references
The owner-only Telegram command `/job INT-XXXXXXXXXX` is implemented in this isolated PR branch. It calls `get_job_by_reference` and displays a safe summary without raw payloads or errors; it reports queue-inactive until the migration is applied. Use `list_job_events` for durable per-symbol progress/error history. The result payload should include the backtest report location/summary, not secrets.

## Required rollout gates
1. Finish and review the current ODR paired historical test without touching the live service.
2. Verify Intraday database identity using a safe identity proof that does not expose `DATABASE_URL`.
3. Review and apply `migrations/001_intraday_durable_jobs.sql` only to Intraday.
4. Test on a disposable Postgres database: enqueue idempotency, parallel claims, lease expiry/recovery, bounded retries, progress history, and outbox retries.
5. Add a dedicated worker with explicit concurrency/resource limits; do not run heavy backtests inside the Flask web process.
6. The owner-only `/job INT-XXXXXXXXXX` status lookup is implemented in this branch; verify it after migration. Add authorized enqueue commands and completion notification delivery separately.
7. Deploy only after a separate approval and a rollback plan. Keep all Swing resources and credentials separate.
