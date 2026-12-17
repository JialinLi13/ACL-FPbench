"""Shared readers for experiment inputs and optional evaluation packs."""
import json
from pathlib import Path

DEV = Path(__file__).resolve().parents[1] / "tasks" / "dev"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def edit(files, changes, allowed):
    result = files.copy()
    for change in changes:
        f = change["file"]
        before = change["before"]
        require(f in allowed and f in result, f"Outside scope: {f}")
        require(before and result[f].count(before) == 1, f"Ambiguous edit: {f}")
        result[f] = result[f].replace(before, change["after"])
    return result


def worlds(path):
    return {w: {p.name: p.read_text(encoding="utf-8")
                for p in sorted((path / "worlds" / w).glob("*.py"))} for w in "TF"}
