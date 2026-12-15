import ast
from pathlib import Path
import unittest


class IntradayScanCadenceTests(unittest.TestCase):
    def test_buy_and_odr_scans_run_every_five_minutes(self):
        source = Path(__file__).with_name("intraday_app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        start_scheduler = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "start_scheduler"
        )

        schedules = {}
        for node in ast.walk(start_scheduler):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_job":
                continue
            job_id = next(
                (kw.value.value for kw in node.keywords
                 if kw.arg == "id" and isinstance(kw.value, ast.Constant)),
                None,
            )
            trigger = next(
                (arg for arg in node.args
                 if isinstance(arg, ast.Call)
                 and isinstance(arg.func, ast.Name)
                 and arg.func.id == "CronTrigger"),
                None,
            )
            if not job_id or trigger is None:
                continue
            minute = next(
                (kw.value.value for kw in trigger.keywords
                 if kw.arg == "minute" and isinstance(kw.value, ast.Constant)),
                None,
            )
            schedules[job_id] = minute

        self.assertEqual(schedules["intraday_opening_scan"], "30-55/5")
        self.assertEqual(schedules["intraday_regular_scan"], "*/5")
        self.assertEqual(schedules["intraday_odr_opening_scan"], "30-55/5")
        self.assertEqual(schedules["intraday_odr_regular_scan"], "*/5")


if __name__ == "__main__":
    unittest.main()
