import ast
from pathlib import Path
import unittest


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


if __name__ == "__main__":
    unittest.main()
