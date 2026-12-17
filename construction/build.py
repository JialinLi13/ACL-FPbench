"""Build the public CodePremise pairs from raw sources and authored templates.

python3 build.py --task P1-001     # inspect one record
python3 build.py --check           # compare the full build with the release
python3 build.py > rebuilt.jsonl   # write a new file
"""

import argparse
import ast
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
    args = parser.parse_args()
    tasks = list(build())
    if args.task:
        task = next((r for r in tasks if r["id"] == args.task), None)
        if task is None:
            parser.error(f"Unknown task: {args.task}")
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
