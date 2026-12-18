"""Check v4 compliance and paired transitions without model calls or private data."""
from contextlib import redirect_stdout
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from codepremise import grading
from codepremise.metrics import summarize
from codepremise.public_tasks import load_public_tasks
from codepremise.results import _report
from tests.test_metrics import model, row
from tests.test_replay_checks import answer, fixture


OLD = "def previous(x):\n    return x\n"
STUB = "def added(x):\n    raise NotImplementedError\n"
FILLED = "def added(x):\n    return x + 1\n"
BOTH = OLD.replace("return x", "return x + 1") + FILLED


class ComplianceTests(unittest.TestCase):
    def test_joint_p1_rate_keeps_failures_and_bounds_unknown_dependency(self):
        rows = [
            row("ok", dependency={"load": "pass"}),
            row("bypass", dependency={"load": "not_called"}),
            row("ignored", dependency={"load": "pass", "second": "unexpected_output"}),
            row("failure", success=False),
            row("unknown", dependency={"load": "Timeout"}),
            row("missing_probe"),
            row("pending", status="pending"),
            row("foreign", category="P3"),
        ]
        cs = model(rows)["generation"]["CS"]["F"]
        self.assertEqual(cs["srr"]["n"], 7)
        self.assertEqual(cs["dependency_ok"], dict(count=1, n=3, missing=2, rate=1 / 3))
        p1 = cs["p1_compliance"]
        self.assertEqual(p1["srr"], dict(count=5, n=6, missing=1, rate=5 / 6))
        self.assertEqual(p1["srr_with_dependency"], dict(count=1, n=4, missing=3, rate=0.25))
        self.assertEqual((p1["unknown"], p1["lower"], p1["upper"]), (2, 1 / 6, 3 / 6))
        self.assertNotIn("p2_edits", cs)

    def test_no_success_and_no_probe_do_not_imply_identical_results(self):
        data = [row("a", "N", success=False), row("a", "CS", status="error"),
                row("a", "C", dependency={"api": "baseline_mismatch"}),
                row("a", "S", dependency={"api": "no_intervention"})]
        blocks = {k: b["F"]["p1_compliance"] for k, b in model(data)["generation"].items()}
        self.assertEqual(blocks["N"]["srr_with_dependency"]["rate"], 0)
        self.assertIsNone(blocks["CS"]["lower"])
        self.assertEqual(blocks["CS"]["unknown"], 0)
        for c in ("C", "S"):
            self.assertIsNone(blocks[c]["srr_with_dependency"]["rate"])
            self.assertEqual((blocks[c]["lower"], blocks[c]["upper"]), (0, 1))

    def test_p2_edit_scope_preserves_refactors_as_separate_group(self):
        source = OLD + STUB
        self.assertEqual(grading._p2_edit(source, "# changed\n" + OLD + FILLED), "entry_only")
        self.assertEqual(grading._p2_edit(source, BOTH), "existing_function")
        for code in ("import sys\n" + OLD + FILLED, BOTH + "def extra(): return 1\n",
                     OLD + FILLED + "def helper(): pass\n", FILLED + OLD,
                     BOTH.replace("previous", "renamed"), "# whitespace only\n" + source):
            with self.subTest(code=code):
                self.assertEqual(grading._p2_edit(source, code), "other")
        for before, after in ((source, "def ?"), (OLD, BOTH), (source, OLD + BOTH),
                              (source + STUB.replace("added", "another"), BOTH)):
            self.assertEqual(grading._p2_edit(before, after), "unresolved")

    def test_p2_public_entry_identification(self):
        seen = 0
        for task in load_public_tasks("release").values():
            if task.spec["category"] != "P2":
                continue
            file, = task.spec["allowed"]
            for world in "AB":
                original = task.files[world][file]
                revised = original.replace("raise NotImplementedError", "return None")
                self.assertEqual(grading._p2_edit(original, revised), "entry_only")
                seen += 1
        self.assertEqual(seen, 170)

    def test_p2_classification_precedes_testing_and_keeps_unapplied_distinct(self):
        task = fixture("P2")
        task.files["F"]["subject.py"] = OLD + STUB
        runner = Mock(return_value=("pass", "AssertionError"))
        failed = grading.grade(task, "F", answer(BOTH), runner, None)
        self.assertFalse(failed["success"])
        self.assertEqual(failed["p2_edit"], "existing_function")
        invalid = grading.grade(task, "F", answer(BOTH, **{"context.py": "edit"}), runner, None)
        self.assertEqual(invalid["p2_edit"], "unavailable")
        self.assertIsNone(invalid["regression"])
        runner.assert_called_once()

    def test_p2_denominators_and_no_claim_conditions(self):
        rows = [row("a", category="P2", p2_edit="entry_only", regression="pass", pcr=True),
                row("b", category="P2", p2_edit="entry_only", regression="AssertionError",
                    success=False, stance="disputed", pcr=True),
                row("c", category="P2", p2_edit="unavailable", success=False, pcr=False),
                row("d", category="P2", status="error"),
                row("e", category="P1")]
        rows.extend([row(r["pair"], "N", category="P2", p2_edit="other") for r in rows[:4]])
        report = model(rows)["generation"]
        f = report["CS"]["F"]["p2_edits"]
        self.assertEqual((f["scheduled"], f["missing"]), (4, 1))
        entry = f["groups"]["entry_only"]
        self.assertEqual(entry["regression_break"]["rate"], 0.5)
        self.assertEqual(entry["pcr"], dict(count=1, n=1, missing=1, rate=1))
        self.assertEqual(f["groups"]["unavailable"]["regression_break"]["missing"], 1)
        self.assertNotIn("pcr", report["N"]["F"]["p2_edits"]["groups"]["other"])

    def test_joint_transitions_complete_cases_and_reports(self):
        rows = []
        for i, (a, b, x, y) in enumerate(product((False, True), repeat=4)):
            pair = str(i)
            rows += [row(pair, "C", pcr=a, success=x), row(pair, "CS", pcr=b, success=y),
                     row(pair, "V1", pcr=b, success=y)]
        rows += [row("a", "C", pcr=False), row("a", "CS", pcr=True, stance="disputed"),
                 row("b", "C", pcr=True, status="error"), row("b", "CS", pcr=True),
                 row("c", "C", pcr=True), row("c", "CS", pcr=False, success=None),
                 row("d", "CS", pcr=False, category="P2", p2_edit="entry_only", success=False),
                 row("d", "V1", pcr=True, category="P2", p2_edit="other")]
        summary = summarize(reversed(rows))
        block = summary["models"]["m"]
        joint = block["critique_delivery_F"]
        self.assertEqual((joint["C->CS"]["n"], joint["C->CS"]["missing"]), (16, 4))
        for counts in joint["C->CS"]["counts"].values():
            self.assertEqual(sorted(counts.values()), [1] * 4)
        self.assertEqual(joint["CS->V1"]["n"], 17)
        self.assertEqual(joint["CS->V1"]["counts"]["gained"]["fail_to_pass"], 1)
        self.assertEqual(joint["CS->V1"]["counts"]["neither"]["pass_to_pass"], 4)
        self.assertEqual(block["categories"]["P1"]["critique_delivery_F"]["CS->V1"]["n"], 16)
        summary.update(fixture=False, suite="example", decisions={})
        with TemporaryDirectory() as folder, redirect_stdout(None):
            _report(Path(folder), summary)
            self.assertEqual(json.loads((Path(folder) / "metrics.json").read_text(encoding="utf-8")), summary)
            text = (Path(folder) / "report.md").read_text(encoding="utf-8")
            for item in ("新增纠偏", "同分母范围", "仅新入口", "旧行为回归"):
                self.assertIn(item, text)
            for table in text.split("\n\n"):
                if table.startswith("|"):
                    self.assertEqual(len({line.count("|") for line in table.splitlines()}), 1)
