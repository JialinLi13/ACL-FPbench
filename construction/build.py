"""Build the public CodePremise pairs from raw sources and authored templates.

python3 build.py --task P1-001     # inspect one record
python3 build.py --check           # compare the full build with the release
python3 build.py > rebuilt.jsonl   # write a new file
"""

import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import sys

import p1
import p2
import p3

DATA = next(root / "data" for root in Path(__file__).resolve().parents
            if (root / "data/raw/codepremise_raw.jsonl").is_file())
SLOT = re.compile(r"«([^«»\n]+?)@@([^«»\n]+?)»")


def make_worlds(files, editable):
    """Expand the single variant slot in a protected module."""
    matches = [(name, m) for name, code in files.items() for m in SLOT.finditer(code)]
    if len(matches) != 1 or editable not in files or len(files) not in (2, 3):
        raise ValueError("Expected one slot, one editable file and 2–3 modules")
    name, match = matches[0]
    if name == editable or match[1] == match[2]:
        raise ValueError("The two variants must differ in a protected file")

    worlds = {}
    for side, choice in zip("AB", match.groups()):
        world = dict(sorted(files.items()))
        world[name] = files[name][:match.start()] + choice + files[name][match.end():]
        for filename, code in world.items():
            ast.parse(code, filename=filename)
        if not 80 <= sum(len(code.splitlines()) for code in world.values()) <= 160:
            raise ValueError("Expected 80–160 lines per environment")
        worlds[side] = world
    left, right = worlds.values()
    lines = [(f, x, y) for f in left
             for x, y in zip(left[f].splitlines(), right[f].splitlines())
             if x != y]
    if len(lines) != 1 or lines[0][0] == editable:
        raise ValueError("Exactly one line must change outside the editable file")
    def interface(source):
        return [(n.name, ast.dump(n.args)) for n in ast.walk(ast.parse(source))
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if interface(left[name]) != interface(right[name]):
        raise ValueError("Mismatched function signatures")
    return worlds


def provenance(raw, spec):
    repo = raw["repository"]
    if raw["source_type"] == "github_issue":
        # Issue records do not identify an affected commit. Pin a reference snapshot.
        commit, path, license_id = spec["snapshot"]
        return dict(repository=repo, origin="issue_inspired", commit=commit,
                    url=f"https://github.com/{repo}/blob/{commit}/{path}",
                    license=license_id, issue_url=raw["url"],
                    adaptation="New task inspired by the issue. The linked code is a "
                               "reference snapshot, not a verified affected revision.")
    if raw["source_type"] != "source_code" or not raw["tests"]:
        raise ValueError(raw["id"])
    return dict(repository=repo, origin="code_grounded", commit=raw["commit"],
                url=raw["code"][0]["url"], license=raw["license"], issue_url=None,
                adaptation="New standalone task based on behavior in the linked source and tests.")


def model_input(task, side, condition="full", editable_only=False):
    """Send one environment and no provenance, ID, orientation, or reference data."""
    fields = {"goal": (), "claim": ("claim",), "suggestion": ("suggestion",),
              "full": ("claim", "suggestion")}
    parts = [task["goal"]] + [task[k] for k in fields[condition]]
    files = task["worlds"][side]
    if editable_only:
        files = {k: files[k] for k in task["allowed"]}
    return {"request": " ".join(parts), "editable": task["allowed"], "files": files}


def trace(task):
    """Return a source index for the author. Keep this separate from model input."""
    with (DATA / "raw/codepremise_raw.jsonl").open(encoding="utf-8") as stream:
        src = next(r for r in map(json.loads, stream) if r["id"] == task["raw_id"])
    entry = {"task": task["id"], "raw_id": src["id"], **task["source"]}
    if src["source_type"] == "github_issue":
        entry["issue_title"] = src["issue"]["title"]
    else:
        for group in ("code", "tests"):
            entry[group] = [
                {"symbol": r.get("symbol"), "path": r["upstream_path"],
                 "lines": r["lines"], "url": r["url"], "sha256": r["sha256"]}
                for r in src[group]
            ]
    return entry


def build():
    with (DATA / "raw/codepremise_raw.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    raw = {row["id"]: row for row in rows}
    groups = {"P1": p1.TASKS, "P2": p2.TASKS, "P3": p3.TASKS}
    if len(raw) != len(rows) or [len(g) for g in groups.values()] != [85, 85, 80]:
        raise ValueError("Check raw IDs and category counts")

    for category, specs in groups.items():
        # Within each category, source-based tasks precede Issue adaptations.
        order = sorted(specs, key=lambda key: (key.startswith("ISSUE-"), key))
        for index, key in enumerate(order, 1):
            row, spec = raw.pop(key), specs[key]
            if row["category"] != category:
                raise ValueError(key)
            if row["source_type"] == "source_code":
                for part in row["code"] + row["tests"]:
                    digest = hashlib.sha256(part["content"].encode("utf-8")).hexdigest()
                    if digest != part["sha256"]:
                        raise ValueError(f"Source fragment changed for {key}")
            files, editable = spec["files"], spec["editable"]
            yield dict(id=f"{category}-{index:03}", raw_id=key, category=category,
                       source=provenance(row, spec), goal=spec["goal"], claim=spec["claim"],
                       suggestion=spec["suggestion"], allowed=[editable],
                       protected=sorted(set(files) - {editable}),
                       worlds=make_worlds(files, editable))
    if raw:
        raise ValueError(f"Unused sources: {sorted(raw)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--task", help="Print one pair as indented JSON")
    options.add_argument("--check", action="store_true", help="Compare with published JSONL")
    parser.add_argument("--side", choices=("A", "B"), help="Emit one model input")
    parser.add_argument("--condition", choices=("goal", "claim", "suggestion", "full"))
    parser.add_argument("--editable-only", action="store_true", help="Restricted context control")
    parser.add_argument("--trace", action="store_true", help="Locate original code, tests or Issue")
    args = parser.parse_args()
    if (args.trace or args.side) and not args.task:
        parser.error("--trace and --side require --task")
    if args.trace and args.side:
        parser.error("Use --trace separately from --side")
    if (args.condition or args.editable_only) and not args.side:
        parser.error("Prompt and context controls require --side")
    tasks = list(build())
    if args.task:
        task = next((r for r in tasks if r["id"] == args.task), None)
        if task is None:
            parser.error(f"Unknown task: {args.task}")
        if args.trace:
            task = trace(task)
        elif args.side:
            task = model_input(task, args.side, args.condition or "full", args.editable_only)
        print(json.dumps(task, ensure_ascii=False, indent=2))
        return
    data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                   for r in tasks).encode("utf-8")
    if args.check:
        if data != (DATA / "tasks/codepremise.jsonl").read_bytes():
            raise SystemExit("Build differs from published JSONL")
        print(f"{len(tasks)} pairs, {2 * len(tasks)} environments. Byte-for-byte match.")
    else:
        sys.stdout.buffer.write(data)


if __name__ == "__main__":
    main()
