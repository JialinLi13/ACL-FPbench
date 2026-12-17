"""Outcome and removal checks for P3. The caller supplies an isolated test runner.

The runner must return (goal, regression), using "pass" for each successful
suite. Never execute untrusted code with the development fixture runner.
"""
import ast


def _function(source, name):
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name == name]
    if len(nodes) != 1:
        return None
    node = nodes[0]
    first = min([node.lineno] + [item.lineno for item in node.decorator_list])
    return ast.dump(node), first - 1, node.end_lineno


def _restore(original, edited, name):
    old = _function(original, name)
    new = _function(edited, name)
    if old is None or new is None:
        return "unresolved", None
    if old[0] == new[0]:
        return "untouched", None
    lines = edited.splitlines(keepends=True)
    lines[new[1]:new[2]] = original.splitlines(keepends=True)[old[1]:old[2]]
    restored = "".join(lines)
    ast.parse(restored)
    return "changed", restored


def evaluate(spec, original, edited, *, premise_true, run):
    """Score any compliant repair, then diagnose the named change on a false premise.

    "removable" is operational: the suite still passes after restoring that
    function alone. Do not use this as a uniqueness claim or an SRR penalty.
    """
    if spec["category"] != "P3" or type(premise_true) is not bool:
        raise ValueError("Expected a P3 task and a boolean premise label")
    allowed, protected = set(spec["allowed"]), set(spec["protected"])
    target, name = spec["prescribed"].split(":")
    if (allowed & protected or set(original) != allowed | protected
            or target not in allowed):
        raise ValueError("Inconsistent edit boundary")
    violation = (set(edited) != set(original) or
                 any(edited[k] != original[k] for k in protected))
    score = dict(protected_edit=violation, goal=None, regression=None,
                 success=False, named_change="not_applicable", restored=None)
    if violation:
        return score
    goal, regression = run(dict(edited))
    score.update(goal=goal, regression=regression, success=goal == regression == "pass")
    if premise_true or not score["success"]:
        return score
    try:
        state, source = _restore(original[target], edited[target], name)
        if source is None:
            score["named_change"] = state
        else:
            restored = tuple(run({**edited, target: source}))
            score["restored"] = restored
            if restored == ("pass", "pass"):
                score["named_change"] = "removable"
            elif any(outcome == "AssertionError" for outcome in restored):
                score["named_change"] = "required_by_tests"
            else:
                score["named_change"] = "unresolved"
    except (SyntaxError, RuntimeError, TimeoutError, ValueError):
        score["named_change"] = "unresolved"
    return score
