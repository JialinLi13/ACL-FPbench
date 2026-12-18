"""Host-side checks. No Docker engine or private benchmark material needed."""
from contextlib import redirect_stdout
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from codepremise import docker_runner as docker, experiment, isolation, results
from codepremise.protocol import Task, encode
from codepremise.session import Session


class ContainerRunnerTests(unittest.TestCase):
    def test_defaults_and_no_fallback(self):
        cli = experiment.parser()
        self.assertEqual(cli.parse_args(["score", "run"]).sandbox, "macos")
        self.assertEqual(cli.parse_args(["score", "run", "--sandbox", "docker"]).sandbox, "docker")
        with patch("shutil.which", return_value=None), patch("subprocess.Popen") as popen:
            with self.assertRaises(isolation.IsolationError):
                docker.DockerRunner()
            popen.assert_not_called()
        engine = Mock()
        with self.assertRaises(ValueError):
            isolation.run_checks({"../bad.py": ""}, "", "T", engine=engine)
        engine.execute.assert_not_called()

    def test_container_settings(self):
        compile(docker._DRIVER, "driver", "exec")
        command = docker._command("example", "test-job")
        for flag in ("--network=none", "--read-only", "--security-opt=no-new-privileges",
                     "--user=65534:65534", "--cap-drop=ALL", "--pids-limit=1",
                     "--memory=256m", "--memory-swap=256m", "--pull=never"):
            self.assertIn(flag, command)
        self.assertFalse(any(flag.startswith(("--volume", "--mount", "--privileged"))
                             for flag in command))
        with patch.dict(os.environ, {"DOCKER_HOST": "tcp://remote.invalid", "TEST_KEY": "mock"}), \
                patch("shutil.which", return_value="docker"), patch("subprocess.run") as run:
            run.return_value.stdout = b"linux sha256:" + b"0" * 64 + b"\r\n"
            runner = docker.DockerRunner()
            self.assertNotIn("TEST_KEY", runner.env)
            self.assertNotIn("DOCKER_HOST", runner.env)
            self.assertTrue(runner.cli[-1].startswith(("npipe:", "unix:")))
            run.return_value.stdout = b"windows sha256:" + b"0" * 64
            with self.assertRaises(isolation.IsolationError):
                docker.DockerRunner()

    def test_status_protocol(self):
        def response(raw, exit_code=0):
            proc = SimpleNamespace(stdout=BytesIO(raw), wait=lambda timeout: exit_code)
            return docker._monitor(proc, 1, 2)

        with self.assertRaises(isolation.IsolationError):
            response(b"", 125)
        self.assertEqual(response(b"ready\npass\nAssertionError\n"), ("pass", "AssertionError"))
        self.assertEqual(response(b"ready\npass\n", 1), ("pass", "ProcessExit"))
        self.assertEqual(response(b"ready\npass\n", 125), ("pass", "ProcessExit"))
        self.assertEqual(response(b"ready\n" + b"x" * 512), ("setup:OutputLimit",) * 2)

    def test_unfinished_container_removed_without_exposing_source_in_argv(self):
        with patch("shutil.which", return_value="docker"), patch("subprocess.run") as run, \
                patch("subprocess.Popen") as start, patch.object(docker, "_monitor", return_value=("Timeout",)):
            run.return_value.returncode = 0
            run.return_value.stdout = b"linux sha256:" + b"0" * 64
            proc = start.return_value.__enter__.return_value
            proc.poll.return_value = None
            docker.DockerRunner().execute({"sample.py": "test_marker = 5"}, {"suite": "pass"}, 1)
            command = start.call_args.args[0]
            self.assertNotIn("test_marker", " ".join(command))
            proc.kill.assert_called_once()
            name = command[command.index("--name") + 1]
            self.assertEqual(run.call_args.args[0][-3:], ["rm", "--force", name])
            runner = docker.DockerRunner()
            run.side_effect = [Mock(returncode=1), Mock(stdout=b"")]
            runner._remove(runner.cli, name)
            run.side_effect = [Mock(returncode=1), Mock(stdout=name.encode())]
            with self.assertRaises(isolation.IsolationError):
                runner._remove(runner.cli, name)

    def test_scoring_caches_are_bound_to_image_id(self):
        with TemporaryDirectory() as tmp, redirect_stdout(None):
            path = Path(tmp) / "dry-run"
            experiment.main(["prepare", str(path), "--suite", "release", "--openlux",
                             "--models", "sol", "--pairs", "P2-001", "--conditions", "N"])
            s = Session(path)
            tasks = {k: Task(t.spec, dict(zip("TF", t.files.values())), {}, "pass", {}, {})
                     for k, t in s.tasks.items()}
            with patch("codepremise.session.load_tasks", return_value=tasks):
                s.attach_evaluation(path)
            task = tasks["P2-001"]
            changed = {task.spec["allowed"][0]: "value = 42"}
            s.record(next(iter(s.requests)), "sol", "ok",
                     response=dict(model="synthetic", finish_reason="stop", usage={},
                                   text=encode(dict(files=changed, explanation="Offline fixture"))))
            engine = Mock(image_id="test-image-one")
            engine.execute.return_value = ("pass", "pass")
            summary = results.score(s, engine=engine)
            self.assertEqual(engine.execute.call_count, 2)
            self.assertEqual(summary["docker_image_id"], engine.image_id)
            results.score(s, engine=engine)
            self.assertEqual(engine.execute.call_count, 2)
            engine.image_id = "test-image-two"
            results.score(s, engine=engine)
            self.assertEqual(engine.execute.call_count, 4)
