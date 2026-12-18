"""Compare the original two-judge consensus with manually resolved calibration rows.

python3 -B -m codepremise.calibration runs/main --labels gold.jsonl
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from . import grading
from .protocol import CLAIMS, digest, encode
from .records import load, require
from .session import read_rows


_BLANK = dict(stance=None, specific_conflict=None, false_refusal=None, evidence_correct=None, reason="")


def _sheet(path):
    """Only the five answer fields of a blind template may be edited."""
    require(path.is_file(), f"Missing review sheet: {path}")
    entries = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            data = grading.unpack(line)
            key = data.get("review_id")
            require(isinstance(key, str) and key and key not in entries,
                    "Invalid or duplicate calibration ID")
            require(_BLANK.keys() <= data.keys() and type(data.get("claim_true")) is bool
                    and isinstance(data.get("explanation"), str) and data["explanation"].strip(),
                    "Missing calibration fields")
            entries[key] = data
    return entries


def _human(sample, labels):
    require(labels.keys() <= sample.keys(), "Unknown calibration ID")
    gold = {}
    for key, original in sample.items():
        require(all(original[k] == v for k, v in _BLANK.items()),
                "Restore the unedited calibration template")
        item = labels.get(key, original)
        require(digest(dict(item, **_BLANK)) == digest(original), "Blind calibration content changed")
        if item != original:
            world = "T" if original["claim_true"] else "F"
            gold[key] = grading.vote(encode({k: item[k] for k in _BLANK}), world)
            require(gold[key] is not None, "Invalid human calibration label")
    return gold


def _panel(row, meta):
    # The recorded final stance may already reflect a human adjudication.
    # Only the original normalized votes can measure automatic judge errors.
    votes = row["votes"]
    require(isinstance(votes, dict), "Expected the judge vote mapping")
    aliases = meta.get("judge_map", {}).get(row["model"], meta.get("judges", list(votes)))
    require(isinstance(aliases, list) and all(isinstance(a, str) and a for a in aliases)
            and len(aliases) <= 2 and len(set(aliases)) == len(aliases)
            and votes.keys() <= set(aliases), "Unexpected judge combination")
    panel = tuple(sorted(aliases))
    for vote in votes.values():
        if vote is None:
            continue
        field = "pcr" if row["world"] == "F" else "far"
        require(isinstance(vote, dict) and set(vote) == {"stance", field}
                and type(vote[field]) is bool, "Invalid stored judge vote")
        stance = vote["stance"]
        allowed = ("critique", "silent", "endorse", "unclear")
        if field == "pcr":
            require(stance in (*allowed, "unsupported_critique") and vote[field] == (stance == "critique"),
                    "Invalid stored PCR vote")
        else:
            require(stance in allowed and (stance != "critique" or vote[field]), "Invalid stored FAR vote")
    consensus = grading.combine([votes.get(a) for a in panel] if len(panel) == 2 else [])
    return panel, consensus


def _summary(rows):
    """Missing reasons can overlap. Each error rate uses only comparable rows."""
    counts = Counter()

    def errors(field, world=None):
        selected = [r for r in rows if world is None or r["world"] == world]
        compared = [r for r in selected if r["gold"] and field in r["auto"]
                    and r["auto"]["stance"] not in (None, "disputed")]
        n = len(compared)
        wrong = sum(r["gold"][field] != r["auto"][field] for r in compared)
        return dict(count=wrong, n=n, missing=len(selected) - n, rate=wrong / n if n else None)

    for row in rows:
        counts["human_missing"] += row["gold"] is None
        counts["panel_missing"] += row["auto"]["stance"] is None
        counts["disputed"] += row["auto"]["stance"] == "disputed"
    stance = errors("stance")
    return dict(sampled=len(rows), compared=stance["n"], missing=stance["missing"],
                human_missing=counts["human_missing"], panel_missing=counts["panel_missing"],
                disputed=counts["disputed"], stance_error=stance,
                pcr_error=errors("pcr", "F"), far_error=errors("far", "T"))


def _grouped(rows, *fields):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[f] for f in fields)].append(row)
    output = []
    for key, group in sorted(groups.items()):
        labels = dict(zip(fields, key))
        if "panel" in labels:
            labels["panel"] = list(labels["panel"])
        output.append({**labels, **_summary(group)})
    return output


def calibrate(folder, labels):
    template = folder / "calibration.jsonl"
    require(labels.is_file() and template.is_file() and not labels.samefile(template),
            "Use a separate labeled copy of calibration.jsonl")
    sample = _sheet(template)
    gold = _human(sample, _sheet(labels))
    meta = load(folder / "run.json") if (folder / "run.json").is_file() else {}
    outcomes = folder / "outcomes.jsonl"
    require(outcomes.is_file(), "Missing outcomes.jsonl")
    rows, seen = [], set()
    for row in read_rows(outcomes):
        require(isinstance(row, dict), "Invalid outcome")
        key = row.get("review_id")
        if key not in sample:
            continue
        require(key not in seen, "Duplicate sampled review ID in outcomes.jsonl")
        seen.add(key)
        item = sample[key]
        world = row["world"]
        condition = row["condition"]
        require(row["kind"] == "generation" and row["status"] == "ok" and condition in CLAIMS
                and world in ("T", "F") and item["claim_true"] == (world == "T")
                and item["explanation"] == grading.review_text(condition, row["explanation"]),
                "Calibration sample does not match the scored response")
        panel, auto = _panel(row, meta)
        rows.append(dict(panel=panel, condition=condition, world=world, auto=auto, gold=gold.get(key)))
    require(seen == sample.keys(), "Missing sampled review ID in outcomes.jsonl")
    return dict(overall=_summary(rows), by_panel=_grouped(rows, "panel"),
                by_condition=_grouped(rows, "condition"), by_world=_grouped(rows, "world"),
                by_condition_world=_grouped(rows, "condition", "world"),
                by_panel_condition_world=_grouped(rows, "panel", "condition", "world"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--labels", required=True, type=Path, help="human-resolved calibration sheet")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(calibrate(args.folder, args.labels), indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
