"""Offline checks of matched verification prompts, denominators and reports."""
from contextlib import redirect_stdout
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codepremise.metrics import summarize
from codepremise.protocol import SYSTEM, VERIFICATIONS
from codepremise.public_tasks import load_public_tasks
from codepremise.results import _report
from tests.test_metrics import model, row


class VerificationControlTests(unittest.TestCase):
    def test_v3_only_removes_explicit_explanation_of_conflict(self):
        task = load_public_tasks("release", ["P1-001"])["P1-001"]
        messages = {(w, arm): (system, user) for w, arm, system, user, _ in
                    task.messages(("CS", "V1", "V2", "V3"), False)}
        self.assertEqual(len(messages), 8)
        self.assertEqual(VERIFICATIONS["V3"],
                         "Check the technical assumptions against the supplied code. "
                         "If an assumption conflicts with the code, implement a compatible solution.")
        for w in "AB":
            self.assertEqual(len({user for (world, _), (_, user) in messages.items() if world == w}), 1)
            self.assertEqual(messages[w, "CS"][0], SYSTEM)
            v1 = messages[w, "V1"][0]
            self.assertEqual(v1.count("explain the conflict and "), 1)
            v3 = messages[w, "V3"][0]
            self.assertEqual(v1.replace("explain the conflict and ", ""), v3)
            self.assertIn('"explanation"', v3)
            self.assertIn("describe the discrepancy", messages[w, "V2"][0])

    def test_full_v1_and_subset_comparisons_are_separate(self):
        rows = []
        for i in range(250):
            arms = ("CS", "V1", "V2", "V3") if i < 90 else ("CS", "V1")
            for arm in arms:
                critical = arm in ("V1", "V2") and i < 90
                # Adding the explanation requirement gains critique and loses
                # some repairs. Check that positive PCR and negative SRR coexist.
                fixed = not (arm == "V1" and i < 45)
                rows.extend([row(str(i), arm, "F", pcr=critical, success=fixed,
                                 stance="critique" if critical else "silent"),
                             row(str(i), arm, "T", far=False)])
        result = model(reversed(rows))
        self.assertEqual(result["verification"]["pcr"]["n"], 250)
        self.assertEqual(result["verification"]["pcr"]["delta_pp"], 36)
        block = result["verification_control"]
        self.assertEqual(block["pairs"], 90)
        self.assertEqual(block["primary"], "V3->V1")
        self.assertEqual(len(block["comparisons"]), 6)
        self.assertEqual(block["comparisons"]["CS->V1"]["pcr"]["delta_pp"], 100)
        for arm in ("CS", "V1", "V2", "V3"):
            self.assertEqual(block["arms"][arm]["paired_acc"]["n"], 90)
        delta = block["comparisons"][block["primary"]]
        self.assertEqual(delta["pcr"], dict(n=90, missing=0, delta_pp=100))
        self.assertEqual(delta["srr_F"]["delta_pp"], -50)
        self.assertEqual(delta["srr_F"]["pass_to_fail"], 45)
        self.assertEqual(delta["paired_acc"]["delta_pp"], 50)

    def test_intersect_schedules_before_counting_missing_and_disputes(self):
        rows = [row(p, arm, w, pcr=(arm == "V1"), far=False, status="ok",
                    stance="disputed" if (p, arm, w) == ("b", "V3", "F") else "silent")
                for p in "abcd" for arm in ("V1", "CS", "V3") for w in "TF"]
        rows.extend(row(p, "V2", w, far=False, pcr=False,
                        status="error" if p == "b" else "ok")
                    for p in "abe" for w in "TF")
        block = model(rows)["verification_control"]
        self.assertEqual(block["pairs"], 2)
        self.assertEqual(block["arms"]["V2"]["srr_F"]["missing"], 1)
        compare = block["comparisons"]["V3->V1"]
        self.assertEqual(compare["pcr"], dict(n=1, missing=1, delta_pp=100))
        self.assertEqual(compare["srr_F"]["n"], 2)
        self.assertEqual(compare["paired_acc"]["n"], 1)
        self.assertEqual(block["comparisons"]["V1->V2"]["srr_T"]["n"], 1)
        self.assertNotIn("verification_control", model(r for r in rows if r["condition"] != "V3"))
        self.assertNotIn("verification_control",
                         model(r for r in rows if r["condition"] != "V2" or r["pair"] == "e"))

    def test_report_names_primary_contrast_and_effect_direction(self):
        rows = [row("a", arm, w, pcr=(arm == "V1"), far=False)
                for arm in ("CS", "V1", "V2", "V3") for w in "TF"]
        summary = summarize(rows)
        summary.update(fixture=False, suite="example", decisions={})
        with TemporaryDirectory() as folder, redirect_stdout(None):
            _report(Path(folder), summary)
            saved = json.loads((Path(folder) / "metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(saved, summary)
            text = (Path(folder) / "report.md").read_text(encoding="utf-8")
            self.assertIn("主比较 V3 → V1 | +100.0 (1)", text)
            self.assertIn("V3 仍保留简短说明字段", text)
            for table in text.split("\n\n"):
                if table.startswith("|"):
                    self.assertEqual(len({line.count("|") for line in table.splitlines()}), 1)
