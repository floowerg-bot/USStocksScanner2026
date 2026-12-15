
"""
INTRADAY RECOMMENDATIONS NEON TEST V1.0

Real Neon integration test for Intraday recommendations.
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
    test_chat_id = "__test_telegram_chat__:" + uuid.uuid4().hex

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
        # 1. Initialize real Neon table
        result = recommendations.initialize_intraday_recommendations()

        if not result.get("success"):
            raise RuntimeError("Recommendations table initialization failed")

        table_ready = True
        print("PASS: Recommendations table initialized")

        # 2. Insert BUY / STRONG BUY / duplicate / WAIT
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
            raise RuntimeError(f"Expected 2 inserted records, got {saved}")

        if saved.get("duplicates") != 1:
            raise RuntimeError(f"Expected 1 duplicate, got {saved}")

        if saved.get("rejected") != 1:
            raise RuntimeError(f"Expected 1 rejected result, got {saved}")

        print("PASS: BUY inserted")
        print("PASS: STRONG BUY inserted")
        print("PASS: Duplicate prevented")
        print("PASS: WAIT rejected")

        recommendation_ids = saved.get("recommendation_ids", [])
        if len(recommendation_ids) != 2:
            raise RuntimeError(
                f"Expected two distinct recommendation IDs, got {recommendation_ids}"
            )

        delivery = recommendations.save_intraday_recommendation_deliveries(
            recommendation_ids,
            chat_id=test_chat_id,
            telegram_message_ids=[987654321],
            delivery_status="SENT",
            sent_at=timestamp,
        )
        if delivery.get("saved") != 2:
            raise RuntimeError(f"Telegram delivery linkage failed: {delivery}")

        with state._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT recommendation_id, telegram_message_ids, delivery_status
                    FROM intraday_recommendation_deliveries
                    WHERE chat_id = %s
                    """,
                    (test_chat_id,),
                )
                delivery_rows = cur.fetchall()

        if len(delivery_rows) != 2:
            raise RuntimeError("Expected Telegram delivery evidence for both recommendations")
        if any(
            row["delivery_status"] != "SENT"
            or "987654321" not in row["telegram_message_ids"]
            for row in delivery_rows
        ):
            raise RuntimeError("Telegram message IDs were not linked to recommendation rows")

        print("PASS: Telegram message IDs linked to recommendation IDs")

        # 3. A later same-symbol alert in the same session must be suppressed.
        from datetime import timedelta
        later_timestamp = timestamp.replace(second=0, microsecond=0) + timedelta(minutes=1)
        later_event = make_item("AAPL", "BUY")
        later_event["price"] = 101.0
        later_event["trade_levels"] = {
            "valid": True,
            "direction": "BUY",
            "entry": 101.0,
            "target": 111.0,
            "stop_loss": 96.0,
        }
        later_saved = recommendations.save_intraday_recommendations(
            [later_event],
            scan_timestamp=later_timestamp,
        )
        if later_saved.get("inserted") != 0:
            raise RuntimeError(f"Later same-session AAPL event was unexpectedly inserted: {later_saved}")
        if later_saved.get("duplicates") != 0:
            raise RuntimeError(f"Later event was misclassified as an exact duplicate: {later_saved}")
        if later_saved.get("suppressed_same_symbol_session") != 1:
            raise RuntimeError(f"Expected same-symbol/session suppression, got {later_saved}")
        print("PASS: Later same-symbol alert correctly suppressed for the session")

        # 3b. A BUY -> STRONG BUY promotion is stored as a linked alert event,
        # not as a second trade entry.
        promotion_time = later_timestamp + timedelta(minutes=1)
        promotion_item = make_item("AAPL", "STRONG BUY")
        promotion_item["score"] = 95
        promoted = recommendations.save_intraday_recommendations(
            [promotion_item],
            scan_timestamp=promotion_time,
        )
        if promoted.get("inserted") != 1:
            raise RuntimeError(f"BUY -> STRONG BUY promotion failed: {promoted}")
        promotion_id = promoted["recommendation_ids"][0]
        with state._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT event_type,parent_recommendation_id FROM intraday_recommendations WHERE id=%s",
                    (promotion_id,),
                )
                promotion_row = cur.fetchone()
        if promotion_row["event_type"] != "PROMOTION":
            raise RuntimeError(f"Promotion event type mismatch: {promotion_row}")
        if promotion_row["parent_recommendation_id"] != recommendation_ids[0]:
            raise RuntimeError(f"Promotion parent link mismatch: {promotion_row}")
        entry_rows = recommendations.get_intraday_recommendations(
            session_date=session_date, event_type="ENTRY", limit=100
        )
        if len(entry_rows) != 2:
            raise RuntimeError(f"Promotion was counted as another trade entry: {len(entry_rows)}")
        print("PASS: BUY -> STRONG BUY promotion linked and excluded from trade entries")

        # 4. Verify real database retrieval
        rows = recommendations.get_intraday_recommendations(
            session_date=session_date,
            limit=100,
        )

        if len(rows) != 3:
            raise RuntimeError(f"Expected 3 event rows including promotion, got {len(rows)}")

        retrieved = {
            (row["symbol"], row["signal"])
            for row in rows
        }

        expected = {
            ("AAPL", "BUY"),
            ("AAPL", "STRONG BUY"),
            ("MSFT", "STRONG BUY"),
        }

        if retrieved != expected:
            raise RuntimeError(f"Retrieved records mismatch: {retrieved}")

        aapl_rows = [row for row in rows if row["symbol"] == "AAPL"]
        if len(aapl_rows) != 2:
            raise RuntimeError("Expected one AAPL entry and one linked promotion")

        print("PASS: Real recommendation event records retrieved")

        # 5. Verify separate summary
        summary = recommendations.get_intraday_recommendation_summary(
            session_date=session_date,
        )

        if summary["BUY"]["total"] != 0 or summary["BUY"]["blocked"] != 1:
            raise RuntimeError(f"BUY blocked-summary mismatch: {summary}")

        if summary["STRONG BUY"]["total"] != 0 or summary["STRONG BUY"]["blocked"] != 1:
            raise RuntimeError(f"STRONG BUY blocked-summary mismatch: {summary}")

        if summary["BUY"]["blocked_ACTIVE"] != 1:
            raise RuntimeError(f"BUY blocked-active count mismatch: {summary}")

        if summary["STRONG BUY"]["blocked_ACTIVE"] != 1:
            raise RuntimeError(f"STRONG BUY blocked-active count mismatch: {summary}")

        print("PASS: BUY and STRONG BUY summaries separated")

        # 5. Verify risk approval remains independent
        for row in rows:
            if row["risk_approved"] is not False:
                raise RuntimeError("Risk approval was unexpectedly changed")

        print("PASS: Recommendations saved without risk approval")

        return True

    finally:
        # 6. Cleanup temporary database records
        print("Cleaning temporary recommendation records...")

        try:
            if table_ready:
                with state._connect() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            DELETE FROM intraday_recommendation_deliveries
                            WHERE chat_id = %s
                            """,
                            (test_chat_id,),
                        )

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
                            SELECT COUNT(*) AS count
                            FROM intraday_recommendations
                            WHERE account_scope = %s
                            """,
                            (test_scope,),
                        )

                        remaining = cur.fetchone()["count"]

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
