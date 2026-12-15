import ast
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


class GunicornProcessConfigTests(unittest.TestCase):
    def test_scheduler_runs_in_single_post_fork_worker(self):
        config_path = Path(__file__).with_name("gunicorn.conf.py")
        module = ast.parse(config_path.read_text(encoding="utf-8"))
        values = {}
        for node in module.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    values[target.id] = ast.literal_eval(node.value)

        self.assertIs(values.get("preload_app"), False)
        self.assertEqual(values.get("workers"), 1)


    def test_post_worker_init_starts_scheduler_in_worker(self):
        config_path = Path(__file__).with_name("gunicorn.conf.py")
        spec = importlib.util.spec_from_file_location("intraday_gunicorn_config", config_path)
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        app_module = types.SimpleNamespace(
            ENABLE_SCHEDULER=True,
            start_scheduler=Mock(),
            schedule_startup_rollout=Mock(),
        )

        with patch.dict(sys.modules, {"intraday_app": app_module}):
            config.post_worker_init(object())

        app_module.start_scheduler.assert_called_once_with()
        app_module.schedule_startup_rollout.assert_not_called()

    def test_post_worker_init_uses_rollout_when_scheduler_disabled(self):
        config_path = Path(__file__).with_name("gunicorn.conf.py")
        spec = importlib.util.spec_from_file_location("intraday_gunicorn_config", config_path)
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        app_module = types.SimpleNamespace(
            ENABLE_SCHEDULER=False,
            start_scheduler=Mock(),
            schedule_startup_rollout=Mock(),
        )

        with patch.dict(sys.modules, {"intraday_app": app_module}):
            config.post_worker_init(object())

        app_module.start_scheduler.assert_not_called()
        app_module.schedule_startup_rollout.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
