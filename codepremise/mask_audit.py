"""Offline lexical controls. Read public one-sided prompts only, without model replies."""
import argparse
from collections import Counter
import ast
import json
from pathlib import Path
import re

from .matrix import diagnostics, REPRESENTATIVES
from .public_tasks import load_public_tasks
from .records import require

VIEWS = ("evidence_a", "evidence_b", "irrelevant")


def mentioned(name, text):
    return bool(re.search(r"\b" + re.escape(name) + r"\b", text))


def features(payload):
    """Return the visible omission and caller features before observing outcomes."""
    files = payload["files"]
    prompt = payload["goal"] + " " + payload["claim"]
    omitted = []
    for path, src in files.items():
        tree = ast.parse(src)
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and len(fn.body) == 1:
                node = fn.body[0]
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and node.value.value is Ellipsis:
                    omitted.append((path, fn.name, tree))
    if len(omitted) != 1:
        return {}
    path, name, tree = omitted[0]
    outside = "\n".join(src for f, src in files.items() if f != path)
    cues = dict(module_name=mentioned(Path(path).stem, prompt),
                direct_name=mentioned(name, prompt), cross_file=mentioned(name, outside))
    callers = sorted((node.lineno, node) for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef) and len(node.body) == 1
                     and isinstance(node.body[0], ast.Return)
                     and isinstance(node.body[0].value, ast.Call)
                     and isinstance(node.body[0].value.func, ast.Name)
                     and node.body[0].value.func.id.startswith("_operation_"))
    for pos, (_, node) in enumerate(callers, 1):
        if node.body[0].value.func.id == name:
            cues.update(caller_name=mentioned(node.name, prompt),
                        caller_external=mentioned(node.name, outside),
                        method=bool(node.col_offset), caller_position=pos, caller=node.name)
    return cues


def audit(tasks, pairs):
    rows = {}
    for key in sorted(pairs):
        for side, view, _, message, _ in tasks[key].messages((), True):
            if view in VIEWS:
                r = features(json.loads(message))
                require("caller" in r, "Unrecognized masked program")
                rows[key, side, view] = r

    def measure(rule):
        # Values are pair-weighted rates. Sharing an identical masked input does
        # not give its answer twice the weight of an independent observation.
        rates = {v: sum(rule(rows[k, w, v]) for k in pairs for w in "AB") / (2 * len(pairs))
                 for v in VIEWS}
        return dict(rates=rates, delta_pp={v: 100 * (rates[v] - rates["irrelevant"]) for v in VIEWS[:2]})

    counts = Counter(rows[k, "A", v]["caller"] for k in pairs for v in VIEWS)
    rules = {name: measure(lambda x: x[name]) for name in ("module_name", "direct_name", "cross_file",
                                                               "caller_name", "caller_external", "method")}
    rules["name_or_external"] = measure(lambda x: x["direct_name"] or x["cross_file"])
    rules["first_two_callers"] = measure(lambda x: x["caller_position"] < 3)
    # Corpus-level sensitivity check only. A single isolated request cannot see the corpus.
    rules["unique_caller_in_cohort"] = measure(lambda x: counts[x["caller"]] == 1)
    matched = {v: sum(all(profile(rows[k, w, v]) == profile(rows[k, w, "irrelevant"])
                          for w in "AB") for k in pairs) for v in VIEWS[:2]}
    return dict(pairs=len(pairs), matched=matched, abstention_rules=rules)


def profile(features):
    keys = ("caller_name", "caller_external", "method")
    if all(k in features for k in keys):
        return "".join(str(int(features[k])) for k in keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("release", "remaining"), default="release")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--all", action="store_true", help="use all pairs from the suite")
    args = parser.parse_args()
    tasks = load_public_tasks(args.suite)
    keys = sorted(tasks) if args.all else diagnostics(tasks, REPRESENTATIVES, args.seed)["pairs"]
    report = {"overall": audit(tasks, keys)}
    for cat in ("P1", "P2", "P3"):
        report[cat] = audit(tasks, [k for k in keys if tasks[k].spec["category"] == cat])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
