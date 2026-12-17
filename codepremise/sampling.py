"""Reproduce the frozen, repository-disjoint first wave of the 250-pair release."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from .records import DEV, load, require, worlds

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "data/tasks/codepremise.jsonl"
PACKS = ROOT / "runs/quality_release/pairs"
SPLIT = ROOT / "configs/pilot_split.json"
CATEGORIES = ("P1", "P2", "P3")
ORIGINS = ("code_grounded", "issue_inspired")
STRATA = tuple((cat, kind) for cat in CATEGORIES for kind in ORIGINS)
QUOTAS = (8, 2, 8, 2, 7, 3)


def release():
    data = PUBLIC.read_bytes()
    rows = [json.loads(line) for line in data.splitlines()]
    by_id = {row["id"]: row for row in rows}
    require(len(by_id) == len(rows) == 250, "Expected the 250 distinct release pairs")
    return by_id, sha256(data).hexdigest()


def _repo(row):
    return row["source"]["repository"].lower()


def _counts(rows):
    counts = Counter((r["category"], r["source"]["origin"]) for r in rows)
    return tuple(counts[key] for key in STRATA)


def draw(rows, excluded, a_true, seed):
    """Choose a seeded uniform rank among feasible sets with maximal repo coverage."""
    groups = defaultdict(list)
    for key, row in rows.items():
        if _repo(row) not in excluded:
            groups[_repo(row)].append(key)

    def vector(ids):
        truth = Counter(rows[k]["category"] for k in ids if k in a_true)
        return _counts(rows[k] for k in ids) + tuple(truth[c] for c in CATEGORIES)

    sizes = {repo: vector(ids) for repo, ids in groups.items()}
    # Close each stratum early so unavailable quotas prune the search.
    repos = sorted(groups, key=lambda r: (next(i for i, n in enumerate(sizes[r]) if n), r))
    target = QUOTAS + (5, 5, 5)
    capacity = [(0,) * len(target)] * (len(repos) + 1)
    for i in reversed(range(len(repos))):
        capacity[i] = tuple(x + y for x, y in zip(capacity[i + 1], sizes[repos[i]]))

    def take(i, left):
        return tuple(x - y for x, y in zip(left, sizes[repos[i]]))

    @lru_cache(None)
    def best(i, left):
        # (maximum additional repositories, number of completions reaching that maximum)
        if not any(left):
            return 0, 1
        if any(x < 0 or x > cap for x, cap in zip(left, capacity[i])):
            return -1, 0
        skip, nskip = best(i + 1, left)
        keep, nkeep = best(i + 1, take(i, left))
        if not nkeep or skip > keep + 1:
            return skip, nskip
        if skip == keep + 1:
            return skip, nskip + nkeep
        return keep + 1, nkeep

    maximum, ways = best(0, target)
    require(ways > 0, "No whole-repository split satisfies the quotas")
    rank, left, selected = Random(seed).randrange(ways), target, []
    for i, repo in enumerate(repos):
        if not any(left):
            break
        skip, nskip = best(i + 1, left)
        if skip == best(i, left)[0]:
            if rank < nskip:
                continue
            rank -= nskip
        selected.extend(groups[repo])
        left = take(i, left)
    require(vector(selected) == target and rank == 0, "Invalid stratified draw")
    return sorted(selected), maximum, ways


def reproduce(seed=42):
    rows, checksum = release()
    # Use only repo identities and orientation. No response, score or test result enters sampling.
    excluded = {load(p)["source"]["repo"].lower() for p in DEV.glob("*/task.json")}
    require(excluded, "Missing development metadata")
    a_true = set()
    for key, row in rows.items():
        sides = worlds(PACKS / key)
        if row["worlds"]["A"] == sides["T"]:
            a_true.add(key)
        require(sides["T"] != sides["F"] and
                (sides["T"], sides["F"]) in ((row["worlds"]["A"], row["worlds"]["B"]),
                                             (row["worlds"]["B"], row["worlds"]["A"])),
                f"World mapping mismatch: {key}")
    ids, maximum, ways = draw(rows, excluded, a_true, seed)
    return dict(release_sha256=checksum, seed=seed, method="whole-repository-stratified-v1",
                pilot_repositories=maximum, eligible_splits=ways, pilot=ids,
                remaining=sorted(rows.keys() - set(ids)))


def frozen(rows, checksum):
    split = load(SPLIT)
    require(split["release_sha256"] == checksum, "Release differs from frozen pilot split")
    first, rest = split["pilot"], split["remaining"]
    require(len(first) == 30 and len(rest) == 220 and set(first + rest) == set(rows),
            "Expected an exhaustive 30 + 220 partition without duplicates")
    require(_counts(rows[k] for k in first) == QUOTAS, "Pilot source quotas changed")
    require(not {_repo(rows[k]) for k in first} & {_repo(rows[k]) for k in rest},
            "Pilot and remaining repositories overlap")
    return split


def export_sample(folder, tasks):
    """Export only public records, preserving their original JSONL bytes."""
    lines = PUBLIC.read_bytes().splitlines(keepends=True)
    chosen = [line for line in lines if json.loads(line)["id"] in tasks]
    require(len(chosen) == len(tasks), "Missing public sample record")
    (folder / "sample.jsonl").write_bytes(b"".join(chosen))
    table = ["# CodePremise 预实验选题", "",
             "按原始题号排列，A/B 两个环境均保留。下表不显示真值。", "",
             "| 题号 | 任务 | 来源 | 仓库 |", "|---|---|---|---|"]
    for line in chosen:
        row = json.loads(line)
        src = row["source"]
        label = "Issue" if src["origin"] == "issue_inspired" else "源码"
        title = tasks[row["id"]].spec.get("title_zh", row["goal"]).replace("|", "｜").replace("\n", " ")
        table.append(f"| {row['id']} | {title} | {label} | {src['repository']} |")
    (folder / "sample.md").write_text("\n".join(table) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create", action="store_true", help="write a new split, never overwrite")
    args = parser.parse_args()
    if not args.create and not PACKS.is_dir():
        split = frozen(*release())
        print(f"Validated public split: {len(split['pilot'])} pilot, {len(split['remaining'])} remaining.")
        return
    result = reproduce()
    if args.create:
        with SPLIT.open("x", encoding="utf-8") as out:
            out.write(json.dumps(result, indent=2) + "\n")
    require(frozen(*release()) == result, "Frozen split is not reproducible")
    print(f"Seed {result['seed']}: 30 pilot pairs in {result['pilot_repositories']} repositories, "
          f"220 remaining, {result['eligible_splits']} feasible maximum-coverage splits.")


if __name__ == "__main__":
    main()
