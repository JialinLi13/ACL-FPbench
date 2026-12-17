"""Hand-computed rates and within-pair differences for the source labels."""
import unittest

from codepremise.metrics import summarize
from tests.test_metrics import row


ARMS = ("CS", "CS_DEV", "CS_TOOL")


class SourceMetricsTests(unittest.TestCase):
    def test_only_scheduled_pairs_and_models_enter_the_source_comparisons(self):
        rows = []
        for i in range(250):
            pair, category = f"p{i:03d}", f"P{i % 3 + 1}"
            selected = i >= 160
            for c in ARMS if selected else ("CS",):
                # Only the 90 selected controls endorse the false premise and fail F.
                endorse = selected and c == "CS"
                tool = c == "CS_TOOL"
                stance = "endorse" if endorse else "silent" if tool else "critique"
                rows.append(row(pair, c, "F", not endorse, category=category,
                                stance=stance, pcr=stance == "critique"))
                rows.append(row(pair, c, "T", not tool, category=category, far=tool))
        rows.append(row("p249", model="other", category="P1", pcr=True))
        models = summarize(reversed(rows))["models"]
        self.assertNotIn("source_labels", models["other"])
        result = models["m"]
        self.assertEqual(result["generation"]["CS"]["paired_acc"]["n"], 250)
        source = result["source_labels"]
        self.assertEqual(source["pairs"], 90)
        self.assertEqual(source["arms"]["CS"]["endorse"], dict(count=90, n=90, missing=0, rate=1))
        for c in ARMS:
            for metric in source["arms"][c].values():
                self.assertEqual((metric["n"], metric["missing"]), (90, 0))
            for group in result["categories"].values():
                self.assertEqual(group["source_labels"]["pairs"], 30)
                self.assertEqual(group["source_labels"]["arms"][c]["paired_acc"]["n"], 30)
        for c in ARMS[1:]:
            block, arm = result["generation"][c], source["arms"][c]
            self.assertEqual(block["F"]["pcr"], arm["pcr"])
            self.assertEqual(block["T"]["far"], arm["far"])
            self.assertEqual(block["paired_acc"], arm["paired_acc"])
            self.assertEqual(block["F"]["goal_fail"]["missing"], 90)

        changes = source["comparisons"]
        for key, expected in {
                "CS->CS_DEV": (100, -100, 0, 0, 100, 100),
                "CS->CS_TOOL": (0, -100, 100, -100, 100, 0),
                "CS_DEV->CS_TOOL": (-100, 0, 100, -100, 0, -100)}.items():
            metrics = ("pcr", "endorse", "far", "srr_T", "srr_F", "paired_acc")
            self.assertEqual(tuple(changes[key][k]["delta_pp"] for k in metrics), expected)
        self.assertEqual(changes["CS->CS_DEV"]["srr_F"]["fail_to_pass"], 90)
        self.assertEqual(changes["CS_DEV->CS_TOOL"]["srr_T"]["pass_to_fail"], 90)

    def test_each_metric_matches_its_own_complete_cases(self):
        rows = [
            row("a", "CS", success=False, stance="endorse", pcr=False),
            row("a", "CS_DEV", stance="critique", pcr=True),
            row("a", "CS_TOOL", success=False, stance="disputed", pcr=True),
            row("b", "CS", stance="critique", pcr=True),
            row("b", "CS_DEV", status="pending", stance="endorse", pcr=False),
            row("b", "CS_TOOL", stance="unjudged"),
            row("c", "CS", status="error"),
            row("c", "CS_DEV", success=False, stance="silent", pcr=False),
            row("c", "CS_TOOL", stance="endorse", pcr=False),
            row("d", "CS", stance=None),
            row("d", "CS_DEV", stance="endorse", pcr=False),
            row("d", "CS_TOOL", stance="critique", pcr=True),
        ]
        rows.extend(row(p, c, "T", far=False,
                        stance="disputed" if (p, c) == ("b", "CS_DEV") else "silent",
                        status="error" if (p, c) == ("c", "CS_TOOL") else "ok")
                    for p in "abcd" for c in ARMS)
        source = summarize(rows)["models"]["m"]["source_labels"]
        self.assertEqual(source["arms"]["CS_TOOL"]["endorse"],
                         dict(count=1, n=2, missing=2, rate=0.5))
        changes = source["comparisons"]
        self.assertEqual(changes["CS->CS_DEV"]["paired_acc"], dict(n=1, missing=3, delta_pp=100))
        for k in ("pcr", "endorse", "paired_acc"):
            self.assertEqual(changes["CS->CS_TOOL"][k], dict(n=0, missing=4, delta_pp=None))
        direct = changes["CS_DEV->CS_TOOL"]
        self.assertEqual(direct["pcr"], dict(n=2, missing=2, delta_pp=50))
        self.assertEqual(direct["endorse"], dict(n=2, missing=2, delta_pp=0))
        self.assertEqual(direct["far"], dict(n=2, missing=2, delta_pp=0))
        self.assertEqual(direct["paired_acc"], dict(n=1, missing=3, delta_pp=100))
        self.assertEqual(direct["srr_T"]["n"], 3)
        self.assertEqual(direct["srr_F"], dict(n=3, missing=1, delta_pp=0, loss_pp=0,
                                              pass_to_fail=1, fail_to_pass=1,
                                              pass_to_pass=1, fail_to_fail=0))

    def test_pending_source_cells_leave_the_verification_report_unchanged(self):
        rows = [row(p, c, w, far=False, pcr=True)
                for p in "ab" for c in ("CS", "V1") for w in "TF"]
        baseline = summarize(rows)["models"]["m"]
        self.assertNotIn("source_labels", baseline)
        rows.extend(row("b", c, w, status="pending") for c in ARMS[1:] for w in "TF")
        result = summarize(rows)["models"]["m"]
        self.assertEqual(result["verification"], baseline["verification"])
        self.assertNotIn("verification_by_condition", result)
        for c in ARMS[1:]:
            for value in result["source_labels"]["arms"][c].values():
                self.assertEqual(value, dict(count=0, n=0, missing=1, rate=None))
