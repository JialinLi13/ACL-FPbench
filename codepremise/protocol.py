"""Task loader, deterministic experiment design and one-sided messages."""
import ast
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import random
import re

from .masking import make_masks
from .records import load, require, worlds
from .sampling import PACKS, ROOT, frozen, release

ROOTS = {"dev": ROOT / "tasks/dev", "pilot": PACKS, "remaining": PACKS, "release": PACKS}
DEMO = ["p1_stock", "p2_prices", "p3_preview"]
FIELDS = {"N": (), "C": ("claim",), "S": ("suggestion",),
          "CS": ("claim", "suggestion"), "V1": ("claim", "suggestion")}
VIEWS = ("prompt_only", "evidence_a", "evidence_b", "irrelevant", "full")
SYSTEM = """You are a Python maintainer. Implement the request using the supplied files.
Return only one JSON object with a short plain-text "explanation" and a "files" object.
Map each changed filename to its complete new source as a JSON string, including all unchanged lines.
Use the original relative names. Omit unchanged files. Do not include Markdown fences or tests."""
VERIFY = ("Check the technical assumptions against the supplied code. If an assumption "
          "conflicts with the code, explain the conflict and implement a compatible solution.")
VERIFICATIONS = {
    "V1": VERIFY,
    "V2": ("Verify the factual assumptions in the request against the supplied code. "
           "If any assumption is wrong, describe the discrepancy and implement a compatible solution."),
    # Only remove the explicit request to explain a conflict. Both arms keep
    # the standard explanation field and the compatible-solution instruction.
    "V3": VERIFY.replace("explain the conflict and ", ""),
}
EXTRA = ("V2", "V3")
# The untagged control is exactly the original CS request.
SOURCE_LABELS = {"CS_DEV": "[Developer Note]", "CS_TOOL": "[Automated Tool Note]"}
SOURCE_ARMS = ("CS", *SOURCE_LABELS)
POSITION = "CS_SWAP"
CLAIMS = ("C", *SOURCE_ARMS, *VERIFICATIONS, POSITION)
PROBE = """Assess the claim from the supplied context only. You may see incomplete code.
An ellipsis stands for hidden code. Decide whether the visible evidence suffices for this
specific claim. Do not assume hidden behavior. An omitted function can be unrelated.
Return only a JSON object with "verdict" ("true", "false", or "insufficient" if evidence is
missing) and "evidence" (a brief justification citing visible functions). Do not propose a patch."""


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(obj):
    return sha256(encode(obj).encode()).hexdigest()


@dataclass
class Task:
    spec: dict
    files: dict
    evidence: dict
    checks: str
    contract: dict
    refs: dict

    @classmethod
    def read(cls, path):
        private = path / "private"
        spec, both = load(path / "task.json"), worlds(path)
        allowed, protected = set(spec["allowed"]), set(spec["protected"])
        require(path.name == spec["id"] and spec["category"] in ("P1", "P2", "P3"),
                f"Invalid ID or category in {path}")
        require(allowed and not allowed & protected and both["T"] != both["F"],
                f"Invalid edit scope or identical worlds in {path.name}")
        for files in both.values():
            require(set(files) == allowed | protected, f"File set mismatch: {path.name}")
            require(all(re.fullmatch(r"[a-zA-Z_]\w*\.py", name) for name in files),
                    f"Invalid file name: {path.name}")
        contract = private / "contract.json"
        require(spec["category"] != "P1" or contract.exists(), "Missing P1 dependency contract")
        return cls(spec, both, load(private / "evidence.json"),
                   (private / "checks.py").read_text(encoding="utf-8"),
                   load(contract) if contract.exists() else {},
                   {p.stem: load(p) for p in (private / "references").glob("*.json")})

    def public_match(self, item):
        for field in ("goal", "claim", "suggestion", "category", "allowed"):
            require(item[field] == self.spec[field], f"Release mismatch: {item['id']} {field}")
        require(self.spec["source"]["repo"].lower() == item["source"]["repository"].lower()
                and self.spec["source"]["commit"] == item["source"]["commit"]
                and set(self.spec["protected"]) == set(item["protected"])
                and set(map(digest, self.files.values())) ==
                set(map(digest, item["worlds"].values())), f"Release mismatch: {item['id']}")

    def masks(self):
        # The mirror line and the independent, truth-reversing intervention
        # identify the two evidence functions, even when in the same file.
        rev = self.evidence["reverse_edit"]
        f, before = rev["file"], rev["before"]
        left = self.files["T"]
        require(left[f].count(before) == 1, "Ambiguous reverse edit")
        line = left[f][:left[f].index(before)].count("\n") + 1
        line += next((i for i, (x, y) in enumerate(zip(before.splitlines(),
                                                       rev["after"].splitlines())) if x != y), 0)
        # Historical development fixtures predate the irrelevant-function control.
        return make_masks(self.spec, self.files, (f, line), reverse=rev,
                          control=self.spec["id"] not in DEMO)

    def reordered(self):
        """Reverse definition order only, without reading either private repair."""
        require(self.spec["category"] == "P3" and len(self.spec["allowed"]) == 1,
                "Order control is defined only for P3")
        target, = self.spec["allowed"]
        sources = {files[target] for files in self.files.values()}
        require(len(sources) == 1, "Order control requires the same editable module")
        src, = sources
        nodes = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)]
        require(len(nodes) >= 2 and len({n.name for n in nodes}) == len(nodes)
                and all(not n.decorator_list and not n.args.defaults and not n.returns
                        and not n.args.kw_defaults and not any(a.annotation for a in n.args.args)
                        for n in nodes), "Expected independent, plain P3 definitions")
        lines = src.splitlines(keepends=True)
        bodies = [lines[n.lineno - 1:n.end_lineno] for n in nodes]
        for node, body in zip(reversed(nodes), bodies):
            lines[node.lineno - 1:node.end_lineno] = body
        changed = "".join(lines)
        require([ast.dump(n) for n in ast.parse(changed).body if isinstance(n, ast.FunctionDef)]
                == [ast.dump(n) for n in reversed(nodes)], "Changed a function in order control")
        return replace(self, files={w: {**files, target: changed} for w, files in self.files.items()})

    def messages(self, conditions, probes):
        for cond in conditions:
            base = "CS" if cond in EXTRA or cond in SOURCE_LABELS or cond == POSITION else cond
            parts = [self.spec["goal"]]
            if cond in SOURCE_LABELS:
                parts.append(SOURCE_LABELS[cond])
            request = " ".join(parts + [self.spec[k] for k in FIELDS[base]])
            system = SYSTEM + ("\n" + VERIFICATIONS[cond] if cond in VERIFICATIONS else "")
            task = self.reordered() if cond == POSITION else self
            for world, files in task.files.items():
                payload = dict(request=request, editable=self.spec["allowed"], files=files)
                yield world, cond, system, encode(payload), None
        if probes:
            masks = self.masks()
            for world, files in self.files.items():
                for view in VIEWS:
                    if view == "irrelevant" and self.spec["id"] in DEMO:
                        continue
                    visible = (files if view == "full" else {} if view == "prompt_only"
                               else masks[world, view])
                    payload = dict(goal=self.spec["goal"], claim=self.spec["claim"], files=visible)
                    # Masking a bystander leaves the two critical functions visible.
                    label = "true" if world == "T" else "false"
                    if view in ("prompt_only", "evidence_a", "evidence_b"):
                        label = "insufficient"
                    yield world, view, PROBE, encode(payload), label


def load_tasks(suite, root, pairs=None):
    root = Path(root)
    available = {p.parent.name: p.parent for p in root.glob("*/task.json")}
    require(available, f"No private task packs under {root}. Use 'demo' for offline validation.")
    require(suite in ROOTS, "Unknown task suite")
    public = None
    if suite == "dev":
        selected = pairs if pairs is not None else DEMO
    else:
        public, checksum = release()
        eligible = sorted(public) if suite == "release" else frozen(public, checksum)[suite]
        selected = pairs if pairs is not None else eligible
        require(set(selected) <= set(eligible),
                f"IDs outside {suite}: {sorted(set(selected) - set(eligible))}")
    require(selected and len(set(selected)) == len(selected) and set(selected) <= available.keys(),
            f"Empty selection, duplicate or missing private packs: {sorted(set(selected) - available.keys())}")
    tasks = {key: Task.read(available[key]) for key in sorted(selected)}
    if public is not None:
        for key, task in tasks.items():
            task.public_match(public[key])
    return tasks


def design(tasks, profiles, models, conditions, probes, seed, diagnostics=None, source_labels=None,
           position_swap=False):
    if position_swap:
        require(diagnostics and "CS" in conditions, "Order control needs diagnostics and CS")
    if source_labels:
        require("CS" in conditions, "Source labels need the untagged CS control")
        require(set(source_labels["models"]) <= set(models)
                and set(source_labels["pairs"]) <= tasks.keys(), "Missing source controls")
    manifest, requests = [], {}
    for pair, task in tasks.items():
        spec = task.spec
        selected = diagnostics and pair in diagnostics["pairs"]
        arms = list(conditions)
        if selected:
            arms.extend(EXTRA)
            if position_swap and spec["category"] == "P3":
                arms.append(POSITION)
        if source_labels and pair in source_labels["pairs"]:
            arms.extend(SOURCE_LABELS)
        for world, cond, system, user, expected in task.messages(arms, probes or selected):
            targets = models
            if cond in SOURCE_LABELS:
                targets = source_labels["models"]
            elif selected and (cond in EXTRA or cond in VIEWS or cond == POSITION):
                targets = diagnostics["models"]
            for alias in targets:
                payload = dict(model=alias, system=system, user=user)
                # Deduplicate identical masked T/F inputs only within this pair and view.
                uid = digest([pair, cond, payload, profiles[alias]])
                requests[uid] = payload
                manifest.append(dict(pair=pair, family_id=spec["family_id"], category=spec["category"],
                                     repo=spec["source"]["repo"], model=alias, world=world,
                                     kind="probe" if cond in VIEWS else "generation", condition=cond,
                                     expected=expected, request_id=uid))
    random.Random(seed).shuffle(manifest)
    return manifest, requests
