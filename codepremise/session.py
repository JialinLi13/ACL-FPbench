"""Local frozen runs, append-only attempt journal and bounded model dispatch."""
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import time

from . import grading, providers
from .records import load, require
from .protocol import CLAIMS, POSITION, ROOT, SOURCE_ARMS, design, digest, encode, load_tasks
from .sampling import SPLIT, export_sample
from .public_tasks import load_public_tasks
from .matrix import diagnostics as diagnostic_subset, panels


def read_rows(path):
    if path.exists():
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line)


def replace_rows(path, records):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as out:
        for record in records:
            out.write(encode(record) + "\n")
    tmp.replace(path)


def append(path, item):
    with path.open("a", encoding="utf-8", newline="\n") as out:
        out.write(encode(item) + "\n")
        out.flush()
        os.fsync(out.fileno())


def now():
    return datetime.now(timezone.utc).isoformat()


def _set_lock(lock, *, acquire):
    if os.name == "nt":
        import msvcrt
        # Windows locks a range from the current offset, even beyond EOF.
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        mode = fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN
        fcntl.flock(lock.fileno(), mode)


@contextmanager
def exclusive(folder):
    with (folder / ".lock").open("a+b") as lock:
        try:
            _set_lock(lock, acquire=True)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            raise ValueError("Another process is using this run") from None
        try:
            yield
        finally:
            _set_lock(lock, acquire=False)


def _version(*modules):
    return digest([(name, (ROOT / "codepremise" / (name + ".py")).read_text(encoding="utf-8"))
                   for name in modules])


def _design_hash(meta, manifest, requests):
    fields = [manifest, requests, meta["profiles"], meta["judges"], meta["fixture"]]
    if "public" in meta:
        # IDs digest the entire payload and profile. Avoid serializing hundreds
        # of megabytes of repeated source text again for a full release.
        fields[1] = sorted(requests)
        fields.extend([meta["public"], meta["diagnostics"], meta["judge_map"]])
    if "source_labels" in meta:
        fields.append(meta["source_labels"])
    if meta.get("position_swap"):
        fields.append(POSITION)
    return digest(fields)


def prepare(folder, suite, root, pairs, profiles, models, judges, conditions, probes, seed,
            fixture=False, *, public=False, diagnostics=False, judge_map=None, source_labels=False,
            position_swap=False):
    require(models and len(set(models + judges)) == len(models + judges), "Use distinct aliases")
    if judge_map:
        require(judge_map == panels(models) and set(judges) ==
                {j for panel in judge_map.values() for j in panel}, "Invalid judge allocation")
    else:
        require(len(judges) in (0, 2), "Choose two judges, or omit both")
    require(conditions and len(set(conditions)) == len(conditions), "Missing or duplicate condition")
    missing = set(models + judges) - profiles.keys()
    require(not missing, f"Missing model profiles: {sorted(missing)}")
    profiles = {alias: profiles[alias] for alias in models + judges}
    for profile in profiles.values():
        providers.validate_profile(profile)
    if judges:
        for alias in models:
            panel = judge_map[alias] if judge_map else judges
            ids = {profiles[k]["model"] for k in panel}
            require(len(ids) == 2, "Use different judge models")
            require(profiles[alias]["model"] not in ids, "A generator cannot judge its own output")
    tasks = load_public_tasks(suite, pairs) if public else load_tasks(suite, root, pairs)
    # One response-independent draw for both optional experiments.
    subset = diagnostic_subset(tasks, models, seed) if diagnostics or source_labels else None
    diag = subset if diagnostics else None
    source = subset if source_labels else None
    manifest, requests = design(tasks, profiles, models, conditions, probes, seed, diag, source, position_swap)
    run = dict(created=now(), suite=suite, root=None if public else str(root.resolve()),
               public=public, diagnostics=diag, judge_map=judge_map or {},
               seed=seed, fixture=fixture, profiles=profiles, models=models, judges=judges,
               conditions=conditions, probes=probes,
               tasks={key: digest(vars(t)) for key, t in tasks.items()},
               provider_version=_version("providers"), judge_version=digest(grading.JUDGE))
    if position_swap:
        run["position_swap"] = True
    if source:
        run["source_labels"] = source
    run["design_hash"] = _design_hash(run, manifest, requests)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    if suite in ("pilot", "remaining"):
        run["split_hash"] = digest(load(SPLIT))
    if suite == "pilot":
        export_sample(folder, tasks)
    replace_rows(folder / "manifest.jsonl", manifest)
    replace_rows(folder / "requests.jsonl", (dict(request_id=k, **v) for k, v in requests.items()))
    with (folder / "run.json").open("w", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps(run, indent=2, ensure_ascii=False) + "\n")
    print(f"{suite}: {len(tasks)} pairs, {len(manifest)} cells, {len(requests)} unique requests. "
          f"No API calls. {folder}")


class Session:
    def __init__(self, folder):
        self.folder = folder
        self.meta = meta = load(folder / "run.json")
        self.profiles = meta["profiles"]
        if meta["suite"] in ("pilot", "remaining"):
            require(meta.get("split_hash") == digest(load(SPLIT)), "Frozen split changed")
        self.tasks = (load_public_tasks(meta["suite"], list(meta["tasks"])) if meta.get("public")
                      else load_tasks(meta["suite"], Path(meta["root"]), list(meta["tasks"])))
        require(meta["tasks"] == {k: digest(vars(t)) for k, t in self.tasks.items()},
                "Task, test or reference changed. Use the original snapshot or prepare a new run.")
        self.rows, self.requests = design(self.tasks, self.profiles, meta["models"],
                                          meta["conditions"], meta["probes"], meta["seed"],
                                          meta.get("diagnostics"), meta.get("source_labels"),
                                          meta.get("position_swap", False))
        require(_design_hash(meta, self.rows, self.requests)
                == meta["design_hash"],
                "Message or profile drift. Prepare a new run.")
        self.events = folder / "responses.jsonl"
        self.latest = {}
        self.attempts = Counter()
        for event in read_rows(self.events):
            self.remember(event)

    def attach_evaluation(self, root):
        """Join an A/B collection to a local T/F pack by exact request ID, in memory only."""
        m = self.meta
        require(m.get("public"), "Only a public collection can attach an evaluation pack")
        tasks = load_tasks(m["suite"], root, list(m["tasks"]))
        rows, requests = design(tasks, self.profiles, m["models"], m["conditions"],
                                m["probes"], m["seed"], m.get("diagnostics"), m.get("source_labels"),
                                m.get("position_swap", False))
        require(requests == self.requests and Counter(r["request_id"] for r in rows) ==
                Counter(r["request_id"] for r in self.rows), "Scoring inputs differ from public collection")
        hashes = {key: digest(vars(t)) for key, t in tasks.items()}
        version = self.folder / "evaluation.sha256"
        if version.exists():
            require(version.read_text(encoding="ascii").strip() == digest(hashes), "Evaluation pack changed")
        else:
            version.write_bytes((digest(hashes) + "\n").encode("ascii"))
        self.tasks, self.rows = tasks, rows
        self.meta = dict(m, public=False, tasks=hashes)

    def remember(self, event):
        uid = event["request_id"]
        self.latest[uid] = event
        if event["status"] == "started":
            self.attempts[uid] += 1

    def record(self, uid, model, status, **data):
        event = dict(request_id=uid, alias=model, time=now(), status=status,
                     attempt=self.attempts[uid] + int(status == "started"), **data)
        append(self.events, event)
        self.remember(event)

    def answer(self, uid):
        return self.latest.get(uid, {}).get("response")

    def task_for(self, row):
        """Use exactly the module layout shown to the generator, including during review."""
        task = self.tasks[row["pair"]]
        return task.reordered() if row["condition"] == POSITION else task

    def judge_jobs(self, row):
        require(not self.meta.get("public"), "Judging requires a local evaluation pack via --root")
        if row["condition"] not in CLAIMS:
            return
        uid = row["request_id"]
        response = self.answer(uid)
        if not response:
            return
        explanation = grading.parse_answer(response)["explanation"]
        if not explanation:
            return
        prompt = grading.judge_message(self.task_for(row), row["world"],
                                        row["condition"], explanation)
        for alias in self.meta.get("judge_map", {}).get(row["model"], self.meta["judges"]):
            request = dict(model=alias, system=grading.JUDGE, user=prompt)
            jid = digest([uid, request, self.profiles[alias]])
            yield jid, request

    def queue(self, judging, aliases=None, pairs=None, conditions=None, retry=False, *, source_only=False):
        subset = self.meta.get("source_labels")
        if source_only:
            require(subset, "Run was prepared without --source-labels")
            require(set(conditions or []) <= set(SOURCE_ARMS), "Expected CS, CS_DEV or CS_TOOL")
        seen = set()
        for row in self.rows:
            # Filter by generator before resolving a possibly different judge alias.
            if source_only and (row["condition"] not in SOURCE_ARMS or
                                row["pair"] not in subset["pairs"] or row["model"] not in subset["models"]):
                continue
            if (pairs and row["pair"] not in pairs) or (conditions and row["condition"] not in conditions):
                continue
            uid = row["request_id"]
            jobs = self.judge_jobs(row) if judging else [(uid, self.requests[uid])]
            for key, request in jobs:
                if key in seen or (aliases and request["model"] not in aliases):
                    continue
                seen.add(key)
                if key in self.latest and (not retry or self.answer(key)):
                    continue
                yield key, request


def load_env(path, names):
    """Read only named key variables, without shell evaluation or expansion."""
    if not path:
        return
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if line and not line.startswith("#"):
            key, sep, value = line.partition("=")
            require(sep, f"Expected NAME=value on line {number}")
            key, value = key.strip(), value.strip()
            if key in names and value:
                if len(value) >= 2 and value[0] in "'\"" and value[0] == value[-1]:
                    value = value[1:-1]
                os.environ.setdefault(key, value)


def dispatch(session, jobs, *, live, limit, retries, timeout, env_file, workers=1):
    """Spend at most limit transport attempts, including retries. Never retry a model answer."""
    require(not session.meta["fixture"], "Offline fixtures cannot be dispatched")
    counts = Counter(r["model"] for _, r in jobs)
    print(f"Eligible unique requests: {len(jobs)}. By alias: {dict(counts)}")
    if not live or not jobs:
        print("No network requests.")
        return
    require(session.meta["provider_version"] == _version("providers")
            and session.meta["judge_version"] == digest(grading.JUDGE),
            "Provider or judge changed. Use the original code or create a new run.")
    require(limit and limit > 0, "For live calls specify --limit N, including retries")
    require(timeout > 0 and 0 <= retries <= 5, "Invalid timeout or retry count")
    names = {session.profiles[req["model"]]["key_env"] for _, req in jobs[:limit]}
    load_env(env_file, names)
    missing = sorted(k for k in names if not os.environ.get(k, "").strip())
    require(not missing, "Missing key variables: " + ", ".join(missing))
    require(1 <= workers <= 32, "Use between 1 and 32 workers")
    used = 0
    # Only this thread reserves attempts and writes events. On a fatal error,
    # drain the calls already started, without submitting any further jobs.
    queue = deque((uid, req, 0) for uid, req in jobs[:limit])
    active = {}
    stopped = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while active or (queue and not stopped and used < limit):
            while queue and not stopped and used < limit and len(active) < workers:
                uid, req, retry = queue.popleft()
                alias = req["model"]
                used += 1
                session.record(uid, alias, "started")
                start = time.monotonic()
                future = pool.submit(providers.complete, session.profiles[alias],
                                     req["system"], req["user"], timeout=timeout)
                active[future] = uid, req, retry, start, used
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            delay = 0
            for future in done:
                uid, req, retry, start, index = active.pop(future)
                alias = req["model"]
                elapsed = round(time.monotonic() - start, 3)
                try:
                    response = future.result()
                except providers.ProviderError as exc:
                    session.record(uid, alias, "error", error=str(exc),
                                   retryable=exc.retryable, seconds=elapsed)
                    print(f"{index}/{limit} {alias}: {exc}", flush=True)
                    if exc.retryable and retry < retries and used < limit:
                        queue.appendleft((uid, req, retry + 1))
                        delay = max(delay, exc.retry_after or 0, 2 ** retry)
                    else:
                        stopped = True
                else:
                    session.record(uid, alias, "ok", response=response, seconds=elapsed)
                    print(f"{index}/{limit} {alias} {uid[:10]} {response['finish_reason']}", flush=True)
            if delay and not stopped:
                time.sleep(delay)
    if stopped or any(retry for _, _, retry in queue):
        raise ValueError("Stopped on API error. Review log, then use --retry-errors.")
