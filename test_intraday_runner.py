
"""
INTRADAY RUNNER TESTS V1.0

Tests:
- Baseline success and failure handling.
- Baseline retry behavior.
- Existing valid baseline handling.
- Market-session scan gating.
- BUY / STRONG BUY signal counting.
- Scheduler configuration.

No network calls.
No API credentials.
No orders submitted.
"""

import sys
import types
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo


# ==========================================================
# APSCHEDULER TEST FALLBACK
# ==========================================================

try:
    import apscheduler  # noqa: F401
except ImportError:
    apscheduler_module = types.ModuleType("apscheduler")
    schedulers_module = types.ModuleType("apscheduler.schedulers")
    blocking_module = types.ModuleType(
        "apscheduler.schedulers.blocking"
    )
    triggers_module = types.ModuleType("apscheduler.triggers")
    interval_module = types.ModuleType(
        "apscheduler.triggers.interval"
    )

    class BlockingSchedulerStub:
        pass

    class IntervalTriggerStub:
        pass

    blocking_module.BlockingScheduler = BlockingSchedulerStub
    interval_module.IntervalTrigger = IntervalTriggerStub

    sys.modules["apscheduler"] = apscheduler_module
    sys.modules["apscheduler.schedulers"] = schedulers_module
    sys.modules[
        "apscheduler.schedulers.blocking"
    ] = blocking_module
    sys.modules["apscheduler.triggers"] = triggers_module
    sys.modules[
        "apscheduler.triggers.interval"
    ] = interval_module


import intraday_runner as runner


NY = ZoneInfo("America/New_York")


# ==========================================================
# BASELINE TESTS
# ==========================================================

class TestBaselineCapture(unittest.TestCase):

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_valid_baseline_succeeds(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.return_value = {
            "created": True,
            "session_date": "2026-12-01",
            "baseline_valid": True,
        }

        result = runner.capture_daily_baseline()

        self.assertTrue(result["success"])
        self.assertTrue(result["baseline_valid"])
        self.assertTrue(result["created"])

        capture_mock.assert_called_once()
        sleep_mock.assert_not_called()

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_existing_valid_baseline_succeeds(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.return_value = {
            "created": False,
            "session_date": "2026-12-01",
            "baseline_valid": True,
        }

        result = runner.capture_daily_baseline()

        self.assertTrue(result["success"])
        self.assertFalse(result["created"])
        self.assertTrue(result["baseline_valid"])

        capture_mock.assert_called_once()
        sleep_mock.assert_not_called()

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_invalid_baseline_retries(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.return_value = {
            "created": False,
            "baseline_valid": False,
            "reason": "Invalid baseline",
        }

        result = runner.capture_daily_baseline()

        self.assertFalse(result["success"])
        self.assertEqual(
            capture_mock.call_count,
            runner.BASELINE_RETRIES,
        )
        self.assertEqual(
            sleep_mock.call_count,
            runner.BASELINE_RETRIES - 1,
        )

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_exception_retries(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.side_effect = RuntimeError(
            "Neon unavailable"
        )

        result = runner.capture_daily_baseline()

        self.assertFalse(result["success"])
        self.assertEqual(
            capture_mock.call_count,
            runner.BASELINE_RETRIES,
        )
        self.assertEqual(
            sleep_mock.call_count,
            runner.BASELINE_RETRIES - 1,
        )

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_success_after_retry(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.side_effect = [
            {
                "baseline_valid": False,
                "reason": "Temporary failure",
            },
            {
                "created": True,
                "baseline_valid": True,
                "session_date": "2026-12-01",
            },
        ]

        result = runner.capture_daily_baseline()

        self.assertTrue(result["success"])
        self.assertTrue(result["baseline_valid"])
        self.assertEqual(capture_mock.call_count, 2)
        sleep_mock.assert_called_once_with(
            runner.BASELINE_RETRY_DELAY
        )

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_none_result_is_handled_safely(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.return_value = None

        result = runner.capture_daily_baseline()

        self.assertFalse(result["success"])
        self.assertEqual(
            capture_mock.call_count,
            runner.BASELINE_RETRIES,
        )

    @patch("intraday_runner.time.sleep")
    @patch("intraday_runner.capture_intraday_session_start")
    def test_success_legacy_response(
        self,
        capture_mock,
        sleep_mock,
    ):
        capture_mock.return_value = {
            "success": True,
            "session_date": "2026-12-01",
        }

        result = runner.capture_daily_baseline()

        self.assertTrue(result["success"])
        capture_mock.assert_called_once()
        sleep_mock.assert_not_called()


# ==========================================================
# INTRADAY SCAN TESTS
# ==========================================================

class TestIntradayScan(unittest.TestCase):

    @patch("intraday_runner.scan_watchlist")
    @patch("intraday_runner.is_regular_session")
    @patch("intraday_runner.get_market_clock")
    def test_scan_runs_during_regular_session(
        self,
        clock_mock,
        session_mock,
        scan_mock,
    ):
        clock_mock.return_value = {"is_open": True}
        session_mock.return_value = True

        scan_mock.return_value = {
            "results": [
                {"signal": "BUY"},
                {"signal": "STRONG BUY"},
                {"signal": "WAIT"},
                {"signal": "AVOID"},
            ],
            "symbols_scanned": 4,
            "orders_submitted": 0,
            "execution_mode": "READ_ONLY",
        }

        runner.run_intraday_scan()

        clock_mock.assert_called_once()
        session_mock.assert_called_once()
        scan_mock.assert_called_once()

    @patch("intraday_runner.scan_watchlist")
    @patch("intraday_runner.is_regular_session")
    @patch("intraday_runner.get_market_clock")
    def test_scan_does_not_run_outside_session(
        self,
        clock_mock,
        session_mock,
        scan_mock,
    ):
        clock_mock.return_value = {"is_open": False}
        session_mock.return_value = False

        runner.run_intraday_scan()

        clock_mock.assert_called_once()
        session_mock.assert_called_once()
        scan_mock.assert_not_called()

    @patch("intraday_runner.scan_watchlist")
    @patch("intraday_runner.is_regular_session")
    @patch("intraday_runner.get_market_clock")
    def test_scan_handles_market_clock_failure(
        self,
        clock_mock,
        session_mock,
        scan_mock,
    ):
        clock_mock.side_effect = RuntimeError(
            "Market clock unavailable"
        )

        runner.run_intraday_scan()

        session_mock.assert_not_called()
        scan_mock.assert_not_called()

    @patch("intraday_runner.scan_watchlist")
    @patch("intraday_runner.is_regular_session")
    @patch("intraday_runner.get_market_clock")
    def test_scan_handles_invalid_report(
        self,
        clock_mock,
        session_mock,
        scan_mock,
    ):
        clock_mock.return_value = {"is_open": True}
        session_mock.return_value = True
        scan_mock.return_value = None

        runner.run_intraday_scan()

        scan_mock.assert_called_once()

    @patch("intraday_runner.scan_watchlist")
    @patch("intraday_runner.is_regular_session")
    @patch("intraday_runner.get_market_clock")
    def test_scan_handles_scan_exception(
        self,
        clock_mock,
        session_mock,
        scan_mock,
    ):
        clock_mock.return_value = {"is_open": True}
        session_mock.return_value = True
        scan_mock.side_effect = RuntimeError(
            "Scan failed"
        )

        runner.run_intraday_scan()

        scan_mock.assert_called_once()


# ==========================================================
# SCHEDULER TESTS
# ==========================================================

class TestSchedulerConfiguration(unittest.TestCase):

    @patch("intraday_runner.IntervalTrigger")
    @patch("intraday_runner.BlockingScheduler")
    def test_scheduler_uses_new_york_timezone(
        self,
        scheduler_class,
        trigger_class,
    ):
        scheduler_instance = MagicMock()
        scheduler_class.return_value = scheduler_instance

        runner.create_scheduler()

        scheduler_class.assert_called_once_with(
            timezone=NY
        )

    @patch("intraday_runner.IntervalTrigger")
    @patch("intraday_runner.BlockingScheduler")
    def test_scheduler_registers_one_dynamic_dispatcher_job(
        self,
        scheduler_class,
        trigger_class,
    ):
        scheduler_instance = MagicMock()
        scheduler_class.return_value = scheduler_instance

        runner.create_scheduler()

        self.assertEqual(
            scheduler_instance.add_job.call_count,
            1,
        )

    @patch("intraday_runner.IntervalTrigger")
    @patch("intraday_runner.BlockingScheduler")
    def test_scheduler_job_ids(
        self,
        scheduler_class,
        trigger_class,
    ):
        scheduler_instance = MagicMock()
        scheduler_class.return_value = scheduler_instance

        runner.create_scheduler()

        job_ids = [
            call.kwargs["id"]
            for call in scheduler_instance.add_job.call_args_list
        ]

        self.assertEqual(
            job_ids,
            [
                "dynamic_market_session_dispatcher",
            ],
        )

    @patch("intraday_runner.IntervalTrigger")
    @patch("intraday_runner.BlockingScheduler")
    def test_all_jobs_are_single_instance(
        self,
        scheduler_class,
        trigger_class,
    ):
        scheduler_instance = MagicMock()
        scheduler_class.return_value = scheduler_instance

        runner.create_scheduler()

        for call in scheduler_instance.add_job.call_args_list:
            self.assertEqual(
                call.kwargs["max_instances"],
                1,
            )
            self.assertTrue(
                call.kwargs["coalesce"]
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
