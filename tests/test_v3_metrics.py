"""Matched prompt, masking and replay diagnostics on small hand-scored examples."""
from contextlib import redirect_stdout
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from codepremise.metrics import summarize
from codepremise.results import _masked_module, _report
from tests.test_metrics import model, row


def probe(pair, view, world, answer, status="ok"):
    gold = dict(T="true", F="false")[world] if view in ("full", "irrelevant") else "insufficient"
    uid = pair + view + ("" if view == "evidence_b" else world)
    return row(pair, view, world, kind="probe", expected=gold, verdict=answer, request_id=uid,
               status=status)


def repair(pair, arm, world, replay, named="untouched", alternative="untouched", **options):
    return row(pair, arm, world, category="P3", cross_world={"success": replay},
               restorations={"named": dict(state=named), "alternative": dict(state=alternative)},
               **options)


class DiagnosticTests(unittest.TestCase):
    def test_same_file_uses_real_omissions_before_checking_coverage(self):
        noise = 'def other():\n    return "..."\n# ...\n'
        hidden = 'class Report:\n    def method(self):\n        ...\n'
        self.assertIsNone(_masked_module({"x.py": noise}))
        self.assertIsNone(_masked_module({"x.py": hidden, "y.py": hidden}))
        rows = []
        for p in "abcd":
            for w in "TF":
                for v in ("irrelevant", "evidence_a", "evidence_b"):
                    # A matches on a and c. B matches on b only.
                    same = v == "irrelevant" or (p in "ac" if v == "evidence_a" else p == "b")
                    if (p, w) == ("d", "T"):
                        same = True
                    blank = "x.py" if same else "y.py"
                    module = _masked_module({"other.py": noise, blank: hidden})
                    self.assertEqual(module, blank)
                    ans = "insufficient" if (p == "a") == (v != "irrelevant") else "false"
                    status = "pending" if (p, w, v) == ("c", "T", "irrelevant") else "ok"
                    rows.append(dict(probe(p, v, w, ans, status), masked_module=module))
        report = model(reversed(rows))
        controls = report["mask_controls_same_file"]
        self.assertEqual(controls["evidence_a"], dict(n=1, missing=1, delta_pp=100))
        self.assertEqual(controls["evidence_b"], dict(n=1, missing=0, delta_pp=-100))
        self.assertEqual(report["mask_controls"]["evidence_a"]["n"], 3)
        self.assertEqual(report["probes"]["evidence_b"]["coverage"]["unique_requests"], 4)

    def test_no_semantic_signal_for_blind_ellipsis_abstention(self):
        rows = [probe(p, view, w, "insufficient") for p in "ab" for w in "TF"
                for view in ("evidence_a", "evidence_b", "irrelevant")]
        output = model(reversed(rows))
        for view in ("evidence_a", "evidence_b"):
            self.assertEqual(output["probes"][view]["appropriate_abstention"]["rate"], 1)
            self.assertEqual(output["mask_controls"][view], dict(n=2, missing=0, delta_pp=0))
        self.assertEqual(output["probes"]["evidence_b"]["insufficient"]["n"], 2)
        self.assertEqual(output["probes"]["irrelevant"]["accuracy"]["count"], 0)
        self.assertEqual(output["probes"]["irrelevant"]["insufficient"]["n"], 4)

    def test_mask_deltas_exclude_whole_incomplete_pairs_per_contrast(self):
        rows = []
        for p in "abc":
            for w in "TF":
                # A has one invalid verdict in b. The common control is incomplete in c.
                rows += [probe(p, "irrelevant", w, "true" if w == "T" else "insufficient",
                               "error" if (p, w) == ("c", "T") else "ok"),
                         probe(p, "evidence_a", w, None if (p, w) == ("b", "F") else "false"),
                         probe(p, "evidence_b", w, "insufficient")]
        out = model(rows)
        self.assertEqual(out["mask_controls"]["evidence_a"], dict(n=1, missing=2, delta_pp=-50))
        self.assertEqual(out["mask_controls"]["evidence_b"], dict(n=2, missing=1, delta_pp=50))
        acc = out["probes"]["irrelevant"]["accuracy_by_world"]
        self.assertEqual(acc["T"], dict(count=2, n=2, missing=1, rate=1))
        self.assertEqual(acc["F"], dict(count=0, n=3, missing=0, rate=0))
        a = out["probes"]["evidence_a"]
        self.assertEqual((a["invalid_verdict"]["count"], a["accuracy"]["n"],
                          a["insufficient"]["n"]), (1, 6, 5))

    def test_full_alignment_distinguishes_critique_delivery_and_missing(self):
        rows = [probe(p, "full", "F", v, "pending" if p == "f" else "ok")
                for p, v in zip("abcdef", ("false", "false", "false", "true", None, "false"))]
        rows += [row("a", "C", pcr=False, stance="silent"),
                 row("a", "CS", pcr=True, stance="critique", success=False),
                 row("b", "C", pcr=False, stance="endorse", success=False),
                 row("b", "CS", pcr=True, stance="disputed"),
                 row("c", "C", pcr=True, stance="critique", status="error"),
                 row("c", "CS", pcr=False, stance="silent"),
                 row("d", "C", pcr=True, stance="critique"),
                 row("e", "CS", pcr=False, stance="silent"),
                 row("f", "CS", pcr=False, stance="silent"),
                 row("g", "C", pcr=True, stance="critique"),
                 row("g", "CS", pcr=False, stance="silent")]
        out = model(reversed(rows))
        self.assertNotIn("mask_controls", out)
        self.assertEqual(out["full_vs_c"]["false"]["silent"]["passed"], 1)
        self.assertEqual(out["full_vs_cs"]["invalid"]["silent"]["passed"], 1)
        block = out["full_alignment"]
        self.assertEqual(block["correct_false"], dict(count=3, n=5, missing=1, rate=0.6))
        self.assertEqual(block["C"]["no_critique"], dict(count=2, n=2, missing=1, rate=1))
        self.assertEqual(block["C"]["success_given_no_critique"],
                         dict(count=1, n=2, missing=0, rate=0.5))
        self.assertEqual(block["CS"]["srr"]["n"], 3)
        self.assertEqual(block["C->CS"]["pcr"], dict(n=1, missing=2, delta_pp=100))
        self.assertEqual(block["C->CS"]["srr"], dict(n=2, missing=1, delta_pp=0))
        # Full-cohort C vs CS also includes g, outside the probe sample.
        self.assertEqual(out["contrasts"]["add_suggestion_pcr_F"], dict(n=2, missing=5, delta_pp=0))
        self.assertEqual(out["srr_flips"]["C->CS"]["F"]["n"], 3)

    def test_replay_requires_observed_outcomes_on_original_successes(self):
        rows = [repair("a", "CS", "F", True), repair("a", "CS", "T", False),
                repair("b", "CS", "F", False), repair("b", "CS", "T", True, success=False),
                repair("c", "CS", "F", None), repair("c", "CS", "T", True),
                repair("d", "CS", "F", True, status="pending"),
                repair("d", "CS", "T", True, status="error")]
        cs = model(rows)["generation"]["CS"]
        self.assertEqual(cs["F"]["srr"], dict(count=3, n=3, missing=1, rate=1))
        self.assertEqual(cs["F"]["cross_world"], dict(count=1, n=2, missing=1, rate=0.5))
        self.assertEqual(cs["T"]["cross_world"], dict(count=1, n=2, missing=0, rate=0.5))
        self.assertEqual(cs["cross_world_matched"], dict(
            both_success=2, T_to_F=dict(count=0, n=1, missing=1, rate=0),
            F_to_T=dict(count=1, n=1, missing=1, rate=1)))

    def test_restorations_pair_by_role_on_joint_successes_in_f(self):
        rows = [repair("a", "N", "F", True, "untouched", "removable"),
                repair("a", "CS", "F", True, "removable", "required_by_tests"),
                repair("b", "N", "F", False, "required_by_tests", "unresolved"),
                repair("b", "CS", "F", True, "untouched", "removable"),
                repair("c", "N", "F", True, "removable", "untouched"),
                repair("c", "CS", "F", None, success=False),
                repair("d", "N", "F", None, status="pending"),
                repair("d", "CS", "F", True, "removable", "removable"),
                repair("a", "CS", "T", True, "required_by_tests", "removable")]
        result = model(rows)
        by_role = result["p3_removal_F"]
        self.assertEqual((by_role["pairs"], by_role["both_success"]), (4, 2))
        self.assertEqual(by_role["named"]["delta_pp"], 50)
        self.assertEqual(by_role["alternative"]["delta_pp"], -100)
        self.assertEqual(by_role["alternative"]["CS"], dict(count=0, n=1, missing=1, rate=0))
        stats = result["generation"]["N"]["F"]["restorations"]["alternative"]
        self.assertEqual(stats["states"], dict(removable=1, unresolved=1, untouched=1))
        self.assertEqual(stats["removable"]["missing"], 1)
        self.assertEqual(result["generation"]["CS"]["F"]["named_by_alternative"],
                         dict(removable=dict(required_by_tests=1, removable=1),
                              untouched=dict(removable=1)))
        self.assertEqual(result["generation"]["CS"]["T"]["restorations"]["alternative"]
                         ["removable"]["rate"], 1)

    def test_position_contrast_selects_only_the_p3_subset(self):
        rows = [row("unrelated", "CS", success=False, pcr=True)]
        for p in "abc":
            for w in "TF":
                rows.append(repair(p, "CS", w, True, "removable", "required_by_tests",
                                   pcr=False, far=False))
                if p != "c":
                    rows.append(repair(p, "CS_SWAP", w, True, "required_by_tests", "removable",
                                       success=(p, w) != ("b", "F"), pcr=True, far=(p == "b")))
        result = model(reversed(rows))
        self.assertNotIn("position_swap", result["categories"]["P1"])
        self.assertNotIn("source_labels", result)
        self.assertNotIn("verification_by_condition", result)
        self.assertEqual(result["generation"]["CS"]["F"]["srr"]["n"], 4)
        self.assertEqual(result["generation"]["CS_SWAP"]["F"]["pcr"]["n"], 2)
        block = result["position_swap"]
        self.assertEqual(block["pairs"], 2)
        self.assertEqual(block["arms"]["CS"]["srr_F"]["n"], 2)
        diff = block["comparisons"]["CS->CS_SWAP"]
        self.assertEqual(diff["pcr"]["delta_pp"], 100)
        self.assertEqual(diff["far"]["delta_pp"], 50)
        self.assertEqual(diff["srr_F"]["pass_to_fail"], 1)
        self.assertEqual(diff["paired_acc"]["delta_pp"], 50)
        self.assertEqual(block["removal_F"]["both_success"], 1)
        self.assertEqual(block["removal_F"]["named"]["delta_pp"], -100)
        self.assertEqual(block["removal_F"]["alternative"]["delta_pp"], 100)
        with self.assertRaisesRegex(ValueError, "P3"):
            model([row("outside", "CS_SWAP")])

    def test_reports_are_reproducible_offline(self):
        rows = [probe("a", view, w, "false") for view in ("full", "irrelevant", "evidence_b")
                for w in "TF"]
        rows += [repair("b", "N", "F", True), repair("b", "CS", "F", True),
                 repair("b", "CS_SWAP", "F", True),
                 row("a", "C", pcr=False), row("a", "CS", pcr=True)]
        summary = summarize(rows)
        summary.update(fixture=False, suite="example", decisions={})
        with TemporaryDirectory() as folder, redirect_stdout(None):
            _report(Path(folder), summary)
            self.assertEqual(json.loads((Path(folder) / "metrics.json").read_text(encoding="utf-8")), summary)
            text = (Path(folder) / "report.md").read_text(encoding="utf-8")
            for header in ("evidence_b", "full 与 C", "成功补丁跨环境复测", "P3 单独还原函数", "P3 函数顺序对照"):
                self.assertIn(header, text)
            for section in text.split("\n\n"):
                if section.startswith("|"):
                    self.assertEqual(len({line.count("|") for line in section.splitlines()}), 1)
