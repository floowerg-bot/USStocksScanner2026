import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).with_name("maintenance.py")
SPEC = importlib.util.spec_from_file_location("swing_maintenance_module", MODULE_PATH)
maintenance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(maintenance)


class SwingMaintenanceTests(unittest.TestCase):
    def test_required_files_report_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bot.py").write_text("pass\n", encoding="utf-8")
            results = maintenance.check_files(root)
            self.assertEqual(len(results), 3)
            self.assertEqual(results[0]["status"], "PASS")
            self.assertEqual(results[1]["status"], "FAIL")

    def test_python_syntax_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ok.py").write_text("value = 1\n", encoding="utf-8")
            (root / "bad.py").write_text("def broken(:\n", encoding="utf-8")
            statuses = {item["check"]: item["status"]
                        for item in maintenance.check_python_syntax(root)}
            self.assertEqual(statuses["python_syntax:ok.py"], "PASS")
            self.assertEqual(statuses["python_syntax:bad.py"], "FAIL")

    def test_requirements_detect_missing_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("flask\nrequests\n", encoding="utf-8")
            result = maintenance.check_requirements(root)[0]
            self.assertEqual(result["status"], "WARN")
            self.assertIn("gunicorn", result["detail"])

    def test_environment_report_never_contains_values(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://private-value"}, clear=True):
            results = maintenance.check_environment_presence()
            serialized = repr(results)
            self.assertNotIn("private-value", serialized)
            self.assertIn("present (value withheld)", serialized)

    def test_repair_plan_is_advisory(self):
        report = {"checks": [{"check": "x", "status": "FAIL", "detail": "missing"}]}
        self.assertIn("Review and correct", maintenance.repair_plan(report)[0])

    def test_report_declares_offline_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("bot.py", "market_data.py", "requirements.txt"):
                (root / name).write_text("flask\n" if name.endswith(".txt") else "pass\n",
                                         encoding="utf-8")
            report = maintenance.build_report(root)
            self.assertFalse(report["safety"]["network_used"])
            self.assertFalse(report["safety"]["database_accessed"])
            self.assertFalse(report["safety"]["repairs_applied"])


if __name__ == "__main__":
    unittest.main()
