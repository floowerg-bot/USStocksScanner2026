"""Persistent task registry shared by Intraday and authenticated companion services."""
import json
import secrets
from datetime import datetime, timezone

from intraday_state import _connect


def initialize_task_store():
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS chatgpt_task_registry (
                    task_id TEXT PRIMARY KEY,
                    reference_code TEXT,
                    project TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    symbols TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                    requested_count INTEGER NOT NULL DEFAULT 0,
                    completed_count INTEGER NOT NULL DEFAULT 0,
                    progress JSONB NOT NULL DEFAULT '{}'::jsonb,
                    result_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
                    error TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    completed_at TIMESTAMPTZ
                )
            """)
            cur.execute("""
                ALTER TABLE chatgpt_task_registry
                ADD COLUMN IF NOT EXISTS reference_code TEXT
            """)
            # Give older tasks stable, deterministic references without changing
            # their original task IDs or result payloads.
            cur.execute("""
                UPDATE chatgpt_task_registry
                SET reference_code =
                    UPPER(LEFT(project, 2)) || '-' ||
                    TO_CHAR(created_at AT TIME ZONE 'UTC', 'YYYYMMDD') || '-' ||
                    UPPER(SUBSTRING(MD5(task_id) FROM 1 FOR 6))
                WHERE reference_code IS NULL
            """)
            cur.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS
                idx_chatgpt_task_registry_reference
                ON chatgpt_task_registry(reference_code)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_chatgpt_task_registry_recent
                ON chatgpt_task_registry (project, created_at DESC)
            """)
    return {"success": True, "table": "chatgpt_task_registry"}


def _new_reference(project):
    prefix = "SW" if str(project).lower().startswith("swing") else "IN"
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"{prefix}-{day}-{secrets.token_hex(3).upper()}"


def create_task(task_id, project, task_type, symbols, feed=None):
    normalized = list(dict.fromkeys(
        str(s).strip().upper() for s in (symbols or []) if str(s).strip()
    ))
    progress = {"completed": 0, "total": len(normalized), "feed": feed}
    reference_code = _new_reference(project)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO chatgpt_task_registry
                    (task_id, reference_code, project, task_type, status, symbols,
                     requested_count, completed_count, progress)
                VALUES (%s, %s, %s, %s, 'running', %s, %s, 0, %s::jsonb)
            """, (
                str(task_id), reference_code, project, task_type, normalized,
                len(normalized), json.dumps(progress, ensure_ascii=False),
            ))
    return {
        "task_id": str(task_id),
        "reference_code": reference_code,
        "status": "running",
    }


def update_task_progress(task_id, progress, status="running"):
    data = dict(progress or {})
    completed = int(data.get("completed", 0) or 0)
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE chatgpt_task_registry
                SET status=%s, completed_count=%s, progress=%s::jsonb,
                    updated_at=NOW()
                WHERE task_id=%s
            """, (
                str(status), completed,
                json.dumps(data, ensure_ascii=False, default=str), str(task_id),
            ))
            if cur.rowcount != 1:
                raise LookupError("Task reference was not found")
    return True


def finish_task(task_id, status, result=None, error=None):
    allowed = {"completed", "completed_with_coverage_gaps", "failed"}
    if status not in allowed:
        raise ValueError("Invalid terminal task status")
    fields = (
        "period_days", "feed", "symbols_requested", "symbols_backtested",
        "total_trades", "resolved_trades", "target_hits", "stop_hits",
        "expired", "win_rate_pct", "failed_signal_rate_pct",
        "average_return_pct", "expectancy_pct_per_trade", "average_mfe_pct",
        "average_mae_pct", "average_time_to_target_minutes",
        "slippage_bps_per_side", "fee_bps_per_side", "coverage_errors",
        "exit_variant_analysis", "execution_mode", "orders_submitted",
        "report_date", "report_type", "recommendations_count", "success_rate_pct", "source",
        "status_detail",
    )
    summary = {key: result[key] for key in fields if key in (result or {})}
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE chatgpt_task_registry
                SET status=%s, result_summary=%s::jsonb, error=%s,
                    updated_at=NOW(), completed_at=NOW()
                WHERE task_id=%s
            """, (
                status, json.dumps(summary, ensure_ascii=False, default=str),
                str(error)[:500] if error else None, str(task_id),
            ))
            if cur.rowcount != 1:
                raise LookupError("Task reference was not found")
    return True


def get_task_reference(task_id):
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT reference_code FROM chatgpt_task_registry WHERE task_id=%s",
                (str(task_id),),
            )
            row = cur.fetchone()
    return row[0] if row else None


def get_task_by_reference(reference_code):
    reference = str(reference_code or "").strip().upper()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT reference_code, project, task_type, status, symbols,
                       requested_count, completed_count, progress,
                       result_summary, error, created_at, updated_at, completed_at
                FROM chatgpt_task_registry
                WHERE UPPER(reference_code)=%s
                LIMIT 1
            """, (reference,))
            row = cur.fetchone()
    if not row:
        return None
    keys = (
        "reference_code", "project", "task_type", "status", "symbols",
        "requested_count", "completed_count", "progress", "result_summary",
        "error", "created_at", "updated_at", "completed_at",
    )
    return dict(zip(keys, row))
