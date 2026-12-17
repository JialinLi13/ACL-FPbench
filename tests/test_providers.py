"""Offline transport tests. No credentials, network or model costs."""
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from codepremise import providers


PROFILES = json.loads((Path(__file__).resolve().parents[1] / "configs/models.json").read_text())
TOKEN = "fake-test-token-0000"
HIDDEN = "private scratch block"
COMPAT = {"provider": "openai_compatible", "model": "other/some_model", "key_env": "TEST_API_KEY",
          "base_url": "https://gateway.example.invalid/v1/", "max_tokens": 2048}


class ProvidersTest(unittest.TestCase):
    def setUp(self):
        env = {p["key_env"]: TOKEN for p in [*PROFILES.values(), COMPAT]}
        fake = patch.dict(os.environ, env, clear=True)
        fake.start()
        self.addCleanup(fake.stop)
        patcher = patch("codepremise.providers.build_opener")
        self.send = patcher.start().return_value.open
        self.addCleanup(patcher.stop)

    def call(self, alias, response, expected="stop", headers=None):
        self.send.return_value = BytesIO(json.dumps(response).encode("utf-8"))
        self.send.return_value.headers = headers or {}
        p = COMPAT if alias == "gateway" else PROFILES[alias]
        result = providers.complete(p, "system", "开发", timeout=10)
        self.assertEqual(result["finish_reason"], expected)
        request = self.send.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(self.send.call_args.kwargs["timeout"], 10)
        self.assertNotIn(TOKEN, request.full_url + request.data.decode() + json.dumps(result))
        self.assertNotIn(HIDDEN, json.dumps(result))
        body = json.loads(request.data)
        self.assertNotIn("temperature", body)
        return result, request, body

    def test_openai(self):
        response = {
            "model": "sol-version", "status": "completed", "id": "resp_test",
            "output": [{"type": "reasoning", "summary": [{"text": HIDDEN}]},
                       {"type": "message", "phase": "commentary", "content": [
                           {"type": "output_text", "text": HIDDEN}]},
                       {"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
            "usage": {"input_tokens": 50, "output_tokens": 22,
                      "output_tokens_details": {"reasoning_tokens": 20}}
        }
        result, req, data = self.call("sol", response, headers={"x-request-id": "req_001"})
        self.assertEqual(req.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(req.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(data, {"model": "gpt-6-sol", "store": False, "instructions": "system",
                                "input": "开发", "reasoning": {"effort": "medium"},
                                "max_output_tokens": 8192})
        self.assertEqual(result["text"], "ok")
        self.assertEqual(result["model"], "sol-version")
        self.assertEqual(result["request_id"], "req_001")
        self.assertEqual(result["usage"]["output_tokens"], 22)  # no double-count
        self.call("sol", dict(response, status="incomplete", output=[],
                              incomplete_details={"reason": "max_output_tokens"}), "length")
        self.call("sol", dict(response, output=[{"type": "message", "content": [
            {"type": "refusal", "refusal": "No"}]}]), "refusal")

    def test_anthropic(self):
        response = {"id": "msg-1", "stop_reason": "end_turn",
                    "content": [{"type": "thinking", "thinking": HIDDEN},
                                {"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 7, "cache_read_input_tokens": 8, "output_tokens": 9}}
        for alias in ("sonnet", "opus"):
            result, req, data = self.call(alias, response)
            self.assertEqual(req.full_url, "https://api.anthropic.com/v1/messages")
            self.assertEqual(req.get_header("X-api-key"), TOKEN)
            self.assertTrue(req.get_header("Anthropic-version"))
            self.assertEqual(data["output_config"]["effort"], PROFILES[alias]["effort"])
            self.assertEqual(data["system"], "system")
            self.assertEqual(data["messages"], [{"role": "user", "content": "开发"}])
            self.assertEqual(result["text"], "ok")
            self.assertEqual(result["request_id"], "msg-1")
            self.assertEqual(result["usage"]["input_tokens"], 15)

    def test_deepseek_and_gateway(self):
        reply = {"choices": [{"message": {"reasoning_content": HIDDEN,
                                          "content": "<think>" + HIDDEN + "</think>ok"},
                              "finish_reason": "length"}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
        result, req, data = self.call("deepseek", reply, "length")
        self.assertEqual(req.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(data["messages"], [{"role": "system", "content": "system"},
                                            {"role": "user", "content": "开发"}])
        self.assertEqual(data["reasoning_effort"], "high")
        self.assertEqual(result["text"], "ok")
        self.assertEqual(result["usage"]["output_tokens"], 4)
        _, req, data = self.call("gateway", reply, "length")
        self.assertEqual(req.full_url, COMPAT["base_url"] + "chat/completions")
        self.assertNotIn("reasoning_effort", data)
        reply["choices"][0]["finish_reason"] = "insufficient_system_resource"
        with self.assertRaises(providers.ProviderError) as ctx:
            self.call("deepseek", reply)
        self.assertTrue(ctx.exception.retryable)

    def test_compatible_visible_content_only(self):
        for text, visible in (("<analysis>" + HIDDEN, ""), ("<think>1</think> <analysis>" +
                                                            HIDDEN + "</analysis>ok", "ok")):
            reply = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
            result, _, _ = self.call("gateway", reply)
            self.assertEqual(result["text"], visible)
            self.assertFalse(result["usage"]["usage_reported"])

    def test_gemini(self):
        response = {"responseId": "abc", "modelVersion": "carbon-v1",
                    "candidates": [{"content": {"parts": [
                        {"thought": True, "text": HIDDEN}, {"text": "ok"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 3,
                                      "thoughtsTokenCount": 7}}
        result, req, data = self.call("gemini", response)
        self.assertTrue(req.full_url.endswith("/v1beta/models/gemini-4-carbon:generateContent"))
        self.assertEqual(req.get_header("X-goog-api-key"), TOKEN)
        self.assertEqual(data["systemInstruction"]["parts"][0]["text"], "system")
        self.assertEqual(data["contents"][0]["parts"][0]["text"], "开发")
        self.assertEqual(data["generationConfig"]["maxOutputTokens"], 4096)
        self.assertEqual(result["text"], "ok")
        self.assertEqual(result["model"], "carbon-v1")
        self.assertEqual(result["usage"]["output_tokens"], 10)
        self.call("gemini", {"promptFeedback": {"blockReason": "SAFETY"}}, "refusal")

    def test_network_and_http_errors_do_not_echo_body_key_or_url(self):
        for code in (301, 400, 401, 429, 502):
            self.send.side_effect = HTTPError("https://example.invalid/" + TOKEN, code, TOKEN,
                                              {"Retry-After": "7"}, BytesIO(TOKEN.encode()))
            with self.assertRaises(providers.ProviderError) as ctx:
                self.call("sonnet", {})
            self.assertNotIn(TOKEN, str(ctx.exception))
            self.assertEqual(ctx.exception.retryable, code in (429, 502))
            self.assertEqual(ctx.exception.retry_after, 7)
        self.send.side_effect = TimeoutError(TOKEN)
        with self.assertRaises(providers.ProviderError) as ctx:
            self.call("sol", {})
        self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertTrue(ctx.exception.retryable)

    def test_bad_response_or_echoed_key(self):
        for value in ({"error": {"message": TOKEN}}, [], {"choices": []},
                      {"choices": [{"message": {"content": TOKEN}, "finish_reason": "stop"}]}):
            with self.assertRaises(providers.ProviderError) as ctx:
                self.call("deepseek", value)
            self.assertNotIn(TOKEN, str(ctx.exception))

    def test_offline_config_and_no_redirects(self):
        self.assertIsNone(providers._NoRedirect().redirect_request(None))
        os.environ.clear()
        providers.validate_profile(dict(COMPAT, base_url="http://127.0.0.1:8000/v1"))
        for url in ("http://example.org", "https://user:pw@example.org",
                    "https://example.org?key=dummy", "file:///tmp/other", "http://localhost.fake"):
            with self.assertRaises(providers.ProviderError):
                providers.validate_profile(dict(COMPAT, base_url=url))
        with self.assertRaises(providers.ProviderError):
            providers.validate_profile(dict(COMPAT, api_key=TOKEN))
        with self.assertRaises(providers.ProviderError):
            providers.complete(COMPAT, "system", "prompt")
        self.send.assert_not_called()
