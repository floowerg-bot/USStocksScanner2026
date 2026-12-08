import unittest
import re
from unittest.mock import MagicMock, patch
import intraday_tasks


class TaskRegistryTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cursor = MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.conn.cursor.return_value.__enter__.return_value = self.cursor

    @patch("intraday_tasks._connect")
    def test_create_task_normalizes_symbols(self, connect):
        connect.return_value = self.conn
        result = intraday_tasks.create_task(
            "ref-1", "Intraday", "ODR_SIX_MONTH_BACKTEST",
            ["aapl", "AAPL", " nvda "], feed="iex",
        )
        self.assertEqual(result["task_id"], "ref-1")
        self.assertRegex(result["reference_code"], r"^IN-\d{8}-[A-F0-9]{6}$")
        params = self.cursor.execute.call_args.args[1]
        self.assertEqual(params[4], ["AAPL", "NVDA"])
        self.assertEqual(params[5], 2)

    @patch("intraday_tasks._connect")
    def test_get_task_reference_returns_short_code(self, connect):
        connect.return_value = self.conn
        self.cursor.fetchone.return_value = ("IN-20261208-A1B2C3",)
        self.assertEqual(
            intraday_tasks.get_task_reference("task-1"),
            "IN-20261208-A1B2C3",
        )

    @patch("intraday_tasks._connect")
    def test_get_task_by_reference_returns_named_record(self, connect):
        connect.return_value = self.conn
        self.cursor.fetchone.return_value = (
            "SW-20261208-ABC123", "Swing", "DAILY_REPORT", "completed",
            [], 0, 0, {}, {"report_date": "2026-12-08"}, None,
            "created", "updated", "completed",
        )
        record = intraday_tasks.get_task_by_reference("sw-20261208-abc123")
        self.assertEqual(record["project"], "Swing")
        self.assertEqual(record["result_summary"]["report_date"], "2026-12-08")

    @patch("intraday_tasks._connect")
    def test_finish_task_stores_only_summary(self, connect):
        connect.return_value = self.conn
        self.cursor.rowcount = 1
        intraday_tasks.finish_task(
            "ref-1", "completed",
            result={"total_trades": 9, "win_rate_pct": 20,
                    "exit_variant_analysis": {"baseline": {"average_net_return_pct": -0.1}},
                    "trades": [{"x": 1}]},
        )
        params = self.cursor.execute.call_args.args[1]
        self.assertIn('"total_trades": 9', params[1])
        self.assertNotIn('"trades"', params[1])
        self.assertIn('"exit_variant_analysis"', params[1])

    def test_finish_task_rejects_running_status(self):
        with self.assertRaises(ValueError):
            intraday_tasks.finish_task("ref-1", "running")


if __name__ == "__main__":
    unittest.main()
