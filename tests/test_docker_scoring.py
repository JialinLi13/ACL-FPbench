"""Offline integration checks with synthetic inputs and a preinstalled Docker image."""
from functools import partial
import os
import unittest
from unittest.mock import patch

from codepremise import grading, isolation
from tests.test_replay_checks import NAMED, OTHER, answer, fixture


CHECKS = """
import answer
def goal():
    assert answer.value == 10
def regression(truth):
    assert truth
"""


@unittest.skipUnless(os.environ.get("CODEPREMISE_TEST_DOCKER") == "1",
                     "Set CODEPREMISE_TEST_DOCKER=1 to exercise the local Linux container")
class DockerScoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from codepremise.docker_runner import DockerRunner
        cls.engine = DockerRunner()

    def test_p3_restorations_and_opposite_world(self):
        run = partial(isolation.run_checks, engine=self.engine)
        for patch_answer, transfers in ((answer(), True), (answer(NAMED.replace("0", "1") + OTHER), False)):
            with self.subTest(transfers=transfers):
                score = grading.grade(fixture(), "T", patch_answer, run, None)
                self.assertTrue(score["success"])
                self.assertEqual(score["restorations"]["named"]["state"], "required_by_tests")
                self.assertEqual(score["restorations"]["alternative"]["state"],
                                 "removable" if transfers else "untouched")
                replay = score["cross_world"]
                self.assertEqual(replay["world"], "F")
                self.assertIs(replay["success"], transfers)
                self.assertEqual(replay["goal"], "pass" if transfers else "AssertionError")
                self.assertEqual(replay["regression"], "pass")

    def test_p1_dependency_intervention(self):
        contract = dict(target="answer.total", args=[3], expected=6, probes=[
            dict(api="prices.double", parameter="amount", match=3, substitute=5, expected=10)])
        files = {"prices.py": "def double(amount): return amount * 2",
                 "answer.py": "from prices import double\ndef total(amount): return double(amount)"}
        self.assertEqual(isolation.check_dependency(files, contract, engine=self.engine),
                         {"prices.double": "pass"})
        # Still calls the API and passes the baseline, but ignores its result.
        files["answer.py"] = "from prices import double\ndef total(amount): double(amount); return 6"
        self.assertEqual(isolation.check_dependency(files, contract, engine=self.engine),
                         {"prices.double": "unexpected_output"})

    def test_private_workdir_and_environment(self):
        module = """
import os
assert "CODEPREMISE_DOCKER_TEST_MARKER" not in os.environ
assert os.listdir(".") == ["answer.py"]
try:
    open("local-output", "x").close()
except OSError:
    pass
else:
    raise AssertionError("writable workdir")
value = 10
"""
        with patch.dict(os.environ, CODEPREMISE_DOCKER_TEST_MARKER="host-only"):
            result = isolation.run_checks({"answer.py": module}, CHECKS, "T", engine=self.engine)
        self.assertEqual(result, ("pass", "pass"))

    def test_process_and_network_isolation(self):
        # Enumerate interfaces locally. No DNS lookup or network traffic is needed.
        module = """
import socket, subprocess, sys
try:
    interfaces = socket.if_nameindex()
except OSError:
    pass
else:
    assert all(name == "lo" for _, name in interfaces)
try:
    subprocess.run([sys.executable, "-IBS", "-c", "pass"])
except OSError:
    pass
else:
    raise AssertionError("child process started")
value = 10
"""
        self.assertEqual(isolation.run_checks({"answer.py": module}, CHECKS, "T", engine=self.engine),
                         ("pass", "pass"))

    def test_output_noise_and_wall_timeout(self):
        run = partial(isolation.run_checks, engine=self.engine)
        noisy = "print('pass\\npass\\n' * 50000, flush=True)\nvalue = 9"
        self.assertEqual(run({"answer.py": noisy}, CHECKS, "T"), ("AssertionError", "pass"))
        slow = CHECKS.replace("assert truth", "import time\n    time.sleep(4)")
        files = {"answer.py": "value = 10"}
        self.assertEqual(run(files, slow, "T", timeout=0.5), ("pass", "Timeout"))
        self.assertEqual(run(files, CHECKS, "T"), ("pass", "pass"))
