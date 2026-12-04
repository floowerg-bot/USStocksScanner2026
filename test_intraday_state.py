
"""
INTRADAY STATE TESTS V1.2

Mock database only.
No Neon connection.
No real database changes.

Coverage:
- Validation
- Database initialization
- Session baseline
- Baseline immutability
- Account scope isolation
- Daily P/L
- Verified and unverified cash flows
- Daily risk inputs
- Database failure handling
"""

import unittest

from datetime import datetime, date
from decimal import Decimal
from zoneinfo import ZoneInfo
from unittest.mock import patch

import intraday_state as state


NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")

TEST_DATE = date(2026, 12, 1)


# ==========================================================
# MOCK DATABASE
# ==========================================================

class FakeCursor:

    def __init__(self, database):
        self.database = database
        self.result = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        normalized = " ".join(query.split()).upper()

        if normalized.startswith("CREATE TABLE"):
            self.result = None
            return

        if normalized.startswith("CREATE INDEX"):
            self.result = None
            return

        if normalized.startswith("ALTER TABLE"):
            self.result = None
            return

        if "INSERT INTO INTRADAY_SESSIONS" in normalized:
            (
                account_scope,
                session_date,
                equity,
                captured_at,
                baseline_valid,
                reason,
            ) = params

            key = (account_scope, session_date)

            if key not in self.database.sessions:
                row = {
                    "account_scope": account_scope,
                    "session_date": session_date,
                    "session_start_equity": equity,
                    "captured_at": captured_at,
                    "baseline_valid": baseline_valid,
                    "baseline_reason": reason,
                }

                self.database.sessions[key] = row
                self.result = row
            else:
                self.result = None

            return

        if "SELECT * FROM INTRADAY_SESSIONS" in normalized:
            account_scope, session_date = params
            key = (account_scope, session_date)

            self.result = self.database.sessions.get(key)
            return

        if "INSERT INTO INTRADAY_CASHFLOW_VERIFICATIONS" in normalized:
            (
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
                error_type,
            ) = params

            self.database.verifications.append({
                "account_scope": account_scope,
                "session_date": session_date,
                "baseline_captured_at": baseline_captured_at,
                "checked_at": checked_at,
                "verification_status": verification_status,
                "net_cash_flows": net_cash_flows,
                "activity_count": activity_count,
                "page_count": page_count,
                "source": source,
                "activity_types_summary": activity_types_summary,
                "reason": reason,
                "error_type": error_type,
            })
            self.result = None
            return

        if "INSERT INTO INTRADAY_EQUITY_SNAPSHOTS" in normalized:
            (
                account_scope,
                session_date,
                current_equity,
                net_cash_flows,
                cash_flows_verified,
                daily_pnl,
                snapshot_at,
            ) = params

            self.database.snapshots.append({
                "account_scope": account_scope,
                "session_date": session_date,
                "current_equity": current_equity,
                "net_cash_flows": net_cash_flows,
                "cash_flows_verified": cash_flows_verified,
                "daily_pnl": daily_pnl,
                "snapshot_at": snapshot_at,
            })

            self.result = None
            return

        raise AssertionError(
            f"Unexpected SQL statement: {normalized}"
        )

    def fetchone(self):
        return self.result


class FakeDatabase:

    def __init__(self):
        self.sessions = {}
        self.snapshots = []
        self.verifications = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def cursor(self):
        return FakeCursor(self)


# ==========================================================
# TEST BASE
# ==========================================================

class IntradayStateTestBase(unittest.TestCase):

    def setUp(self):
        self.database = FakeDatabase()

        self.database_patch = patch.object(
            state,
            "_connect",
            side_effect=lambda: self.database,
        )

        self.database_patch.start()
        self.addCleanup(self.database_patch.stop)

        self.scope_patch = patch.object(
            state,
            "ACCOUNT_SCOPE",
            "alpaca_paper",
        )

        self.scope_patch.start()
        self.addCleanup(self.scope_patch.stop)

        self.opening_time = datetime(
            2026, 12, 1, 9, 25,
            tzinfo=NY,
        )

    def add_baseline(
        self,
        valid=True,
        equity=Decimal("10000"),
        account_scope=None,
    ):
        scope = (
            account_scope
            if account_scope is not None
            else state.ACCOUNT_SCOPE
        )

        key = (scope, TEST_DATE)

        self.database.sessions[key] = {
            "account_scope": scope,
            "session_date": TEST_DATE,
            "session_start_equity": equity,
            "captured_at": self.opening_time.astimezone(UTC),
            "baseline_valid": valid,
            "baseline_reason": (
                "Baseline captured before market open"
                if valid
                else "Invalid test baseline"
            ),
        }

    def snapshot_time(self):
        return datetime(
            2026, 12, 1, 11, 0,
            tzinfo=NY,
        )


# ==========================================================
# VALIDATION
# ==========================================================

class TestValidation(IntradayStateTestBase):

    def test_valid_decimal(self):
        self.assertEqual(
            state._to_decimal("123.45", "test"),
            Decimal("123.45"),
        )

    def test_rejects_none(self):
        with self.assertRaises(ValueError):
            state._to_decimal(None, "test")

    def test_rejects_boolean(self):
        with self.assertRaises(ValueError):
            state._to_decimal(True, "test")

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            state._to_decimal("NaN", "test")

    def test_rejects_infinity(self):
        with self.assertRaises(ValueError):
            state._to_decimal("Infinity", "test")

    def test_rejects_invalid_number(self):
        with self.assertRaises(ValueError):
            state._to_decimal("invalid", "test")

    def test_positive_equity(self):
        self.assertEqual(
            state._positive_equity(10000),
            Decimal("10000"),
        )

    def test_rejects_zero_equity(self):
        with self.assertRaises(ValueError):
            state._positive_equity(0)

    def test_rejects_negative_equity(self):
        with self.assertRaises(ValueError):
            state._positive_equity(-100)

    def test_aware_datetime_converts_to_utc(self):
        result = state._aware_datetime(self.opening_time)
        self.assertEqual(result.tzinfo, UTC)

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            state._aware_datetime(
                datetime(2026, 12, 1, 9, 25)
            )

    def test_rejects_invalid_datetime(self):
        with self.assertRaises(ValueError):
            state._aware_datetime("2026-12-01")

    def test_session_date_from_datetime(self):
        self.assertEqual(
            state._session_date(self.opening_time),
            TEST_DATE,
        )

    def test_rejects_naive_session_datetime(self):
        with self.assertRaises(ValueError):
            state._session_date(
                datetime(2026, 12, 1, 9, 25)
            )

    def test_accepts_date(self):
        self.assertEqual(
            state._session_date(TEST_DATE),
            TEST_DATE,
        )

    def test_rejects_invalid_session_date(self):
        with self.assertRaises(ValueError):
            state._session_date("2026-12-01")


# ==========================================================
# DATABASE INITIALIZATION
# ==========================================================

class TestDatabaseInitialization(IntradayStateTestBase):

    def test_initialization_succeeds(self):
        result = state.initialize_intraday_state()
        self.assertTrue(result["success"])

    def test_initialization_version(self):
        result = state.initialize_intraday_state()
        self.assertEqual(result["version"], "1.1")

    def test_initialization_message(self):
        result = state.initialize_intraday_state()
        self.assertEqual(
            result["message"],
            "Intraday state tables initialized",
        )


# ==========================================================
# SESSION BASELINE
# ==========================================================

class TestSessionBaseline(IntradayStateTestBase):

    def test_baseline_valid_at_0925(self):
        result = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 25,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertTrue(result["created"])
        self.assertTrue(result["baseline_valid"])

    def test_baseline_valid_at_092959(self):
        result = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 29, 59,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertTrue(result["baseline_valid"])

    def test_baseline_invalid_before_0925(self):
        result = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 24, 59,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertFalse(result["baseline_valid"])
        self.assertIn("early", result["reason"])

    def test_baseline_invalid_at_market_open(self):
        result = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 30,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertFalse(result["baseline_valid"])
        self.assertIn("after market open", result["reason"])

    def test_baseline_invalid_after_market_open(self):
        result = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 31,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertFalse(result["baseline_valid"])

    def test_existing_baseline_not_overwritten(self):
        first = state.record_session_start(
            10000,
            captured_at=self.opening_time,
            session_date=TEST_DATE,
        )

        second = state.record_session_start(
            12000,
            captured_at=datetime(
                2026, 12, 1, 9, 27,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(
            second["session_start_equity"],
            10000.0,
        )

    def test_invalid_first_baseline_is_not_replaced(self):
        first = state.record_session_start(
            10000,
            captured_at=datetime(
                2026, 12, 1, 9, 24,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        second = state.record_session_start(
            12000,
            captured_at=datetime(
                2026, 12, 1, 9, 27,
                tzinfo=NY,
            ),
            session_date=TEST_DATE,
        )

        self.assertTrue(first["created"])
        self.assertFalse(first["baseline_valid"])
        self.assertFalse(second["created"])
        self.assertFalse(second["baseline_valid"])
        self.assertEqual(
            second["session_start_equity"],
            10000.0,
        )

    def test_rejects_zero_equity(self):
        with self.assertRaises(ValueError):
            state.record_session_start(
                0,
                captured_at=self.opening_time,
                session_date=TEST_DATE,
            )

    def test_rejects_naive_capture_timestamp(self):
        with self.assertRaises(ValueError):
            state.record_session_start(
                10000,
                captured_at=datetime(2026, 12, 1, 9, 25),
                session_date=TEST_DATE,
            )

    def test_rejects_capture_date_mismatch(self):
        with self.assertRaises(ValueError):
            state.record_session_start(
                10000,
                captured_at=self.opening_time,
                session_date=date(2026, 12, 2),
            )


# ==========================================================
# LOAD BASELINE
# ==========================================================

class TestLoadSessionBaseline(IntradayStateTestBase):

    def test_missing_baseline(self):
        result = state.get_session_start(TEST_DATE)

        self.assertFalse(result["available"])
        self.assertFalse(result["baseline_valid"])

    def test_existing_baseline(self):
        self.add_baseline()

        result = state.get_session_start(TEST_DATE)

        self.assertTrue(result["available"])
        self.assertTrue(result["baseline_valid"])
        self.assertEqual(
            result["session_start_equity"],
            10000.0,
        )

    def test_invalid_baseline(self):
        self.add_baseline(valid=False)

        result = state.get_session_start(TEST_DATE)

        self.assertTrue(result["available"])
        self.assertFalse(result["baseline_valid"])

    def test_baseline_isolated_by_account_scope(self):
        self.add_baseline(
            equity=Decimal("10000"),
            account_scope="alpaca_paper",
        )

        self.add_baseline(
            equity=Decimal("20000"),
            account_scope="another_account",
        )

        result = state.get_session_start(TEST_DATE)

        self.assertTrue(result["available"])
        self.assertEqual(
            result["session_start_equity"],
            10000.0,
        )

    def test_other_account_baseline_does_not_authorize_current_scope(self):
        self.add_baseline(
            equity=Decimal("20000"),
            account_scope="another_account",
        )

        result = state.get_session_start(TEST_DATE)

        self.assertFalse(result["available"])
        self.assertFalse(result["baseline_valid"])


# ==========================================================
# DATABASE FAILURE HANDLING
# ==========================================================

class TestDatabaseFailureHandling(IntradayStateTestBase):

    def test_connection_failure_during_baseline_read_raises(self):
        with patch.object(
            state,
            "_connect",
            side_effect=RuntimeError("Neon unavailable"),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Neon unavailable",
            ):
                state.get_session_start(TEST_DATE)

    def test_connection_failure_during_baseline_write_raises(self):
        with patch.object(
            state,
            "_connect",
            side_effect=RuntimeError("Neon unavailable"),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Neon unavailable",
            ):
                state.record_session_start(
                    10000,
                    captured_at=self.opening_time,
                    session_date=TEST_DATE,
                )

    def test_connection_failure_during_pnl_calculation_raises(self):
        with patch.object(
            state,
            "_connect",
            side_effect=RuntimeError("Neon unavailable"),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "Neon unavailable",
            ):
                state.calculate_daily_pnl(
                    current_equity=10500,
                    session_date=TEST_DATE,
                    snapshot_at=self.snapshot_time(),
                )

    def test_database_failure_does_not_return_usable_risk_inputs(self):
        with patch.object(
            state,
            "_connect",
            side_effect=RuntimeError("Neon unavailable"),
        ):
            with self.assertRaises(RuntimeError):
                state.get_daily_risk_inputs(
                    current_equity=10500,
                    session_date=TEST_DATE,
                    snapshot_at=self.snapshot_time(),
                )


# ==========================================================
# CASH-FLOW VERIFICATION AUDIT
# ==========================================================

class TestCashFlowVerificationAudit(IntradayStateTestBase):

    def test_verified_attempt_is_persisted(self):
        self.add_baseline()

        result = state.record_cash_flow_verification(
            baseline_captured_at=self.opening_time.astimezone(UTC).isoformat(),
            session_date=TEST_DATE,
            checked_at=self.snapshot_time(),
            verified=True,
            net_cash_flows=125.50,
            activity_count=3,
            page_count=1,
            activity_types_summary="CSD:1, DIV:2",
            reason="Cash flows reconciled",
        )

        self.assertTrue(result["saved"])
        self.assertTrue(result["verification_status"])
        self.assertEqual(len(self.database.verifications), 1)
        row = self.database.verifications[0]
        self.assertEqual(row["net_cash_flows"], Decimal("125.5"))
        self.assertEqual(row["activity_count"], 3)
        self.assertEqual(row["page_count"], 1)
        self.assertEqual(row["activity_types_summary"], "CSD:1, DIV:2")

    def test_failed_attempt_is_persisted_without_cash_value(self):
        result = state.record_cash_flow_verification(
            baseline_captured_at=self.opening_time.astimezone(UTC).isoformat(),
            session_date=TEST_DATE,
            checked_at=self.snapshot_time(),
            verified=False,
            reason="HTTPError: Alpaca returned 429",
            error_type="HTTPError",
        )

        self.assertTrue(result["saved"])
        self.assertFalse(result["verification_status"])
        self.assertIsNone(self.database.verifications[0]["net_cash_flows"])
        self.assertEqual(self.database.verifications[0]["error_type"], "HTTPError")

    def test_verified_attempt_requires_cash_value(self):
        with self.assertRaises(ValueError):
            state.record_cash_flow_verification(
                baseline_captured_at=self.opening_time.astimezone(UTC).isoformat(),
                session_date=TEST_DATE,
                checked_at=self.snapshot_time(),
                verified=True,
                reason="Missing cash amount",
            )

    def test_rejects_naive_baseline_timestamp(self):
        with self.assertRaises(ValueError):
            state.record_cash_flow_verification(
                baseline_captured_at="2026-12-01T09:25:00",
                session_date=TEST_DATE,
                checked_at=self.snapshot_time(),
                verified=False,
                reason="Invalid baseline",
            )


# ==========================================================
# DAILY P/L
# ==========================================================

class TestDailyPnL(IntradayStateTestBase):

    def test_verified_positive_pnl(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=True,
        )

        self.assertTrue(result["available"])
        self.assertTrue(result["daily_pnl_verified"])
        self.assertTrue(result["risk_usable"])
        self.assertEqual(result["daily_pnl"], 300.0)

    def test_verified_negative_pnl(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=9500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=True,
        )

        self.assertEqual(result["daily_pnl"], -500.0)

    def test_verified_withdrawal(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=9900,
            net_cash_flows=-100,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=True,
        )

        self.assertEqual(result["daily_pnl"], 0.0)

    def test_unverified_pnl_is_estimated(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertTrue(result["available"])
        self.assertFalse(result["daily_pnl_verified"])
        self.assertFalse(result["risk_usable"])
        self.assertEqual(result["daily_pnl"], 500.0)
        self.assertIn("Estimated", result["reason"])

    def test_unverified_cash_flow_not_subtracted(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=False,
        )

        self.assertEqual(result["daily_pnl"], 500.0)
        self.assertFalse(result["risk_usable"])

    def test_verified_cash_flow_requires_value(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                net_cash_flows=None,
                session_date=TEST_DATE,
                snapshot_at=self.snapshot_time(),
                cash_flows_verified=True,
            )

    def test_verified_flag_must_be_boolean(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                net_cash_flows=0,
                session_date=TEST_DATE,
                snapshot_at=self.snapshot_time(),
                cash_flows_verified=1,
            )

    def test_missing_baseline_blocks_pnl(self):
        result = state.calculate_daily_pnl(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertFalse(result["available"])
        self.assertFalse(result["risk_usable"])
        self.assertIsNone(result["daily_pnl"])

    def test_invalid_baseline_blocks_pnl(self):
        self.add_baseline(valid=False)

        result = state.calculate_daily_pnl(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertFalse(result["available"])
        self.assertIsNone(result["daily_pnl"])

    def test_verified_calculation_records_snapshot(self):
        self.add_baseline()

        state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=True,
        )

        self.assertEqual(len(self.database.snapshots), 1)

        snapshot = self.database.snapshots[0]

        self.assertTrue(snapshot["cash_flows_verified"])
        self.assertEqual(
            snapshot["daily_pnl"],
            Decimal("300"),
        )

    def test_unverified_calculation_records_unverified_snapshot(self):
        self.add_baseline()

        state.calculate_daily_pnl(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        snapshot = self.database.snapshots[0]

        self.assertFalse(snapshot["cash_flows_verified"])
        self.assertIsNone(snapshot["net_cash_flows"])
        self.assertEqual(
            snapshot["daily_pnl"],
            Decimal("500"),
        )

    def test_missing_baseline_does_not_record_snapshot(self):
        state.calculate_daily_pnl(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertEqual(len(self.database.snapshots), 0)

    def test_rejects_naive_snapshot(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                session_date=TEST_DATE,
                snapshot_at=datetime(2026, 12, 1, 11, 0),
            )

    def test_rejects_snapshot_date_mismatch(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                session_date=TEST_DATE,
                snapshot_at=datetime(
                    2026, 12, 2, 11, 0,
                    tzinfo=NY,
                ),
            )

    def test_rejects_invalid_cash_flow(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                net_cash_flows=float("nan"),
                session_date=TEST_DATE,
                snapshot_at=self.snapshot_time(),
                cash_flows_verified=True,
            )

    def test_rejects_non_positive_current_equity(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=0,
                session_date=TEST_DATE,
                snapshot_at=self.snapshot_time(),
            )


# ==========================================================
# DAILY RISK INPUTS
# ==========================================================

class TestDailyRiskInputs(IntradayStateTestBase):

    def test_verified_inputs_are_usable(self):
        self.add_baseline()

        result = state.get_daily_risk_inputs(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
            cash_flows_verified=True,
        )

        self.assertTrue(result["available"])
        self.assertTrue(result["risk_usable"])
        self.assertTrue(result["daily_pnl_verified"])
        self.assertEqual(result["daily_pnl"], 300.0)

    def test_unverified_inputs_are_not_usable(self):
        self.add_baseline()

        result = state.get_daily_risk_inputs(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertFalse(result["available"])
        self.assertFalse(result["risk_usable"])
        self.assertIsNone(result["daily_pnl"])
        self.assertIn("Estimated", result["reason"])

    def test_missing_baseline_blocks_risk_inputs(self):
        result = state.get_daily_risk_inputs(
            current_equity=10500,
            session_date=TEST_DATE,
            snapshot_at=self.snapshot_time(),
        )

        self.assertFalse(result["available"])
        self.assertIsNone(result["daily_pnl"])
        self.assertIsNone(result["session_start_equity"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
