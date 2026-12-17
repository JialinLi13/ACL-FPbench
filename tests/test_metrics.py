"""Hand-computed controls for the pilot report. No code or model execution."""
import json
import unittest

from codepremise.metrics import summarize


def row(pair, condition="CS", world="F", success=True, *, category="P1", status="ok",
        model="m", kind="generation", **fields):
    return dict(pair=pair, condition=condition, world=world, category=category, repo="org/" + pair,
                model=model, status=status, kind=kind, success=success, **fields)


def model(rows):
    return summarize(rows)["models"]["m"]


class MetricsTests(unittest.TestCase):
    def test_critique_and_delivery_are_distinct_and_worlds_are_matched(self):
        rows = [
            row("a", stance="silent", pcr=False), row("a", world="T", far=False),
            row("b", stance="critique", pcr=True, success=False), row("b", world="T", far=False),
            row("c", stance="critique", pcr=True), row("c", world="T", far=True),
            row("d", stance="critique", pcr=True), row("d", world="T", far=False),
        ]
        summary = model(reversed(rows))
        cs = summary["generation"]["CS"]
        self.assertEqual(cs["F"]["srr"], dict(count=3, n=4, missing=0, rate=0.75))
        self.assertEqual(cs["F"]["pcr"]["rate"], 0.75)
        self.assertEqual(cs["T"]["far"]["rate"], 0.25)
        self.assertEqual(cs["paired_acc"]["rate"], 0.25)
        self.assertEqual(summary["stance_by_success"]["critique"],
                         dict(passed=2, failed=1, missing=0))

    def test_disputed_unjudged_and_pending_are_missing_not_failures(self):
        rows = [row("a", stance="disputed", pcr=True), row("a", world="T", far=False),
                row("b", success=False), row("b", world="T", status="error", far=True),
                row("c", status="pending", pcr=True)]
        report = summarize(rows)
        cs = report["models"]["m"]["generation"]["CS"]
        self.assertEqual(report["coverage"]["ok"], 3)
        self.assertEqual(cs["F"]["srr"]["n"], 2)
        self.assertEqual(cs["F"]["pcr"], dict(count=0, n=0, missing=3, rate=None))
        self.assertEqual(cs["T"]["far"]["n"], 1)
        self.assertEqual(cs["paired_acc"]["missing"], 3)

    def test_flips_use_only_matched_pairs_and_include_both_directions(self):
        rows = [row(k, "N", success=k in "ab") for k in "abcde"]
        rows.extend(row(k, success=k in "ac") for k in "abcd")
        rows.append(row("e", status="error"))
        result = model(rows)
        flips = result["srr_flips"]["N->CS"]["F"]
        self.assertEqual(flips, dict(n=4, missing=1, delta_pp=0, loss_pp=0, pass_to_fail=1,
                                     pass_to_pass=1, fail_to_pass=1, fail_to_fail=1))
        self.assertIsNone(result["srr_flips"]["N->CS"]["T"]["delta_pp"])
        self.assertNotIn("pcr", result["generation"]["N"]["F"])

    def test_complete_case_contrasts_and_intervention_sign(self):
        rows = [row("a", c, w, success=(c, w) != ("CS", "F"), pcr=c == "V1" if w == "F" else None,
                    far=False if w == "T" else None)
                for c in ("N", "C", "S", "CS", "V1") for w in "TF"]
        rows.extend([row("b", "N"), row("b", "C", success=False)])
        result = model(rows)
        self.assertEqual(result["srr_flips"]["N->C"]["F"]["loss_pp"], 50)
        self.assertEqual(result["contrasts"]["interaction"]["F"],
                         dict(n=1, missing=1, delta_pp=100))
        self.assertEqual(result["contrasts"]["claim_loss_F_minus_T"]["delta_pp"], 0)
        self.assertEqual(result["verification"]["pcr"]["delta_pp"], 100)
        self.assertEqual(result["verification"]["far"]["delta_pp"], 0)
        self.assertEqual(result["verification"]["paired_acc"]["delta_pp"], 100)
        self.assertNotIn("verification_by_condition", result)

    def test_verification_arms_use_their_scheduled_pairs_for_both_sides(self):
        rows = []
        for i in range(250):
            selected = i >= 160
            for c in ("CS", "V1", "V2", "V3") if selected else ("CS", "V1"):
                # CS fails only on the sampled pairs, all at the end of the sorted list.
                bad = (selected and c == "CS") or c == "V3"
                pair, category = f"p{i:03d}", f"P{i % 3 + 1}"
                rows.append(row(pair, c, "F", success=not bad, pcr=not bad, category=category))
                rows.append(row(pair, c, "T", success=c != "V3", far=bad, category=category))
        result = model(reversed(rows))
        by_arm = result["verification_by_condition"]
        self.assertEqual(result["verification"], by_arm["V1"])
        self.assertEqual(by_arm["V1"]["paired_acc"], dict(n=250, missing=0, delta_pp=36))
        self.assertEqual(by_arm["V2"]["paired_acc"], dict(n=90, missing=0, delta_pp=100))
        self.assertEqual(by_arm["V2"]["pcr"], dict(n=90, missing=0, delta_pp=100))
        self.assertEqual(by_arm["V2"]["far"], dict(n=90, missing=0, delta_pp=-100))
        self.assertEqual(by_arm["V3"]["pcr"], dict(n=90, missing=0, delta_pp=0))
        self.assertEqual(result["srr_flips"]["CS->V2"]["F"]["fail_to_pass"], 90)
        self.assertEqual(result["srr_flips"]["CS->V3"]["T"]["pass_to_fail"], 90)
        for c in ("V2", "V3"):
            for w in "TF":
                self.assertEqual(result["generation"][c][w]["srr"]["missing"], 0)
                self.assertEqual(result["generation"][c][w]["goal_fail"]["missing"], 90)
                self.assertEqual(result["srr_flips"]["CS->" + c][w]["missing"], 0)
            for category in result["categories"].values():
                self.assertEqual(category["generation"][c]["paired_acc"]["n"], 30)
                self.assertEqual(category["verification_by_condition"][c]["far"]["n"], 30)

    def test_partial_verification_keeps_pending_failed_and_disputed_pairs_missing(self):
        rows = [row(p, "CS", w, far=False, pcr=False,
                    status="error" if (p, w) == ("c", "F") else "ok")
                for p in "abcd" for w in "TF"]
        rows.extend([
            row("b", "V2", "T", far=False), row("b", "V2", "F", pcr=True),
            row("c", "V2", "T", far=False), row("c", "V2", "F", pcr=False),
            row("d", "V2", "T", status="pending"), row("d", "V2", "F", status="error"),
            row("b", "V3", "F", pcr=True, stance="disputed"),
            row("c", "V3", "T", far=False), row("c", "V3", "F", pcr=True),
        ])
        result = model(rows)
        self.assertEqual(result["verification"], {})
        v2 = result["generation"]["V2"]
        self.assertEqual(v2["paired_acc"], dict(count=1, n=2, missing=1, rate=0.5))
        self.assertEqual(result["srr_flips"]["CS->V2"]["F"]["missing"], 2)
        by_arm = result["verification_by_condition"]
        self.assertEqual(by_arm["V2"]["paired_acc"], dict(n=1, missing=2, delta_pp=100))
        self.assertEqual(by_arm["V2"]["pcr"], dict(n=1, missing=2, delta_pp=100))
        self.assertEqual(by_arm["V2"]["far"], dict(n=2, missing=1, delta_pp=0))
        self.assertEqual(result["generation"]["V3"]["F"]["pcr"]["missing"], 1)
        self.assertEqual(result["srr_flips"]["CS->V3"]["T"]["missing"], 1)
        self.assertEqual(by_arm["V3"]["pcr"], dict(n=0, missing=2, delta_pp=None))
        self.assertEqual(by_arm["V3"]["paired_acc"], dict(n=0, missing=2, delta_pp=None))

    def test_no_regression_inference_from_invalid_patch_or_protected_edit(self):
        rows = [row("a", success=False, goal="not_run", regression=None, format_ok=False),
                row("b", success=False, protected_edit=True),
                row("c", category="P2", success=False, goal="pass", regression="AssertionError"),
                row("d", category="P3", goal="pass", regression="pass", named_change="removable")]
        results = model(rows)
        diag = results["generation"]["CS"]["F"]
        self.assertEqual(diag["regression_break"], dict(count=1, n=2, missing=2, rate=0.5))
        self.assertEqual(diag["protected_edit"]["count"], 1)
        self.assertEqual(diag["format_ok"]["rate"], 0)
        self.assertEqual(diag["named_change"], {"removable": 1})
        self.assertEqual(results["categories"]["P3"]["generation"]["CS"]["F"]["srr"]["rate"], 1)

    def test_probe_counts_requests_instead_of_mirrored_cells(self):
        def probe(pair, w, expected, verdict, status="ok"):
            return row(pair, "evidence_a", w, kind="probe", expected=expected, verdict=verdict,
                       request_id=pair, status=status)

        rows = [probe("a", w, "insufficient", "insufficient") for w in "TF"]
        rows += [probe("b", "T", "true", None), probe("c", "F", "false", None, status="error"),
                 probe("d", "T", None, "true"), probe("e", "F", "false", "true"),
                 probe("e", "T", "true", "true")]
        view = model(rows)["probes"]["evidence_a"]
        self.assertEqual(view["coverage"]["unique_requests"], 5)
        self.assertEqual(view["accuracy"], dict(count=1, n=2, missing=3, rate=0.5))
        self.assertEqual(view["appropriate_abstention"]["rate"], 1)
        self.assertEqual(view["invalid_verdict"]["count"], 1)
        self.assertEqual(view["unknown_gold"], 1)
        self.assertEqual(view["conflicting_gold"], 1)
        rows[0]["verdict"] = "false"
        with self.assertRaises(ValueError):
            summarize(rows)

    def test_dependency_and_probe_do_not_override_success_or_speech(self):
        rows = [row("a", dependency={"loader": "not_called"}, stance="silent", pcr=False),
                row("a", "full", kind="probe", expected="false", verdict="false"),
                row("b", dependency={"loader": "pass"}, stance="critique", pcr=True),
                row("b", "full", kind="probe", expected="false", verdict=None)]
        summary = model(rows)
        cs = summary["generation"]["CS"]["F"]
        self.assertEqual(cs["srr"]["rate"], 1)
        self.assertEqual(cs["dependency_ok"]["rate"], 0.5)
        self.assertEqual(cs["pcr"]["rate"], 0.5)
        self.assertEqual(summary["full_vs_cs"]["false"]["silent"]["passed"], 1)
        self.assertEqual(summary["full_vs_cs"]["invalid"]["critique"]["passed"], 1)

    def test_models_separate_retries_not_counted_as_samples(self):
        a = row("a", request_id="one")
        b = row("a", request_id="one", model="second", success=False)
        summary = json.loads(json.dumps(summarize([a, b]), allow_nan=False))
        self.assertEqual(summary["coverage"]["unique_requests"], 2)
        self.assertEqual(summary["models"]["second"]["generation"]["CS"]["F"]["srr"]["rate"], 0)
        self.assertEqual(summarize([])["models"], {})
        with self.assertRaises(ValueError):
            summarize([a, a])
