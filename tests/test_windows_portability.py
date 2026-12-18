"""Offline checks for native Windows collection and cross-machine handoff."""
from contextlib import redirect_stdout
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from codepremise import experiment, session
from codepremise.sampling import ROOT


class PortabilityTests(unittest.TestCase):
    def test_second_process_cannot_enter_until_exception_releases_lock(self):
        script = """
import sys
from pathlib import Path
from codepremise.session import exclusive
try:
    with exclusive(Path(sys.argv[1])):
        print("acquired")
except ValueError as exc:
    print(exc)
"""

        def probe():
            return subprocess.check_output(
                [sys.executable, "-B", "-c", script, str(folder)], cwd=ROOT,
                timeout=10, encoding="utf-8").strip()

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "interrupt"):
                with session.exclusive(folder):
                    self.assertEqual(probe(), "Another process is using this run")
                    raise RuntimeError("interrupt")
            self.assertEqual(probe(), "acquired")

    def test_windows_locks_first_byte_even_for_nonempty_lock_file(self):
        calls = []

        def locking(fd, mode, size):
            calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), size))

        windows = SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / ".lock").write_bytes(b"existing")
            with patch.object(session, "os", SimpleNamespace(name="nt")), \
                    patch.dict(sys.modules, msvcrt=windows), session.exclusive(folder):
                self.assertEqual(calls, [(windows.LK_NBLCK, 0, 1)])
            self.assertEqual(calls[-1], (windows.LK_UNLCK, 0, 1))

    def test_bom_and_crlf_preserve_environment_precedence(self):
        with TemporaryDirectory() as tmp, patch("os.environ", {"EXISTING": "process"}) as env:
            path = Path(tmp) / "本地 配置.env"
            path.write_bytes("TEST_KEY='fixture'\r\nEXISTING=file\r\nOTHER=ignored\r\n".encode("utf-8-sig"))
            session.load_env(path, {"TEST_KEY", "EXISTING"})
            self.assertEqual(env, {"TEST_KEY": "fixture", "EXISTING": "process"})

    def test_moved_public_run_resumes_from_utf8_journal(self):
        with TemporaryDirectory() as tmp, redirect_stdout(None):
            original = Path(tmp) / "采集 目录"
            experiment.main(["prepare", str(original), "--openlux", "--suite", "release",
                             "--models", "sol", "--pairs", "P1-001", "--conditions", "N"])
            run = session.Session(original)
            self.assertIsNone(run.meta["root"])
            first, pending = list(run.queue(False))
            uid = first[0]
            response = dict(text="测试回复", model="fixture", finish_reason="stop", usage={})
            run.record(uid, "sol", "started")
            run.record(uid, "sol", "ok", response=response)
            for name in ("run.json", "manifest.jsonl", "requests.jsonl", "responses.jsonl"):
                data = (original / name).read_bytes()
                self.assertTrue(data.endswith(b"\n"))
                self.assertNotIn(b"\r", data)

            # Simulate a journal originating from an older CRLF writer.
            run.events.write_bytes(run.events.read_bytes().replace(b"\n", b"\r\n"))
            moved = original.rename(Path(tmp) / "移交 目录")
            resumed = session.Session(moved)
            self.assertEqual(resumed.answer(uid), response)
            self.assertEqual(list(resumed.queue(False, retry=True)), [pending])
