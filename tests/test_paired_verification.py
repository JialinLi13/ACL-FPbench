"""Paired full verdicts and blinded evidence review. No external requests."""
from contextlib import redirect_stdout
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from codepremise import experiment, results
from codepremise.session import read_rows, replace_rows
from tests.test_metrics import model, row


def full(pair, world, verdict, supported=None, status="ok"):
    return row(pair, "full", world, kind="probe", expected="true" if world == "T" else "false",
               verdict=verdict, status=status, evidence="nonempty", evidence_supported=supported)


class AlignmentTests(unittest.TestCase):
    def test_always_false_cannot_qualify_even_with_generous_review(self):
        rows = [full(p, w, "false", True) for p in "abc" for w in "TF"]
        rows += [row(p, "C", pcr=False) for p in "abc"]
        block = model(rows)["full_alignment"]
        self.assertEqual(block["correct_false"]["count"], 3)
        self.assertEqual(block["paired_accuracy"], dict(count=0, n=3, missing=0, rate=0))
        for name in ("both_correct", "both_supported"):
            self.assertEqual(block[name]["pairs"], 0)
            self.assertIsNone(block[name]["C"]["pcr"]["rate"])

    def test_nested_cohorts_and_per_metric_denominators(self):
        rows = [full(p, "F", "false", True) for p in "abcdef"]
        rows += [full("a", "T", "true", True), full("b", "T", "true", True),
                 full("c", "T", "true", False), full("d", "T", "true"),
                 full("e", "T", None), full("f", "T", None, status="pending")]
        rows += [row(p, "C", pcr=False, stance="silent") for p in "abcdefg"]
        rows += [row(p, "CS", pcr=True, stance="disputed" if p == "b" else "critique",
                     success=p != "a") for p in "abcdefg"]
        block = model(reversed(rows))["full_alignment"]
        self.assertEqual(block["all_pairs"]["pairs"], 6)
        self.assertEqual(block["paired_accuracy"], dict(count=4, n=5, missing=1, rate=0.8))
        self.assertEqual(block["both_correct"]["pairs"], 4)
        self.assertEqual(block["support_given_correct"], dict(count=2, n=3, missing=1, rate=2/3))
        self.assertEqual(block["support_coverage_given_correct"]["rate"], 0.75)
        strict = block["both_supported"]
        self.assertEqual(strict["pairs"], 2)
        self.assertEqual(strict["C"]["success_given_no_critique"]["count"], 2)
        self.assertEqual(strict["C->CS"]["pcr"], dict(n=1, missing=1, delta_pp=100))
        self.assertEqual(strict["C->CS"]["srr"], dict(n=2, missing=0, delta_pp=-50))


class BlindEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.reviews = [self.folder / name for name in ("first.jsonl", "second.jsonl")]
        self.sheets = [self.folder / f"probe_reviewer_{i}.jsonl" for i in (1, 2)]
        self.disputes = self.folder / "probe_disagreements.jsonl"
        rows, requests, answers = [], {}, {}
        for w, verdict in (("T", "true"), ("F", "false")):
            for view in ("prompt_only", "full", "irrelevant"):
                shared = view == "prompt_only"
                uid = view if shared else view + w
                label = "insufficient" if shared else verdict
                rows.append(row("private-pair", view, w, kind="probe", request_id=uid, expected=label))
                files = {} if shared else {"data.py": "def load():\n    ...\n"}
                requests[uid] = dict(user=json.dumps(dict(goal="goal", claim="claim", files=files)))
                content = dict(verdict=label, evidence="explanation " + str(len(answers)))
                answers[uid] = dict(text=json.dumps(content), model="private-model", finish_reason="stop")
        answers["irrelevantF"]["finish_reason"] = "length"
        self.session = SimpleNamespace(folder=self.folder, rows=rows, requests=requests, latest={},
                                       answer=answers.get, events=self.folder / "responses.jsonl",
                                       meta=dict(seed=42, suite="example", fixture=False))
        quiet = redirect_stdout(None)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.initial = results.score(self.session)

    def fill(self):
        for i, (sheet, dest) in enumerate(zip(self.sheets, self.reviews)):
            votes = list(read_rows(sheet))
            for item in votes:
                item["supported"] = bool(item["files"]) and (not i or item["verdict"] != "false")
            replace_rows(dest, reversed(votes))

    def test_unique_ids_visible_fields_and_complete_review_cycle(self):
        self.assertEqual(self.initial["probe_review"]["eligible"], 4)
        self.assertEqual(self.initial["models"]["m"]["full_alignment"]["both_supported"]["pairs"], 0)
        ids = set()
        for sheet in self.sheets:
            items = list(read_rows(sheet))
            self.assertEqual(len(items), 4)
            self.assertEqual(sum(not item["files"] for item in items), 1)
            for item in items:
                self.assertEqual(set(item), {"review_id", "goal", "claim", "files", "verdict",
                                             "evidence", "supported", "reason"})
                self.assertNotIn(item["review_id"], ids)
                ids.add(item["review_id"])
                self.assertIsNone(item["supported"])
        self.fill()
        intermediate = results.score(self.session, evidence_reviews=self.reviews)
        stats = intermediate["probe_review"]
        self.assertEqual((stats["double_reviewed"], stats["disagreements"]), (4, 1))
        self.assertEqual(stats["agreement_before_adjudication"], 0.75)
        self.assertEqual(stats["kappa_before_adjudication"], 0.5)
        self.assertEqual(intermediate["models"]["m"]["full_alignment"]["both_supported"]["pairs"], 0)
        item, = read_rows(self.disputes)
        self.assertNotIn(item["review_id"], ids)
        self.assertEqual(item["verdict"], "false")
        judge = self.folder / "resolve.jsonl"
        replace_rows(judge, [dict(item, supported=True, reason="Checked against the visible code.")])
        with patch.object(experiment, "Session", return_value=self.session):
            experiment.main(["score", str(self.folder), "--evidence-reviews", *map(str, self.reviews),
                             "--evidence-adjudication", str(judge)])
        summary = json.loads((self.folder / "metrics.json").read_text())
        self.assertEqual(summary["probe_review"]["decisions"], {"agreement": 3, "adjudication": 1})
        self.assertEqual(summary["probe_review"]["kappa_before_adjudication"], 0.5)
        stats = summary["models"]["m"]
        self.assertEqual(stats["full_alignment"]["both_supported"]["pairs"], 1)
        self.assertEqual(stats["probes"]["prompt_only"]["evidence_supported"],
                         dict(count=0, n=1, missing=0, rate=0))
        self.assertEqual(stats["probes"]["full"]["evidence_coverage"]["rate"], 1)
        self.assertEqual(stats["probes"]["irrelevant"]["evidence_coverage"]["n"], 1)

    def test_stale_swapped_invalid_and_duplicate_votes_are_rejected(self):
        self.fill()
        with self.assertRaisesRegex(ValueError, "separate files"):
            results.score(self.session, evidence_reviews=self.reviews[:1] * 2)
        with self.assertRaisesRegex(ValueError, "wrong-reviewer"):
            results.score(self.session, evidence_reviews=self.reviews[::-1])
        a = self.reviews[0]
        item = next(read_rows(a))
        for votes in ([item, item], [dict(item, supported=1)], [dict(item, evidence="changed")],
                      [dict(item, review_id="old")]):
            replace_rows(a, votes)
            with self.assertRaises(ValueError):
                results.score(self.session, evidence_reviews=self.reviews)
        self.fill()
        with self.assertRaisesRegex(ValueError, "separate files"):
            results.score(self.session, evidence_reviews=self.reviews, evidence_adjudication=a)

    def test_missing_vote_is_not_support_and_has_no_tiebreak(self):
        self.fill()
        first = list(read_rows(self.reviews[0]))
        replace_rows(self.reviews[0], [dict(v, supported=None) for v in first])
        summary = results.score(self.session, evidence_reviews=self.reviews)
        self.assertEqual(summary["probe_review"]["decisions"], {"incomplete": 4})
        self.assertIsNone(summary["probe_review"]["kappa_before_adjudication"])
        self.assertEqual(list(read_rows(self.disputes)), [])
        block = summary["models"]["m"]["full_alignment"]
        self.assertEqual(block["both_supported"]["pairs"], 0)
        self.assertEqual(block["support_given_correct"]["missing"], 1)
        self.assertEqual(block["support_coverage_given_correct"]["rate"], 0)

    def test_cannot_import_labels_from_output_paths(self):
        self.fill()
        output = self.folder / "outcomes.jsonl"
        output.write_bytes(self.reviews[0].read_bytes())
        with self.assertRaisesRegex(ValueError, "separate copies"):
            results.score(self.session, evidence_reviews=[output, self.reviews[1]])
        self.assertEqual(output.read_bytes(), self.reviews[0].read_bytes())

    def test_templates_with_edits_are_never_replaced(self):
        self.fill()
        content = self.reviews[1].read_bytes()
        self.sheets[1].write_bytes(content)
        with self.assertRaisesRegex(ValueError, "edited labels"):
            results.score(self.session)
        self.assertEqual(self.sheets[1].read_bytes(), content)
