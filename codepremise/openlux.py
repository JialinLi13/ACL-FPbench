"""List the OpenLux profiles offline or check their IDs with one GET /models."""
import argparse
import json
import os
from pathlib import Path
from urllib.request import Request

from . import providers
from .records import require
from .sampling import ROOT

CATALOG = ROOT / "configs/openlux.json"
BASE_URL = "https://api.openlux.ai/v1"
KEY_ENV = "OPENLUX_API_KEY"

# Pin the experimental lineup. A profile edit must not silently redirect an alias.
MODEL_IDS = {
    "sol": "gpt-6-sol",
    "luna": "gpt-6-luna",
    "terra": "gpt-5.6-terra",
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
    "gemini": "gemini-4-carbon",
    "hydrogen": "gemini-4-hydrogen",
    "deepseek": "deepseek-v4.1-flash",
    "qwen_max": "qwen3.8-max",
    "qwen_27b": "qwen3.8-27b",
    "kimi_pro": "kimi-k3.1-pro",
    "kimi_code": "kimi-k2.7-code",
    "glm": "glm-5.3",
}


def _unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "Duplicate field in OpenLux catalog")
    return obj


def load_catalog():
    """Return validated runner profiles without loading keys or accessing the network."""
    try:
        profiles = json.loads(CATALOG.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        raise ValueError("Cannot read valid OpenLux catalog JSON") from None
    require(isinstance(profiles, dict) and profiles.keys() == MODEL_IDS.keys(),
            "Expected all 14 OpenLux model aliases")
    for alias, model in MODEL_IDS.items():
        profile = profiles[alias]
        providers.validate_profile(profile)
        require(profile == dict(provider="openai_compatible", model=model, base_url=BASE_URL,
                                key_env=KEY_ENV, max_tokens=8192),
                f"Unexpected OpenLux settings for {alias}")
    return profiles


def _check_models(env_file):
    from .session import load_env

    try:
        load_env(env_file, {KEY_ENV})
    except (OSError, ValueError):
        raise ValueError("Cannot read OpenLux environment file") from None
    key = os.getenv(KEY_ENV, "").strip()
    require(key and key.isascii() and key.isprintable(), f"Missing or invalid {KEY_ENV}")
    request = Request(BASE_URL + "/models", headers={"Accept": "application/json",
                                                     "Authorization": "Bearer " + key})
    try:
        body, _ = providers._send(request, timeout=30)
    except providers.ProviderError:
        raise
    except (ValueError, RecursionError):
        raise ValueError("Invalid JSON from OpenLux /models") from None
    require(isinstance(body, dict) and body.get("error") is None
            and body.get("status", "ok") in ("ok", "success", "completed", 200)
            and body.get("object", "list") == "list" and isinstance(body.get("data"), list),
            "Invalid OpenLux /models response")
    available = set()
    for entry in body["data"]:
        model = entry.get("id") if isinstance(entry, dict) else None
        require(isinstance(model, str) and model and model.isprintable()
                and not any(c.isspace() for c in model) and model not in available,
                "Invalid or duplicate OpenLux model ID")
        available.add(model)
    missing = [model for model in MODEL_IDS.values() if model not in available]
    require(not missing, "Missing OpenLux model IDs: " + ", ".join(missing))


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", help="make one authenticated model list request")
    cli.add_argument("--env-file", type=Path, help="optional NAME=value file for --check")
    args = cli.parse_args(argv)
    if args.env_file and not args.check:
        cli.error("--env-file requires --check")
    try:
        profiles = load_catalog()
        if args.check:
            _check_models(args.env_file)
            print(f"OpenLux lists all {len(profiles)} configured model IDs. No generation requests.")
        else:
            for alias, profile in profiles.items():
                print(f"{alias}\t{profile['model']}")
    except ValueError as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
