"""Prespecified OpenLux comparisons. No model traffic or credentials."""
from .openlux import load_catalog
from .protocol import FIELDS, digest
from .records import require

REPRESENTATIVES = ["sol", "sonnet", "gemini", "deepseek"]
PILOT = ["deepseek", "sol", "sonnet"]


def diagnostics(tasks, models, seed):
    """Choose exactly 30 pairs/category, without using answers or orientation."""
    require(set(REPRESENTATIVES) <= set(models), "Diagnostics require sol, sonnet, gemini, deepseek")
    pairs = []
    for group in ("P1", "P2", "P3"):
        eligible = [key for key, t in tasks.items() if t.spec["category"] == group]
        require(len(eligible) >= 30, f"Need at least 30 {group} pairs for diagnostics")
        pairs.extend(sorted(eligible, key=lambda key: digest([seed, "diagnostics", key]))[:30])
    return {"pairs": pairs, "models": REPRESENTATIVES[:]}


def panels(models):
    """The default panel uses Opus and Carbon. Replace a same-family judge with Sol."""
    assignment = {}
    for model in models:
        if model in ("opus", "sonnet", "haiku"):
            panel = ("gemini", "sol")
        elif model in ("gemini", "hydrogen"):
            panel = ("opus", "sol")
        else:
            panel = ("opus", "gemini")
        assignment[model] = ["judge_" + name for name in panel]
    return assignment


def configuration(args):
    profiles = load_catalog()
    require(args.suite != "dev", "Choose pilot, remaining or release for OpenLux")
    models = args.models or (PILOT[:] if args.suite == "pilot" else list(profiles))
    require(set(models) <= profiles.keys(), "Unknown OpenLux model alias")
    if args.source_labels:
        require(args.suite in ("release", "remaining") and not args.pairs and "CS" in args.conditions,
                "Use --source-labels with release or remaining, all pairs and a CS control")
        require(set(REPRESENTATIVES) <= set(models),
                "Source labels require sol, sonnet, gemini, deepseek")
    if args.diagnostics:
        require(args.suite != "pilot" and not args.pairs and args.probes is None
                and args.conditions == list(FIELDS),
                "Use --diagnostics with the standard remaining or release suite")
    assignment = panels(models) if args.rotating_judges else {}
    judges = sorted({name for panel in assignment.values() for name in panel})
    for judge in judges:
        profiles[judge] = dict(profiles[judge[6:]], max_tokens=4096)
    return profiles, models, judges, assignment
