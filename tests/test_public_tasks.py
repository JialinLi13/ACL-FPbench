"""Check the public release and optional equivalence to local scoring packs."""
from collections import Counter
import json
import unittest
from unittest.mock import patch

from codepremise.protocol import FIELDS, VIEWS, Task, design, digest
from codepremise.public_tasks import load_public_tasks
from codepremise.sampling import PACKS, release


class PublicTaskTests(unittest.TestCase):
    def test_split_and_selection(self):
        pilot = load_public_tasks("pilot")
        rest = load_public_tasks("remaining")
        self.assertEqual((len(pilot), len(rest)), (30, 220))
        self.assertFalse(pilot.keys() & rest.keys())
        self.assertEqual(pilot.keys() | rest.keys(), release()[0].keys())
        key = next(iter(pilot))
        self.assertEqual(load_public_tasks("pilot", [key]), {key: pilot[key]})
        for suite, pairs in (("remaining", [key]), ("pilot", []), ("release", [key, key])):
            with self.assertRaises(ValueError):
                load_public_tasks(suite, pairs)

    @patch.object(Task, "read", side_effect=AssertionError("Private pack access"))
    def test_blind_pilot_design(self, _):
        tasks = load_public_tasks("pilot")
        rows, requests = design(tasks, {"mock": {}}, ["mock"], FIELDS, True, 42)
        self.assertEqual((len(rows), len(requests)), (600, 540))
        self.assertEqual({row["world"] for row in rows}, {"A", "B"})
        for row in rows:
            self.assertIsNone(row.get("expected"))
            probe = row["condition"] in VIEWS
            self.assertEqual(row["kind"], "probe" if probe else "generation")
            body = json.loads(requests[row["request_id"]]["user"])
            self.assertEqual(set(body), {"goal", "claim", "files"} if probe
                             else {"request", "editable", "files"})
            if row["condition"] == "prompt_only":
                self.assertEqual(body["files"], {})
            if not probe or row["condition"] == "full":
                self.assertEqual(body["files"], tasks[row["pair"]].files[row["world"]])

    def test_all_mask_locations(self):
        for key, task in load_public_tasks("release").items():
            with self.subTest(pair=key):
                masks = task.masks()
                for view in ("evidence_a", "evidence_b", "irrelevant"):
                    self.assertEqual(masks["A", view] == masks["B", view], view == "evidence_b")
                    for side, files in task.files.items():
                        shown = masks[side, view]
                        self.assertEqual(files.keys(), shown.keys())
                        for name in task.spec["allowed"]:
                            self.assertEqual(files[name], shown[name])
                        hidden, = [f for f in files if "...\n" in shown[f]]
                        self.assertIn(hidden, task.spec["protected"])

    @unittest.skipUnless(len(list(PACKS.glob("*/task.json"))) == 250, "Local scoring packs absent")
    def test_inputs_match_local_protocol(self):
        def fingerprints(task):
            return Counter(digest((condition, system, user))
                           for _, condition, system, user, _ in task.messages(FIELDS, True))

        for key, task in load_public_tasks("release").items():
            with self.subTest(pair=key):
                self.assertEqual(fingerprints(task), fingerprints(Task.read(PACKS / key)))
