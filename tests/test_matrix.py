"""Public collector, guardrails and quota accounting with simulated replies only."""
from collections import Counter
from concurrent.futures import wait
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from codepremise import experiment, grading, matrix, providers
from codepremise.openlux import MODEL_IDS
from codepremise.protocol import FIELDS, Task, design
from codepremise.public_tasks import load_public_tasks
from codepremise.session import Session, read_rows


def reply(*args, **kwargs):
    return dict(model=args[0]["model"], text='{"explanation":"Checked.","files":{}}',
                finish_reason="stop", usage={"input_tokens": 11, "output_tokens": 12,
                                            "usage_reported": True})


class MatrixTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test"
        self.output = StringIO()
        self.enter(redirect_stdout(self.output))
        self.enter(patch.dict(os.environ, {"OPENLUX_API_KEY": "offline-test-only"}, clear=True))
        self.complete = self.enter(patch.object(providers, "complete", side_effect=reply))

    def enter(self, manager):
        self.addCleanup(manager.__exit__, None, None, None)
        return manager.__enter__()

    def call(self, command, *args):
        parsed = experiment.parser().parse_args([command, str(self.path), *args])
        return experiment.execute(parsed)

    def prepare(self, *args):
        self.call("prepare", "--openlux", "--suite", "release", "--pairs", "P1-001", *args)

    def test_matrix_and_matching(self):
        tasks = load_public_tasks("release")
        models = list(MODEL_IDS)
        sample = matrix.diagnostics(tasks, models, 42)
        self.assertEqual(sample, matrix.diagnostics(dict(reversed(list(tasks.items()))), models, 42))
        self.assertEqual(Counter(key[:2] for key in sample["pairs"]), dict(P1=30, P2=30, P3=30))
        rows, requests = design(tasks, matrix.load_catalog(), models, list(FIELDS), False, 42, sample)
        self.assertEqual((len(rows), len(requests)), (40040, 39320))
        self.assertEqual(Counter(r["kind"] for r in rows), {"generation": 36440, "probe": 3600})
        observed = Counter(req["model"] for req in requests.values())
        self.assertEqual(observed, {a: 3580 if a in sample["models"] else 2500 for a in models})
        selected = {r["condition"]: requests[r["request_id"]] for r in rows
                    if r["model"] == "sol" and r["world"] == "A" and r["pair"] == sample["pairs"][0]}
        controls = [selected[k] for k in ("CS", "V1", "V2", "V3")]
        self.assertEqual(len({req["user"] for req in controls}), 1)
        self.assertEqual(len({req["system"] for req in controls}), 4)
        self.complete.assert_not_called()

    def test_pilot_is_offline_and_explicit(self):
        self.call("prepare", "--openlux", "--suite", "pilot", "--models", "sol", "sonnet")
        self.call("run")
        self.assertEqual(self.call("status")["unique_requests"], 1080)
        self.assertFalse((self.path / "responses.jsonl").exists())
        with self.assertRaisesRegex(ValueError, "limit"):
            self.call("run", "--live")
        with self.assertRaisesRegex(ValueError, "Scoring requires"):
            self.call("score")
        self.complete.assert_not_called()

    def test_one_each_budget_resume(self):
        self.prepare()
        self.call("run", "--one-per-model", "--workers", "4", "--live", "--limit", "14")
        self.assertEqual(self.complete.call_count, 14)
        state = self.call("status")
        self.assertEqual(set(state["usage"]), set(MODEL_IDS))
        self.assertTrue(all(c["ok"] == 1 and c["pending"] == 9
                            for c in state["collection"].values()))
        self.call("run", "--workers", "3", "--live", "--limit", "7")
        session = Session(self.path)
        self.assertEqual(len(list(session.queue(False))), 119)
        events = list(read_rows(session.events))
        self.assertEqual(len(events), 42)
        self.assertEqual(len({e["request_id"] for e in events}), 21)
        self.assertNotIn("offline-test-only", session.events.read_text() + self.output.getvalue())

    def test_two_errors_one_retry_slot(self):
        self.prepare()
        error = providers.ProviderError("HTTP 429", retryable=True)
        self.complete.side_effect = [error, error, reply({"model": "fake"})]
        with patch("codepremise.session.wait", side_effect=lambda items, **kw: wait(items)), \
                patch("codepremise.session.time.sleep"), self.assertRaisesRegex(ValueError, "Stopped"):
            self.call("run", "--workers", "2", "--live", "--limit", "3", "--retries", "1")
        self.assertEqual(self.complete.call_count, 3)
        session = Session(self.path)
        self.assertEqual(len(list(session.queue(False))), 138)
        self.assertEqual(len(list(session.queue(False, retry=True))), 139)

    def test_blind_judging_uses_distinct_families(self):
        self.prepare("--conditions", "CS", "--rotating-judges")
        self.call("run", "--live", "--limit", "28")
        session = Session(self.path)
        with self.assertRaisesRegex(ValueError, "local evaluation"):
            list(session.queue(True))
        # Synthetic orientation for an in-memory join, unrelated to benchmark labels.
        example = session.tasks["P1-001"]
        stub = Task(example.spec, dict(zip("TF", example.files.values())),
                    {"T": "test", "F": "test"}, "", {}, {})
        with patch("codepremise.session.load_tasks", return_value={"P1-001": stub}):
            session.attach_evaluation(self.path)
        self.assertEqual(len(list(session.queue(True))), 56)
        for row in session.rows:
            judges = list(session.judge_jobs(row))
            self.assertEqual(len(judges), 2)
            family = MODEL_IDS[row["model"]].split("-")[0]
            for _, request in judges:
                model = session.profiles[request["model"]]["model"]
                self.assertNotEqual(model.split("-")[0], family)
                self.assertNotIn("model", json.loads(request["user"]))
        self.assertTrue(Session(self.path).meta["public"])

    def test_unstructured_refusal_cannot_send_a_patch_to_a_judge(self):
        parsed = grading.parse_answer(dict(text='{"files":{"x.py":"secret patch"}}',
                                           finish_reason="refusal"))
        self.assertEqual(parsed["explanation"], "")
        self.assertEqual(parsed["reason"], "refusal")

    def test_guard_openlux_key(self):
        profile = dict(matrix.load_catalog()["sol"], base_url="https://example.invalid/v1")
        with self.assertRaises(providers.ProviderError):
            providers.validate_profile(profile)

    def test_plan_mutation_rejected(self):
        self.prepare("--rotating-judges")
        file = self.path / "run.json"
        meta = json.loads(file.read_text())
        meta["judge_map"]["sol"] = ["judge_sol", "judge_gemini"]
        file.write_text(json.dumps(meta))
        with self.assertRaisesRegex(ValueError, "drift"):
            Session(self.path)
