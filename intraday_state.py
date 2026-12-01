"""
INTRADAY STATE V1.0

Persistent session state using Neon PostgreSQL.

Responsibilities:
- Store session-start account equity exactly once.
- Preserve baseline across Render restarts and deployments.
- Validate the baseline capture time.
- Calculate daily P/L from account equity changes.
- Account for net cash flows explicitly.
- Record equity snapshots for audit.

No Alpaca API calls.
No trading orders.
No changes to Swing V10.
"""

import os
import math
import logging

from datetime import datetime, date, time, timedelta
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

MARKET_OPEN = time(9, 30)

# The baseline must be captured within five minutes
# of the regular market open.
MAX_BASELINE_DELAY_SECONDS = 300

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
    """
    Create independent Intraday tables.

    Safe to call repeatedly.
    Does not modify Swing tables.
    """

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
            net_cash_flows NUMERIC(20, 6) NOT NULL,
            daily_pnl NUMERIC(20, 6) NOT NULL,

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
    ]

    with _connect() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)

    return {
        "success": True,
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
    """
    Record the session baseline exactly once.

    A valid baseline must be captured between 09:30
    and 09:35 New York time.

    Existing records are never overwritten.

    A late first capture is stored for auditing but
    marked invalid for trading.
    """

    equity = _positive_equity(
        session_start_equity
    )

    captured_at = _aware_datetime(
        captured_at
    )

    captured_ny = captured_at.astimezone(NY)

    target_date = _session_date(
        session_date
    )

    if captured_ny.date() != target_date:
        raise ValueError(
            "Capture date does not match session date"
        )

    market_open = datetime.combine(
        target_date,
        MARKET_OPEN,
        tzinfo=NY,
    )

    delay = (
        captured_ny - market_open
    ).total_seconds()

    baseline_valid = (
        0 <= delay <= MAX_BASELINE_DELAY_SECONDS
    )

    if baseline_valid:
        reason = "Baseline captured within opening window"
    elif delay < 0:
        reason = "Baseline captured before regular market open"
    else:
        reason = "Baseline captured too late after market open"

    scope = _account_scope()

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
                    scope,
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
                    (scope, target_date),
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
    target_date = _session_date(
        session_date
    )

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT *
                FROM intraday_sessions
                WHERE account_scope = %s
                  AND session_date = %s
                """,
                (
                    _account_scope(),
                    target_date,
                ),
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
# DAILY P/L
# ==========================================================

def calculate_daily_pnl(
    current_equity,
    net_cash_flows,
    session_date=None,
    snapshot_at=None,
):
    """
    Calculate session P/L using account equity.

    Formula:

        Daily P/L =
            Current account equity
            - Session-start equity
            - Net cash flows

    net_cash_flows:
        Deposits are positive.
        Withdrawals are negative.

    The caller MUST supply a verified net cash-flow
    amount for the session. It must not be guessed.

    This calculation captures the account's total equity
    change, including realized and unrealized trading P/L,
    provided cash flows are correctly accounted for.
    """

    current = _positive_equity(
        current_equity
    )

    cash_flows = _to_decimal(
        net_cash_flows,
        "net cash flows",
    )

    snapshot_at = _aware_datetime(
        snapshot_at
    )

    target_date = _session_date(
        session_date
    )

    if snapshot_at.astimezone(NY).date() != target_date:
        raise ValueError(
            "Snapshot date does not match session date"
        )

    state = get_session_start(
        target_date
    )

    if not state["available"]:
        return {
            "available": False,
            "daily_pnl": None,
            "reason": state["reason"],
        }

    if not state["baseline_valid"]:
        return {
            "available": False,
            "daily_pnl": None,
            "reason": state["reason"],
        }

    baseline = _positive_equity(
        state["session_start_equity"]
    )

    daily_pnl = (
        current
        - baseline
        - cash_flows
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
                    daily_pnl,
                    snapshot_at
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    _account_scope(),
                    target_date,
                    current,
                    cash_flows,
                    daily_pnl,
                    snapshot_at,
                ),
            )

    return {
        "available": True,
        "session_date": str(target_date),
        "session_start_equity": float(baseline),
        "current_equity": float(current),
        "net_cash_flows": float(cash_flows),
        "daily_pnl": round(float(daily_pnl), 4),
        "daily_pnl_fraction": (
            round(float(daily_pnl / baseline), 6)
        ),
        "snapshot_at": snapshot_at.isoformat(),
        "baseline_valid": True,
        "reason": "Daily P/L calculated successfully",
    }


# ==========================================================
# DAILY LOSS GUARD INPUT
# ==========================================================

def get_daily_risk_inputs(
    current_equity,
    net_cash_flows,
    session_date=None,
    snapshot_at=None,
):
    """
    Return verified values for intraday_engine.py.

    If baseline or P/L is unavailable, daily_pnl is None.
    The engine must then block execution candidates.
    """

    pnl = calculate_daily_pnl(
        current_equity=current_equity,
        net_cash_flows=net_cash_flows,
        session_date=session_date,
        snapshot_at=snapshot_at,
    )

    if not pnl["available"]:
        return {
            "available": False,
            "session_start_equity": None,
            "daily_pnl": None,
            "reason": pnl["reason"],
        }

    return {
        "available": True,
        "session_start_equity": pnl[
            "session_start_equity"
        ],
        "daily_pnl": pnl["daily_pnl"],
        "reason": pnl["reason"],
        "snapshot_at": pnl["snapshot_at"],
    }
