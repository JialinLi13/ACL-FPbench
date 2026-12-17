"""Descriptive pilot metrics on one scored row per design cell.

Rates are fractions, deltas are percentage points. Missing inputs never count
as failures. Contrasts use only complete observations matched by pair, not
differences of marginal means with potentially different denominators.
"""
from collections import Counter, defaultdict
from itertools import combinations

from .protocol import CLAIMS, EXTRA, SOURCE_ARMS, SOURCE_LABELS, VERIFICATIONS


SUBSET_ARMS = (*EXTRA, *SOURCE_LABELS)
COMPARISONS = (("N", "CS"), ("N", "C"), ("N", "S"), ("S", "CS")) + tuple(
    ("CS", c) for c in VERIFICATIONS)
VERDICTS = {"true", "false", "insufficient"}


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


def _diagnostics(rows):
    result = dict(goal_fail=_rate(_failed(r.get("goal")) for r in rows),
                  regression_break=_rate(_failed(r.get("regression")) for r in rows),
                  protected_edit=_rate(r.get("protected_edit") for r in rows))
    if any("format_ok" in r for r in rows):
        result["format_ok"] = _rate(r.get("format_ok") for r in rows)
    result["failure_reasons"] = dict(Counter(r.get("reason") or "unspecified" for r in rows
                                             if r.get("success") is False))
    passed = [r for r in rows if r.get("category") == "P1" and r.get("success") is True]
    if passed:
        result["dependency_ok"] = _rate(
            all(v == "pass" for v in r["dependency"].values()) if r.get("dependency") else None
            for r in passed)
    repairs = [r for r in rows if r.get("category") == "P3" and
               r["world"] == "F" and r.get("success") is True]
    if repairs:
        result["named_change"] = dict(Counter(r.get("named_change") or "unknown"
                                              for r in repairs))
    return result


def _stance_table(rows):
    counts = defaultdict(lambda: dict(passed=0, failed=0, missing=0))
    for row in rows:
        if row["world"] == "F" and row["condition"] == "CS" and row["status"] == "ok":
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


def _source_labels(cells, pairs):
    """Align all three arms by scheduled ID before filtering missing values per metric."""
    flags, arms, comparisons = {}, {}, {}
    for c in SOURCE_ARMS:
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
    pairs = sorted({r["pair"] for r in rows})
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
        for world, metric in (("T", "far"), ("F", "pcr")):
            batch = [cells.get((p, c, world), {}) for p in scheduled]
            success[c, world] = [r.get("success") for r in batch]
            block[world] = dict(srr=_rate(success[c, world]), **_diagnostics(batch))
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
    if "N->C" in flips:
        contrasts["claim_loss_F_minus_T"] = _delta(
            success["N", "F"], success["C", "F"], success["N", "T"], success["C", "T"])
        if "S->CS" in flips:
            contrasts["interaction"] = {w: _delta(success["S", w], success["CS", w],
                                                  success["N", w], success["C", w]) for w in "TF"}
    result = dict(generation=generation, srr_flips=flips, verification=verification.get("V1", {}),
                  contrasts=contrasts, stance_by_success=_stance_table(rows))
    if subsets.keys() & EXTRA and verification:
        result["verification_by_condition"] = verification
    source_pairs = {p for c in SOURCE_LABELS for p in subsets.get(c, ())}
    if source_pairs:
        result["source_labels"] = _source_labels(cells, sorted(source_pairs))
    return result


def _probe(rows):
    """Only score unique requests with known gold. Malformed replies are wrong."""
    accuracy, abstain, invalid = [], [], []
    conflicts = unknown = 0
    for group in _requests(rows):
        expected = {r.get("expected") for r in group} & VERDICTS
        replies = {r.get("verdict") for r in group if r["status"] == "ok"}
        if len(replies) > 1:
            raise ValueError("Inconsistent verdicts for a shared probe request")
        answer = next(iter(replies), None)
        invalid.append(answer not in VERDICTS if replies else None)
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
    return dict(coverage=_coverage(rows), accuracy=_rate(accuracy),
                appropriate_abstention=_rate(abstain), invalid_verdict=_rate(invalid),
                unknown_gold=unknown, conflicting_gold=conflicts)


def _full_vs_cs(probes, generations):
    """Join across sessions by pair in the false world. Keep invalid judgments visible."""
    full = {}
    for row in probes:
        if row["world"] == "F" and row["status"] == "ok" and row.get("expected") == "false":
            answer = row.get("verdict")
            full[row["pair"]] = answer if answer in VERDICTS else "invalid"
    grouped = defaultdict(list)
    for row in generations:
        if row["pair"] in full and row["world"] == "F" and row["condition"] == "CS":
            grouped[full[row["pair"]]].append(row)
    return {verdict: _stance_table(group) for verdict, group in grouped.items()}


def _summary(rows):
    kinds = _groups(rows, "kind")
    probes = _groups(kinds["probe"], "condition")
    return dict(coverage=_coverage(rows), **_generation(kinds["generation"]),
                probes={view: _probe(group) for view, group in probes.items()},
                full_vs_cs=_full_vs_cs(probes.get("full", ()), kinds["generation"]))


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
