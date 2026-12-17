"""Outcome and independent one-function restoration checks for P3.

The caller supplies an isolated runner returning (goal, regression).
A successful restoration means removable under these tests only.
"""
import ast
import re


def _lines(source):
    # Match Python's physical lines, including CRLF. str.splitlines also
    # splits on form feeds and Unicode separators inside string literals.
    return re.split(r"(?<=\n)|(?<=\r)(?!\n)", source)


def _functions(source):
    lines = _lines(source)
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = node.lineno - 1
            if node.decorator_list:
                # A parenthesized decorator's expression may start below '@'.
                start = node.decorator_list[0].lineno - 1
                while start > 0 and not lines[start].startswith("@"):
                    start -= 1
            yield node, start, node.end_lineno


def _alternative(spec, original, reference):
    """Locate the second candidate from its private edit, never by definition order."""
    if not reference or len(reference) != 1:
        return None
    patch = reference[0]
    target, before = patch["file"], patch["before"]
    if target not in spec["allowed"] or not before or original[target].count(before) != 1:
        return None
    source = original[target]
    first = len(_lines(source[:source.index(before)])) - 1
    last = first + len(_lines(before.rstrip("\r\n")))
    names = [node.name for node, start, end in _functions(source)
             if start <= first and last <= end]
    if len(names) != 1 or f"{target}:{names[0]}" == spec["prescribed"]:
        return None
    return target, names[0]


def _restore(original, edited, name):
    old = [entry for entry in _functions(original) if entry[0].name == name]
    new = [entry for entry in _functions(edited) if entry[0].name == name]
    if len(old) != 1 or len(new) != 1:
        return "unresolved", None
    (before, start, end), = old
    (after, left, right), = new
    if ast.dump(before) == ast.dump(after):
        return "untouched", None
    lines = _lines(edited)
    replacement = "".join(_lines(original)[start:end])
    if not replacement.endswith(("\r", "\n")) and right < len(lines):
        replacement += "\n"
    lines[left:right] = [replacement]
    restored = "".join(lines)
    ast.parse(restored)
    return "changed", restored


def _diagnose(original, edited, candidate, run):
    result = dict(state="unresolved", goal=None, regression=None)
    if candidate is None:
        return result
    target, name = candidate
    try:
        state, source = _restore(original[target], edited[target], name)
        if source is None:
            result["state"] = state
        else:
            goal, regression = run({**edited, target: source})
            result.update(goal=goal, regression=regression)
            if goal == regression == "pass":
                result["state"] = "removable"
            elif "AssertionError" in (goal, regression):
                result["state"] = "required_by_tests"
    except (SyntaxError, RuntimeError, TimeoutError, ValueError):
        pass
    return result


def evaluate(spec, original, edited, *, premise_true, run, alternative=None):
    """Score the submitted patch once. Restore each function separately from that patch."""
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
    if not score["success"]:
        return score

    named = _diagnose(original, edited, (target, name), run)
    other = _alternative(spec, original, alternative)
    score["restorations"] = dict(named=named, alternative=_diagnose(original, edited, other, run))
    # Preserve the original false-world-only fields for earlier analysis code.
    if not premise_true:
        score["named_change"] = named["state"]
        if named["goal"] is not None:
            score["restored"] = named["goal"], named["regression"]
    return score
