"""Durable Postgres job queue with leases, idempotency, progress and notification outbox.

This module is intentionally not wired into application startup. Apply the matching
SQL migration and integrate a worker only in a separately reviewed deployment.
"""
from __future__ import annotations

import json
import re
import secrets
import uuid
from typing import Any, Callable

TABLE = "intraday_jobs"
EVENTS_TABLE = "intraday_job_events"
OUTBOX_TABLE = "intraday_notification_outbox"
REFERENCE_PREFIX = "INT"

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS intraday_jobs (
        id UUID PRIMARY KEY,
        reference_code TEXT NOT NULL UNIQUE,
        job_type TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('queued','running','retry','succeeded','failed','cancelled')),
        payload JSONB NOT NULL,
        result JSONB,
        error TEXT,
        idempotency_key TEXT UNIQUE,
        priority INTEGER NOT NULL DEFAULT 0,
        progress_current INTEGER NOT NULL DEFAULT 0 CHECK (progress_current >= 0),
        progress_total INTEGER CHECK (progress_total IS NULL OR progress_total >= 0),
        progress_message TEXT,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
        available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        lease_owner TEXT,
        lease_token UUID,
        lease_expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ,
        CHECK (progress_total IS NULL OR progress_current <= progress_total)
    )""",
    """CREATE INDEX IF NOT EXISTS intraday_jobs_claim_idx
       ON intraday_jobs (priority DESC, available_at, created_at)
       WHERE status IN ('queued','retry','running')""",
    """CREATE TABLE IF NOT EXISTS intraday_job_events (
        id BIGSERIAL PRIMARY KEY,
        job_id UUID NOT NULL REFERENCES intraday_jobs(id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        progress_current INTEGER,
        progress_total INTEGER,
        detail TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )""",
    """CREATE INDEX IF NOT EXISTS intraday_job_events_job_idx
       ON intraday_job_events (job_id, id)""",
    """CREATE TABLE IF NOT EXISTS intraday_notification_outbox (
        id UUID PRIMARY KEY,
        job_id UUID NOT NULL REFERENCES intraday_jobs(id) ON DELETE CASCADE,
        recipient_id TEXT NOT NULL,
        notification_kind TEXT NOT NULL,
        message_text TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued','sending','retry','sent','failed')),
        attempts INTEGER NOT NULL DEFAULT 0,
        available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        lease_token UUID,
        lease_expires_at TIMESTAMPTZ,
        last_error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        delivered_at TIMESTAMPTZ,
        UNIQUE (job_id, recipient_id, notification_kind)
    )""",
    """CREATE INDEX IF NOT EXISTS intraday_notification_outbox_claim_idx
       ON intraday_notification_outbox (available_at, created_at)
       WHERE state IN ('queued','retry','sending')"""
)

def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value

def _row(cursor: Any) -> dict[str, Any] | None:
    value = cursor.fetchone()
    if value is None:
        return None
    if isinstance(value, dict):
        result = dict(value)
    else:
        names = [column.name for column in cursor.description]
        result = dict(zip(names, value))
    for key in ("payload", "result"):
        if key in result:
            result[key] = _decode(result[key])
    return result

def _assert_no_sensitive_keys(value: Any, path: str = "payload") -> None:
    forbidden = ("token", "secret", "password", "api_key", "authorization",
                 "database_url", "connection_string", "private_key")
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key).lower()
            if any(marker in key_text for marker in forbidden):
                raise ValueError(f"sensitive field is not allowed in persisted {path}")
            _assert_no_sensitive_keys(child, path)
    elif isinstance(value, list):
        for child in value:
            _assert_no_sensitive_keys(child, path)

def _validate_job(job_type: str, payload: dict[str, Any], max_attempts: int) -> None:
    if not isinstance(job_type, str) or not job_type.strip() or len(job_type) > 120:
        raise ValueError("job_type must be a non-empty string of at most 120 characters")
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    _json(payload)
    _assert_no_sensitive_keys(payload)
    if not isinstance(max_attempts, int) or not 1 <= max_attempts <= 20:
        raise ValueError("max_attempts must be between 1 and 20")

def initialize_schema(connection_factory: Callable[[], Any]) -> None:
    """Explicit migration helper. Never call automatically from web-app startup."""
    with connection_factory() as conn, conn.cursor() as cursor:
        for statement in SCHEMA_STATEMENTS:
            cursor.execute(statement)

def enqueue_job(
    connection_factory: Callable[[], Any],
    job_type: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    max_attempts: int = 3,
    priority: int = 0,
) -> dict[str, Any]:
    _validate_job(job_type, payload, max_attempts)
    if idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 240):
        raise ValueError("idempotency_key must be 1-240 non-space characters")
    if not isinstance(priority, int) or not -100 <= priority <= 100:
        raise ValueError("priority must be between -100 and 100")
    job_id = str(uuid.uuid4())
    reference = REFERENCE_PREFIX + "-" + secrets.token_hex(5).upper()
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """INSERT INTO intraday_jobs
               (id, reference_code, job_type, status, payload, idempotency_key, max_attempts, priority)
               VALUES (%s::uuid, %s, %s, 'queued', %s::jsonb, %s, %s, %s)
               ON CONFLICT (idempotency_key) DO UPDATE
                 SET idempotency_key = EXCLUDED.idempotency_key
               RETURNING id::text, reference_code, job_type, status, payload, attempts, max_attempts""",
            (job_id, reference, job_type.strip(), _json(payload), idempotency_key, max_attempts, priority),
        )
        result = _row(cursor)
    if result is None:
        raise RuntimeError("enqueue did not return a job")
    result["created"] = result["id"] == job_id
    return result

def claim_next_job(
    connection_factory: Callable[[], Any],
    worker_id: str,
    lease_seconds: int = 120,
) -> dict[str, Any] | None:
    if not worker_id or len(worker_id) > 160:
        raise ValueError("worker_id is required and must be at most 160 characters")
    if not 10 <= lease_seconds <= 3600:
        raise ValueError("lease_seconds must be between 10 and 3600")
    lease_token = str(uuid.uuid4())
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_jobs
               SET status='failed', error=COALESCE(error, 'Lease expired after final attempt'),
                   lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                   updated_at=NOW(), completed_at=NOW()
               WHERE status='running' AND lease_expires_at < NOW() AND attempts >= max_attempts"""
        )
        cursor.execute(
            """WITH candidate AS (
                 SELECT id FROM intraday_jobs
                 WHERE attempts < max_attempts
                   AND (
                     (status IN ('queued','retry') AND available_at <= NOW())
                     OR (status='running' AND lease_expires_at < NOW())
                   )
                 ORDER BY priority DESC, available_at, created_at
                 FOR UPDATE SKIP LOCKED
                 LIMIT 1
               )
               UPDATE intraday_jobs AS job
               SET status='running', attempts=job.attempts+1,
                   lease_owner=%s, lease_token=%s::uuid,
                   lease_expires_at=NOW() + (%s * INTERVAL '1 second'),
                   updated_at=NOW()
               FROM candidate
               WHERE job.id=candidate.id
               RETURNING job.id::text, job.reference_code, job.job_type, job.status,
                         job.payload, job.attempts, job.max_attempts,
                         job.lease_token::text, job.progress_current, job.progress_total""",
            (worker_id, lease_token, lease_seconds),
        )
        result = _row(cursor)
    return result

def record_progress(
    connection_factory: Callable[[], Any],
    job_id: str,
    lease_token: str,
    current: int,
    total: int | None = None,
    message: str = "",
    lease_seconds: int = 120,
) -> bool:
    if not 10 <= lease_seconds <= 3600:
        raise ValueError("lease_seconds must be between 10 and 3600")
    if not isinstance(current, int) or current < 0:
        raise ValueError("current progress must be a non-negative integer")
    if total is not None and (not isinstance(total, int) or total < current):
        raise ValueError("total must be an integer greater than or equal to current")
    detail = str(message)[:1000]
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_jobs
               SET progress_current=%s, progress_total=%s, progress_message=%s,
                   lease_expires_at=NOW() + (%s * INTERVAL '1 second'), updated_at=NOW()
               WHERE id=%s::uuid AND status='running' AND lease_token=%s::uuid
               RETURNING id""",
            (current, total, detail, lease_seconds, job_id, lease_token),
        )
        if cursor.fetchone() is None:
            return False
        cursor.execute(
            """INSERT INTO intraday_job_events
               (job_id, event_type, progress_current, progress_total, detail)
               VALUES (%s::uuid, 'progress', %s, %s, %s)""",
            (job_id, current, total, detail),
        )
    return True

def renew_job_lease(
    connection_factory: Callable[[], Any],
    job_id: str,
    lease_token: str,
    lease_seconds: int = 120,
) -> bool:
    if not 10 <= lease_seconds <= 3600:
        raise ValueError("lease_seconds must be between 10 and 3600")
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE __TABLE__
               SET lease_expires_at=NOW() + (%s * INTERVAL '1 second'), updated_at=NOW()
               WHERE id=%s::uuid AND status='running' AND lease_token=%s::uuid
               RETURNING id""",
            (lease_seconds, job_id, lease_token),
        )
        return cursor.fetchone() is not None

def complete_job(
    connection_factory: Callable[[], Any],
    job_id: str,
    lease_token: str,
    result: dict[str, Any],
    notification: dict[str, str] | None = None,
) -> bool:
    if not isinstance(result, dict):
        raise ValueError("result must be a JSON object")
    _assert_no_sensitive_keys(result, "result")
    encoded = _json(result)
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_jobs
               SET status='succeeded', result=%s::jsonb, error=NULL,
                   lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                   updated_at=NOW(), completed_at=NOW()
               WHERE id=%s::uuid AND status='running' AND lease_token=%s::uuid
               RETURNING id""",
            (encoded, job_id, lease_token),
        )
        if cursor.fetchone() is None:
            return False
        cursor.execute(
            """INSERT INTO intraday_job_events (job_id, event_type, detail)
               VALUES (%s::uuid, 'completed', 'Job completed successfully')""",
            (job_id,),
        )
        if notification is not None:
            recipient = notification.get("recipient_id", "").strip()
            kind = notification.get("kind", "completed").strip()
            message = notification.get("message", "").strip()
            if not recipient or not kind or not message:
                raise ValueError("notification requires recipient_id, kind and message")
            cursor.execute(
                """INSERT INTO intraday_notification_outbox
                   (id, job_id, recipient_id, notification_kind, message_text, state)
                   VALUES (%s::uuid, %s::uuid, %s, %s, %s, 'queued')
                   ON CONFLICT (job_id, recipient_id, notification_kind) DO NOTHING""",
                (str(uuid.uuid4()), job_id, recipient, kind, message[:3900]),
            )
    return True

def fail_job(
    connection_factory: Callable[[], Any],
    job_id: str,
    lease_token: str,
    error: str,
    retryable: bool = True,
    retry_delay_seconds: int = 60,
) -> str | None:
    if not 1 <= retry_delay_seconds <= 86400:
        raise ValueError("retry_delay_seconds must be between 1 and 86400")
    safe_error = str(error).replace("\x00", "")[:2000]
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_jobs
               SET status=CASE WHEN %s AND attempts < max_attempts THEN 'retry' ELSE 'failed' END,
                   error=%s,
                   available_at=CASE WHEN %s AND attempts < max_attempts
                                     THEN NOW() + (%s * INTERVAL '1 second')
                                     ELSE available_at END,
                   lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                   updated_at=NOW(),
                   completed_at=CASE WHEN NOT (%s AND attempts < max_attempts) THEN NOW() ELSE NULL END
               WHERE id=%s::uuid AND status='running' AND lease_token=%s::uuid
               RETURNING status""",
            (retryable, safe_error, retryable, retry_delay_seconds, retryable, job_id, lease_token),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        status = row[0] if not isinstance(row, dict) else row["status"]
        cursor.execute(
            """INSERT INTO intraday_job_events (job_id, event_type, detail)
               VALUES (%s::uuid, %s, %s)""",
            (job_id, status, safe_error[:1000]),
        )
    return status

def get_job_by_reference(connection_factory: Callable[[], Any], reference_code: str) -> dict[str, Any] | None:
    if not isinstance(reference_code, str) or not reference_code.strip():
        raise ValueError("reference_code is required")
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """SELECT id::text, reference_code, job_type, status, payload, result, error,
                      progress_current, progress_total, progress_message, attempts, max_attempts,
                      created_at, updated_at, completed_at
               FROM intraday_jobs WHERE reference_code=%s""",
            (reference_code.strip().upper(),),
        )
        return _row(cursor)

def list_job_events(connection_factory: Callable[[], Any], reference_code: str, limit: int = 100) -> list[dict[str, Any]]:
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500")
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """SELECT events.event_type, events.progress_current, events.progress_total,
                      events.detail, events.created_at
               FROM intraday_job_events events
               JOIN intraday_jobs jobs ON jobs.id=events.job_id
               WHERE jobs.reference_code=%s ORDER BY events.id DESC LIMIT %s""",
            (reference_code.strip().upper(), limit),
        )
        rows = cursor.fetchall()
        names = [column.name for column in cursor.description]
    return [dict(zip(names, row)) if not isinstance(row, dict) else dict(row) for row in rows]

def claim_notification(connection_factory: Callable[[], Any], lease_seconds: int = 60) -> dict[str, Any] | None:
    if not 10 <= lease_seconds <= 600:
        raise ValueError("lease_seconds must be between 10 and 600")
    token = str(uuid.uuid4())
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_notification_outbox
               SET state='failed', last_error=COALESCE(last_error, 'Notification lease expired after final attempt'),
                   lease_token=NULL, lease_expires_at=NULL
               WHERE state='sending' AND lease_expires_at < NOW() AND attempts >= 5"""
        )
        cursor.execute(
            """WITH candidate AS (
                 SELECT id FROM intraday_notification_outbox
                 WHERE (state IN ('queued','retry') AND available_at <= NOW())
                    OR (state='sending' AND lease_expires_at < NOW())
                 ORDER BY available_at, created_at
                 FOR UPDATE SKIP LOCKED LIMIT 1
               )
               UPDATE intraday_notification_outbox AS item
               SET state='sending', attempts=item.attempts+1,
                   lease_token=%s::uuid,
                   lease_expires_at=NOW() + (%s * INTERVAL '1 second')
               FROM candidate WHERE item.id=candidate.id
               RETURNING item.id::text, item.job_id::text, item.recipient_id,
                         item.notification_kind, item.message_text, item.attempts,
                         item.lease_token::text""",
            (token, lease_seconds),
        )
        return _row(cursor)

def mark_notification_sent(connection_factory: Callable[[], Any], notification_id: str, lease_token: str) -> bool:
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_notification_outbox
               SET state='sent', delivered_at=NOW(), lease_token=NULL, lease_expires_at=NULL,
                   last_error=NULL
               WHERE id=%s::uuid AND state='sending' AND lease_token=%s::uuid
               RETURNING id""",
            (notification_id, lease_token),
        )
        return cursor.fetchone() is not None

def mark_notification_failed(
    connection_factory: Callable[[], Any],
    notification_id: str,
    lease_token: str,
    error: str,
    max_attempts: int = 5,
    retry_delay_seconds: int = 120,
) -> str | None:
    if not 1 <= max_attempts <= 20 or not 1 <= retry_delay_seconds <= 86400:
        raise ValueError("notification retry limits are out of range")
    safe_error = str(error).replace("\x00", "")[:1000]
    with connection_factory() as conn, conn.cursor() as cursor:
        cursor.execute(
            """UPDATE intraday_notification_outbox
               SET state=CASE WHEN attempts < %s THEN 'retry' ELSE 'failed' END,
                   available_at=CASE WHEN attempts < %s
                                     THEN NOW() + (%s * INTERVAL '1 second')
                                     ELSE available_at END,
                   last_error=%s, lease_token=NULL, lease_expires_at=NULL
               WHERE id=%s::uuid AND state='sending' AND lease_token=%s::uuid
               RETURNING state""",
            (max_attempts, max_attempts, retry_delay_seconds, safe_error,
             notification_id, lease_token),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return row[0] if not isinstance(row, dict) else row["state"]

def format_completion_message(reference_code: str, job_type: str, status: str, summary: str) -> str:
    return (
        f"✅ {job_type.upper()} — {status.upper()}\n"
        f"Reference: {reference_code}\n"
        f"{str(summary)[:3500]}"
    )

def validate_job_lookup(chat_id: Any, owner_id: Any, reference: str) -> str:
    """Return FORBIDDEN, INVALID_REFERENCE, or the normalized valid reference."""
    if not owner_id or str(chat_id) != str(owner_id):
        return "FORBIDDEN"
    normalized = str(reference or "").strip().upper()
    pattern = rf"{REFERENCE_PREFIX}-[A-F0-9]{{10}}"
    if not re.fullmatch(pattern, normalized):
        return "INVALID_REFERENCE"
    return normalized

def format_job_status(job: dict[str, Any]) -> str:
    """Render a safe, compact status view without exposing payloads or raw errors."""
    if not isinstance(job, dict):
        raise ValueError("job must be a dictionary")
    reference = str(job.get("reference_code", "UNKNOWN"))
    job_type = str(job.get("job_type", "job"))
    status = str(job.get("status", "unknown")).upper()
    current = int(job.get("progress_current") or 0)
    total = job.get("progress_total")
    if isinstance(total, int) and total > 0:
        progress = f"{current}/{total} ({min(100, int(current * 100 / total))}%)"
    else:
        progress = "not reported"
    lines = [
        f"Task: {job_type}",
        f"Reference: {reference}",
        f"Status: {status}",
        f"Progress: {progress}",
        f"Attempts: {job.get('attempts', 0)}/{job.get('max_attempts', 0)}",
    ]
    result = job.get("result")
    if status == "SUCCEEDED" and isinstance(result, dict) and result.get("summary"):
        lines.append("Summary: " + str(result["summary"])[:500])
    elif status == "FAILED":
        lines.append("Error: failure details are recorded in the job event log.")
    return "\\n".join(lines)

def run_one_job(
    connection_factory: Callable[[], Any],
    worker_id: str,
    handlers: dict[str, Callable[[dict[str, Any], Callable[..., bool]], dict[str, Any]]],
    notification_recipient: str | None = None,
) -> dict[str, Any] | None:
    """Run one claimed job. The caller owns worker lifecycle and scheduling."""
    job = claim_next_job(connection_factory, worker_id)
    if job is None:
        return None

    def progress(current: int, total: int | None = None, message: str = "") -> bool:
        return record_progress(connection_factory, job["id"], job["lease_token"],
                               current, total, message)

    handler = handlers.get(job["job_type"])
    if handler is None:
        status = fail_job(connection_factory, job["id"], job["lease_token"],
                          "No handler registered for job type", retryable=False)
        return {"reference_code": job["reference_code"], "status": status or "lease_lost"}

    try:
        result = handler(job["payload"], progress)
        message = format_completion_message(
            job["reference_code"], job["job_type"], "completed",
            str(result.get("summary", "Job completed")),
        )
        notification = (
            {"recipient_id": notification_recipient, "kind": "completed", "message": message}
            if notification_recipient else None
        )
        ok = complete_job(connection_factory, job["id"], job["lease_token"], result, notification)
        return {"reference_code": job["reference_code"], "status": "succeeded" if ok else "lease_lost"}
    except Exception as exc:
        status = fail_job(connection_factory, job["id"], job["lease_token"],
                          f"{type(exc).__name__}: job handler failed", retryable=True)
        return {"reference_code": job["reference_code"], "status": status or "lease_lost"}

def send_claimed_telegram_notification(
    connection_factory: Callable[[], Any],
    bot_token: str,
    post: Callable[..., Any],
) -> dict[str, Any] | None:
    """Deliver one outbox item. Token is supplied at call time and never persisted/logged."""
    if not bot_token:
        raise ValueError("bot_token is required")
    item = claim_notification(connection_factory)
    if item is None:
        return None
    try:
        response = post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": item["recipient_id"], "text": item["message_text"]},
            timeout=15,
        )
        response.raise_for_status()
        ok = mark_notification_sent(connection_factory, item["id"], item["lease_token"])
        return {"sent": bool(ok), "notification_id": item["id"]}
    except Exception as exc:
        state = mark_notification_failed(
            connection_factory, item["id"], item["lease_token"],
            f"{type(exc).__name__}: delivery failed",
        )
        return {"sent": False, "state": state or "lease_lost", "notification_id": item["id"]}
