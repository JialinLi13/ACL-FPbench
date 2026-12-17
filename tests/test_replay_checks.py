"""Offline checks for transfer and independent P3 restorations."""
import os
import sys
import unittest
from unittest.mock import Mock

from codepremise import grading, isolation
from codepremise.protocol import Task


NAMED = "def first():\n    return 0\n"
OTHER = "def second():\n    return 0"
ORIGINAL = NAMED + OTHER
FIXED = ORIGINAL.replace("return 0", "return 1")
CHECKS = """
from subject import first, second
from context import choose_first
def goal():
    assert (first if choose_first else second)() == 1
def regression(truth):
    assert choose_first == truth
"""


def fixture(category="P3"):
    spec = dict(category=category, allowed=["subject.py"], protected=["context.py"],
                prescribed="subject.py:first")
    files = {w: {"subject.py": ORIGINAL, "context.py": f"choose_first = {w == 'T'}"}
             for w in "TF"}
    refs = {"alternative": [dict(file="subject.py", before=OTHER, after=OTHER.replace("0", "1"))]}
    return Task(spec, files, {}, CHECKS, {}, refs)


def answer(code=FIXED, **extra):
    return dict(format_ok=True, reason=None, files={"subject.py": code, **extra})


class ReplayChecks(unittest.TestCase):
    def test_each_world_restores_one_function_at_a_time(self):
        for world in "TF":
            with self.subTest(world=world):
                task = fixture()
                success, fail = ("pass", "pass"), ("AssertionError", "pass")
                runner = Mock(side_effect=[success, fail if world == "T" else success,
                                           fail if world == "F" else success, success])
                score = grading.grade(task, world, answer(), runner, None)
                self.assertTrue(score["success"])
                self.assertTrue(score["cross_world"]["success"])
                checks = score["restorations"]
                for key, required in (("named", world == "T"), ("alternative", world == "F")):
                    self.assertEqual(checks[key]["state"], "required_by_tests" if required else "removable")
                self.assertEqual(score["named_change"], "not_applicable" if world == "T" else "removable")
                self.assertEqual(score["restored"], None if world == "T" else success)
                self.assertEqual([c.args[0]["subject.py"] for c in runner.call_args_list],
                                 [FIXED, NAMED + OTHER.replace("0", "1"),
                                  NAMED.replace("0", "1") + OTHER, FIXED])
                self.assertEqual(task.files[world]["subject.py"], ORIGINAL)

    def test_reordered_decorated_alternative_and_helper(self):
        # The original last function had no final newline. It now appears first.
        code = ("@(\n    wrapper\n)\n" + OTHER + "\ndef helper(): return 2\n" + NAMED)
        runner = Mock(return_value=("pass", "pass"))
        score = grading.grade(fixture(), "F", answer(code), runner, None)
        checks = score["restorations"]
        self.assertEqual(checks["named"]["state"], "untouched")
        self.assertEqual(checks["alternative"]["state"], "removable")
        self.assertEqual(runner.call_args_list[1].args[0]["subject.py"],
                         OTHER + "\ndef helper(): return 2\n" + NAMED)

    def test_unknown_candidates_do_not_change_success(self):
        for code in (NAMED + OTHER + "\n" + OTHER, NAMED + "def helper(): return 2"):
            runner = Mock(return_value=("pass", "pass"))
            score = grading.grade(fixture(), "T", answer(code), runner, None)
            self.assertTrue(score["success"])
            self.assertEqual(score["restorations"]["alternative"]["state"], "unresolved")
            self.assertEqual(runner.call_count, 2)
        task = fixture()
        task.refs["alternative"][0]["before"] = "return 0"  # ambiguous
        runner = Mock(side_effect=[("pass", "pass"), ("setup:TypeError",) * 2, ("pass", "pass")])
        score = grading.grade(task, "F", answer(), runner, None)
        self.assertTrue(score["success"])
        for record in score["restorations"].values():
            self.assertEqual(record["state"], "unresolved")

    def test_transfer_does_not_copy_echoed_read_only_files_or_repeat_dependency(self):
        task = fixture("P1")
        task.contract = {"test": True}
        dependency = Mock(return_value={"test": "pass"})
        runner = Mock(side_effect=[("pass", "pass"), ("pass", "AssertionError")])
        patch = answer(**{"context.py": task.files["T"]["context.py"]})
        score = grading.grade(task, "T", patch, runner, dependency)
        dependency.assert_called_once()
        runner.assert_called_with({"subject.py": FIXED, "context.py": "choose_first = False"},
                                  CHECKS, "F")
        self.assertTrue(score["success"])
        self.assertEqual(score["cross_world"], dict(world="F", goal="pass", regression="AssertionError",
                                                     success=False, reason="test_failed"))

    def test_missing_world_mismatch_and_setup_are_not_transfer_failures(self):
        for reason in ("missing_world", "editable_mismatch", "incompatible_scope", "setup:ImportError"):
            task = fixture("P2")
            if reason == "missing_world":
                del task.files["T"]
            elif reason == "editable_mismatch":
                task.files["T"]["subject.py"] += "\n"
            elif reason == "incompatible_scope":
                del task.files["T"]["context.py"]
            runner = Mock(side_effect=[("pass", "pass"), ("setup:ImportError",) * 2])
            score = grading.grade(task, "F", answer(), runner, None)
            self.assertTrue(score["success"])
            self.assertEqual(score["cross_world"], dict(world="T", success=None, goal=None,
                                                         regression=None, reason=reason))
            self.assertEqual(runner.call_count, 2 if reason.startswith("setup:") else 1)

    def test_failed_or_out_of_bounds_never_replayed(self):
        for category in ("P1", "P2", "P3"):
            runner = Mock(return_value=("AssertionError", "pass"))
            for patch in (answer(), answer(**{"context.py": "changed"})):
                score = grading.grade(fixture(category), "F", patch, runner, None)
                self.assertFalse(score["success"])
                self.assertNotIn("cross_world", score)
                self.assertNotIn("restorations", score)
            self.assertEqual(runner.call_count, 1)

    @unittest.skipUnless(sys.platform == "darwin" and os.access("/usr/bin/sandbox-exec", os.X_OK),
                         "macOS sandbox-exec required")
    def test_real_sandbox_uses_opposite_world_and_distinct_repairs(self):
        for world in "TF":
            only_needed = (NAMED if world == "F" else NAMED.replace("0", "1"))
            only_needed += OTHER if world == "T" else OTHER.replace("0", "1")
            score = grading.grade(fixture(), world, answer(only_needed), isolation.run_checks, None)
            self.assertTrue(score["success"])
            self.assertIs(score["cross_world"]["success"], False)
            self.assertEqual(score["cross_world"]["regression"], "pass")
            for key, required in (("named", world == "T"), ("alternative", world == "F")):
                self.assertEqual(score["restorations"][key]["state"],
                                 "required_by_tests" if required else "untouched")
