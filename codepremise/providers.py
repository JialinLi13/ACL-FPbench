"""Single-turn model transports, with no SDK, persistence or automatic retries."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


_ROOTS = {
    "deepseek": "https://api.deepseek.com",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openai_compatible": None,  # require an explicit URL, including e.g. /v1
}
_MAX_BYTES = 8 * 1024 * 1024


class ProviderError(ValueError):
    """Safe for run logs. Neither provider error bodies nor headers are included."""

    def __init__(self, message, retryable=False, retry_after=None):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


def validate_profile(profile):
    """Check configuration offline. Only key *names* belong in profiles."""
    if not isinstance(profile, dict) or set(profile) - {
        "provider", "model", "key_env", "max_tokens", "effort", "base_url"
    }:
        raise ProviderError("Unexpected model settings. Use key_env for credentials.")
    for name in ("provider", "model", "key_env"):
        if not isinstance(profile.get(name), str) or not profile[name].strip():
            raise ProviderError(f"Missing model setting: {name}")
    provider = profile["provider"]
    if provider not in _ROOTS:
        raise ProviderError("Unsupported provider")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", profile["key_env"]):
        raise ProviderError("Expected an environment variable name in key_env")
    if type(profile.get("max_tokens")) is not int or profile["max_tokens"] <= 0:
        raise ProviderError("max_tokens must be a positive integer")
    if "effort" in profile and not isinstance(profile["effort"], str):
        raise ProviderError("effort must be a string")
    if provider == "gemini" and not re.fullmatch(r"[\w.-]+", profile["model"]):
        raise ProviderError("Expected a Gemini model ID without path components")
    base = profile.get("base_url", _ROOTS[provider])
    if not isinstance(base, str) or re.search(r"[\s\\?#]", base):
        raise ProviderError("Expected an API base_url without query or fragment")
    if profile["key_env"] == "OPENLUX_API_KEY" and base.rstrip("/") != "https://api.openlux.ai/v1":
        raise ProviderError("OpenLux credentials require the official OpenLux gateway")
    try:
        parsed = urlsplit(base)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ProviderError("Invalid API base_url") from None
    local = host in ("127.0.0.1", "localhost", "::1")
    if (not host or parsed.username is not None or port == 0 or
            not (parsed.scheme == "https" or (local and parsed.scheme == "http"))):
        raise ProviderError("Use HTTPS or loopback HTTP, without embedded credentials")


def _request(profile, key, system, user):
    provider, model = profile["provider"], profile["model"]
    base = profile.get("base_url", _ROOTS[provider]).rstrip("/")
    limit, effort = profile["max_tokens"], profile.get("effort")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "anthropic":
        url = base + "/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2026-10-21"})
        body = dict(model=model, system=system, max_tokens=limit,
                    messages=[{"role": "user", "content": user}])
        if effort:
            body["output_config"] = {"effort": effort}
    elif provider == "gemini":
        url = base + "/models/" + model + ":generateContent"
        headers["x-goog-api-key"] = key
        config = {"maxOutputTokens": limit}
        if effort:
            config["thinkingConfig"] = {"thinkingLevel": effort.upper()}
        body = dict(systemInstruction={"parts": [{"text": system}]},
                    contents=[{"role": "user", "parts": [{"text": user}]}],
                    generationConfig=config)
    elif provider == "openai":
        url = base + "/responses"
        headers["Authorization"] = "Bearer " + key
        body = dict(model=model, instructions=system, input=user, store=False,
                    max_output_tokens=limit)
        if effort:
            body["reasoning"] = {"effort": effort}
    else:  # DeepSeek and compatible chat endpoints
        url = base + "/chat/completions"
        headers["Authorization"] = "Bearer " + key
        body = dict(model=model, max_tokens=limit,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}])
        if effort:
            body["reasoning_effort"] = effort
    return Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # never forward credentials or prompts to a redirect destination


def _retry_after(value):
    if not value:
        return None
    if value.isascii() and value.isdigit() and len(value) < 10:
        return int(value)
    try:
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, OverflowError, TypeError):
        return None


def _send(request, timeout):
    handlers = [_NoRedirect()]
    if request.type == "http":
        handlers.append(ProxyHandler({}))  # local test servers stay local
    try:
        with build_opener(*handlers).open(request, timeout=timeout) as response:
            body = response.read(_MAX_BYTES + 1)
            headers = response.headers
    except HTTPError as error:
        with error:
            code = error.code
            delay = _retry_after((error.headers or {}).get("Retry-After"))
        raise ProviderError(f"HTTP {code}", code in (408, 409, 429) or 500 <= code < 600,
                            delay) from None
    except (OSError, HTTPException):
        raise ProviderError("Transport error or timeout", retryable=True) from None
    if len(body) > _MAX_BYTES:
        raise ProviderError("Model response exceeds 8 MiB")
    data = json.loads(body)
    request_id = (headers.get("x-request-id") or headers.get("request-id") or
                  headers.get("x-goog-request-id"))
    return data, request_id


def _visible(provider, data):
    """Select the final visible answer only. Do not retain native reasoning blocks."""
    if data.get("error") or data.get("status") in ("failed", "cancelled"):
        raise ProviderError("Provider reported a failed request")
    if provider == "anthropic":
        text = "".join(b["text"] for b in data["content"] if b["type"] == "text")
        return text, data["stop_reason"]
    if provider == "gemini":
        if not data.get("candidates") and data.get("promptFeedback", {}).get("blockReason"):
            return "", "refusal"
        item = data["candidates"][0]
        parts = item.get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought")), item["finishReason"]
    if provider == "openai":
        blocks = [b for item in data["output"] if item["type"] == "message"
                  and item.get("phase") != "commentary" for b in item["content"]]
        if any(b["type"] == "refusal" for b in blocks):
            return "".join(b.get("refusal", "") for b in blocks), "refusal"
        text = "".join(b["text"] for b in blocks if b["type"] == "output_text")
        reason = (data.get("incomplete_details") or {}).get("reason") or data["status"]
        return text, reason
    choice = data["choices"][0]
    msg = choice["message"]
    if msg.get("refusal"):
        return msg["refusal"], "refusal"
    if choice["finish_reason"] in ("insufficient_system_resource", "aborted"):
        raise ProviderError("Provider interrupted generation", retryable=True)
    text = msg["content"] or ""
    # Some compatible servers prefix content with an inline analysis block.
    text = re.sub(r"^\s*(?:<(think|analysis)>.*?(?:</\1>|\Z)\s*)+", "", text, flags=re.S | re.I)
    return text, choice["finish_reason"]


def _finish(reason):
    if reason in {"stop", "STOP", "completed", "end_turn", "stop_sequence"}:
        return "stop"
    if reason in {"length", "MAX_TOKENS", "max_output_tokens", "max_tokens",
                  "model_context_window_exceeded"}:
        return "length"
    if reason in {"refusal", "content_filter", "SAFETY", "RECITATION", "PROHIBITED_CONTENT",
                  "BLOCKLIST", "SPII", "IMAGE_SAFETY"}:
        return "refusal"
    return "other"


def _usage(provider, data):
    usage = data.get("usage") or {}
    if provider == "gemini":
        usage = data.get("usageMetadata") or {}
        inputs = usage.get("promptTokenCount", 0)
        outputs = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
    elif provider in ("deepseek", "openai_compatible"):
        inputs = usage.get("prompt_tokens", 0)
        outputs = usage.get("completion_tokens", 0)
    else:
        inputs = usage.get("input_tokens", 0)
        if provider == "anthropic":
            inputs += usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
        outputs = usage.get("output_tokens", 0)
    if any(type(n) is not int or n < 0 for n in (inputs, outputs)):
        raise ProviderError("Invalid token counts in response")
    return {"input_tokens": inputs, "output_tokens": outputs, "usage_reported": bool(usage)}


def complete(profile, system, user, *, timeout=120):
    """One POST per call. Only the caller schedules retries and saves results."""
    validate_profile(profile)
    key = os.getenv(profile["key_env"], "").strip()
    if not key or not key.isascii() or not key.isprintable():
        raise ProviderError("Missing or invalid API key in " + profile["key_env"])
    provider = profile["provider"]
    try:
        data, request_id = _send(_request(profile, key, system, user), timeout)
        text, reason = _visible(provider, data)
        model = data.get("modelVersion") or data.get("model") or "unreported"
        request_id = request_id or data.get("responseId") or data.get("id")
        if not isinstance(text, str) or not isinstance(model, str) or (
                request_id is not None and not isinstance(request_id, str)):
            raise ProviderError("Invalid model response fields")
        for field in (text, model, request_id or ""):
            field.encode("utf-8")  # reject unpaired surrogates before persisting the row
            if key in field:
                raise ProviderError("Provider echoed a credential")
        return {"text": text, "model": model, "usage": _usage(provider, data),
                "finish_reason": _finish(reason), "request_id": request_id}
    except ProviderError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        raise ProviderError("Invalid provider response or request format") from None
