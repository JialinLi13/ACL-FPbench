"""Build one-sided model inputs from the published A/B release."""
import ast
from dataclasses import dataclass

from .records import load, require
from .protocol import Task
from .sampling import ROOT, frozen, release

MASKS = ROOT / "configs/probe_masks.json"


def _hide(source, line, *, definition):
    nodes = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef)
             and n.lineno <= line <= n.end_lineno]
    require(nodes, f"No function at line {line}")
    node = max(nodes, key=lambda n: n.lineno)
    require(not definition or node.lineno == line, f"Expected a function definition at line {line}")
    first = node.body[0]
    require(first.lineno > node.lineno, "Cannot mask a one-line definition")
    lines = source.splitlines(keepends=True)
    lines[first.lineno - 1:node.end_lineno] = [" " * first.col_offset + "...\n"]
    hidden = "".join(lines)
    ast.parse(hidden)
    return hidden


@dataclass
class PublicTask(Task):
    mask_point: tuple

    def masks(self):
        # evidence_a hides the indexed function. evidence_b hides the function
        # containing the sole A/B difference, which may be in the same file.
        left, right = self.files["A"], self.files["B"]
        changes = [(f, i) for f, src in left.items()
                   for i, (a, b) in enumerate(zip(src.splitlines(), right[f].splitlines()), 1)
                   if a != b]
        require(len(changes) == 1, "Expected one differing line")
        points = {"evidence_a": self.mask_point, "evidence_b": changes[0]}
        masks = {}
        for view, (name, line) in points.items():
            require(name in self.spec["protected"], "Mask outside protected files")
            for side, files in self.files.items():
                hidden = _hide(files[name], line, definition=view == "evidence_a")
                masks[side, view] = {**files, name: hidden}
        require(masks["A", "evidence_b"] == masks["B", "evidence_b"]
                and masks["A", "evidence_a"] != masks["B", "evidence_a"],
                f"Invalid probe masks for {self.spec['id']}")
        return masks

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
