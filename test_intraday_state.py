"""
INTRADAY STATE TESTS V1.0

Tests intraday_state.py using a mocked database.

No Neon connection.
No DATABASE_URL required.
No real database changes.
"""

import unittest

from datetime import datetime, date, time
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

        if "INSERT INTO INTRADAY_EQUITY_SNAPSHOTS" in normalized:
            (
                account_scope,
                session_date,
                current_equity,
                net_cash_flows,
                daily_pnl,
                snapshot_at,
            ) = params

            self.database.snapshots.append({
                "account_scope": account_scope,
                "session_date": session_date,
                "current_equity": current_equity,
                "net_cash_flows": net_cash_flows,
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
        self.executed_statements = []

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

        self.opening_time = datetime(
            2026, 12, 1, 9, 30,
            tzinfo=NY,
        )

        self.valid_baseline = {
            "available": True,
            "session_date": str(TEST_DATE),
            "session_start_equity": 10000.0,
            "captured_at": self.opening_time.isoformat(),
            "baseline_valid": True,
            "reason": "Baseline captured within opening window",
        }

    def add_baseline(
        self,
        valid=True,
        equity=Decimal("10000"),
    ):
        key = (state.ACCOUNT_SCOPE, TEST_DATE)

        self.database.sessions[key] = {
            "account_scope": state.ACCOUNT_SCOPE,
            "session_date": TEST_DATE,
            "session_start_equity": equity,
            "captured_at": self.opening_time.astimezone(UTC),
            "baseline_valid": valid,
            "baseline_reason": (
                "Baseline captured within opening window"
                if valid
                else "Invalid test baseline"
            ),
        }


# ==========================================================
# VALIDATION TESTS
# ==========================================================

class TestValidation(IntradayStateTestBase):

    def test_valid_decimal(self):
        result = state._to_decimal(
            "123.45",
            "test value",
        )

        self.assertEqual(result, Decimal("123.45"))

    def test_decimal_integer(self):
        result = state._to_decimal(
            100,
            "test value",
        )

        self.assertEqual(result, Decimal("100"))

    def test_rejects_none(self):
        with self.assertRaises(ValueError):
            state._to_decimal(None, "test value")

    def test_rejects_boolean(self):
        with self.assertRaises(ValueError):
            state._to_decimal(True, "test value")

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            state._to_decimal("NaN", "test value")

    def test_rejects_infinity(self):
        with self.assertRaises(ValueError):
            state._to_decimal("Infinity", "test value")

    def test_rejects_invalid_number(self):
        with self.assertRaises(ValueError):
            state._to_decimal("not-a-number", "test value")

    def test_positive_equity(self):
        result = state._positive_equity("10000")

        self.assertEqual(result, Decimal("10000"))

    def test_rejects_zero_equity(self):
        with self.assertRaises(ValueError):
            state._positive_equity(0)

    def test_rejects_negative_equity(self):
        with self.assertRaises(ValueError):
            state._positive_equity(-100)

    def test_aware_datetime_converts_to_utc(self):
        result = state._aware_datetime(
            self.opening_time
        )

        self.assertEqual(result.tzinfo, UTC)

    def test_rejects_naive_datetime(self):
        with self.assertRaises(ValueError):
            state._aware_datetime(
                datetime(2026, 12, 1, 9, 30)
            )

    def test_rejects_non_datetime_timestamp(self):
        with self.assertRaises(ValueError):
            state._aware_datetime("2026-12-01")

    def test_session_date_from_aware_datetime(self):
        result = state._session_date(
            self.opening_time
        )

        self.assertEqual(result, TEST_DATE)

    def test_rejects_naive_session_datetime(self):
        with self.assertRaises(ValueError):
            state._session_date(
                datetime(2026, 12, 1, 9, 30)
            )

    def test_accepts_date_object(self):
        self.assertEqual(
            state._session_date(TEST_DATE),
            TEST_DATE,
        )

    def test_rejects_invalid_session_date(self):
        with self.assertRaises(ValueError):
            state._session_date("2026-12-01")


# ==========================================================
# DATABASE INITIALIZATION TESTS
# ==========================================================

class TestDatabaseInitialization(IntradayStateTestBase):

    def test_initialization_succeeds(self):
        result = state.initialize_intraday_state()

        self.assertTrue(result["success"])

    def test_initialization_returns_message(self):
        result = state.initialize_intraday_state()

        self.assertEqual(
            result["message"],
            "Intraday state tables initialized",
        )


# ==========================================================
# SESSION BASELINE TESTS
# ==========================================================

class TestSessionBaseline(IntradayStateTestBase):

    def test_records_baseline_at_market_open(self):
        result = state.record_session_start(
            session_start_equity=10000,
            captured_at=self.opening_time,
            session_date=TEST_DATE,
        )

        self.assertTrue(result["created"])
        self.assertTrue(result["baseline_valid"])
        self.assertEqual(
            result["session_start_equity"],
            10000.0,
        )

    def test_records_baseline_at_five_minute_boundary(self):
        captured = datetime(
            2026, 12, 1, 9, 35,
            tzinfo=NY,
        )

        result = state.record_session_start(
            10000,
            captured_at=captured,
            session_date=TEST_DATE,
        )

        self.assertTrue(result["baseline_valid"])

    def test_rejects_baseline_before_market_open_for_trading(self):
        captured = datetime(
            2026, 12, 1, 9, 29, 59,
            tzinfo=NY,
        )

        result = state.record_session_start(
            10000,
            captured_at=captured,
            session_date=TEST_DATE,
        )

        self.assertFalse(result["baseline_valid"])
        self.assertIn("before", result["reason"])

    def test_rejects_late_baseline_for_trading(self):
        captured = datetime(
            2026, 12, 1, 9, 35, 1,
            tzinfo=NY,
        )

        result = state.record_session_start(
            10000,
            captured_at=captured,
            session_date=TEST_DATE,
        )

        self.assertFalse(result["baseline_valid"])
        self.assertIn("late", result["reason"])

    def test_does_not_overwrite_existing_baseline(self):
        first = state.record_session_start(
            10000,
            captured_at=self.opening_time,
            session_date=TEST_DATE,
        )

        second = state.record_session_start(
            12000,
            captured_at=datetime(
                2026, 12, 1, 9, 32,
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

    def test_rejects_non_positive_equity(self):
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
                captured_at=datetime(2026, 12, 1, 9, 30),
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
# LOAD BASELINE TESTS
# ==========================================================

class TestLoadSessionBaseline(IntradayStateTestBase):

    def test_missing_baseline_returns_unavailable(self):
        result = state.get_session_start(TEST_DATE)

        self.assertFalse(result["available"])
        self.assertFalse(result["baseline_valid"])

    def test_existing_baseline_is_loaded(self):
        self.add_baseline()

        result = state.get_session_start(TEST_DATE)

        self.assertTrue(result["available"])
        self.assertTrue(result["baseline_valid"])
        self.assertEqual(
            result["session_start_equity"],
            10000.0,
        )

    def test_invalid_baseline_remains_invalid(self):
        self.add_baseline(valid=False)

        result = state.get_session_start(TEST_DATE)

        self.assertTrue(result["available"])
        self.assertFalse(result["baseline_valid"])


# ==========================================================
# DAILY P/L TESTS
# ==========================================================

class TestDailyPnL(IntradayStateTestBase):

    def test_calculates_positive_daily_pnl(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertTrue(result["available"])
        self.assertEqual(result["daily_pnl"], 300.0)

    def test_calculates_negative_daily_pnl(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=9500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertEqual(result["daily_pnl"], -500.0)

    def test_withdrawal_is_subtracted_as_negative_cash_flow(self):
        self.add_baseline()

        result = state.calculate_daily_pnl(
            current_equity=9900,
            net_cash_flows=-100,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertEqual(result["daily_pnl"], 0.0)

    def test_missing_baseline_blocks_pnl(self):
        result = state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertFalse(result["available"])
        self.assertIsNone(result["daily_pnl"])

    def test_invalid_baseline_blocks_pnl(self):
        self.add_baseline(valid=False)

        result = state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertFalse(result["available"])
        self.assertIsNone(result["daily_pnl"])

    def test_successful_calculation_records_snapshot(self):
        self.add_baseline()

        state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertEqual(
            len(self.database.snapshots),
            1,
        )

        snapshot = self.database.snapshots[0]

        self.assertEqual(
            snapshot["daily_pnl"],
            Decimal("300"),
        )

    def test_missing_baseline_does_not_record_snapshot(self):
        state.calculate_daily_pnl(
            current_equity=10500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertEqual(
            len(self.database.snapshots),
            0,
        )

    def test_rejects_naive_snapshot_timestamp(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                net_cash_flows=0,
                session_date=TEST_DATE,
                snapshot_at=datetime(2026, 12, 1, 11, 0),
            )

    def test_rejects_snapshot_date_mismatch(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=10500,
                net_cash_flows=0,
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
                snapshot_at=datetime(
                    2026, 12, 1, 11, 0,
                    tzinfo=NY,
                ),
            )

    def test_rejects_non_positive_current_equity(self):
        self.add_baseline()

        with self.assertRaises(ValueError):
            state.calculate_daily_pnl(
                current_equity=0,
                net_cash_flows=0,
                session_date=TEST_DATE,
                snapshot_at=datetime(
                    2026, 12, 1, 11, 0,
                    tzinfo=NY,
                ),
            )


# ==========================================================
# DAILY RISK INPUT TESTS
# ==========================================================

class TestDailyRiskInputs(IntradayStateTestBase):

    def test_valid_risk_inputs(self):
        self.add_baseline()

        result = state.get_daily_risk_inputs(
            current_equity=10500,
            net_cash_flows=200,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertTrue(result["available"])
        self.assertEqual(
            result["session_start_equity"],
            10000.0,
        )
        self.assertEqual(
            result["daily_pnl"],
            300.0,
        )

    def test_missing_baseline_blocks_risk_inputs(self):
        result = state.get_daily_risk_inputs(
            current_equity=10500,
            net_cash_flows=0,
            session_date=TEST_DATE,
            snapshot_at=datetime(
                2026, 12, 1, 11, 0,
                tzinfo=NY,
            ),
        )

        self.assertFalse(result["available"])
        self.assertIsNone(result["session_start_equity"])
        self.assertIsNone(result["daily_pnl"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
