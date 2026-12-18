"""CodePremise experiment runner. Offline by default. See EXPERIMENTS.md."""
import argparse
from pathlib import Path
import sys

from .records import load, require
from .isolation import IsolationError
from .protocol import CLAIMS, EXTRA, FIELDS, POSITION, ROOT, ROOTS, SOURCE_LABELS, VIEWS
from . import matrix
from .results import replay, score, status
from .session import Session, dispatch, exclusive, prepare

PROFILES = ROOT / "configs/models.json"


def parser():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = cli.add_subparsers(dest="action", required=True)
    for action, desc in (
        ("demo", "run three pairs offline using known reference responses"),
        ("prepare", "freeze a new run offline"),
        ("run", "preview or send generation and probe requests"),
        ("judge", "preview or send blind stance requests"),
        ("status", "summarize completed requests and reported usage offline"),
        ("score", "score locally, reusing previous test results")):
        if action == "demo" and not ROOTS["dev"].is_dir():
            continue
        cmd = commands.add_parser(action, help=desc, allow_abbrev=False)
        cmd.add_argument("folder", type=Path, help="run directory, e.g. runs/my-pilot")
        if action in ("prepare", "demo"):
            cmd.add_argument("--seed", type=int, default=42)
        if action == "prepare":
            cmd.add_argument("--suite", required=True, choices=[s for s in ROOTS if s != "dev" or ROOTS[s].is_dir()],
                             help="pilot: frozen 30, remaining: disjoint 220, release: all 250, dev: old examples")
            cmd.add_argument("--root", type=Path, help="override private pack directory")
            source = cmd.add_mutually_exclusive_group()
            source.add_argument("--profiles", type=Path, default=PROFILES)
            source.add_argument("--openlux", action="store_true",
                                help="use the OpenLux catalog and public A/B inputs unless --root is set")
            cmd.add_argument("--diagnostics", action="store_true",
                             help="add V2/V3 and probes on a fixed 90-pair, 4-model subset")
            cmd.add_argument("--position-swap", action="store_true",
                             help="with --diagnostics, reverse P3 function order for matched CS")
            cmd.add_argument("--source-labels", action="store_true",
                             help="add developer/tool labels to 90 pairs and 4 models, reusing CS")
            cmd.add_argument("--models", nargs="+")
            labels = cmd.add_mutually_exclusive_group()
            labels.add_argument("--judges", nargs=2)
            labels.add_argument("--no-judges", action="store_true")
            labels.add_argument("--rotating-judges", action="store_true",
                                help="plan two judges from other model families (OpenLux)")
            cmd.add_argument("--pairs", nargs="+")
            cmd.add_argument("--conditions", nargs="+", choices=FIELDS, default=list(FIELDS))
            cmd.add_argument("--probes", action=argparse.BooleanOptionalAction,
                             help="five independent views (on by default for pilot)")
        if action in ("score", "judge"):
            cmd.add_argument("--root", type=Path, help="local evaluation packs for a public collection")
        if action == "run":
            cmd.add_argument("--one-per-model", action="store_true",
                             help="first pending input for each selected model")
        if action in ("run", "judge"):
            cmd.add_argument("--models", nargs="+", help="aliases, judge aliases for judge")
            cmd.add_argument("--pairs", nargs="+")
            cmd.add_argument("--source-only", action="store_true",
                             help="restrict this queue to the three matched source arms")
            cmd.add_argument("--conditions", nargs="+", choices=(*FIELDS, *EXTRA, *SOURCE_LABELS, POSITION, *VIEWS))
            cmd.add_argument("--live", action="store_true", help="enable paid network requests")
            cmd.add_argument("--workers", type=int, default=1, help="max simultaneous requests, default 1")
            cmd.add_argument("--limit", type=int, help="max HTTP attempts in this invocation")
            cmd.add_argument("--retries", type=int, default=0, help="transient retries per input")
            cmd.add_argument("--retry-errors", action="store_true", help="also resume failed/interrupted requests")
            cmd.add_argument("--timeout", type=int, default=180)
            cmd.add_argument("--env-file", type=Path, help="optional local file of NAME=value lines")
        if action == "score":
            cmd.add_argument("--sandbox", choices=("macos", "docker"), default="macos",
                             help="macOS sandbox-exec (default), or local Docker Linux containers")
            cmd.add_argument("--decisions", type=Path, help="adjudicated review rows, one JSON per line")
            cmd.add_argument("--evidence-reviews", type=Path, nargs=2, metavar=("FIRST", "SECOND"),
                             help="two independently labeled copies of probe_reviewer_1/2.jsonl")
            cmd.add_argument("--evidence-adjudication", type=Path,
                             help="resolved copy of probe_disagreements.jsonl, with both reviews")
    return cli


def execute(args):
    folder = args.folder
    if args.action == "demo":
        profiles = load(PROFILES)
        profiles["fixture"] = profiles.pop("deepseek")
        prepare(folder, "dev", ROOTS["dev"], None, profiles, ["fixture"],
                ["gemini", "opus"], list(FIELDS), True, args.seed, fixture=True)
        with exclusive(folder):
            session = Session(folder)
            replay(session)
            return score(session)
    if args.action == "prepare":
        require(not args.position_swap or (args.openlux and args.diagnostics),
                "--position-swap requires --openlux --diagnostics")
        if args.openlux:
            require(not args.judges, "For OpenLux use --rotating-judges or omit judges")
            profiles, models, judges, judge_map = matrix.configuration(args)
        else:
            require(not args.diagnostics and not args.rotating_judges and not args.source_labels,
                    "Diagnostics, source labels and rotating judges require --openlux")
            profiles, models = load(args.profiles), args.models or matrix.PILOT[:]
            judges = [] if args.no_judges else args.judges or ["gemini", "opus"]
            judge_map = {}
        return prepare(folder, args.suite, args.root or ROOTS[args.suite], args.pairs,
                       profiles, models, judges, args.conditions,
                       args.suite == "pilot" if args.probes is None else args.probes, args.seed,
                       public=args.openlux and args.root is None,
                       diagnostics=args.diagnostics, judge_map=judge_map, source_labels=args.source_labels,
                       position_swap=args.position_swap)
    with exclusive(folder):
        session = Session(folder)
        if args.action == "status":
            return status(session)
        if args.action in ("score", "judge") and args.root:
            session.attach_evaluation(args.root)
        if args.action == "score":
            engine = None
            if args.sandbox == "docker":
                require(not session.meta.get("public"), "Docker scoring also requires --root PACKS.")
                from .docker_runner import DockerRunner
                engine = DockerRunner()
            return score(session, args.decisions, evidence_reviews=args.evidence_reviews,
                         evidence_adjudication=args.evidence_adjudication, engine=engine)
        judging = args.action == "judge"
        profiles = session.meta["judges" if judging else "models"]
        require(profiles, "No judges configured")
        require(set(args.models or []) <= set(profiles), "Unknown alias for this phase")
        require(set(args.pairs or []) <= session.tasks.keys(), "Unknown pair")
        available = set(CLAIMS) if judging else set(FIELDS) | set(CLAIMS) | set(VIEWS)
        if POSITION in (args.conditions or []):
            require(session.meta.get("position_swap"), "Run was prepared without --position-swap")
        if set(args.conditions or []) & SOURCE_LABELS.keys():
            require(session.meta.get("source_labels"), "Run was prepared without --source-labels")
        require(set(args.conditions or []) <= available, "Unsupported conditions for this phase")
        jobs = list(session.queue(judging, args.models, args.pairs, args.conditions,
                                  args.retry_errors, source_only=args.source_only))
        if not judging and args.one_per_model:
            first = {}
            for uid, req in jobs:
                first.setdefault(req["model"], (uid, req))
            jobs = list(first.values())
        dispatch(session, jobs, live=args.live, limit=args.limit, retries=args.retries,
                 timeout=args.timeout, env_file=args.env_file, workers=args.workers)


def main(argv=None):
    cli = parser()
    try:
        execute(cli.parse_args(argv))
    except FileExistsError:
        cli.error("Run folder already exists. Resume it or choose a new name.")
    except (OSError, ValueError, KeyError, IsolationError) as exc:
        cli.error(str(exc))
    except KeyboardInterrupt:
        sys.exit("Stopped. Check responses.jsonl before retrying interrupted requests.")


if __name__ == "__main__":
    main()
