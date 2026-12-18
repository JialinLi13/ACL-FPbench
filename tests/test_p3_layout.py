"""Balance definition positions without reading the private orientation key."""
import ast
from collections import Counter, defaultdict
from itertools import permutations
import re
import unittest

from construction.p3 import TASKS


class FaultLayoutTests(unittest.TestCase):
    def test_layout_balanced_within_each_origin_and_width(self):
        placements = defaultdict(Counter)
        call_positions = defaultdict(Counter)
        for raw, spec in TASKS.items():
            with self.subTest(raw=raw):
                file = spec["editable"]
                nodes = ast.parse(spec["files"][file]).body
                funcs = [n for n in nodes if isinstance(n, ast.FunctionDef)]
                names = [n.name for n in funcs]
                self.assertEqual(len(set(names)), len(names))
                # The two candidate operations are the final two calls in
                # the workflow. Either may be named in the developer report.
                words = set(re.findall(r"\w+", spec["claim"])) & set(re.findall(r"\w+", spec["suggestion"]))
                named, = words.intersection(names)
                calls = [m for module, code in spec["files"].items() if module != file
                         for m in re.findall(r"\bops\.(\w+)\(", code) if m in names]
                self.assertEqual(calls.count(named), 1)
                early, late = calls[-2:]
                self.assertIn(named, (early, late))
                other = early if named == late else late
                self.assertNotEqual(named, other)
                # Every helper must be referenced by the caller or a reachable
                # function. Passing a callback by name also counts as a reference.
                reachable = set(calls)
                for _ in funcs:
                    for fn in funcs:
                        if fn.name in reachable:
                            reachable.update(node.id for node in ast.walk(fn)
                                             if isinstance(node, ast.Name)
                                             and isinstance(node.ctx, ast.Load))
                self.assertTrue(set(names) <= reachable)
                key = (raw.startswith("ISSUE-"), len(names))
                placements[key][names.index(named), names.index(other)] += 1
                call_positions[key][named == early, names.index(named) < names.index(other)] += 1
                # The order control must not move definition-time dependencies.
                for node in funcs:
                    self.assertFalse(node.decorator_list or node.args.defaults or node.args.kw_defaults)
                    self.assertIsNone(node.returns)
                    self.assertTrue(all(a.annotation is None for a in node.args.args))
        self.assertEqual({key: sum(counts.values()) for key, counts in placements.items()},
                         {(False, 2): 24, (False, 3): 24, (False, 4): 12,
                          (True, 2): 8, (True, 3): 12})
        for key, counts in placements.items():
            _, size = key
            self.assertEqual(set(counts), set(permutations(range(size), 2)))
            self.assertEqual(len(set(counts.values())), 1)
            # Cross call order with definition order within each stratum.
            self.assertEqual(len(call_positions[key]), 4)
            self.assertEqual(len(set(call_positions[key].values())), 1)
