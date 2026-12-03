
"""
INTRADAY NEON INTEGRATION TEST V1.0

Tests the real intraday_engine + intraday_state path against Neon.

Verifies:
- Neon initialization through the engine.
- Temporary session baseline insertion and retrieval.
- Daily P/L calculation through the engine.
- Real equity snapshot persistence.
- Unverified P/L remains unusable for risk.
- Temporary test data cleanup.

Safety:
- No Alpaca network calls.
- No Telegram calls.
- No trading orders.
- Uses a unique temporary account scope.
"""

import os
import sys
import uuid

from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg


NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


def run_integration_test():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL secret is missing")

    import intraday_state as state
    import intraday_engine as engine

    test_scope = "__intraday_engine_test__:" + uuid.uuid4().hex

    session_date = datetime.now(NY).date()

    baseline_at = datetime.combine(
        session_date,
        time(9, 26),
        tzinfo=NY,
    )

    snapshot_at = datetime.combine(
        session_date,
        time(10, 5),
        tzinfo=NY,
    )

    baseline_equity = 12345.678901
    current_equity = 12470.678901
    expected_pnl = 125.0

    state.ACCOUNT_SCOPE = test_scope
    engine._STATE_INITIALIZED = False

    print("Starting Intraday Neon integration test...")
    print("Temporary account scope created.")

    try:
        # ------------------------------------------
        # 1. REAL ENGINE INITIALIZATION
        # ------------------------------------------

        initialization = engine._ensure_state()

        if not initialization.get("available"):
            raise RuntimeError(
                "Engine Neon initialization failed: "
                + str(initialization)
            )

        print("PASS: Engine initialized Neon state")

        # ------------------------------------------
        # 2. INSERT BASELINE THROUGH STATE MODULE
        # ------------------------------------------

        baseline = state.record_session_start(
            session_start_equity=baseline_equity,
            captured_at=baseline_at.astimezone(UTC),
            session_date=session_date,
        )

        if not baseline.get("baseline_valid"):
            raise RuntimeError(
                "Temporary baseline is not valid"
            )

        if not baseline.get("created"):
            raise RuntimeError(
                "Temporary baseline was not newly inserted"
            )

        print("PASS: Temporary baseline inserted")

        # ------------------------------------------
        # 3. READ BASELINE THROUGH REAL ENGINE
        # ------------------------------------------

        # Block any accidental Alpaca HTTP request.
        from unittest.mock import patch

        with patch.object(
            engine,
            "_get",
            side_effect=AssertionError(
                "Unexpected Alpaca network request"
            ),
        ):
            result = engine.get_intraday_session_state(
                current_equity=current_equity,
                now=snapshot_at,
            )

        if not result.get("state_available"):
            raise RuntimeError(
                "Engine could not read Neon state: "
                + str(result)
            )

        if not result.get("session_equity_available"):
            raise RuntimeError(
                "Engine could not retrieve session baseline"
            )

        if abs(
            result["session_start_equity"] - baseline_equity
        ) > 0.001:
            raise RuntimeError(
                "Engine returned incorrect baseline equity"
            )

        print("PASS: Engine retrieved baseline from Neon")

        # ------------------------------------------
        # 4. VERIFY P/L CALCULATION AND RISK SAFETY
        # ------------------------------------------

        if not result.get("daily_pnl_available"):
            raise RuntimeError(
                "Engine did not calculate daily P/L"
            )

        if abs(result["daily_pnl"] - expected_pnl) > 0.001:
            raise RuntimeError(
                "Daily P/L calculation mismatch"
            )

        if result.get("daily_pnl_verified"):
            raise RuntimeError(
                "Unverified P/L was incorrectly marked verified"
            )

        if result.get("daily_pnl_risk_usable"):
            raise RuntimeError(
                "Unverified P/L was incorrectly approved for risk"
            )

        if result.get("risk_inputs_available"):
            raise RuntimeError(
                "Unverified P/L incorrectly enabled risk inputs"
            )

        print("PASS: Daily P/L calculated correctly")
        print("PASS: Unverified P/L blocked from risk")

        # ------------------------------------------
        # 5. VERIFY REAL DATABASE SNAPSHOT
        # ------------------------------------------

        with psycopg.connect(
            database_url,
            connect_timeout=10,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        current_equity,
                        daily_pnl,
                        cash_flows_verified,
                        net_cash_flows,
                        snapshot_at
                    FROM intraday_equity_snapshots
                    WHERE account_scope = %s
                    AND session_date = %s
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (test_scope, session_date),
                )

                snapshot = cur.fetchone()

                if snapshot is None:
                    raise RuntimeError(
                        "Engine did not persist an equity snapshot"
                    )

                if abs(
                    float(snapshot[0]) - current_equity
                ) > 0.001:
                    raise RuntimeError(
                        "Persisted equity does not match"
                    )

                if abs(
                    float(snapshot[1]) - expected_pnl
                ) > 0.001:
                    raise RuntimeError(
                        "Persisted daily P/L does not match"
                    )

                if snapshot[2] is not False:
                    raise RuntimeError(
                        "Snapshot verification flag is incorrect"
                    )

                if snapshot[3] is not None:
                    raise RuntimeError(
                        "Unexpected cash flow value"
                    )

        print("PASS: Real engine snapshot persisted in Neon")

        return True

    finally:
        # ------------------------------------------
        # 6. CLEAN UP TEMPORARY DATABASE RECORDS
        # ------------------------------------------

        print("Cleaning temporary test records...")

        with psycopg.connect(
            database_url,
            connect_timeout=10,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    DELETE FROM intraday_equity_snapshots
                    WHERE account_scope = %s
                    """,
                    (test_scope,),
                )

                cur.execute(
                    """
                    DELETE FROM intraday_sessions
                    WHERE account_scope = %s
                    """,
                    (test_scope,),
                )

                cur.execute(
                    """
                    SELECT
                        (
                            SELECT COUNT(*)
                            FROM intraday_equity_snapshots
                            WHERE account_scope = %s
                        ),
                        (
                            SELECT COUNT(*)
                            FROM intraday_sessions
                            WHERE account_scope = %s
                        )
                    """,
                    (test_scope, test_scope),
                )

                remaining = cur.fetchone()

                if remaining != (0, 0):
                    raise RuntimeError(
                        "Temporary records remain in Neon"
                    )

        print("PASS: Temporary records deleted")
        print("PASS: Cleanup verified")


if __name__ == "__main__":
    try:
        run_integration_test()

        print("--------------------------------")
        print("INTRADAY NEON INTEGRATION: SUCCESS")
        print("--------------------------------")

    except Exception as exc:
        print("--------------------------------")
        print("INTRADAY NEON INTEGRATION: FAILED")
        print(f"{type(exc).__name__}: {exc}")
        print("--------------------------------")
        sys.exit(1)

