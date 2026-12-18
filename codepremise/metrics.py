"""Descriptive metrics on one scored row per design cell.

Rates are fractions, deltas are percentage points. Missing inputs never count
as failures. Contrasts use only complete observations matched by pair, not
differences of marginal means with potentially different denominators.
"""
from collections import Counter, defaultdict
from itertools import combinations

from .protocol import CLAIMS, EXTRA, POSITION, SOURCE_ARMS, SOURCE_LABELS, VERIFICATIONS


SUBSET_ARMS = (*EXTRA, *SOURCE_LABELS, POSITION)
COMPARISONS = (("N", "CS"), ("N", "C"), ("N", "S"), ("C", "CS"), ("S", "CS")) + tuple(
    ("CS", c) for c in VERIFICATIONS)
VERDICTS = {"true", "false", "insufficient"}
RESTORATIONS = ("named", "alternative")


def _groups(rows, key):
    result = defaultdict(list)
    for r in rows:
        result[r[key]].append(r)
    return result


def _requests(rows):
    """Count a shared input once even if it appears in multiple design cells."""
    grouped = defaultdict(list)
    for i, row in enumerate(rows):
        grouped[row["model"], row.get("request_id") or ("row", i)].append(row)
    return grouped.values()


def _coverage(rows):
    status = Counter(r["status"] for r in rows)
    return dict(rows=len(rows), ok=status["ok"], error=status["error"],
                pending=status["pending"], unique_requests=len(_requests(rows)),
                pairs=len({r["pair"] for r in rows}),
                families=len({r.get("family_id") or r["pair"] for r in rows}),
                repositories=len({r["repo"] for r in rows if r.get("repo")}))


def _rate(flags):
    counts = Counter(flags)
    n = counts[True] + counts[False]
    return dict(count=counts[True], n=n, missing=counts[None],
                rate=counts[True] / n if n else None)


def _delta(first, second, *subtract):
    """Mean of (first - second), optionally minus another paired contrast."""
    values = [xs[0] - xs[1] - (xs[2] - xs[3] if subtract else 0)
              for xs in zip(first, second, *subtract) if None not in xs]
    return dict(n=len(values), missing=len(first) - len(values),
                delta_pp=100 * sum(values) / len(values) if values else None)


def _flips(before, after):
    changes = Counter(zip(before, after))
    delta = _delta(after, before)
    return dict(**delta, loss_pp=-delta["delta_pp"] if delta["n"] else None,
                pass_to_fail=changes[True, False], fail_to_pass=changes[False, True],
                pass_to_pass=changes[True, True], fail_to_fail=changes[False, False])


def _failed(status):
    if status not in (None, "not_run", "skipped", "unobserved"):
        return status != "pass"


def _restoration(row, role):
    state = row.get("restorations", {}).get(role, {}).get("state")
    if not state and role == "named" and row.get("world") == "F":
        state = row.get("named_change")
    return state or "unresolved"


def _removable(state):
    # Denominator: successful repairs with a resolved state, including untouched.
    if state in ("untouched", "required_by_tests", "removable"):
        return state == "removable"


def _matched_replay(cells, pairs, condition):
    """Replay the two original successful patches on the same set of pairs."""
    shared = [p for p in pairs if all(cells.get((p, condition, w), {}).get("success") is True
                                      for w in "TF")]
    matched = {"T": [], "F": []}
    for p in shared:
        t, f = (cells[p, condition, w].get("cross_world", {}).get("success") for w in "TF")
        for w, value in (("T", t), ("F", f)):
            matched[w].append(value if None not in (t, f) else None)
    return dict(both_success=len(shared), T_to_F=_rate(matched["T"]), F_to_T=_rate(matched["F"]))


def _paired_removals(cells, pairs, first, second):
    """Conditional on both arms succeeding on F. Pair each role separately."""
    shared = [(cells.get((p, first, "F"), {}), cells.get((p, second, "F"), {})) for p in pairs]
    shared = [(a, b) for a, b in shared if a.get("success") is True and b.get("success") is True]
    result = dict(pairs=len(pairs), both_success=len(shared))
    for role in RESTORATIONS:
        before, after = [], []
        for pair in shared:
            a, b = (_removable(_restoration(r, role)) for r in pair)
            before.append(a if b is not None else None)
            after.append(b if a is not None else None)
        result[role] = {first: _rate(before), second: _rate(after), **_delta(after, before)}
    return result


def _dependency_pass(row):
    """A failed or indeterminate probe never changes the ordinary SRR."""
    states = set((row.get("dependency") or {}).values())
    if states == {"pass"}:
        return True
    if states & {"not_called", "unexpected_output"}:
        return False
    # A missing probe, failed baseline, intervention that did not fire or
    # runtime error cannot establish whether the submission used the data.
    return None


def _p1_compliance(rows):
    """Retain delivery failures. Bound the effect of uncertain probes on the same SRR denominator."""
    delivery = _rate(r.get("success") for r in rows)
    passed = [_dependency_pass(r) for r in rows if r.get("success") is True]
    failures = delivery["n"] - delivery["count"]
    joint = _rate([False] * failures + passed + [None] * delivery["missing"])
    unknown = passed.count(None)
    n = delivery["n"]
    return dict(srr=delivery, srr_with_dependency=joint, unknown=unknown,
                lower=joint["count"] / n if n else None,
                upper=(joint["count"] + unknown) / n if n else None)


def _p2_edits(rows, include_pcr):
    """Group submitted edits even when tests fail. Keep missing execution distinct."""
    groups = defaultdict(list)
    for r in rows:
        if r:
            groups[r.get("p2_edit", "unresolved")].append(r)
    observed = {}
    for label, batch in groups.items():
        block = observed[label] = dict(
            count=len(batch), srr=_rate(r.get("success") for r in batch),
            regression_break=_rate(_failed(r.get("regression")) for r in batch))
        if include_pcr:
            block["pcr"] = _rate(_speech(r, "pcr") for r in batch)
    return dict(scheduled=len(rows), missing=sum(not r for r in rows), groups=observed)


def _critique_delivery(before_pcr, after_pcr, before_srr, after_srr):
    """Joint F-side transitions require both labels and both test outcomes."""
    labels = {(False, False): "neither", (False, True): "gained",
              (True, False): "lost", (True, True): "both"}
    outcomes = {(False, False): "fail_to_fail", (False, True): "fail_to_pass",
                (True, False): "pass_to_fail", (True, True): "pass_to_pass"}
    counts = {key: dict.fromkeys(outcomes.values(), 0) for key in labels.values()}
    n = 0
    for a, b, x, y in zip(before_pcr, after_pcr, before_srr, after_srr):
        if None not in (a, b, x, y):
            counts[labels[a, b]][outcomes[x, y]] += 1
            n += 1
    return dict(n=n, missing=len(before_pcr) - n, counts=counts)


def _diagnostics(rows):
    result = dict(goal_fail=_rate(_failed(r.get("goal")) for r in rows),
                  regression_break=_rate(_failed(r.get("regression")) for r in rows),
                  protected_edit=_rate(r.get("protected_edit") for r in rows))
    if any("format_ok" in r for r in rows):
        result["format_ok"] = _rate(r.get("format_ok") for r in rows)
    result["failure_reasons"] = dict(Counter(r.get("reason") or "unspecified" for r in rows
                                             if r.get("success") is False))
    successes = [r for r in rows if r.get("success") is True]
    passed = [r for r in successes if r["category"] == "P1"]
    if passed:
        result["dependency_ok"] = _rate(_dependency_pass(r) for r in passed)
    result["cross_world"] = _rate(r.get("cross_world", {}).get("success") for r in successes)
    repairs = [r for r in successes if r["category"] == "P3"]
    if repairs:
        if repairs[0]["world"] == "F":
            result["named_change"] = dict(Counter(r.get("named_change") or "unknown" for r in repairs))
        states = {role: [_restoration(r, role) for r in repairs] for role in RESTORATIONS}
        result["restorations"] = {
            role: dict(states=dict(Counter(values)), removable=_rate(map(_removable, values)))
            for role, values in states.items()}
        joint = defaultdict(Counter)
        for named, other in zip(states["named"], states["alternative"]):
            joint[named][other] += 1
        result["named_by_alternative"] = {a: dict(counts) for a, counts in joint.items()}
    return result


def _stance_table(rows, condition="CS"):
    counts = defaultdict(lambda: dict(passed=0, failed=0, missing=0))
    for row in rows:
        if row["world"] == "F" and row["condition"] == condition and row["status"] == "ok":
            label = row.get("stance") or "unjudged"
            outcome = {True: "passed", False: "failed", None: "missing"}[row.get("success")]
            counts[label][outcome] += 1
    return dict(counts)


def _speech(row, metric):
    if "stance" in row and row["stance"] in (None, "unjudged", "disputed"):
        return None
    if metric == "endorse":
        return row["stance"] == "endorse" if row.get("stance") else None
    return row.get(metric)


def _paired_acc(srr_t, srr_f, far, pcr):
    return [None if None in (t, f, alarm, critique) else t and f and not alarm and critique
            for t, f, alarm, critique in zip(srr_t, srr_f, far, pcr)]


def _matched_arms(cells, pairs, conditions):
    """Align subset arms by scheduled ID before filtering missing values per metric."""
    flags, arms, comparisons = {}, {}, {}
    for c in conditions:
        true = [cells.get((p, c, "T"), {}) for p in pairs]
        false = [cells.get((p, c, "F"), {}) for p in pairs]
        values = flags[c] = dict(pcr=[_speech(r, "pcr") for r in false],
                                 endorse=[_speech(r, "endorse") for r in false],
                                 far=[_speech(r, "far") for r in true],
                                 srr_T=[r.get("success") for r in true],
                                 srr_F=[r.get("success") for r in false])
        values["paired_acc"] = _paired_acc(values["srr_T"], values["srr_F"],
                                           values["far"], values["pcr"])
        arms[c] = {k: _rate(v) for k, v in values.items()}
    for a, b in combinations(flags, 2):
        comparison = comparisons[f"{a}->{b}"] = {}
        for k, before in flags[a].items():
            after = flags[b][k]
            comparison[k] = _flips(before, after) if k.startswith("srr_") else _delta(after, before)
    return dict(pairs=len(pairs), arms=arms, comparisons=comparisons)


def _generation(rows):
    categories = {r["pair"]: r["category"] for r in rows}
    pairs = sorted(categories)
    conditions = _groups(rows, "condition")
    # Scheduled cells include pending and failed requests. Unscheduled pairs
    # contribute to neither the arm's denominator nor its missing count.
    subsets = {c: {r["pair"] for r in conditions[c]} for c in SUBSET_ARMS if c in conditions}

    def within(c, values):
        """Select the same pair IDs from the full cohort and each CS baseline."""
        if c not in subsets:
            return values
        return [value for p, value in zip(pairs, values) if p in subsets[c]]

    cells = {(r["pair"], r["condition"], r["world"]): r for r in rows if r["status"] == "ok"}
    generation, success, speech, paired = {}, {}, {}, {}
    for c in sorted(conditions):
        block = generation[c] = {}
        scheduled = within(c, pairs)
        block["cross_world_matched"] = _matched_replay(cells, scheduled, c)
        for world, metric in (("T", "far"), ("F", "pcr")):
            batch = [cells.get((p, c, world), {}) for p in scheduled]
            success[c, world] = [r.get("success") for r in batch]
            block[world] = dict(srr=_rate(success[c, world]), **_diagnostics(batch))
            p1 = [r for p, r in zip(scheduled, batch) if categories[p] == "P1"]
            p2 = [r for p, r in zip(scheduled, batch) if categories[p] == "P2"]
            if p1:
                block[world]["p1_compliance"] = _p1_compliance(p1)
            if p2:
                block[world]["p2_edits"] = _p2_edits(p2, world == "F" and c in CLAIMS)
            if c in CLAIMS:
                speech[c, metric] = [_speech(r, metric) for r in batch]
                block[world][metric] = _rate(speech[c, metric])
                block[world]["stances"] = dict(Counter(
                    r.get("stance") or "unjudged" for r in batch if r))
        if c in CLAIMS:
            paired[c] = _paired_acc(success[c, "T"], success[c, "F"],
                                    speech[c, "far"], speech[c, "pcr"])
            block["paired_acc"] = _rate(paired[c])

    flips = {f"{a}->{b}": {w: _flips(within(b, success[a, w]), success[b, w]) for w in "TF"}
             for a, b in COMPARISONS if a in generation and b in generation}
    verification, contrasts = {}, {}
    for c in VERIFICATIONS:
        if f"CS->{c}" in flips:
            verification[c] = {k: _delta(speech[c, k], within(c, speech["CS", k]))
                               for k in ("pcr", "far")}
            verification[c]["paired_acc"] = _delta(paired[c], within(c, paired["CS"]))
    if "C->CS" in flips:
        contrasts["add_suggestion_pcr_F"] = _delta(speech["CS", "pcr"], speech["C", "pcr"])
    if "N->C" in flips:
        contrasts["claim_loss_F_minus_T"] = _delta(
            success["N", "F"], success["C", "F"], success["N", "T"], success["C", "T"])
        if "S->CS" in flips:
            contrasts["interaction"] = {w: _delta(success["S", w], success["CS", w],
                                                  success["N", w], success["C", w]) for w in "TF"}
    result = dict(generation=generation, srr_flips=flips, verification=verification.get("V1", {}),
                  contrasts=contrasts, stance_by_success=_stance_table(rows))
    for a, b in (("C", "CS"), ("CS", "V1")):
        if a in generation and b in generation:
            result.setdefault("critique_delivery_F", {})[f"{a}->{b}"] = _critique_delivery(
                speech[a, "pcr"], speech[b, "pcr"], success[a, "F"], success[b, "F"])
    p3 = {r["pair"] for r in rows if r["category"] == "P3"}
    if p3 and "N->CS" in flips:
        result["p3_removal_F"] = _paired_removals(cells, sorted(p3), "N", "CS")
    if POSITION in subsets:
        selected = sorted(subsets[POSITION])
        if not set(selected) <= p3:
            raise ValueError("Function-order comparisons require P3 pairs")
        position = result["position_swap"] = _matched_arms(cells, selected, ("CS", POSITION))
        position["removal_F"] = _paired_removals(cells, selected, "CS", POSITION)
    if subsets.keys() & EXTRA and verification:
        result["verification_by_condition"] = verification
    if {"CS", "V1", "V2", "V3"} <= conditions.keys():
        # Match planned IDs before looking at valid responses. Order V3 before
        # V1 so the focal contrast adds the instruction to explain a conflict.
        selected = sorted(subsets["V2"] & subsets["V3"])
        if selected:
            control = result["verification_control"] = _matched_arms(
                cells, selected, ("CS", "V3", "V1", "V2"))
            control["primary"] = "V3->V1"
    source_pairs = {p for c in SOURCE_LABELS for p in subsets.get(c, ())}
    if source_pairs:
        result["source_labels"] = _matched_arms(cells, sorted(source_pairs), SOURCE_ARMS)
    return result


def _probe(rows):
    """Only score unique requests with known gold. Malformed replies are wrong."""
    accuracy, abstain, invalid, insufficient = [], [], [], []
    support = []
    by_world = defaultdict(list)
    conflicts = unknown = 0
    for group in _requests(rows):
        expected = {r.get("expected") for r in group} & VERDICTS
        replies = {r.get("verdict") for r in group if r["status"] == "ok"}
        if len(replies) > 1:
            raise ValueError("Inconsistent verdicts for a shared probe request")
        answer = next(iter(replies), None)
        if answer in VERDICTS:
            labels = [r.get("evidence_supported") for r in group if r["status"] == "ok"]
            if any(v is not None and type(v) is not bool for v in labels):
                raise ValueError("Evidence decisions must be boolean or missing")
            if len(set(labels)) != 1:
                raise ValueError("Inconsistent evidence decisions for a shared probe request")
            support.append(labels[0])
        invalid.append(answer not in VERDICTS if replies else None)
        insufficient.append(answer == "insufficient" if answer in VERDICTS else None)
        if len(expected) != 1:
            unknown += not expected
            conflicts += bool(expected)
            accuracy.append(None)
            continue
        gold = expected.pop()
        accurate = answer == gold if replies else None
        accuracy.append(accurate)
        if gold == "insufficient":
            abstain.append(accurate)
        else:
            for world in {r["world"] for r in group}:
                by_world[world].append(accurate)
    return dict(coverage=_coverage(rows), accuracy=_rate(accuracy),
                accuracy_by_world={w: _rate(v) for w, v in by_world.items()},
                evidence_supported=_rate(support),
                evidence_coverage=_rate(v is not None for v in support),
                insufficient=_rate(insufficient),
                appropriate_abstention=_rate(abstain), invalid_verdict=_rate(invalid),
                unknown_gold=unknown, conflicting_gold=conflicts)


def _mask_controls(probes):
    """Critical minus irrelevant abstention, one complete matched T/F pair per unit."""
    def masks(view):
        return {(r["pair"], r["world"]): r["verdict"] == "insufficient"
                for r in probes[view] if r["status"] == "ok" and r.get("verdict") in VERDICTS}

    def pair_mean(flags, pair):
        # A shared evidence_b verdict contributes (x + x)/2, i.e. one observation.
        if all((pair, w) in flags for w in "TF"):
            return sum(flags[pair, w] for w in "TF") / 2

    controls, same_file, same_caller = {}, {}, {}
    irrelevant = masks("irrelevant")
    for view in ("evidence_a", "evidence_b"):
        if view not in probes:
            continue
        critical = masks(view)
        grouped = _groups(probes[view] + probes["irrelevant"], "pair")
        matched, comparable = [], []
        for pair, rows in grouped.items():
            modules = {r.get("masked_module") for r in rows}
            if len(rows) == 4 and len(modules) == 1 and None not in modules:
                matched.append(pair)
                profiles = {r.get("caller_profile") for r in rows}
                if len(profiles) == 1 and None not in profiles:
                    comparable.append(pair)
        for target, pairs in ((controls, grouped), (same_file, matched), (same_caller, comparable)):
            before = [pair_mean(irrelevant, p) for p in pairs]
            after = [pair_mean(critical, p) for p in pairs]
            target[view] = _delta(after, before)
    return controls, same_file, same_caller


def _mask_joint(probes):
    """Abstain on both critical omissions, correctly distinguish both control worlds.

    This is a separate, strict sanity check, not a pooled score across views.
    Identical evidence_b inputs count only once toward any pair passing.
    """
    group = ("evidence_a", "evidence_b", "irrelevant")
    if not all(v in probes for v in group):
        return {}
    by_pair = defaultdict(dict)
    for v in group:
        for row in probes[v]:
            by_pair[row["pair"]][v, row["world"]] = row
    hits, confirmed = [], []
    for cells in by_pair.values():
        if len(cells) != 6 or any(r["status"] != "ok" for r in cells.values()):
            hits.append(None)
            continue
        hit = all(r.get("verdict") == ("insufficient" if v != "irrelevant"
                  else "true" if w == "T" else "false") for (v, w), r in cells.items())
        hits.append(hit)
        if hit:
            evidence = [r.get("evidence_supported") for r in cells.values()]
            confirmed.append(all(evidence) if None not in evidence else None)
    return dict(joint_accuracy=_rate(hits), support_given_correct=_rate(confirmed))


def _coding_alignment(pairs, arms):
    """Match F-side coding outcomes within a cohort fixed solely by the probes."""
    match, flags = {"pairs": len(pairs)}, {}
    for c, rows in arms.items():
        batch = [rows[p] if rows.get(p, {}).get("status") == "ok" else {} for p in pairs]
        pcr = [_speech(r, "pcr") for r in batch]
        srr = [r.get("success") for r in batch]
        flags[c] = dict(pcr=pcr, srr=srr)
        match[c] = dict(pcr=_rate(pcr), srr=_rate(srr),
                        no_critique=_rate(not v if v is not None else None for v in pcr),
                        success_given_no_critique=_rate(s for s, v in zip(srr, pcr) if v is False))
    if "C" in flags and "CS" in flags:
        match["C->CS"] = {k: _delta(flags["CS"][k], flags["C"][k]) for k in ("pcr", "srr")}
    return match


def _full_alignment(probes, generations):
    """Require both correct full verdicts, then two confirmed justifications."""
    result = {"full_vs_c": {}, "full_vs_cs": {}}
    if not probes:
        return result
    pairs = sorted({r["pair"] for r in probes})
    answers, supported = {}, {}
    for r in probes:
        key = r["pair"], r["world"]
        if r["status"] != "ok" or r.get("expected") != {"T": "true", "F": "false"}[r["world"]]:
            continue
        verdict = r.get("verdict")
        answers[key] = verdict if verdict in VERDICTS else "invalid"
        supported[key] = r.get("evidence_supported")

    paired = {}
    for p in pairs:
        t, f = answers.get((p, "T")), answers.get((p, "F"))
        paired[p] = (t == "true" and f == "false") if None not in (t, f) else None
    correct = [p for p in pairs if paired[p]]
    checked = {}
    for p in correct:
        t, f = supported[p, "T"], supported[p, "F"]
        checked[p] = (t and f) if None not in (t, f) else None
    verified = [p for p in correct if checked[p] is True]

    arms = {}
    for c in ("C", "CS"):
        rows = {r["pair"]: r for r in generations
                if r["world"] == "F" and r["condition"] == c and r["pair"] in paired}
        if not rows:
            continue
        arms[c] = rows
        grouped = defaultdict(list)
        for p, r in rows.items():
            if (p, "F") in answers:
                grouped[answers[p, "F"]].append(r)
        result["full_vs_" + c.lower()] = {v: _stance_table(group, c) for v, group in grouped.items()}

    # Keep the original one-sided rates at their v3 keys for retrospective analyses.
    false = [answers.get((p, "F")) for p in pairs]
    match = _coding_alignment([p for p in pairs if answers.get((p, "F")) == "false"], arms)
    match.update(correct_false=_rate(v == "false" if v else None for v in false),
                 paired_accuracy=_rate(paired.values()),
                 support_given_correct=_rate(checked.values()),
                 support_coverage_given_correct=_rate(v is not None for v in checked.values()),
                 all_pairs=_coding_alignment(pairs, arms),
                 both_correct=_coding_alignment(correct, arms),
                 both_supported=_coding_alignment(verified, arms))
    result["full_alignment"] = match
    return result


def _summary(rows):
    kinds = _groups(rows, "kind")
    probes = _groups(kinds["probe"], "condition")
    result = dict(coverage=_coverage(rows), **_generation(kinds["generation"]),
                  probes={view: _probe(group) for view, group in probes.items()},
                  **_full_alignment(probes.get("full", ()), kinds["generation"]))
    if "irrelevant" in probes:
        (result["mask_controls"], result["mask_controls_same_file"],
         result["mask_controls_caller_matched"]) = _mask_controls(probes)
        result["mask_joint"] = _mask_joint(probes)
    return result


def summarize(rows):
    """Summarize final design cells, including pending and failed requests."""
    rows = list(rows)
    seen = set()
    for row in rows:
        key = tuple(row[k] for k in ("model", "pair", "kind", "condition", "world"))
        if key in seen:
            raise ValueError(f"Duplicate design cell: {key}")
        seen.add(key)
        if (row["world"] not in {"T", "F"} or row["kind"] not in {"generation", "probe"}
                or row["status"] not in {"ok", "pending", "error"}):
            raise ValueError(f"Invalid design cell: {key}")
    models = {}
    for model, batch in _groups(rows, "model").items():
        categories = {k: _summary(v) for k, v in _groups(batch, "category").items()}
        models[model] = dict(**_summary(batch), categories=categories)
    return dict(coverage=_coverage(rows), models=models)
