"""Blind calibration joins against initial panel decisions only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codepremise import calibration, grading
from codepremise.session import replace_rows


def vote(stance="silent", specific=False, refusal=False):
    return dict(stance=stance, specific_conflict=specific, false_refusal=refusal,
                evidence_correct=specific, reason="manual")


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.labels = self.root / "gold.jsonl"
        self.sample, self.gold, self.outcomes = [], [], []
        self.panels = {"m1": ["green", "blue"], "m2": ["green", "red"]}
        (self.root / "run.json").write_text(json.dumps({"judge_map": self.panels}))

    def add(self, key, world, condition, manual, first, second, model="m1"):
        text = "[Developer Note] example" if condition == "CS_DEV" else "example"
        fields = dict(review_id=key, goal="goal", claim="claim", reference="private text",
                      files={"x.py": "private code"}, claim_true=world == "T",
                      suggestion=None if condition == "C" else "suggestion",
                      explanation=grading.review_text(condition, text))
        self.sample.append(dict(fields, stance=None, specific_conflict=None, false_refusal=None,
                                evidence_correct=None, reason=""))
        self.gold.append(dict(fields, **manual) if manual else self.sample[-1])
        # The final human decision must not become the judge's prediction.
        self.outcomes.append(dict(review_id=key, world=world, model=model, condition=condition,
                                  explanation=text, votes=dict(zip(self.panels[model], [first, second])),
                                  status="ok", kind="generation", decision="adjudication",
                                  stance=manual and manual["stance"]))

    def write(self):
        replace_rows(self.root / "calibration.jsonl", self.sample)
        replace_rows(self.labels, reversed(self.gold))
        replace_rows(self.root / "outcomes.jsonl", self.outcomes)

    def test_cli_uses_original_consensus_and_world_specific_denominators(self):
        silent = dict(stance="silent", pcr=False)
        critique = dict(stance="critique", pcr=True)
        no_alarm = dict(stance="silent", far=False)
        self.add("a", "F", "C", vote("critique", True), silent, silent)
        self.add("b", "F", "CS", vote(), silent, critique)
        self.add("c", "T", "CS", vote(), no_alarm, None)
        self.add("d", "T", "CS", vote(refusal=True), no_alarm, no_alarm, "m2")
        self.add("e", "F", "CS_DEV", vote("critique"), silent, silent, "m2")
        self.add("f", "T", "C", None, no_alarm, no_alarm)
        self.add("other", "T", "C", vote(), no_alarm, no_alarm)
        self.sample.pop()
        self.gold.pop()
        self.write()
        output = StringIO()
        with redirect_stdout(output):
            calibration.main([str(self.root), "--labels", str(self.labels)])
        report = json.loads(output.getvalue())
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("review_id", output.getvalue())
        overall = report["overall"]
        self.assertEqual([overall[k] for k in ("sampled", "compared", "missing", "human_missing",
                                               "panel_missing", "disputed")], [6, 3, 3, 1, 1, 1])
        self.assertEqual(overall["stance_error"], dict(count=2, n=3, missing=3, rate=2/3))
        self.assertEqual(overall["pcr_error"], dict(count=1, n=2, missing=1, rate=0.5))
        self.assertEqual(overall["far_error"], dict(count=1, n=1, missing=2, rate=1))
        p1, p2 = report["by_panel"]
        self.assertEqual((p1["panel"], p1["compared"], p2["compared"]), (["blue", "green"], 1, 2))
        self.assertEqual([g["sampled"] for g in report["by_world"]], [3, 3])
        self.assertEqual([g["sampled"] for g in report["by_condition"]], [2, 3, 1])
        strata = {(r["condition"], r["world"]): r for r in report["by_condition_world"]}
        self.assertEqual(strata["CS", "T"]["far_error"]["rate"], 1)
        self.assertIsNone(strata["CS", "F"]["pcr_error"]["rate"])
        self.assertEqual(len(report["by_panel_condition_world"]), 6)

    def test_blank_omitted_and_missing_ballots_are_not_agreements(self):
        auto = dict(stance="silent", pcr=False)
        self.add("a", "F", "CS", vote(), auto, auto)
        self.add("b", "F", "CS", None, auto, auto)
        self.add("c", "F", "CS", None, auto, auto)
        self.gold.pop()
        self.outcomes[0]["votes"].pop("green")
        self.write()
        summary = calibration.calibrate(self.root, self.labels)["overall"]
        self.assertEqual(summary["human_missing"], 2)
        self.assertEqual(summary["panel_missing"], 1)
        self.assertEqual(summary["compared"], 0)
        self.assertIsNone(summary["stance_error"]["rate"])

    def test_invalid_or_unmatched_labels_fail(self):
        self.add("a", "T", "CS", vote(), None, None)
        self.write()
        original = self.gold[0]
        for rows in ([original, original], [dict(original, review_id="wrong")],
                     [dict(original, files={})], [dict(original, claim_true=1)],
                     [dict(original, evidence_correct=0)], [dict(original, specific_conflict=True)]):
            replace_rows(self.labels, rows)
            with self.assertRaises(ValueError):
                calibration.calibrate(self.root, self.labels)
        with self.assertRaises(ValueError):
            calibration.calibrate(self.root, self.root / "calibration.jsonl")

    def test_stale_or_corrupt_outcomes_fail(self):
        self.add("a", "T", "CS", vote(), None, None)
        self.write()
        row = self.outcomes[0]
        for rows in ([], [row, row], [dict(row, world="F")], [dict(row, explanation="changed")],
                     [dict(row, votes={"unknown": None})],
                     [dict(row, votes={"green": dict(stance="critique", far=False)})]):
            replace_rows(self.root / "outcomes.jsonl", rows)
            with self.assertRaises(ValueError):
                calibration.calibrate(self.root, self.labels)
