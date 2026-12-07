import unittest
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
        params = self.cursor.execute.call_args.args[1]
        self.assertEqual(params[3], ["AAPL", "NVDA"])
        self.assertEqual(params[4], 2)

    @patch("intraday_tasks._connect")
    def test_finish_task_stores_only_summary(self, connect):
        connect.return_value = self.conn
        self.cursor.rowcount = 1
        intraday_tasks.finish_task(
            "ref-1", "completed",
            result={"total_trades": 9, "win_rate_pct": 20,
                    "exit_variant_analysis": {"baseline": {"average_net_return_pct": -0.1}},
                    "symbol_persistence_errors": [{"symbol": "AAPL", "error": "db unavailable"}],
                    "trades": [{"x": 1}]},
        )
        params = self.cursor.execute.call_args.args[1]
        self.assertIn('"total_trades": 9', params[1])
        self.assertNotIn('"trades"', params[1])
        self.assertIn('"exit_variant_analysis"', params[1])
        self.assertIn('"symbol_persistence_errors"', params[1])

    @patch("intraday_tasks._connect")
    def test_get_task_reads_durable_registry_row(self, connect):
        connect.return_value = self.conn
        self.cursor.fetchone.return_value = (
            "ref-2", "Intraday", "ODR_SIX_MONTH_BACKTEST", "running",
            ["AAPL", "NVDA"], 2, 1, {"feed": "sip"}, {}, None,
            "created", "updated", None,
        )
        result = intraday_tasks.get_task("ref-2")
        self.assertEqual(result["task_id"], "ref-2")
        self.assertEqual(result["symbols"], ["AAPL", "NVDA"])
        self.assertEqual(result["progress"]["feed"], "sip")
        self.assertEqual(result["status"], "running")
        self.cursor.execute.assert_called_once()

    def test_finish_task_rejects_running_status(self):
        with self.assertRaises(ValueError):
            intraday_tasks.finish_task("ref-1", "running")


if __name__ == "__main__":
    unittest.main()
