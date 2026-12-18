"""Persistent per-symbol ODR diagnostics, including NO_SETUP and data errors."""
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import intraday_state as state

logger = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")


def initialize_odr_diagnostics():
    statements = [
        """
        CREATE TABLE IF NOT EXISTS intraday_odr_scan_diagnostics (
            id BIGSERIAL PRIMARY KEY,
            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,
            scan_id TEXT NOT NULL,
            scanned_at TIMESTAMPTZ NOT NULL,
            symbol TEXT NOT NULL,
            status TEXT NOT NULL,
            reason TEXT,
            data_bars INTEGER,
            diagnostic JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(account_scope, scan_id, symbol)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_odr_scan_diag_session
        ON intraday_odr_scan_diagnostics(account_scope, session_date, scanned_at DESC)
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_odr_scan_diag_symbol
        ON intraday_odr_scan_diagnostics(account_scope, symbol, scanned_at DESC)
        """,
    ]
    with state._connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    return {"success": True, "table": "intraday_odr_scan_diagnostics"}


def persist_odr_scan_diagnostics(scan_result, scanned_at=None):
    """Persist all ODR outcomes and symbol errors as one atomic DB batch."""
    scanned_at = scanned_at or datetime.now(NY)
    if scanned_at.tzinfo is None:
        raise ValueError("scanned_at must be timezone-aware")
    scan_id = str(
        scan_result.get("scan_id")
        or scan_result.get("timestamp")
        or scanned_at.astimezone(NY).isoformat()
    )
    rows = []
    for item in scan_result.get("results", []) if isinstance(scan_result, dict) else []:
        if isinstance(item, dict) and item.get("symbol"):
            rows.append({
                "symbol": str(item["symbol"]).strip().upper(),
                "status": str(item.get("status") or "UNKNOWN").upper(),
                "reason": item.get("reason"),
                "data_bars": item.get("data_bars"),
                "diagnostic": item,
            })
    for item in scan_result.get("errors", []) if isinstance(scan_result, dict) else []:
        if isinstance(item, dict) and item.get("symbol"):
            rows.append({
                "symbol": str(item["symbol"]).strip().upper(),
                "status": "SCAN_ERROR",
                "reason": item.get("error"),
                "data_bars": None,
                "diagnostic": item,
            })
    rows = [row for row in rows if row["symbol"]]
    if not rows:
        return {"success": True, "saved": 0, "errors": 0, "scan_id": scan_id}
    try:
        with state._connect() as conn:
            with conn.cursor() as cur:
                for row in rows:
                    cur.execute(
                        """
                        INSERT INTO intraday_odr_scan_diagnostics(
                            account_scope, session_date, scan_id, scanned_at,
                            symbol, status, reason, data_bars, diagnostic
                        )
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                        ON CONFLICT(account_scope, scan_id, symbol) DO UPDATE SET
                            status=EXCLUDED.status,
                            reason=EXCLUDED.reason,
                            data_bars=EXCLUDED.data_bars,
                            diagnostic=EXCLUDED.diagnostic
                        """,
                        (
                            state._account_scope(),
                            scanned_at.astimezone(NY).date(),
                            scan_id,
                            scanned_at,
                            row["symbol"],
                            row["status"][:80],
                            str(row["reason"] or "")[:500],
                            row["data_bars"],
                            json.dumps(row["diagnostic"], default=str),
                        ),
                    )
        return {"success": True, "saved": len(rows), "errors": 0, "scan_id": scan_id}
    except Exception:
        logger.exception("ODR diagnostic batch persistence failed.")
        return {"success": False, "saved": 0, "errors": len(rows), "scan_id": scan_id}
