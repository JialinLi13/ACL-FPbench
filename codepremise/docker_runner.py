"""Opt-in execution on a local Docker Linux engine (Windows or Linux host).

One short-lived container per test. Only the submitted modules and the single
test payload cross stdin. No host directories, Docker socket, or keys mounted.
"""
import json
import math
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

from . import isolation
from .isolation import IsolationError

IMAGE = "python:3.12-slim-bookworm"
# Fail before loading modules if the Linux engine did not apply the restrictions.
# The image's own standard library and system files are visible inside the guest.
_GUEST = """
if sys.platform != 'linux' or sys.version_info[:2] != (3, 12) or os.geteuid() != 65534:
    raise RuntimeError('Wrong container runtime')
with open('/proc/self/status') as f:
    status = dict(line.split(':',1) for line in f if ':' in line)
if (int(status['CapEff'],16) or int(status['NoNewPrivs']) != 1 or int(status['Seccomp']) != 2
    or not os.statvfs('/').f_flag & os.ST_RDONLY or set(os.listdir('/sys/class/net')) != {'lo'}):
    raise RuntimeError('Missing container restrictions')
for limit_file, upper in [('memory.max', 268435456), ('pids.max', 1)]:
    with open('/sys/fs/cgroup/' + limit_file) as f:
        if not 0 < int(f.read()) <= upper:
            raise RuntimeError('Missing cgroup limit')
os.environ.clear()
os.chdir('/work')
for name, body in data.pop('files').items():
    with open(name, 'x', encoding='utf-8') as f:
        f.write(body)
    os.chmod(name, 0o400)
os.chmod('.', 0o500)
"""
_DRIVER = isolation._INPUT + _GUEST + isolation._LIMITS + isolation._TESTS


def _command(image_id, name):
    return [
        "run", "--rm", "--name", name, "--pull=never", "--interactive",
        "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--user=65534:65534", "--init=false", "--pids-limit=1", "--cpus=1",
        "--memory=256m", "--memory-swap=256m", "--log-driver=none",
        "--tmpfs=/work:rw,noexec,nosuid,nodev,size=8m,mode=0700,uid=65534,gid=65534",
        "--entrypoint=/usr/bin/env", image_id, "-i", "/usr/local/bin/python",
        "-IBS", "-X", "utf8", "-c", _DRIVER,
    ]


def _monitor(proc, timeout, size):
    # Windows selectors cannot watch process pipes. Read at most 257 bytes,
    # even if submitted code sends arbitrary output to the status descriptor.
    events = queue.Queue()

    def read():
        try:
            for _ in range(257):
                byte = proc.stdout.read(1)
                if not byte:
                    break
                events.put(byte)
        finally:
            events.put(None)

    threading.Thread(target=read, daemon=True).start()
    raw = bytearray()
    deadline = time.monotonic() + 30
    failure = "Timeout"
    try:
        while True:
            byte = events.get(timeout=max(0, deadline - time.monotonic()))
            if byte is None:
                code = proc.wait(timeout=5)
                if code in (125, 126, 127) and not raw.startswith(b"ready\n"):
                    raise IsolationError("Docker could not run the evaluation container.")
                failure = None if code == 0 else "ProcessExit"
                break
            raw.extend(byte)
            if raw == b"ready\n":
                deadline = time.monotonic() + timeout
            if len(raw) > 256:
                failure = "OutputLimit"
                break
    except queue.Empty:
        pass
    if not raw.startswith(b"ready\n"):
        raise IsolationError("Docker bootstrap failed. Check the local Linux engine, cgroup v2, "
                             "seccomp and image. No candidate was scored.")
    return isolation._decode(raw, size, failure)


class DockerRunner:
    def __init__(self):
        # Do not route a private evaluation through a remote Docker context.
        exe = shutil.which("docker.exe" if os.name == "nt" else "docker")
        if not exe:
            raise IsolationError("Docker CLI missing. See WINDOWS.md for the local scoring setup.")
        endpoint = ("npipe:////./pipe/docker_engine" if os.name == "nt"
                    else "unix:///var/run/docker.sock")
        self.cli = [exe, "--host", endpoint]
        self.env = {k: v for k, v in os.environ.items()
                    if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "HOME"}}
        try:
            info = subprocess.run(self.cli + ["image", "inspect", "--format", "{{.Os}} {{.Id}}", IMAGE],
                                  env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL, check=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise IsolationError(f"Local Docker image unavailable. Start the Linux engine and "
                                 f"run 'docker pull {IMAGE}' first.") from exc
        match = re.fullmatch(rb"linux (sha256:[0-9a-f]{64})", info.stdout.strip())
        if not match:
            raise IsolationError("Expected a local Linux image with a SHA-256 image ID")
        self.image_id = match[1].decode("ascii")

    def _remove(self, cli, name):
        options = dict(env=self.env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, timeout=10)
        removed = subprocess.run(cli + ["rm", "--force", name], **options)
        if removed.returncode:
            # --rm may already have won the race after the CLI exited.
            remaining = subprocess.run(cli + ["ps", "-a", "--filter", "name=" + name,
                                              "--format", "{{.Names}}"], check=True, **options)
            if remaining.stdout.strip():
                raise IsolationError(f"Could not confirm cleanup of {name}. Check the local engine.")

    def execute(self, files, payload, timeout):
        name = "codepremise-" + uuid.uuid4().hex
        job = json.dumps(dict(payload, files=files, cpu=math.ceil(timeout))).encode("ascii")
        try:
            # Empty CLI config prevents automatic proxy variables in the guest.
            with tempfile.TemporaryDirectory() as config, tempfile.TemporaryFile() as source:
                source.write(job)
                source.seek(0)
                cli = self.cli + ["--config", config]
                with subprocess.Popen(cli + _command(self.image_id, name), env=self.env,
                                      stdin=source, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL) as proc:
                    try:
                        return _monitor(proc, timeout, 2 if "world" in payload else 1)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)
                            # Killing the client alone can leave the container running.
                            self._remove(cli, name)
        except (OSError, subprocess.SubprocessError) as exc:
            raise IsolationError(f"Check local Docker and cleanup for {name}. No unisolated retry.") from exc
