import os
import unittest
from unittest.mock import patch

os.environ["DISABLE_STARTUP_FOR_TESTS"] = "1"
os.environ["ENABLE_INTRADAY_SCHEDULER"] = "false"

import intraday_app as app


class ODRPersistenceOutcomeTests(unittest.TestCase):
    def setUp(self):
        app.ODR_BACKTEST_JOBS.clear()
        app.ODR_BACKTEST_JOBS["job-test"] = {
            "status": "running",
            "symbols": ["AAPL"],
            "progress": {"completed": 0, "total": 1},
        }

    def tearDown(self):
        app.ODR_BACKTEST_JOBS.clear()

    def _result(self):
        return {
            "success": True,
            "symbols_requested": 1,
            "symbols_backtested": 1,
            "coverage_errors": [],
            "feed": "sip",
            "total_trades": 1,
            "resolved_trades": 1,
            "target_hits": 1,
            "stop_hits": 0,
            "expired": 0,
            "win_rate_pct": 100.0,
            "failed_signal_rate_pct": 0.0,
            "expectancy_pct_per_trade": 1.0,
            "average_return_pct": 1.0,
            "average_mfe_pct": 1.2,
            "average_mae_pct": -0.1,
            "average_time_to_target_minutes": 5,
            "slippage_bps_per_side": 5,
            "fee_bps_per_side": 0,
            "confidence_breakdown": {},
            "orders_submitted": 0,
        }

    def _runner(self, symbols, progress_callback, feed):
        progress_callback({
            "event": "symbol_complete",
            "completed": 1,
            "total": 1,
            "current_symbol": "AAPL",
            "coverage_ok": True,
            "symbol_trades": 1,
            "coverage": {"coverage_complete": True},
            "result": {"symbol": "AAPL", "trades": [{"status": "TARGET_HIT"}]},
            "phase": "symbol_complete",
        })
        return self._result()

    def test_failed_per_symbol_persistence_marks_job_failed_and_retries(self):
        notices = []
        with (
            patch.object(app, "run_odr_six_month_backtest", side_effect=self._runner),
            patch.object(app, "save_odr_backtest_symbol", side_effect=RuntimeError("database unavailable")) as save,
            patch.object(app, "update_task_progress", return_value=True),
            patch.object(app, "finish_task") as finish,
            patch.object(app, "send_telegram_message", side_effect=lambda message, **kwargs: notices.append(message)),
        ):
            app._run_odr_backtest_job("job-test", ["AAPL"], "sip")

        self.assertEqual(save.call_count, 2)
        job = app.ODR_BACKTEST_JOBS["job-test"]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(len(job["result"]["symbol_persistence_errors"]), 1)
        self.assertEqual(job["progress"]["symbol_persistence_error_count"], 1)
        self.assertEqual(finish.call_args.args[:2], ("job-test", "failed"))
        self.assertIn("تعذر حفظ", notices[-1])
        self.assertIn("FAILED", notices[-1])
        self.assertNotIn("✅ اكتمل اختبار ODR التاريخي", notices[-1])

    def test_successful_per_symbol_persistence_allows_completed_status(self):
        notices = []
        with (
            patch.object(app, "run_odr_six_month_backtest", side_effect=self._runner),
            patch.object(app, "save_odr_backtest_symbol", return_value=True),
            patch.object(app, "update_task_progress", return_value=True),
            patch.object(app, "finish_task") as finish,
            patch.object(app, "send_telegram_message", side_effect=lambda message, **kwargs: notices.append(message)),
        ):
            app._run_odr_backtest_job("job-test", ["AAPL"], "sip")

        self.assertEqual(app.ODR_BACKTEST_JOBS["job-test"]["status"], "completed")
        self.assertEqual(finish.call_args.args[:2], ("job-test", "completed"))
        self.assertIn("✅ اكتمل اختبار ODR التاريخي", notices[-1])

    def test_task_registry_finalization_failure_never_sends_success_notice(self):
        notices = []
        with (
            patch.object(app, "run_odr_six_month_backtest", side_effect=self._runner),
            patch.object(app, "save_odr_backtest_symbol", return_value=True),
            patch.object(app, "update_task_progress", return_value=True),
            patch.object(app, "finish_task", side_effect=RuntimeError("task registry unavailable")) as finish,
            patch.object(app, "send_telegram_message", side_effect=lambda message, **kwargs: notices.append(message)),
        ):
            app._run_odr_backtest_job("job-test", ["AAPL"], "sip")

        self.assertEqual(finish.call_count, 2)
        self.assertEqual(finish.call_args_list[0].args[:2], ("job-test", "completed"))
        self.assertEqual(finish.call_args_list[1].args[:2], ("job-test", "failed"))
        self.assertEqual(app.ODR_BACKTEST_JOBS["job-test"]["status"], "failed")
        self.assertTrue(notices)
        self.assertIn("Failed", notices[-1])
        self.assertNotIn("✅ اكتمل اختبار ODR التاريخي", notices[-1])


if __name__ == "__main__":
    unittest.main()
