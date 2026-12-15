import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("maintenance.py")
SPEC = importlib.util.spec_from_file_location("intraday_maintenance_module", MODULE_PATH)
maintenance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(maintenance)


class IntradayMaintenanceTests(unittest.TestCase):
    def test_required_files_detect_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "intraday_app.py").write_text("pass\n", encoding="utf-8")
            results = maintenance.check_files(root)
            self.assertEqual(results[0]["status"], "PASS")
            self.assertEqual(results[1]["status"], "FAIL")

    def test_python_syntax_detects_invalid_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "valid.py").write_text("value = 1\n", encoding="utf-8")
            (root / "invalid.py").write_text("def broken(:\n", encoding="utf-8")
            statuses = {item["check"]: item["status"] for item in maintenance.check_python_syntax(root)}
            self.assertEqual(statuses["python_syntax:valid.py"], "PASS")
            self.assertEqual(statuses["python_syntax:invalid.py"], "FAIL")

    def test_requirements_detect_missing_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("flask\nrequests\n", encoding="utf-8")
            result = maintenance.check_requirements(root)[0]
            self.assertEqual(result["status"], "WARN")
            self.assertIn("apscheduler", result["detail"])

    def test_odr_contract_checks_expected_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "intraday_odr.py").write_text("def run_odr_six_month_backtest(): pass\n", encoding="utf-8")
            result = maintenance.check_odr_contract(root)[0]
            self.assertEqual(result["status"], "WARN")
            self.assertIn("save_odr_backtest_symbol", result["detail"])

    def test_environment_values_are_never_exposed(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://private-value"}, clear=True):
            result = maintenance.check_environment_presence()
            self.assertNotIn("private-value", repr(result))
            self.assertIn("present (value withheld)", repr(result))

    def test_report_declares_no_production_or_odr_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in maintenance.REQUIRED_FILES:
                (root / name).write_text("pass\n", encoding="utf-8")
            (root / "intraday_odr.py").write_text(
                "\n".join(maintenance.ODR_REQUIRED_MARKERS), encoding="utf-8"
            )
            report = maintenance.build_report(root)
            self.assertFalse(report["safety"]["database_accessed"])
            self.assertFalse(report["safety"]["odr_backtest_executed"])
            self.assertFalse(report["safety"]["repairs_applied"])

    def test_repair_plan_is_advisory(self):
        report = {"checks": [{"check": "x", "status": "FAIL", "detail": "missing"}]}
        self.assertIn("Review and correct", maintenance.repair_plan(report)[0])


if __name__ == "__main__":
    unittest.main()
