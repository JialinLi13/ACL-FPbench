"""Label-free selection and rendering of matched critical and control omissions."""
import ast
from hashlib import sha256
import re
import textwrap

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


def _exports(tree):
    """Top-level definitions that we must preserve under their original import path."""
    for item in tree.body:
        if isinstance(item, (ast.FunctionDef, ast.ClassDef)):
            yield item.name
        elif isinstance(item, ast.Assign):
            for target in item.targets:
                require(isinstance(target, ast.Name), "Unsupported module binding")
                yield target.id
        else:
            require(isinstance(item, (ast.Import, ast.ImportFrom)), "Eager module code")


def _combine(files, modules, owner):
    """Present the protected code together, retaining its public import paths.

    Only the three masked views use this layout. The original editable file is
    never rewritten. In this corpus the two read-only modules, when combined,
    have a single one-way import, no module initializers and no wildcard imports.
    """
    if len(modules) == 1:
        return files
    other, = modules - {owner}
    trees = {p: ast.parse(files[p]) for p in modules}
    exports = {p: set(_exports(tree)) for p, tree in trees.items()}
    conflicts = exports[owner] & exports[other]
    # Two distinct notation functions in the meter task. Rename the private
    # policy definition locally and export it under its original spelling.
    require(conflicts <= {"notation"}, "Conflicting module bindings")
    require("policy_notation" not in "".join(files.values()), "Reserved policy name")
    imports, parts, links = [], {}, []
    for p in sorted(modules):
        lines = files[p].splitlines(keepends=True)
        for node in trees[p].body:
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(node, ast.ImportFrom) and node.module + ".py" in modules:
                dependency = node.module + ".py"
                require(all(not a.asname and a.name in exports[dependency] - conflicts
                            for a in node.names), "Cannot inline this import")
                links.append((dependency, p))
            else:
                imports.append("".join(lines[node.lineno - 1:node.end_lineno]).strip())
            lines[node.lineno - 1:node.end_lineno] = [""] * (node.end_lineno + 1 - node.lineno)
        body = "".join(lines).strip("\n")
        if p == other and conflicts:
            body = re.sub(r"\bnotation\b", "policy_notation", body)
        parts[p] = body
    require(len(links) == 1 and set(links[0]) == modules, "Expected one local import")
    merged = "\n\n\n".join(["\n".join(dict.fromkeys(imports)), *(parts[p] for p in links[0])])
    # A selective re-export list would disclose the source module of a
    # caller. Both public paths expose the same definitions in this view.
    aliases = sorted((exports[other] | exports[owner]) - conflicts)
    if conflicts:
        aliases.append("policy_notation as notation")
    bridge = f"from {owner[:-3]} import {', '.join(aliases)}\n"
    return {**files, owner: merged.strip("\n") + "\n", other: bridge}


def _layout(spec, files, points):
    """Extract all three actual bodies before deciding which one to hide.

    Each private operation has one visible local caller, a neutral name, the
    same signature and no references from the request or another module. The
    original caller retains its public name, defaults and argument binding.
    Keep data flow visible: a reader can still follow the caller into a block.
    """
    modules = set(spec["protected"])
    owner = points["evidence_b"][0]
    if len(modules) > 1:
        # Keep the public service module named in the request or editable file.
        editable, = spec["allowed"]
        prompt = spec["goal"] + " " + spec["claim"]
        owner = next((m for m in sorted(modules) if m in prompt or
                      re.search(r"\b" + re.escape(m[:-3]) + r"\b", files[editable])), owner)
    trees = {m: ast.parse(files[m]) for m in modules}

    def order(view):
        module, line = points[view]
        # The public index names a definition, private edits may point inside it.
        line = _function(trees[module], line).lineno
        return sha256(f"42/{spec['id']}/{module}/{line}".encode()).hexdigest()

    lines = {m: files[m].splitlines(keepends=True) for m in modules}
    operations, names = [], {}
    for index, view in enumerate(sorted(points, key=order), 1):
        f, line = points[view]
        node = _function(trees[f], line)
        args = node.args
        require(not (args.vararg or args.kwarg or args.kwonlyargs or args.posonlyargs)
                and node.body[0].lineno == node.lineno + 1, "Unsupported probe definition")
        require(not any(isinstance(n, (ast.Global, ast.Nonlocal)) or
                        isinstance(n, ast.Name) and n.id in {"super", "locals", "globals"}
                        for n in ast.walk(node)), "Context-dependent operation")
        name = names[view] = f"_operation_{index}"
        require(name not in "".join(files.values()) + spec["claim"] + spec["goal"],
                "Probe identifier already in use")
        params = ", ".join(a.arg for a in args.args)
        if len(args.args) == 1:
            params += ","
        # Always pass a tuple. No hidden signature, filename, import, or
        # argument count identifies the omitted role at the definition.
        prefix = f"    {params} = inputs\n" if params else ""
        original = lines[f][node.lineno:node.end_lineno]
        body = textwrap.dedent("".join(original))
        operations.append(f"def {name}(inputs):\n" + prefix + textwrap.indent(body, "    "))
        indent = " " * (node.col_offset + 4)
        invocation = f"{indent}return {name}(({params}))\n"
        lines[f][node.lineno:node.end_lineno] = [invocation] + [""] * (len(original) - 1)
    bridged = _combine({**files, **{m: "".join(src) for m, src in lines.items()}}, modules, owner)
    tree = ast.parse(bridged[owner])
    header = 0
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            break
        header = node.end_lineno
    src = bridged[owner].splitlines(keepends=True)
    # Data-flow roles must not determine which caller appears last. Move
    # whole classes, not methods, preserving descriptors and class scope.
    callers = []
    for node in tree.body:
        if not isinstance(node, (ast.ClassDef, ast.FunctionDef)):
            continue
        refs = [x.id for x in ast.walk(node) if isinstance(x, ast.Name)
                and x.id in names.values()]
        if not refs:
            continue
        require(len(refs) == 1, "Expected a single use in each caller")
        start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
        block = "".join(src[start:node.end_lineno])
        key = sha256(f"caller/{spec['id']}/{node.name}".encode()).hexdigest()
        callers.append((key, block))
        src[start:node.end_lineno] = [""] * (node.end_lineno - start)
    require(len(callers) == 3, "Expected three distinct callers")
    rest = re.sub(r"\n{4,}", "\n\n\n", "".join(src[header:]))
    pieces = ["".join(src[:header]), *operations, *(v for _, v in sorted(callers)), rest]
    bridged[owner] = "\n\n\n".join(s.strip("\n") for s in pieces if s.strip()) + "\n"
    nodes = {n.name: n for n in ast.parse(bridged[owner]).body if isinstance(n, ast.FunctionDef)}
    return bridged, {view: (owner, nodes[name]) for view, name in names.items()}


def make_masks(spec, files, point, *, reverse=None, control=True, with_layout=False):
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
    for view, (original_file, line) in points.items():
        for side, modules in files.items():
            f = original_file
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
    if with_layout:
        return masks, layouts, points
    return masks
