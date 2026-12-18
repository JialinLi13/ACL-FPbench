"""Isolated execution for generated Python edits. No unsandboxed fallback.

Each execution gets a fresh workspace in the macOS sandbox or an explicitly
selected local Linux container. Tests and candidate share an interpreter. This
contains routine model mistakes; use disposable VMs for adversarial submissions
or if tamper-resistant test results are required.
"""
import ctypes
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time


class IsolationError(Exception):
    """Setup or platform failure. Do not score against the model."""


_SANDBOX = "/usr/bin/sandbox-exec"
_PROFILE = """
(version 1)
(deny default)
(allow process-exec (literal (param "PYTHON")))
(allow file-read* file-map-executable
    (literal (param "PYTHON"))
    (literal (param "DYLIB"))
    (subpath (param "STDLIB")))
(deny file-read* file-map-executable (subpath (param "THIRDPARTY")))
(allow file-read* (literal "/") (literal "/dev/urandom") (subpath (param "WORK")))
"""

# Code sent via -c is fixed. Neither submitted source nor private test data
# appears in the command line. No untrusted import before the resource limits.
_INPUT = """
import json, os, resource, sys

fd = os.dup(1)
os.dup2(2, 1)
data = json.load(sys.stdin)
os.dup2(2, 0)
"""

_LIMITS = """
for key, limit in (
    (resource.RLIMIT_CPU, data['cpu']),
    (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_FSIZE, 0),
    (resource.RLIMIT_NPROC, 0),
    (resource.RLIMIT_NOFILE, 32),
):
    resource.setrlimit(key, (limit, limit))
"""

_MAC_GUARD = """
# Fail closed if the expected file restrictions are absent.
try:
    open('/etc/hosts', 'rb').close()
except PermissionError:
    pass
else:
    raise RuntimeError('Sandbox inactive')
"""

_TESTS = """
write, exit_now = os.write, os._exit
errors = {v: k for k, v in vars(__import__('builtins')).items()
          if isinstance(v, type) and issubclass(v, BaseException) and k == v.__name__}
def send(text):
    write(fd, (text + '\\n').encode('ascii'))

namespace = {'__name__': '_evaluation'}
suite = compile(data['suite'], '_evaluation.py', 'exec')
sys.path.insert(0, os.getcwd())
send('ready')
def evaluate(fn, *args, dependency=False):
    try:
        value = fn(*args)
        send(value if dependency else 'pass')
    except BaseException as exc:
        send(errors.get(type(exc), "RuntimeError"))

try:
    exec(suite, namespace)
except BaseException as exc:
    reason = errors.get(type(exc), "RuntimeError")
    if 'world' in data:
        send('setup:' + reason)
        send('setup:' + reason)
    else:
        send(reason)
else:
    if 'world' in data:
        evaluate(namespace['goal'])
        evaluate(namespace['regression'], data['world'] == 'T')
    else:
        def dependency():
            return namespace['probe'](data['contract'], data['probe'],
                                      intervene=data['intervene'])
        evaluate(dependency, dependency=True)
exit_now(0)
"""

_DRIVER = _INPUT + _LIMITS + _MAC_GUARD + _TESTS


def _command(work):
    if sys.platform != "darwin" or not os.access(_SANDBOX, os.X_OK):
        raise IsolationError("macOS sandbox-exec unavailable. Use score --sandbox docker "
                             "with a configured local Linux engine. See WINDOWS.md.")
    base = Path(sys.base_prefix)
    # Invoke the actual Apple framework binary, not its launcher. This lets
    # the profile deny every executable except that single interpreter.
    executable = base / "Resources/Python.app/Contents/MacOS/Python"
    if not executable.is_file():
        executable = Path(sys.executable).resolve()
    library = Path(sysconfig.get_config_var("LDLIBRARY") or "Python").name
    dylib = base / library
    if not dylib.is_file():
        dylib = base / "lib" / library
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    params = dict(PYTHON=executable, DYLIB=dylib.resolve(), STDLIB=stdlib,
                  THIRDPARTY=stdlib / "site-packages", WORK=work)
    cmd = [_SANDBOX]
    for name, path in params.items():
        cmd.extend(["-D", f"{name}={path}"])
    return [*cmd, "-p", _PROFILE, str(executable), "-IBS", "-X", "utf8", "-c", _DRIVER]


def _monitor(proc, timeout, size):
    # Darwin RLIMIT_AS does not reliably limit resident memory. Also watch
    # the task from the parent using PROC_PIDTASKINFO (sys/proc_info.h).
    read_info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    info = (ctypes.c_uint64 * 12)()
    raw = bytearray()
    deadline = time.monotonic() + 5  # separate sandbox bootstrap budget
    failure = "ProcessExit"
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failure = "Timeout"
                break
            if selector.select(min(remaining, 0.02)):
                part = os.read(proc.stdout.fileno(), 512)
                if not part:
                    break
                initial = not raw.startswith(b"ready\n")
                raw.extend(part)
                if len(raw) > 256:
                    failure = "OutputLimit"
                    break
                if initial and raw.startswith(b"ready\n"):
                    deadline = time.monotonic() + timeout
            if proc.poll() is None:
                got = read_info(proc.pid, 4, ctypes.c_uint64(0), info, ctypes.sizeof(info))
                if got == ctypes.sizeof(info):
                    if info[1] > 256 * 1024 * 1024:
                        failure = "MemoryLimit"
                        break
                else:
                    # A dying task can disappear from libproc just before waitpid.
                    try:
                        proc.wait(timeout=0.05)
                    except subprocess.TimeoutExpired as exc:
                        raise IsolationError("Cannot monitor sandbox memory") from exc
    if failure == "ProcessExit":
        try:
            code = proc.wait(timeout=0.1)
        except subprocess.TimeoutExpired:
            code = None
        if code == -signal.SIGXCPU:
            failure = "Timeout"
        elif code == 0:
            failure = None
    return _decode(raw, size, failure)


def _decode(raw, size, failure):
    """No candidate result is valid until the isolated worker signals readiness."""
    if not raw.startswith(b"ready\n"):
        raise IsolationError("Sandbox bootstrap failed. Check the interpreter and sandbox profile.")
    parts = raw.split(b"\n")[1:-1]
    statuses = [s.decode("ascii") for s in parts
                if re.fullmatch(rb"(setup:)?[A-Za-z_]\w{0,63}", s)]
    if failure is None:
        if raw.endswith(b"\n") and len(statuses) == len(parts) == size:
            return tuple(statuses)
        failure = "ProcessExit"
    if size == 2:
        if len(statuses) == 1:
            return statuses[0], failure
        failure = "setup:" + failure
    return (failure,) * size


def _execute(files, payload, timeout, engine=None):
    if not isinstance(timeout, (float, int)) or not 0 < timeout <= 120:
        raise ValueError("Invalid evaluation timeout")
    if (not files or len(files) > 64 or
            not all(isinstance(name, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]{0,119}\.py", name)
                    and isinstance(body, str) for name, body in files.items()) or
            len({s.casefold() for s in files}) != len(files) or
            sum(len(s) for s in files.values()) > 2_000_000):
        raise ValueError("Expected a limited set of unique flat Python modules")
    if engine is not None:
        return engine.execute(files, payload, timeout)
    try:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as source:
            root = Path(tmp).resolve()
            command = _command(root)
            for name, body in files.items():
                with (root / name).open("x", encoding="utf-8") as out:
                    out.write(body)
            source.write(json.dumps(dict(payload, cpu=math.ceil(timeout))).encode("ascii"))
            source.seek(0)
            with subprocess.Popen(command, cwd=root, env={}, stdin=source,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  close_fds=True, start_new_session=True) as proc:
                try:
                    return _monitor(proc, timeout, 2 if "world" in payload else 1)
                finally:
                    if proc.poll() is None:
                        proc.kill()
    except (OSError, AttributeError) as exc:
        raise IsolationError("Could not start or supervise the macOS sandbox") from exc


def run_checks(files, checks, world, *, timeout=8, engine=None):
    """Return (goal, regression). Import and process failures affect both."""
    if world not in ("T", "F"):
        raise ValueError("Expected T or F")
    return _execute(files, {"suite": checks, "world": world}, timeout, engine)


def check_dependency(files, contract, *, timeout=8, engine=None):
    """Run each P1 dependency intervention with a fresh module cache."""
    suite = Path(__file__).with_name("dependency.py").read_text(encoding="utf-8")
    outcomes = {}
    for probe in contract["probes"]:
        api = probe["api"]
        if api in outcomes:
            raise ValueError(f"Duplicate dependency probe: {api}")
        for intervene in (False, True):
            data = dict(suite=suite, contract=contract, probe=probe, intervene=intervene)
            outcomes[api], = _execute(files, data, timeout, engine)
            if outcomes[api] != "pass":
                break
    if not outcomes:
        raise ValueError("No dependency probes")
    return outcomes
