
"""
INTRADAY NEON ROUND-TRIP TEST V1.0

Tests real Neon database operations:
- Connect
- Insert session baseline
- Read and verify session baseline
- Insert equity snapshot
- Read and verify equity snapshot
- Delete temporary records
- Verify deletion

All operations run inside one transaction.
No permanent test records are committed.
No trading logic or Swing files are modified.
"""

import os
import sys
import uuid

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg


NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


def run_neon_roundtrip_test():

    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise RuntimeError(
            "DATABASE_URL secret is missing"
        )

    # CI may point at a clean Neon test branch. Initialize the exact
    # application-owned state schema before exercising the round-trip.
    from intraday_state import initialize_intraday_state
    initialize_intraday_state()

    test_scope = (
        "__neon_roundtrip_test__:"
        + uuid.uuid4().hex
    )

    session_date = datetime.now(NY).date()
    timestamp = datetime.now(UTC)

    baseline_equity = Decimal("12345.678901")
    current_equity = Decimal("12346.928901")
    test_pnl = Decimal("1.250000")

    session_deleted = False
    snapshot_deleted = False

    print("Connecting to Neon...")

    with psycopg.connect(
        database_url,
        connect_timeout=10,
    ) as conn:

        with conn.cursor() as cur:

            # ------------------------------------------
            # 1. INSERT SESSION BASELINE
            # ------------------------------------------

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
                RETURNING account_scope
                """,
                (
                    test_scope,
                    session_date,
                    baseline_equity,
                    timestamp,
                    False,
                    "Temporary Neon round-trip test",
                ),
            )

            if cur.fetchone() is None:
                raise RuntimeError(
                    "Session insert failed"
                )

            print("PASS: Session record inserted")

            # ------------------------------------------
            # 2. READ SESSION BASELINE
            # ------------------------------------------

            cur.execute(
                """
                SELECT
                    session_start_equity,
                    baseline_valid,
                    baseline_reason
                FROM intraday_sessions
                WHERE account_scope = %s
                AND session_date = %s
                """,
                (test_scope, session_date),
            )

            session = cur.fetchone()

            if session is None:
                raise RuntimeError(
                    "Session record could not be read"
                )

            if session[0] != baseline_equity:
                raise RuntimeError(
                    "Session equity mismatch"
                )

            if session[1] is not False:
                raise RuntimeError(
                    "Session validity mismatch"
                )

            if session[2] != (
                "Temporary Neon round-trip test"
            ):
                raise RuntimeError(
                    "Session reason mismatch"
                )

            print("PASS: Session record read and verified")

            # ------------------------------------------
            # 3. INSERT EQUITY SNAPSHOT
            # ------------------------------------------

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
                RETURNING id
                """,
                (
                    test_scope,
                    session_date,
                    current_equity,
                    Decimal("0"),
                    False,
                    test_pnl,
                    timestamp,
                ),
            )

            snapshot_result = cur.fetchone()

            if snapshot_result is None:
                raise RuntimeError(
                    "Snapshot insert failed"
                )

            snapshot_id = snapshot_result[0]

            print("PASS: Equity snapshot inserted")

            # ------------------------------------------
            # 4. READ EQUITY SNAPSHOT
            # ------------------------------------------

            cur.execute(
                """
                SELECT
                    account_scope,
                    current_equity,
                    daily_pnl,
                    cash_flows_verified
                FROM intraday_equity_snapshots
                WHERE id = %s
                """,
                (snapshot_id,),
            )

            snapshot = cur.fetchone()

            if snapshot is None:
                raise RuntimeError(
                    "Snapshot could not be read"
                )

            if snapshot[0] != test_scope:
                raise RuntimeError(
                    "Snapshot account scope mismatch"
                )

            if snapshot[1] != current_equity:
                raise RuntimeError(
                    "Snapshot equity mismatch"
                )

            if snapshot[2] != test_pnl:
                raise RuntimeError(
                    "Snapshot P/L mismatch"
                )

            if snapshot[3] is not False:
                raise RuntimeError(
                    "Snapshot verification flag mismatch"
                )

            print("PASS: Equity snapshot read and verified")

            # ------------------------------------------
            # 5. DELETE TEMPORARY SNAPSHOT
            # ------------------------------------------

            cur.execute(
                """
                DELETE FROM intraday_equity_snapshots
                WHERE id = %s
                AND account_scope = %s
                """,
                (snapshot_id, test_scope),
            )

            snapshot_deleted = cur.rowcount == 1

            if not snapshot_deleted:
                raise RuntimeError(
                    "Temporary snapshot deletion failed"
                )

            # ------------------------------------------
            # 6. DELETE TEMPORARY SESSION
            # ------------------------------------------

            cur.execute(
                """
                DELETE FROM intraday_sessions
                WHERE account_scope = %s
                AND session_date = %s
                """,
                (test_scope, session_date),
            )

            session_deleted = cur.rowcount == 1

            if not session_deleted:
                raise RuntimeError(
                    "Temporary session deletion failed"
                )

            # ------------------------------------------
            # 7. VERIFY DELETION
            # ------------------------------------------

            cur.execute(
                """
                SELECT COUNT(*)
                FROM intraday_equity_snapshots
                WHERE id = %s
                """,
                (snapshot_id,),
            )

            if cur.fetchone()[0] != 0:
                raise RuntimeError(
                    "Snapshot still exists after deletion"
                )

            cur.execute(
                """
                SELECT COUNT(*)
                FROM intraday_sessions
                WHERE account_scope = %s
                AND session_date = %s
                """,
                (test_scope, session_date),
            )

            if cur.fetchone()[0] != 0:
                raise RuntimeError(
                    "Session still exists after deletion"
                )

            print("PASS: Temporary records deleted")
            print("PASS: Deletion verified")

    # Transaction committed only after successful cleanup.
    print("--------------------------------")
    print("NEON ROUND-TRIP TEST: SUCCESS")
    print("Insert: PASS")
    print("Read: PASS")
    print("Delete: PASS")
    print("Cleanup: PASS")
    print("--------------------------------")

    return True


if __name__ == "__main__":

    try:
        run_neon_roundtrip_test()

    except Exception as exc:
        print("--------------------------------")
        print("NEON ROUND-TRIP TEST: FAILED")
        print(f"Error: {type(exc).__name__}: {exc}")
        print("Transaction will be rolled back.")
        print("--------------------------------")
        sys.exit(1)
