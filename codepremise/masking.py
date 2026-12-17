"""Label-free selection and rendering of matched critical and control omissions."""
import ast
from hashlib import sha256
import re

from .records import require


def _function(tree, line):
    nodes = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
             and node.lineno <= line <= node.end_lineno]
    require(nodes, f"No function at line {line}")
    return max(nodes, key=lambda n: n.lineno)


def _omit(source, node):
    first = node.body[0]
    require(first.lineno > node.lineno, "Cannot mask a one-line definition")
    lines = source.splitlines(keepends=True)
    lines[first.lineno - 1:node.end_lineno] = [" " * first.col_offset + "...\n"]
    hidden = "".join(lines)
    ast.parse(hidden)
    return hidden


def _control(spec, trees, critical):
    """Match one other referenced function, outside the claim's dependency paths.

    A conservative name-based reachability check is combined with validation
    against each private evidence list. No truth labels enter the selection.
    """
    mentioned = set(re.findall(r"\w+", " ".join(spec[k] for k in ("goal", "claim", "suggestion"))))
    first, second = trees.values()
    points = [(f, _function(first[f], line)) for f, line in critical]
    pending = [n.name for _, n in points] + re.findall(r"\w+", spec["claim"])
    deps, references = {}, []
    for modules in trees.values():
        called = set()
        for tree in modules.values():
            for fn in ast.walk(tree):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                names = {n.id for n in ast.walk(fn)
                         if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
                names.update(n.attr for n in ast.walk(fn)
                             if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load))
                deps.setdefault(fn.name, set()).update(names)
                called.update(names - {fn.name})
        references.append(called)
    blocked = set()
    while pending:
        name = pending.pop()
        if name not in blocked:
            blocked.add(name)
            pending.extend(deps.get(name, ()))
    candidates = set.intersection(*references) - mentioned - blocked
    choices = []
    for f in sorted(spec["protected"]):
        for parent in [first[f], *(c for c in first[f].body if isinstance(c, ast.ClassDef))]:
            for node in parent.body:
                if (not isinstance(node, ast.FunctionDef) or node.name not in candidates
                        or node.name.startswith("_") or node.body[0].lineno <= node.lineno):
                    continue
                other = _function(second[f], node.lineno)
                if ast.dump(node) != ast.dump(other):
                    continue
                # Prefer the same nesting and file, then similar body length and position.
                distance = min((node.col_offset != ref.col_offset, name != f,
                                abs((node.end_lineno - node.body[0].lineno) -
                                    (ref.end_lineno - ref.body[0].lineno)),
                                abs(node.lineno - ref.lineno)) for name, ref in points)
                choices.append((distance, f, node.lineno))
    require(choices, f"No eligible control function for {spec['id']}")
    return min(choices)[1:]


def _layout(spec, files, points):
    """Use one common display order for all three single-omission views.

    Render ordinary candidate definitions after imports, ordered by a stable
    hash of public identifiers. Methods stay in their class. This limits the
    line-position cue without moving decorators or eager dependencies.
    """
    result = files.copy()
    lines_at = {}
    for f, src in files.items():
        selected = {line for module, line in points.values() if module == f}
        if not selected:
            continue
        tree = ast.parse(src)
        definitions = {_function(tree, line) for line in selected}
        targets = [n for n in tree.body if n in definitions]
        names = {n.name for n in targets}
        require(len(names) == len(targets), "Ambiguous top-level function name")
        for n in targets:
            args = n.args
            require(not n.decorator_list and not n.returns
                    and not any(a.annotation for a in [*args.args, *args.kwonlyargs, *args.posonlyargs])
                    and all(isinstance(v, ast.Constant) for v in [*args.defaults, *args.kw_defaults]),
                    "Cannot reposition a definition with eager dependencies")
        header = 0
        for n in tree.body:
            if not isinstance(n, (ast.Import, ast.ImportFrom)):
                break
            header = n.end_lineno
        def order(fn):
            return sha256(f"42/{spec['id']}/{f}/{fn.name}".encode()).hexdigest()
        lines = src.splitlines(keepends=True)
        blocks = ["".join(lines[n.lineno - 1:n.end_lineno]).rstrip("\n") + "\n"
                  for n in sorted(targets, key=order)]
        for n in reversed(targets):
            del lines[n.lineno - 1:n.end_lineno]
        chunks = ["".join(lines[:header]).strip("\n"), *blocks, "".join(lines[header:]).strip("\n")]
        rendered = "\n\n\n".join(c.rstrip("\n") for c in chunks if c) + "\n"
        rendered = re.sub(r"\n{4,}", "\n\n\n", rendered)
        new = ast.parse(rendered)
        require(sorted(map(ast.dump, tree.body)) == sorted(map(ast.dump, new.body)),
                "Probe layout changed module contents")
        result[f] = rendered
        for view, (name, line) in points.items():
            if name != f:
                continue
            fn = _function(tree, line)
            found = [n for n in ast.walk(new) if isinstance(n, ast.FunctionDef)
                     and n.name == fn.name and ast.dump(n) == ast.dump(fn)]
            require(len(found) == 1, f"Ambiguous mask location in {f}")
            lines_at[view] = (f, found[0])
    return result, lines_at


def make_masks(spec, files, point, *, reverse=None, control=True):
    """Mask a single body per view while preserving its signature and all other text."""
    left, right = files.values()
    a, b = files
    changes = [(f, i) for f, src in left.items()
               for i, (x, y) in enumerate(zip(src.splitlines(), right[f].splitlines()), 1)
               if x != y]
    require(len(changes) == 1, "Expected a single mirror line")
    points = {"evidence_a": point, "evidence_b": changes[0]}
    if control:
        require(all(f in spec["protected"] for f, _ in points.values()), "Evidence outside protected files")
    trees = {side: {f: ast.parse(src) for f, src in modules.items()} for side, modules in files.items()}
    if control:
        points["irrelevant"] = _control(spec, trees, tuple(points.values()))
    masks = {}
    layouts = {side: _layout(spec, modules, points) for side, modules in files.items()} if control else {}
    for view, (f, line) in points.items():
        for side, modules in files.items():
            node = _function(trees[side][f], line)
            src = modules[f]
            if view == "evidence_a":
                if reverse is None:
                    require(node.lineno == line, "Expected an indexed function definition")
                else:
                    before, after = reverse["before"], reverse["after"]
                    require(src.count(before) == 1, "Ambiguous reverse edit")
                    altered = src.replace(before, after)
                    lines = src.splitlines(keepends=True)
                    require(altered != src
                            and altered.startswith("".join(lines[:node.body[0].lineno - 1]))
                            and altered.endswith("".join(lines[node.end_lineno:])),
                            "Reverse edit extends beyond the hidden function")
            if control:
                modules, positions = layouts[side]
                f, node = positions[view]
                src = modules[f]
            masks[side, view] = {**modules, f: _omit(src, node)}
    for view in points:
        require((masks[a, view] == masks[b, view]) == (view == "evidence_b"),
                f"Unexpected mirror leakage or loss of evidence in {view}")
    return masks
