"""Persistent, read-only archive for Intraday opening and closing reports."""
import hashlib
import hmac
import json
import secrets
from datetime import date

import intraday_state as state

TABLE_NAME = "intraday_report_archive"


def new_report_access_token():
    """Create an unguessable bearer token for one archived report."""
    return secrets.token_urlsafe(32)


def initialize_report_archive():
    statements = [
        """
        CREATE TABLE IF NOT EXISTS intraday_report_archive (
            account_scope TEXT NOT NULL,
            report_id TEXT NOT NULL,
            report_type TEXT NOT NULL CHECK (report_type IN ('opening', 'closing')),
            session_date DATE NOT NULL,
            access_token_hash TEXT NOT NULL,
            image_png BYTEA NOT NULL,
            report_data JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (account_scope, report_id),
            UNIQUE (account_scope, session_date, report_type)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_intraday_report_archive_latest
        ON intraday_report_archive (account_scope, report_type, session_date DESC)
        """,
        """
        CREATE TABLE IF NOT EXISTS intraday_report_delivery (
            account_scope TEXT NOT NULL,
            report_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('SENDING', 'SENT', 'FAILED')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ,
            PRIMARY KEY (account_scope, report_id)
        )
        """,
    ]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    return {"success": True, "table": TABLE_NAME}


def save_report_archive(report_id, report_type, session_date, access_token, image_png, report_data):
    if not isinstance(report_id, str) or not report_id.strip():
        raise ValueError("report_id is required")
    if report_type not in ("opening", "closing"):
        raise ValueError("report_type must be opening or closing")
    if isinstance(session_date, str):
        session_date = date.fromisoformat(session_date)
    if not isinstance(session_date, date):
        raise ValueError("session_date must be a date")
    if not isinstance(access_token, str) or len(access_token) < 32:
        raise ValueError("A strong report access token is required")
    if not isinstance(image_png, (bytes, bytearray, memoryview)) or not image_png:
        raise ValueError("PNG image bytes are required")
    if not isinstance(report_data, dict):
        raise ValueError("report_data must be an object")

    payload = json.dumps(report_data, ensure_ascii=False, default=str)
    token_hash = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
    account_scope = state._account_scope()
    sql = """
        INSERT INTO intraday_report_archive (
            account_scope, report_id, report_type, session_date,
            access_token_hash, image_png, report_data
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (account_scope, report_id)
        DO UPDATE SET
            report_type = EXCLUDED.report_type,
            session_date = EXCLUDED.session_date,
            access_token_hash = EXCLUDED.access_token_hash,
            image_png = EXCLUDED.image_png,
            report_data = EXCLUDED.report_data,
            created_at = NOW()
    """
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    account_scope, report_id, report_type, session_date,
                    token_hash, bytes(image_png), payload,
                ),
            )
    return {"success": True, "report_id": report_id, "report_type": report_type}



def claim_report_delivery(report_id):
    """Atomically claim one report delivery; SENT/SENDING reports are never resent."""
    if not isinstance(report_id, str) or not report_id.strip():
        raise ValueError("report_id is required")
    sql = """
        INSERT INTO intraday_report_delivery (
            account_scope, report_id, status
        )
        VALUES (%s, %s, 'SENDING')
        ON CONFLICT (account_scope, report_id)
        DO UPDATE SET
            status = 'SENDING',
            updated_at = NOW(),
            completed_at = NULL
        WHERE intraday_report_delivery.status = 'FAILED'
        RETURNING report_id
    """
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (state._account_scope(), report_id))
            row = cur.fetchone()
    return bool(row)


def complete_report_delivery(report_id, status):
    """Persist the terminal result for a claimed report delivery."""
    if status not in ("SENT", "FAILED"):
        raise ValueError("status must be SENT or FAILED")
    sql = """
        UPDATE intraday_report_delivery
        SET status = %s, updated_at = NOW(), completed_at = NOW()
        WHERE account_scope = %s AND report_id = %s AND status = 'SENDING'
        RETURNING report_id
    """
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (status, state._account_scope(), report_id))
            row = cur.fetchone()
    return bool(row)

def get_report_archive(report_id, access_token):
    if not isinstance(report_id, str) or not isinstance(access_token, str):
        return None
    sql = """
        SELECT report_id, report_type, session_date, access_token_hash,
               image_png, report_data, created_at
        FROM intraday_report_archive
        WHERE account_scope = %s AND report_id = %s
        LIMIT 1
    """
    with state._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (state._account_scope(), report_id))
            row = cur.fetchone()
    provided_hash = hashlib.sha256(access_token.encode("utf-8")).hexdigest()
    if not row or not hmac.compare_digest(str(row["access_token_hash"]), provided_hash):
        return None
    return {
        "report_id": row["report_id"],
        "report_type": row["report_type"],
        "session_date": row["session_date"],
        "image_png": bytes(row["image_png"]),
        "report_data": row["report_data"],
        "created_at": row["created_at"],
    }
