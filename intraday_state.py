"""
INTRADAY STATE V1.1

Persistent session state using Neon PostgreSQL.

Features:
- Session baseline captured before market open.
- Baseline stored exactly once.
- Optional cash-flow verification.
- Unverified P/L is informational only.
- Unverified P/L cannot authorize trading risk.
- Persistent equity snapshots.

No Alpaca API calls.
No trading orders.
No changes to Swing V10.
"""

import os
import logging

from datetime import datetime, date, time
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row


logger = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")

DATABASE_URL = os.getenv("DATABASE_URL")

ACCOUNT_SCOPE = os.getenv(
    "INTRADAY_ACCOUNT_SCOPE",
    "alpaca_paper",
).strip()

BASELINE_START = time(9, 25)
MARKET_OPEN = time(9, 30)

DB_CONNECT_TIMEOUT = 10


# ==========================================================
# VALIDATION
# ==========================================================

def _to_decimal(value, field_name):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid {field_name}")

    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid {field_name}")

    if not number.is_finite():
        raise ValueError(f"Invalid {field_name}")

    return number


def _positive_equity(value):
    number = _to_decimal(value, "account equity")

    if number <= 0:
        raise ValueError("Account equity must be positive")

    return number


def _aware_datetime(value=None):
    if value is None:
        return datetime.now(UTC)

    if not isinstance(value, datetime):
        raise ValueError("Timestamp must be a datetime")

    if value.tzinfo is None:
        raise ValueError("Timestamp must be timezone-aware")

    return value.astimezone(UTC)


def _session_date(value=None):
    if value is None:
        return datetime.now(NY).date()

    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError(
                "Session datetime must be timezone-aware"
            )

        return value.astimezone(NY).date()

    if isinstance(value, date):
        return value

    raise ValueError("Invalid session date")


def _account_scope():
    if not ACCOUNT_SCOPE:
        raise ValueError("Account scope is missing")

    return ACCOUNT_SCOPE


# ==========================================================
# DATABASE CONNECTION
# ==========================================================

def _connect():
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL environment variable is missing"
        )

    return psycopg.connect(
        DATABASE_URL,
        connect_timeout=DB_CONNECT_TIMEOUT,
        row_factory=dict_row,
    )


# ==========================================================
# DATABASE INITIALIZATION
# ==========================================================

def initialize_intraday_state():
    statements = [
        """
        CREATE TABLE IF NOT EXISTS intraday_sessions (
            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,
            session_start_equity NUMERIC(20, 6) NOT NULL,
            captured_at TIMESTAMPTZ NOT NULL,
            baseline_valid BOOLEAN NOT NULL,
            baseline_reason TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (account_scope, session_date)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS intraday_equity_snapshots (
            id BIGSERIAL PRIMARY KEY,
            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,
            current_equity NUMERIC(20, 6) NOT NULL,
            net_cash_flows NUMERIC(20, 6),
            cash_flows_verified BOOLEAN NOT NULL,
            daily_pnl NUMERIC(20, 6),
            snapshot_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_intraday_snapshots_session
        ON intraday_equity_snapshots (
            account_scope,
            session_date,
            snapshot_at
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS intraday_cashflow_verifications (
            id BIGSERIAL PRIMARY KEY,
            account_scope TEXT NOT NULL,
            session_date DATE NOT NULL,
            baseline_captured_at TIMESTAMPTZ NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL,
            verification_status BOOLEAN NOT NULL,
            net_cash_flows NUMERIC(20, 6),
            activity_count INTEGER NOT NULL DEFAULT 0,
            page_count INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL,
            activity_types_summary TEXT,
            reason TEXT NOT NULL,
            error_type TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS
        idx_intraday_cashflow_verifications_session
        ON intraday_cashflow_verifications (
            account_scope,
            session_date,
            checked_at DESC
        )
        """,
    ]

    with _connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)

            # Upgrade existing V1.0 installations safely.
            cur.execute("""
                ALTER TABLE intraday_equity_snapshots
                ADD COLUMN IF NOT EXISTS
                cash_flows_verified BOOLEAN NOT NULL DEFAULT FALSE
            """)

            cur.execute("""
                ALTER TABLE intraday_equity_snapshots
                ALTER COLUMN net_cash_flows DROP NOT NULL
            """)

            cur.execute("""
                ALTER TABLE intraday_equity_snapshots
                ALTER COLUMN daily_pnl DROP NOT NULL
            """)

    return {
        "success": True,
        "version": "1.1",
        "message": "Intraday state tables initialized",
    }


# ==========================================================
# SESSION BASELINE
# ==========================================================

def record_session_start(
    session_start_equity,
    captured_at=None,
    session_date=None,
):
    equity = _positive_equity(session_start_equity)

    captured_at = _aware_datetime(captured_at)
    captured_ny = captured_at.astimezone(NY)

    target_date = _session_date(session_date)

    if captured_ny.date() != target_date:
        raise ValueError(
            "Capture date does not match session date"
        )

    start_dt = datetime.combine(
        target_date,
        BASELINE_START,
        tzinfo=NY,
    )

    open_dt = datetime.combine(
        target_date,
        MARKET_OPEN,
        tzinfo=NY,
    )

    baseline_valid = (
        start_dt <= captured_ny < open_dt
    )

    if baseline_valid:
        reason = "Baseline captured before market open"
    elif captured_ny < start_dt:
        reason = "Baseline captured too early"
    else:
        reason = "Baseline captured at or after market open"

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO intraday_sessions (
                    account_scope,
                    session_date,
                    session_start_equity,
                    captured_at,
                    baseline_valid,
                    baseline_reason
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (account_scope, session_date)
                DO NOTHING
                RETURNING *
                """,
                (
                    _account_scope(),
                    target_date,
                    equity,
                    captured_at,
                    baseline_valid,
                    reason,
                ),
            )

            inserted = cur.fetchone()

            if inserted is not None:
                state = inserted
                created = True
            else:
                cur.execute(
                    """
                    SELECT *
                    FROM intraday_sessions
                    WHERE account_scope = %s
                    AND session_date = %s
                    """,
                    (_account_scope(), target_date),
                )

                state = cur.fetchone()
                created = False

    if state is None:
        raise RuntimeError(
            "Unable to retrieve session baseline"
        )

    return {
        "created": created,
        "session_date": str(state["session_date"]),
        "session_start_equity": float(
            state["session_start_equity"]
        ),
        "captured_at": state["captured_at"].isoformat(),
        "baseline_valid": state["baseline_valid"],
        "reason": state["baseline_reason"],
    }


# ==========================================================
# LOAD SESSION BASELINE
# ==========================================================

def get_session_start(session_date=None):
    target_date = _session_date(session_date)

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM intraday_sessions
                WHERE account_scope = %s
                AND session_date = %s
                """,
                (_account_scope(), target_date),
            )

            state = cur.fetchone()

    if state is None:
        return {
            "available": False,
            "baseline_valid": False,
            "reason": "Session baseline does not exist",
        }

    return {
        "available": True,
        "session_date": str(state["session_date"]),
        "session_start_equity": float(
            state["session_start_equity"]
        ),
        "captured_at": state["captured_at"].isoformat(),
        "baseline_valid": state["baseline_valid"],
        "reason": state["baseline_reason"],
    }


# ==========================================================
# CASH-FLOW VERIFICATION AUDIT
# ==========================================================

def record_cash_flow_verification(
    baseline_captured_at,
    verified,
    reason,
    session_date=None,
    net_cash_flows=None,
    activity_count=0,
    page_count=0,
    source="alpaca_account_activities",
    activity_types_summary=None,
    error_type=None,
    checked_at=None,
):
    """Persist a read-only reconciliation attempt for later diagnosis."""

    if not isinstance(baseline_captured_at, str):
        raise ValueError("Baseline timestamp is unavailable")

    baseline_time = datetime.fromisoformat(
        baseline_captured_at.replace("Z", "+00:00")
    )

    if baseline_time.tzinfo is None:
        raise ValueError("Baseline timestamp has no timezone")

    if not isinstance(verified, bool):
        raise ValueError("Verification status must be boolean")

    if isinstance(activity_count, bool) or not isinstance(activity_count, int) or activity_count < 0:
        raise ValueError("Invalid activity count")

    if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count < 0:
        raise ValueError("Invalid page count")

    if not isinstance(source, str) or not source.strip():
        raise ValueError("Verification source is required")

    if verified and net_cash_flows is None:
        raise ValueError("Verified cash flows require a net amount")

    cash_flows = (
        _to_decimal(net_cash_flows, "net cash flows")
        if net_cash_flows is not None
        else None
    )

    checked_at = _aware_datetime(checked_at)
    target_date = _session_date(session_date)
    reason = str(reason or "No verification reason supplied")[:1000]
    source = source.strip()[:128]
    error_type = str(error_type)[:128] if error_type else None
    activity_types_summary = (
        str(activity_types_summary)[:1000]
        if activity_types_summary
        else None
    )

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO intraday_cashflow_verifications (
                    account_scope,
                    session_date,
                    baseline_captured_at,
                    checked_at,
                    verification_status,
                    net_cash_flows,
                    activity_count,
                    page_count,
                    source,
                    activity_types_summary,
                    reason,
                    error_type
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    _account_scope(),
                    target_date,
                    baseline_time.astimezone(UTC),
                    checked_at,
                    verified,
                    cash_flows,
                    activity_count,
                    page_count,
                    source,
                    activity_types_summary,
                    reason,
                    error_type,
                ),
            )

    return {
        "saved": True,
        "session_date": str(target_date),
        "checked_at": checked_at.isoformat(),
        "verification_status": verified,
        "activity_count": activity_count,
        "page_count": page_count,
        "source": source,
        "reason": reason,
    }


# ==========================================================
# DAILY P/L
# ==========================================================

def calculate_daily_pnl(
    current_equity,
    net_cash_flows=None,
    session_date=None,
    snapshot_at=None,
    cash_flows_verified=False,
):
    """
    Verified cash flows:
        P/L = current equity - baseline - net cash flows

    Unverified cash flows:
        Estimated P/L = current equity - baseline

    Estimated P/L is informational only.
    It must never authorize trading risk.
    """

    current = _positive_equity(current_equity)

    snapshot_at = _aware_datetime(snapshot_at)
    target_date = _session_date(session_date)

    if snapshot_at.astimezone(NY).date() != target_date:
        raise ValueError(
            "Snapshot date does not match session date"
        )

    if not isinstance(cash_flows_verified, bool):
        raise ValueError(
            "cash_flows_verified must be boolean"
        )

    if cash_flows_verified:
        if net_cash_flows is None:
            raise ValueError(
                "Verified cash flows require a value"
            )

        cash_flows = _to_decimal(
            net_cash_flows,
            "net cash flows",
        )
    else:
        # Preserve an optional unverified estimate.
        cash_flows = (
            _to_decimal(net_cash_flows, "net cash flows")
            if net_cash_flows is not None
            else None
        )

    state = get_session_start(target_date)

    if not state["available"] or not state["baseline_valid"]:
        return {
            "available": False,
            "daily_pnl": None,
            "daily_pnl_verified": False,
            "risk_usable": False,
            "reason": state["reason"],
        }

    baseline = _positive_equity(
        state["session_start_equity"]
    )

    if cash_flows_verified:
        daily_pnl = current - baseline - cash_flows
        pnl_verified = True
        reason = "Daily P/L calculated with verified cash flows"
    else:
        daily_pnl = current - baseline
        pnl_verified = False
        reason = (
            "Estimated P/L only: cash flows are not verified"
        )

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO intraday_equity_snapshots (
                    account_scope,
                    session_date,
                    current_equity,
                    net_cash_flows,
                    cash_flows_verified,
                    daily_pnl,
                    snapshot_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    _account_scope(),
                    target_date,
                    current,
                    cash_flows,
                    pnl_verified,
                    daily_pnl,
                    snapshot_at,
                ),
            )

    return {
        "available": True,
        "session_date": str(target_date),
        "session_start_equity": float(baseline),
        "current_equity": float(current),
        "net_cash_flows": (
            float(cash_flows)
            if cash_flows is not None
            else None
        ),
        "daily_pnl": round(float(daily_pnl), 4),
        "daily_pnl_fraction": round(
            float(daily_pnl / baseline),
            6,
        ),
        "daily_pnl_verified": pnl_verified,
        "risk_usable": pnl_verified,
        "snapshot_at": snapshot_at.isoformat(),
        "baseline_valid": True,
        "reason": reason,
    }


# ==========================================================
# DAILY LOSS GUARD INPUT
# ==========================================================

def get_daily_risk_inputs(
    current_equity,
    net_cash_flows=None,
    session_date=None,
    snapshot_at=None,
    cash_flows_verified=False,
):
    pnl = calculate_daily_pnl(
        current_equity=current_equity,
        net_cash_flows=net_cash_flows,
        session_date=session_date,
        snapshot_at=snapshot_at,
        cash_flows_verified=cash_flows_verified,
    )

    if not pnl["available"] or not pnl["risk_usable"]:
        return {
            "available": False,
            "session_start_equity": (
                pnl.get("session_start_equity")
            ),
            "daily_pnl": None,
            "daily_pnl_verified": False,
            "risk_usable": False,
            "reason": pnl["reason"],
        }

    return {
        "available": True,
        "session_start_equity": pnl[
            "session_start_equity"
        ],
        "daily_pnl": pnl["daily_pnl"],
        "daily_pnl_verified": True,
        "risk_usable": True,
        "reason": pnl["reason"],
        "snapshot_at": pnl["snapshot_at"],
    }
