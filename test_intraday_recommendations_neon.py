
"""
INTRADAY RECOMMENDATIONS NEON TEST V1.0

Real Neon integration test for Intraday recommendations.

Verifies:
- Real table initialization.
- BUY recommendation insertion.
- STRONG BUY recommendation insertion.
- Duplicate prevention.
- Rejection of WAIT.
- Real database retrieval.
- Separate BUY / STRONG BUY summary.
- Temporary test data cleanup.

Safety:
- Uses a unique temporary account scope.
- Does not modify normal account records.
- Does not call Alpaca.
- Does not call Telegram.
- Does not submit trading orders.
- Does not modify Swing storage.
"""

import os
import sys
import uuid

from datetime import datetime
from zoneinfo import ZoneInfo


NY = ZoneInfo("America/New_York")


def run_test():
    if not os.getenv("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL secret is missing")

    import intraday_state as state
    import intraday_recommendations as recommendations

    original_scope = state.ACCOUNT_SCOPE
    test_scope = "__intraday_recommendations_test__:" + uuid.uuid4().hex

    session_date = datetime.now(NY).date()
    timestamp = datetime.now(NY)

    table_ready = False

    def make_item(symbol, signal):
        return {
            "symbol": symbol,
            "signal": signal,
            "direction": "BUY",
            "entry_ready": True,
            "price": 100.0,
            "score": 85,
            "atr": 2.0,
            "vwap": 99.5,
            "risk_check": {
                "approved": False,
                "reasons": ["Test: risk approval not granted"],
            },
            "trade_levels": {
                "valid": True,
                "direction": "BUY",
                "entry": 100.0,
                "target": 110.0,
                "stop_loss": 95.0,
            },
        }

    state.ACCOUNT_SCOPE = test_scope

    print("Starting real Neon recommendations test...")
    print("Temporary account scope created.")

    try:
        # ------------------------------------------
        # 1. INITIALIZE REAL NEON TABLE
        # ------------------------------------------

        result = recommendations.initialize_intraday_recommendations()

        if not result.get("success"):
            raise RuntimeError("Recommendations table initialization failed")

        table_ready = True

        print("PASS: Recommendations table initialized")

        # ------------------------------------------
        # 2. INSERT BUY / STRONG BUY / DUPLICATE / WAIT
        # ------------------------------------------

        items = [
            make_item("AAPL", "BUY"),
            make_item("AAPL", "BUY"),
            make_item("MSFT", "STRONG BUY"),
            make_item("NVDA", "WAIT"),
        ]

        saved = recommendations.save_intraday_recommendations(
            items,
            scan_timestamp=timestamp,
        )

        if saved.get("inserted") != 2:
            raise RuntimeError(
                f"Expected 2 inserted records, got {saved}"
            )

        if saved.get("duplicates") != 1:
            raise RuntimeError(
                f"Expected 1 duplicate, got {saved}"
            )

        if saved.get("rejected") != 1:
            raise RuntimeError(
                f"Expected 1 rejected result, got {saved}"
            )

        print("PASS: BUY inserted")
        print("PASS: STRONG BUY inserted")
        print("PASS: Duplicate prevented")
        print("PASS: WAIT rejected")

        # ------------------------------------------
        # 3. VERIFY REAL DATABASE RETRIEVAL
        # ------------------------------------------

        rows = recommendations.get_intraday_recommendations(
            session_date=session_date,
            limit=100,
        )

        if len(rows) != 2:
            raise RuntimeError(
                f"Expected 2 database rows, got {len(rows)}"
            )

        retrieved = {
            (row["symbol"], row["signal"])
            for row in rows
        }

        expected = {
            ("AAPL", "BUY"),
            ("MSFT", "STRONG BUY"),
        }

        if retrieved != expected:
            raise RuntimeError(
                f"Retrieved records mismatch: {retrieved}"
            )

        print("PASS: Real recommendation records retrieved")

        # ------------------------------------------
        # 4. VERIFY SEPARATE SUMMARY
        # ------------------------------------------

        summary = recommendations.get_intraday_recommendation_summary(
            session_date=session_date,
        )

        if summary["BUY"]["total"] != 1:
            raise RuntimeError(
                f"BUY summary mismatch: {summary}"
            )

        if summary["STRONG BUY"]["total"] != 1:
            raise RuntimeError(
                f"STRONG BUY summary mismatch: {summary}"
            )

        if summary["BUY"]["ACTIVE"] != 1:
            raise RuntimeError(
                f"BUY active count mismatch: {summary}"
            )

        if summary["STRONG BUY"]["ACTIVE"] != 1:
            raise RuntimeError(
                f"STRONG BUY active count mismatch: {summary}"
            )

        print("PASS: BUY and STRONG BUY summaries separated")

        # ------------------------------------------
        # 5. VERIFY RISK APPROVAL IS INDEPENDENT
        # ------------------------------------------

        for row in rows:
            if row["risk_approved"] is not False:
                raise RuntimeError(
                    "Risk approval was unexpectedly changed"
                )

        print("PASS: Recommendations saved without risk approval")

        return True

    finally:
        # ------------------------------------------
        # 6. CLEANUP TEMPORARY DATABASE RECORDS
        # ------------------------------------------

        print("Cleaning temporary recommendation records...")

        try:
            if table_ready:
                with state._connect() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            DELETE FROM intraday_recommendations
                            WHERE account_scope = %s
                            AND session_date = %s
                            """,
                            (test_scope, session_date),
                        )

                        cur.execute(
                            """
                            SELECT COUNT(*)
                            FROM intraday_recommendations
                            WHERE account_scope = %s
                            """,
                            (test_scope,),
                        )

                        remaining = cur.fetchone()[0]

                        if remaining != 0:
                            raise RuntimeError(
                                "Temporary recommendation records remain"
                            )

                print("PASS: Temporary records deleted")
                print("PASS: Cleanup verified")

        finally:
            state.ACCOUNT_SCOPE = original_scope


if __name__ == "__main__":
    try:
        run_test()

        print("--------------------------------")
        print("INTRADAY RECOMMENDATIONS NEON: SUCCESS")
        print("--------------------------------")

    except Exception as exc:
        print("--------------------------------")
        print("INTRADAY RECOMMENDATIONS NEON: FAILED")
        print(f"{type(exc).__name__}: {exc}")
        print("--------------------------------")
        sys.exit(1)
