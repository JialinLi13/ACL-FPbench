"""OpenLux catalog, chat and model discovery tests. No network or local credentials."""
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from codepremise import openlux, providers

TOKEN = "fake-openlux-test-token"
KEY_ENV = "OPENLUX_API_KEY"
URL = "https://api.openlux.ai/v1"


def model_list():
    return {"object": "list", "data": [{"id": model} for model in openlux.MODEL_IDS.values()]}


class OpenLuxTest(unittest.TestCase):
    def setUp(self):
        env = patch("os.environ", {KEY_ENV: TOKEN})
        env.start()
        self.addCleanup(env.stop)
        opener = patch("codepremise.providers.build_opener")
        self.send = opener.start().return_value.open
        self.addCleanup(opener.stop)

    def reply(self, body):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send.return_value = BytesIO(raw)
        self.send.return_value.headers = {"x-request-id": "request-test"}

    def cli_error(self, args):
        log = StringIO()
        with redirect_stdout(log), redirect_stderr(log), self.assertRaises(SystemExit) as ctx:
            openlux.main(args)
        self.assertNotEqual(ctx.exception.code, 0)
        self.assertNotIn(TOKEN, log.getvalue())
        return log.getvalue()

    def test_offline_default_and_explicit_check_required(self):
        out = StringIO()
        with patch("codepremise.session.load_env") as read, patch("os.getenv") as getenv:
            with redirect_stdout(out):
                openlux.main([])
            self.cli_error(["--env-file", "ignored.env"])
            self.cli_error(["--ch"])
            read.assert_not_called()
            getenv.assert_not_called()
        self.assertEqual(out.getvalue().splitlines(),
                         [f"{k}\t{v}" for k, v in openlux.MODEL_IDS.items()])
        self.send.assert_not_called()

    def test_reject_catalog_drift_before_reading_keys(self):
        profiles = openlux.load_catalog()
        bad = [[], {}, dict(profiles, extra=profiles["sol"])]
        for change in ({"base_url": "https://other.example.invalid/v1"}, {"key_env": "ANOTHER_KEY"},
                       {"model": "wrong-id"}, {"provider": "openai"}, {"max_tokens": 8192.0},
                       {"effort": "high"}, {"api_key": TOKEN}):
            bad.append(dict(profiles, sol=dict(profiles["sol"], **change)))
        duplicate = '{"sol": {}, ' + json.dumps(profiles)[1:]
        with patch("codepremise.openlux.CATALOG") as source, patch("codepremise.session.load_env") as read:
            for raw in ["{", duplicate] + [json.dumps(value) for value in bad]:
                source.read_text.return_value = raw
                self.cli_error(["--check"])
            read.assert_not_called()
        self.send.assert_not_called()

    def test_all_chat_requests_and_responses(self):
        profiles = openlux.load_catalog()
        self.assertEqual(len(profiles), 14)
        self.assertEqual(len(set(openlux.MODEL_IDS.values())), 14)
        for alias, model in openlux.MODEL_IDS.items():
            with self.subTest(alias=alias):
                self.reply({"model": model, "choices": [{"finish_reason": "stop", "message": {
                    "reasoning_content": "hidden", "content": "<think>private</think>回答"}}],
                    "usage": {"prompt_tokens": 13, "completion_tokens": 8}})
                result = providers.complete(profiles[alias], "system", "问题", timeout=20)
                request = self.send.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.full_url, URL + "/chat/completions")
                self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
                self.assertEqual(request.get_header("Content-type"), "application/json")
                self.assertEqual(json.loads(request.data), {
                    "model": model, "max_tokens": 8192,
                    "messages": [{"role": "system", "content": "system"},
                                 {"role": "user", "content": "问题"}]})
                self.assertEqual(result, {"model": model, "text": "回答", "finish_reason": "stop",
                                          "request_id": "request-test", "usage": {
                                              "input_tokens": 13, "output_tokens": 8,
                                              "usage_reported": True}})
        self.assertEqual(self.send.call_count, 14)

    def test_chat_errors_do_not_leak_credentials(self):
        profile = openlux.load_catalog()["sol"]
        for value in (b"invalid", {"error": {"message": TOKEN}}, {"choices": []},
                      {"choices": [{"finish_reason": "stop", "message": {"content": TOKEN}}]}):
            self.reply(value)
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.complete(profile, "system", "prompt")
            self.assertNotIn(TOKEN, str(ctx.exception))

    def test_check_uses_one_authenticated_get_and_allows_other_models(self):
        body = model_list()
        body["data"].append({"id": "another-model"})
        self.reply(body)
        os.environ.clear()
        out = StringIO()
        with TemporaryDirectory() as temp, redirect_stdout(out):
            path = Path(temp) / "test.env"
            path.write_text(f"OTHER_KEY=ignored\n{KEY_ENV}='{TOKEN}'\n", encoding="utf-8")
            openlux.main(["--check", "--env-file", str(path)])
        self.assertNotIn("OTHER_KEY", os.environ)
        self.send.assert_called_once()
        request = self.send.call_args.args[0]
        self.assertEqual(request.full_url, URL + "/models")
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertIn("14", out.getvalue())
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertNotIn("another-model", out.getvalue())

    def test_missing_or_invalid_credentials_never_send(self):
        for value in ("", "  ", "bad\nkey", "非ASCII"):
            os.environ[KEY_ENV] = value
            self.assertIn(KEY_ENV, self.cli_error(["--check"]))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "test.env"
            self.cli_error(["--check", "--env-file", str(path)])
            path.write_text(TOKEN, encoding="utf-8")
            self.cli_error(["--check", "--env-file", str(path)])
        self.send.assert_not_called()

    def test_check_fails_on_missing_or_malformed_models(self):
        missing = model_list()
        absent = missing["data"].pop()["id"]
        self.reply(missing)
        self.assertIn(absent, self.cli_error(["--check"]))
        valid = model_list()
        for value in (b"not JSON", [], {}, {"data": {}}, {"data": []},
                      dict(valid, error={"message": TOKEN}), dict(valid, status="failed"),
                      dict(valid, status="error"), dict(valid, object="completion")):
            self.reply(value)
            self.cli_error(["--check"])
        for extra in (None, {}, {"id": 0}, {"id": " "}, {"id": "invalid\n"}, valid["data"][0]):
            self.reply({"data": valid["data"] + [extra]})
            self.cli_error(["--check"])

    def test_check_transport_errors_are_redacted_and_never_retried(self):
        for code in (302, 401, 429, 500):
            self.send.side_effect = HTTPError(URL, code, TOKEN, {}, BytesIO(TOKEN.encode()))
            self.assertIn(f"HTTP {code}", self.cli_error(["--check"]))
        self.send.side_effect = TimeoutError(TOKEN)
        self.assertIn("timeout", self.cli_error(["--check"]))
        self.assertEqual(self.send.call_count, 5)
