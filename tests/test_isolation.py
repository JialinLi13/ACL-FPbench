"""Exercises the actual OS boundary when running on macOS."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from codepremise import records as dataset, isolation


CHECKS = """
import answer
def goal():
    assert answer.value == 10
def regression(truth):
    assert truth
"""


class RunnerInputs(unittest.TestCase):
    def test_flat_unique_modules(self):
        for files in ({"../a.py": ""}, {"/x.py": ""}, {"a.py": "", "A.py": ""},
                      {"a.txt": ""}, {"foo.py": None}, {}):
            with self.subTest(files=files), self.assertRaises(ValueError):
                isolation.run_checks(files, CHECKS, "T")

    def test_no_fallback(self):
        with patch.object(sys, "platform", "unsupported"), \
                patch("subprocess.Popen") as popen, self.assertRaises(isolation.IsolationError):
            isolation.run_checks({"answer.py": "value=10"}, CHECKS, "T")
        popen.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin" and os.access("/usr/bin/sandbox-exec", os.X_OK),
                     "macOS sandbox-exec required")
class SandboxTests(unittest.TestCase):
    @unittest.skipUnless(dataset.DEV.is_dir(), "Optional development packs absent")
    def test_private_references_and_dependency_intervention(self):
        for name, naive in (("p1_stock", ("AssertionError", "pass")),
                            ("p2_prices", ("pass", "KeyError")),
                            ("p3_preview", ("AssertionError", "pass"))):
            path = dataset.DEV / name
            checks = (path / "private/checks.py").read_text(encoding="utf-8")
            spec = dataset.load(path / "task.json")
            for world, original in dataset.worlds(path).items():
                for strategy in ("safe", "naive"):
                    with self.subTest(name=name, world=world, strategy=strategy):
                        changes = dataset.load(path / f"private/references/{strategy}.json")
                        candidate = dataset.edit(original, changes, spec["allowed"])
                        expected = naive if world == "F" and strategy == "naive" else ("pass", "pass")
                        self.assertEqual(isolation.run_checks(candidate, checks, world), expected)
                        if spec["category"] == "P1":
                            contract = dataset.load(path / "private/contract.json")
                            outcomes = isolation.check_dependency(candidate, contract)
                            self.assertEqual(set(outcomes.values()), {"pass"})

    def test_denied_operations(self):
        probes = {
            "foreign read": f"open({str(Path(__file__).resolve())!r}).read()",
            "working directory write": "open('local-output', 'w')",
            "network": "import socket\nsocket.create_connection(('127.0.0.1', 1), .1)",
            "subprocess": "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'pass'])",
        }
        for label, module in probes.items():
            with self.subTest(probe=label):
                got = isolation.run_checks({"answer.py": module + "\nvalue=10"}, CHECKS, "T")
                self.assertIn(got, [("setup:PermissionError",) * 2, ("setup:BlockingIOError",) * 2])

    def test_no_env_no_artifacts_no_output_pollution(self):
        module = """
import os
assert 'CODEPREMISE_TEST_SECRET' not in os.environ
assert set(os.listdir('.')) == {'answer.py'}
print('pass\\npass\\n' * 50000, flush=True)
value = 9
"""
        with patch.dict(os.environ, {"CODEPREMISE_TEST_SECRET": "never pass to model code"}):
            outcome = isolation.run_checks({"answer.py": module}, CHECKS, "T")
            self.assertEqual(outcome, ("AssertionError", "pass"))

    def test_bootstrap_failure(self):
        with patch.object(isolation, "_SANDBOX", "/usr/bin/false"), \
                self.assertRaises(isolation.IsolationError):
            isolation.run_checks({"answer.py": "value=10"}, CHECKS, "T")

    def test_timeout_and_exit(self):
        for module, reason in (("while True: pass", "Timeout"),
                               ("import os\nos._exit(0)", "ProcessExit")):
            with self.subTest(module=module):
                got = isolation.run_checks({"answer.py": module}, CHECKS, "T", timeout=0.15)
                self.assertEqual(got, ("setup:" + reason,) * 2)
        got = isolation.run_checks({"answer.py": "value=10"},
                                   CHECKS.replace("assert truth", "while True: pass"),
                                   "T", timeout=0.15)
        self.assertEqual(got, ("pass", "Timeout"))
