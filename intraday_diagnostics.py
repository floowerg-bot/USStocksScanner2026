"""Persistent per-symbol diagnostics for the core Intraday scanner.

This module is observational only: it does not alter signals, risk gates,
recommendation persistence, Telegram delivery, or execution permissions.
"""
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import intraday_state as state

logger = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")


def initialize_intraday_diagnostics():
    """Create the append-only scan diagnostic ledger idempotently."""
    statements = [
        """
        CREATE TABLE IF NOT EXISTS intraday_scan_diagnostics (
            id BIGSERIAL PRIMARY KEY,
            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,
            scan_id TEXT NOT NULL,
            scanned_at TIMESTAMPTZ NOT NULL,
            source TEXT NOT NULL DEFAULT 'automatic',
            symbol TEXT NOT NULL,
            status TEXT,
            signal TEXT,
            score NUMERIC(12, 4),
            data_quality JSONB NOT NULL DEFAULT '{}'::jsonb,
            history_quality JSONB NOT NULL DEFAULT '{}'::jsonb,
            diagnostic JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(account_scope, scan_id, symbol)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_intraday_scan_diag_session
        ON intraday_scan_diagnostics(account_scope, session_date, scanned_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_intraday_scan_diag_symbol
        ON intraday_scan_diagnostics(account_scope, symbol, scanned_at DESC)
        """,
    ]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    return {"success": True, "table": "intraday_scan_diagnostics"}


def persist_intraday_scan_diagnostics(scan_result, source="automatic", scanned_at=None):
    """Persist one diagnostic row per scanned symbol, best-effort."""
    scanned_at = scanned_at or datetime.now(NY)
    if scanned_at.tzinfo is None:
        raise ValueError("scanned_at must be timezone-aware")
    scan_id = str(
        scan_result.get("scan_id")
        or scan_result.get("timestamp")
        or scanned_at.astimezone(NY).isoformat()
    )
    rows = scan_result.get("results", []) if isinstance(scan_result, dict) else []
    valid_rows = [
        row for row in rows
        if isinstance(row, dict) and str(row.get("symbol") or "").strip()
    ]
    saved = 0
    errors = 0
    if not valid_rows:
        return {"success": True, "saved": 0, "errors": 0, "scan_id": scan_id}

    try:
        with state._connect() as conn:
            with conn.cursor() as cur:
                for row in valid_rows:
                    symbol = str(row["symbol"]).strip().upper()
                    diagnostic = {
                        "direction": row.get("direction"),
                        "reason": row.get("reason"),
                        "entry_ready": row.get("entry_ready"),
                        "execution_ready": row.get("execution_ready"),
                        "execution_candidate": row.get("execution_candidate"),
                        "risk_check": row.get("risk_check"),
                        "trade_levels": row.get("trade_levels"),
                        "failed_conditions": row.get("failed_conditions"),
                        "status": row.get("status"),
                    }
                    try:
                        cur.execute(
                            """
                            INSERT INTO intraday_scan_diagnostics(
                                account_scope, session_date, scan_id, scanned_at,
                                source, symbol, status, signal, score,
                                data_quality, history_quality, diagnostic
                            )
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)
                            ON CONFLICT(account_scope, scan_id, symbol) DO UPDATE SET
                                status=EXCLUDED.status,
                                signal=EXCLUDED.signal,
                                score=EXCLUDED.score,
                                data_quality=EXCLUDED.data_quality,
                                history_quality=EXCLUDED.history_quality,
                                diagnostic=EXCLUDED.diagnostic
                            """,
                            (
                                state._account_scope(),
                                scanned_at.astimezone(NY).date(),
                                scan_id,
                                scanned_at,
                                str(source or "automatic")[:40],
                                symbol,
                                str(row.get("status") or "UNKNOWN")[:80],
                                str(row.get("signal") or "")[:40],
                                row.get("score"),
                                json.dumps(row.get("data_quality") or {}, default=str),
                                json.dumps(row.get("history_quality") or {}, default=str),
                                json.dumps(diagnostic, default=str),
                            ),
                        )
                        saved += 1
                    except Exception:
                        errors += 1
                        logger.exception("Intraday diagnostic persistence failed for %s", symbol)
    except Exception:
        errors += len(valid_rows) - saved
        logger.exception("Intraday diagnostic database connection failed.")
    return {"success": errors == 0, "saved": saved, "errors": errors, "scan_id": scan_id}
