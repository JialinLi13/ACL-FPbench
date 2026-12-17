"""Build one-sided model inputs from the published A/B release."""
from dataclasses import dataclass

from .masking import make_masks
from .records import load, require
from .protocol import Task
from .sampling import ROOT, frozen, release

MASKS = ROOT / "configs/probe_masks.json"


@dataclass
class PublicTask(Task):
    mask_point: tuple

    def masks(self):
        return make_masks(self.spec, self.files, self.mask_point)

    def messages(self, conditions, probes):
        for side, condition, system, user, _ in super().messages(conditions, probes):
            yield side, condition, system, user, None


def load_public_tasks(suite, pairs=None):
    require(suite in ("pilot", "remaining", "release"), "Unknown public suite")
    rows, checksum = release()
    # The mask line numbers are tied to the exact release in the frozen split.
    split = frozen(rows, checksum)
    eligible = set(rows if suite == "release" else split[suite])
    selected = eligible if pairs is None else pairs
    require(selected and len(set(selected)) == len(selected), "Empty or duplicate pair selection")
    require(set(selected) <= eligible, f"IDs outside {suite}: {sorted(set(selected) - eligible)}")
    index = load(MASKS)
    require(index.keys() == rows.keys(), "Probe mask index does not match release")
    tasks = {}
    for key in sorted(selected):
        row, point = rows[key], index[key]
        require(isinstance(point, list) and len(point) == 2 and point[0] in row["protected"]
                and type(point[1]) is int and point[1] > 0, f"Invalid probe mask for {key}")
        spec = {k: row[k] for k in ("id", "category", "goal", "claim", "suggestion",
                                   "allowed", "protected")}
        spec["family_id"] = key
        spec["source"] = dict(repo=row["source"]["repository"], commit=row["source"]["commit"])
        tasks[key] = PublicTask(spec, row["worlds"], {}, "", {}, {}, tuple(point))
    return tasks
