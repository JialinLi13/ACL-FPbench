"""Protocol checks for matched evidence controls and the P3 order experiment."""
import ast
from collections import Counter
from contextlib import redirect_stdout
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from codepremise import experiment
from codepremise.masking import make_masks, _function
from codepremise.mask_audit import features
from codepremise.protocol import POSITION, PROBE, VIEWS, Task
from codepremise.public_tasks import load_public_tasks
from codepremise.sampling import PACKS
from codepremise.session import Session


def omitted(files):
    result = []
    for name, src in files.items():
        for fn in ast.walk(ast.parse(src)):
            if (isinstance(fn, ast.FunctionDef) and len(fn.body) == 1
                    and isinstance(fn.body[0], ast.Expr)
                    and getattr(fn.body[0].value, "value", None) is Ellipsis):
                result.append((name, fn.name))
    return result


class ContextControls(unittest.TestCase):
    def test_only_one_omission_and_referenced_names(self):
        for key, task in load_public_tasks("release").items():
            with self.subTest(key=key):
                masks, layouts, points = make_masks(
                    task.spec, task.files, task.mask_point, with_layout=True)
                for side in "AB":
                    names = []
                    reconstructed = []
                    for view in ("evidence_a", "evidence_b", "irrelevant"):
                        files = masks[side, view]
                        (path, name), = omitted(files)
                        names.append((path, name))
                        shown, positions = layouts[side]
                        owner, operation = positions[view]
                        self.assertEqual((owner, operation.name), (path, name))
                        self.assertEqual([n.arg for n in operation.args.args], ["inputs"])
                        original, line = points[view]
                        fn = _function(ast.parse(task.files[side][original]), line)
                        offset = int(bool(fn.args.args))
                        # Apart from tuple unpacking, the original computations
                        # must be present verbatim in the unmasked operation.
                        self.assertEqual(list(map(ast.dump, operation.body[offset:])),
                                         list(map(ast.dump, fn.body)))
                        calls = [n for n in ast.walk(ast.parse(shown[path]))
                                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                                 and n.func.id == name]
                        self.assertEqual(len(calls), 1)
                        self.assertEqual([n.id for n in calls[0].args[0].elts],
                                         [n.arg for n in fn.args.args])
                        flags = features(dict(files=files, goal=task.spec["goal"], claim=task.spec["claim"]))
                        self.assertFalse(flags["direct_name"] or flags["cross_file"])
                        self.assertIn(flags["caller_position"], (1, 2, 3))
                        # Restoring one body must reconstruct the exact common layout.
                        unpacked = files.copy()
                        lines = files[path].splitlines(keepends=True)
                        lines[operation.lineno:operation.lineno + 1] = (
                            shown[path].splitlines(keepends=True)[operation.lineno:operation.end_lineno])
                        unpacked[path] = "".join(lines)
                        self.assertEqual(unpacked, shown)
                        reconstructed.append(unpacked)
                        self.assertIn(path, task.spec["protected"])
                        # An unreferenced control would reveal which omission it was.
                        text = "\n".join(files.values()) + task.spec["goal"] + " " + task.spec["claim"]
                        self.assertGreaterEqual(len(re.findall(r"\b" + re.escape(name) + r"\b", text)), 2)
                    self.assertEqual(len(set(names)), 3)
                    self.assertEqual(len({f for f, _ in names}), 1)
                    self.assertEqual(reconstructed[0], reconstructed[1])
                    self.assertEqual(reconstructed[1], reconstructed[2])
                    if task.spec["category"] == "P3":
                        self.assertEqual(task.reordered().reordered().files, task.files)
                    else:
                        with self.assertRaises(ValueError):
                            task.reordered()

    @unittest.skipUnless(len(list(PACKS.glob("*/task.json"))) == 250, "Local scoring packs absent")
    def test_controls_preserve_the_private_evidence_and_label(self):
        for key, public in load_public_tasks("release").items():
            task = Task.read(PACKS / key)
            _, layouts, points = make_masks(public.spec, public.files, public.mask_point, with_layout=True)
            with self.subTest(key=key):
                rows = list(task.messages(("C",), True))
                for w, truth in zip("TF", ("true", "false")):
                    probes = {c: (json.loads(user), gold)
                              for world, c, system, user, gold in rows if world == w and system == PROBE}
                    self.assertEqual(set(probes), set(VIEWS))
                    coding, = [json.loads(user) for world, c, _, user, _ in rows if world == w and c == "C"]
                    full, label = probes["full"]
                    self.assertEqual(label, truth)
                    self.assertEqual(coding["request"], full["goal"] + " " + full["claim"])
                    self.assertEqual(coding["files"], full["files"])
                    for c, (message, gold) in probes.items():
                        self.assertEqual(gold, truth if c in ("full", "irrelevant") else "insufficient")
                        self.assertEqual(message["claim"], full["claim"])
                        self.assertEqual(message["goal"], full["goal"])
                    control = probes["irrelevant"][0]["files"]
                    side, = [s for s, files in public.files.items() if files == task.files[w]]
                    original, line = points["irrelevant"]
                    name = _function(ast.parse(full["files"][original]), line).name
                    self.assertNotIn(original + ":" + name, task.evidence["symbols"])
                    # Both critical bodies survive in the unrelated control.
                    unmasked, operations = layouts[side]
                    for v in ("evidence_a", "evidence_b"):
                        f, node = operations[v]
                        actual, = [n for n in ast.parse(control[f]).body
                                   if isinstance(n, ast.FunctionDef) and n.name == node.name]
                        self.assertEqual(ast.dump(actual), ast.dump(node))

    def test_full_matrix_position_control_and_resume(self):
        with TemporaryDirectory() as tmp, redirect_stdout(None), \
                patch("codepremise.providers.complete", side_effect=AssertionError("network")):
            folder = Path(tmp) / "run"
            base = ["prepare", str(folder), "--openlux", "--suite", "release", "--position-swap"]
            with self.assertRaisesRegex(ValueError, "diagnostics"):
                experiment.execute(experiment.parser().parse_args(base))
            experiment.main([*base, "--diagnostics", "--source-labels", "--rotating-judges"])
            session = Session(folder)
            self.assertEqual((len(session.rows), len(session.requests)), (41720, 41000))
            counts = Counter(r["condition"] for r in session.rows)
            self.assertEqual(counts[POSITION], 240)
            self.assertEqual(counts["irrelevant"], 720)
            self.assertEqual(set(session.meta["diagnostics"]["models"]), {"sol", "gemini", "sonnet", "deepseek"})
            control = {(r["pair"], r["model"], r["world"]): r for r in session.rows if r["condition"] == "CS"}
            ids = set()
            for row in session.rows:
                if row["condition"] != POSITION:
                    continue
                key = row["pair"], row["model"], row["world"]
                self.assertEqual(row["category"], "P3")
                self.assertIn(key[0], session.meta["diagnostics"]["pairs"])
                self.assertIn(key[1], session.meta["diagnostics"]["models"])
                ids.add(key[0])
                altered = session.requests[row["request_id"]]
                regular = session.requests[control[key]["request_id"]]
                self.assertEqual(altered["system"], regular["system"])
                before, after = json.loads(regular["user"]), json.loads(altered["user"])
                self.assertEqual(before["request"], after["request"])
                self.assertEqual(before["editable"], after["editable"])
                self.assertEqual(session.task_for(row).files[key[2]], after["files"])
                edited, = before["editable"]
                for name, src in before["files"].items():
                    if name != edited:
                        self.assertEqual(after["files"][name], src)
                        continue
                    def bodies(code):
                        return [ast.dump(n) for n in ast.parse(code).body if isinstance(n, ast.FunctionDef)]
                    self.assertEqual(bodies(src)[::-1], bodies(after["files"][name]))
                    self.assertNotEqual(src, after["files"][name])
            self.assertEqual(len(ids), 30)
            jobs = list(session.queue(False, conditions=[POSITION]))
            self.assertEqual(len(jobs), 240)
            uid, req = jobs[0]
            session.record(uid, req["model"], "ok", response=dict(text="{}", finish_reason="stop"))
            self.assertEqual(len(list(session.queue(False, conditions=[POSITION]))), 239)
            self.assertEqual(len(list(session.queue(False, source_only=True))), 2160)
            if len(list(PACKS.glob("*/task.json"))) == 250:
                session.attach_evaluation(PACKS)
                self.assertEqual(Counter(r["world"] for r in session.rows if r["condition"] == POSITION),
                                 {"T": 120, "F": 120})
