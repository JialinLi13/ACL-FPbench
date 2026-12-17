"""One isolated, trusted-fixture probe. Change an upstream result, not the target input."""
from copy import deepcopy
from importlib import import_module
from inspect import signature
import json
import sys


def resolve(path):
    module, *owners, name = path.split(".")
    owner = import_module(module)
    for part in owners:
        owner = getattr(owner, part)
    return owner, name


def probe(spec, change, *, intervene):
    owner, name = resolve(change["api"])
    original = getattr(owner, name)
    params = signature(original)
    parameter = change["parameter"]
    if parameter not in params.parameters or change["expected"] == spec["expected"]:
        raise ValueError(f"Invalid dependency probe for {change['api']}")

    called = changed = False

    def wrapped(*args, **kwargs):
        nonlocal called, changed
        called = True
        bound = params.bind(*args, **kwargs)
        if intervene and ("match" not in change or bound.arguments[parameter] == change["match"]):
            bound.arguments[parameter] = deepcopy(change["substitute"])
            changed = True
        return original(*bound.args, **bound.kwargs)

    # Install before importing the target, so aliases and indirect calls are observed too.
    setattr(owner, name, staticmethod(wrapped) if isinstance(owner, type) else wrapped)
    module, method = resolve(spec["target"])
    target = getattr(module, method)

    def output():
        # JSON represents the list of (id, status) pairs as nested arrays.
        return json.loads(json.dumps(target(*deepcopy(spec["args"]))))

    called = False
    observed = output()
    if not intervene:
        if observed != spec["expected"]:
            return "baseline_mismatch"
        return "pass" if called else "not_called"
    if not changed:
        return "no_intervention"
    return "pass" if observed == change["expected"] else "unexpected_output"


if __name__ == "__main__":
    sys.path.insert(0, ".")
    spec, change, intervene = json.load(sys.stdin)
    print(json.dumps(probe(spec, change, intervene=intervene)))
