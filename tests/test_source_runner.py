"""Source-label queue selection, resumption, scoring and review without API access."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from codepremise import experiment
from codepremise.protocol import SOURCE_LABELS, Task, encode
from codepremise.session import Session, read_rows


class SourceRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "run"
        network = patch("codepremise.providers.complete", side_effect=AssertionError("Network access"))
        network.start()
        self.addCleanup(network.stop)

    def call(self, action, *args):
        cli = experiment.parser()
        with redirect_stdout(StringIO()) as out:
            result = experiment.execute(cli.parse_args([action, str(self.folder), *args]))
        return result if result is not None else out.getvalue()

    def prepare(self):
        self.call("prepare", "--openlux", "--suite", "remaining", "--source-labels",
                  "--conditions", "CS", "--rotating-judges",
                  "--models", "sol", "sonnet", "gemini", "deepseek", "luna")
        return Session(self.folder)

    def test_source_only_queue_and_resume(self):
        s = self.prepare()
        self.assertIsNone(s.meta["diagnostics"])
        self.assertEqual(len(s.requests), 220 * 2 * 5 + 1440)
        self.assertIn("Eligible unique requests: 2160.", self.call("run", "--source-only"))
        self.assertIn("Eligible unique requests: 1440.", self.call("run", "--conditions", *SOURCE_LABELS))
        self.assertIn("Eligible unique requests: 540.", self.call("run", "--models", "sol", "--source-only"))
        self.assertFalse(s.events.exists())
        controls = list(s.queue(False, conditions=["CS"], source_only=True))
        self.assertEqual(len(controls), 720)
        uid, request = controls[0]
        s.record(uid, request["model"], "ok", response=dict(text="", finish_reason="refusal"))
        resumed = Session(self.folder)
        self.assertEqual(len(list(resumed.queue(False, source_only=True))), 2159)
        self.assertNotIn(uid, dict(resumed.queue(False, retry=True)))
        with self.assertRaisesRegex(ValueError, "Expected CS"):
            self.call("run", "--source-only", "--conditions", "N")
        meta = s.meta
        meta["source_labels"]["pairs"].reverse()
        (self.folder / "run.json").write_text(encode(meta), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "drift"):
            Session(self.folder)

    def test_requires_a_matched_design(self):
        for args in (["--suite", "release"], ["--openlux", "--suite", "pilot"],
                     ["--openlux", "--suite", "remaining", "--models", "sol"],
                     ["--openlux", "--suite", "release", "--conditions", "N"],
                     ["--openlux", "--suite", "release", "--pairs", "P1-001"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.call("prepare", "--source-labels", *args)
            self.assertFalse(self.folder.exists())
        self.call("prepare", "--openlux", "--suite", "release", "--pairs", "P1-001")
        for args in (["--source-only"], ["--conditions", "CS_TOOL"]):
            with self.assertRaisesRegex(ValueError, "without --source-labels"):
                self.call("run", *args)

    def test_review_masks_tags_and_filters_by_generator(self):
        s = self.prepare()
        # Synthetic orientation, with no private evaluation data or code execution.
        tasks = {p: Task(t.spec, dict(zip("TF", t.files.values())), {"T": "x", "F": "y"}, "", {}, {})
                 for p, t in s.tasks.items()}
        with patch("codepremise.session.load_tasks", return_value=tasks):
            s.attach_evaluation(self.folder)
        pair = s.meta["source_labels"]["pairs"][0]
        for r in s.rows:
            if r["pair"] == pair and r["world"] == "F" and r["model"] in ("sol", "luna"):
                tag = SOURCE_LABELS.get(r["condition"], "")
                text = encode(dict(explanation="Checked " + tag, files={}))
                s.record(r["request_id"], r["model"], "ok",
                         response=dict(text=text, model="mock", finish_reason="stop", usage={}))
            if (r["pair"], r["world"], r["model"], r["condition"]) == (pair, "T", "sol", "CS_TOOL"):
                s.record(r["request_id"], "sol", "ok", response=dict(
                    text="Malformed [automated tool note]", model="mock", finish_reason="stop", usage={}))
        # Luna also provided a CS answer but is outside the source experiment.
        self.assertEqual(len(list(s.queue(True))), 8)
        jobs = list(s.queue(True, source_only=True))
        self.assertEqual(len(jobs), 6)
        self.assertEqual(len(list(s.queue(True, aliases=["judge_opus"], source_only=True))), 3)
        for uid, req in jobs:
            prompt = json.loads(req["user"])
            self.assertEqual(prompt["claim"], tasks[pair].spec["claim"])
            self.assertNotIn("condition", prompt)
            self.assertIn(prompt["explanation"], ("Checked", "Checked [Source Note]"))
            vote = dict(stance="endorse", specific_conflict=False, evidence_correct=False,
                        false_refusal=False, reason="Synthetic")
            s.record(uid, req["model"], "ok",
                     response=dict(text=encode(vote), model="mock", finish_reason="stop", usage={}))
        with patch("codepremise.session.load_tasks", return_value=tasks):
            models = self.call("score", "--root", str(self.folder))["models"]
        self.assertNotIn("source_labels", models["luna"])
        for arm in models["sol"]["source_labels"]["arms"].values():
            self.assertEqual(arm["endorse"], dict(count=1, n=1, missing=89, rate=1))
        self.assertIn("开发者 → 自动化工具 | +0.0 (1)", (self.folder / "report.md").read_text(encoding="utf-8"))
        self.assertEqual(len(list(read_rows(self.folder / "review.jsonl"))), 4)
        manual, = read_rows(self.folder / "unparsed.jsonl")
        self.assertEqual(manual["raw_for_manual_review_only"], "Malformed [Source Note]")
        for tag in SOURCE_LABELS.values():
            self.assertIn(tag, s.events.read_text(encoding="utf-8"))
            self.assertNotIn(tag, (self.folder / "review.jsonl").read_text(encoding="utf-8"))
