import ast
from pathlib import Path
import unittest


class IntradayScanCadenceTests(unittest.TestCase):
    def test_scheduler_uses_calendar_dispatcher_not_fixed_cron_hours(self):
        source = Path(__file__).with_name("intraday_app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        start_scheduler = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "start_scheduler"
        )
        calls = [
            node for node in ast.walk(start_scheduler)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_job"
        ]
        self.assertEqual(len(calls), 1)
        self.assertTrue(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "IntervalTrigger"
            for node in ast.walk(start_scheduler)
        ))
        self.assertFalse(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "CronTrigger"
            for node in ast.walk(start_scheduler)
        ))

    def test_dispatcher_uses_calendar_boundaries_and_five_minute_cadence(self):
        source = Path(__file__).with_name("intraday_app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        dispatcher = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "dispatch_market_session_tasks"
        )
        text = ast.get_source_segment(source, dispatcher)
        self.assertIn("get_market_session", text)
        self.assertIn("market_open", text)
        self.assertIn("market_close", text)
        self.assertIn("elapsed_minutes % 5", text)
        self.assertIn("timedelta(minutes=15)", text)


if __name__ == "__main__":
    unittest.main()
