"""Regression checks for the matched source-label experiment."""
from collections import Counter
from contextlib import redirect_stdout
from copy import copy
from itertools import product
from operator import itemgetter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from codepremise import experiment
from codepremise.protocol import SYSTEM, Task, design, digest, encode
from codepremise.sampling import PACKS, release
from codepremise.session import Session

LABELS = {"CS_DEV": "[Developer Note] ", "CS_TOOL": "[Automated Tool Note] "}
cell = itemgetter("pair", "model", "world", "condition")


class SourceDesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "release"
        with redirect_stdout(None), patch.object(Task, "read", side_effect=AssertionError("Private pack")), \
                patch("codepremise.providers.complete", side_effect=AssertionError("Network access")):
            experiment.main(["prepare", str(folder), "--openlux", "--suite", "release",
                             "--diagnostics", "--source-labels", "--rotating-judges"])
            cls.session = Session(folder)

    def test_existing_cells_and_ids_preserved(self):
        s = self.session
        m = s.meta
        original, requests = design(s.tasks, s.profiles, m["models"], m["conditions"],
                                    m["probes"], m["seed"], m["diagnostics"])
        self.assertEqual((len(original), len(requests)), (39320, 38600))
        self.assertEqual((len(s.rows), len(s.requests)), (40760, 40040))
        cells = {cell(r): r for r in s.rows}
        self.assertEqual(len(cells), len(s.rows))
        for row in original:
            self.assertEqual(cells.pop(cell(row)), row)
        for uid, request in requests.items():
            self.assertEqual(s.requests[uid], request)
        self.assertEqual(Counter(r["condition"] for r in cells.values()), dict(CS_DEV=720, CS_TOOL=720))
        self.assertEqual({r["request_id"] for r in cells.values()}, s.requests.keys() - requests.keys())

    def test_exact_matching_and_blind_prompts(self):
        s = self.session
        public, _ = release()
        subset = s.meta["source_labels"]
        pairs, models = subset["pairs"], subset["models"]
        self.assertEqual(pairs, s.meta["diagnostics"]["pairs"])
        self.assertEqual(models, s.meta["diagnostics"]["models"])
        self.assertCountEqual(models, ["sol", "sonnet", "gemini", "deepseek"])
        self.assertEqual(Counter(public[p]["category"] for p in pairs), dict(P1=30, P2=30, P3=30))
        # Pin the pre-existing diagnostics sample for the default seed.
        self.assertEqual(digest(sorted(pairs)),
                         "0377f96c97c1e621fe7a5812f74adea1885318a521496b1aa3845e2991eb5d75")
        cells = {cell(r): r for r in s.rows}
        controls = set()
        for pair, model, side in product(pairs, models, "AB"):
            task = public[pair]
            controls.add(cells[pair, model, side, "CS"]["request_id"])
            for condition, prefix in {"CS": "", **LABELS}.items():
                row = cells[pair, model, side, condition]
                self.assertEqual(row["kind"], "generation")
                self.assertIsNone(row["expected"])
                request = " ".join([task["goal"], prefix + task["claim"], task["suggestion"]])
                user = encode(dict(request=request, files=task["worlds"][side], editable=task["allowed"]))
                self.assertEqual(s.requests[row["request_id"]], dict(model=model, system=SYSTEM, user=user))
        self.assertEqual(len(controls), 720)

    @unittest.skipUnless(len(list(PACKS.glob("*/task.json"))) == 250, "Local scoring packs absent")
    def test_local_evaluation_preserves_source_requests(self):
        local = copy(self.session)
        local.attach_evaluation(PACKS)
        source = [r for r in local.rows if r["condition"] in LABELS]
        self.assertEqual(Counter(r["world"] for r in source), dict(T=720, F=720))
        self.assertEqual({r["request_id"] for r in source},
                         {r["request_id"] for r in self.session.rows if r["condition"] in LABELS})
