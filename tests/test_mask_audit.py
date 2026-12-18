"""Paired mask controls and text-only sanity checks on the public corpus."""
import unittest

from codepremise.mask_audit import VIEWS, audit
from codepremise.matrix import diagnostics, REPRESENTATIVES
from codepremise.public_tasks import load_public_tasks
from tests.test_metrics import model
from tests.test_v3_metrics import probe


class MaskAuditTests(unittest.TestCase):
    def test_surface_rules_on_prespecified_sample(self):
        tasks = load_public_tasks("release")
        pairs = diagnostics(tasks, REPRESENTATIVES, 42)["pairs"]
        for cat in ("P1", "P2", "P3"):
            report = audit(tasks, [k for k in pairs if tasks[k].spec["category"] == cat])
            self.assertEqual(report["pairs"], 30)
            for key in ("module_name", "name_or_external"):
                self.assertEqual(set(report["abstention_rules"][key]["delta_pp"].values()), {0})
            self.assertGreater(sum(report["matched"].values()), 0)

    def test_known_errors_missing_and_caller_imbalance(self):
        rows = []
        for p in "abcd":
            for v in VIEWS:
                for w in "TF":
                    ans = ("true" if w == "T" else "false") if v == "irrelevant" else "insufficient"
                    if p == "a" and v == "irrelevant":
                        ans = "true"
                    bad = p == "b" and v == "evidence_a" and w == "T"
                    r = probe(p, v, w, ans, "error" if bad else "ok")
                    r.update(masked_module="mod.py", caller_profile="100" if p == "c" and
                             v == "irrelevant" else "000", evidence_supported=True if p == "c" else None)
                    rows.append(r)
        out = model(rows)
        self.assertEqual(out["mask_controls_caller_matched"]["evidence_a"]["n"], 2)
        self.assertEqual(out["mask_controls_caller_matched"]["evidence_b"]["n"], 3)
        self.assertEqual(out["mask_joint"]["joint_accuracy"],
                         dict(n=3, missing=1, count=2, rate=2/3))
        self.assertEqual(out["mask_joint"]["support_given_correct"],
                         dict(n=1, missing=1, count=1, rate=1))
