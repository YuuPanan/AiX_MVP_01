"""Synthetic offline gateway onboarding. No database, DNS, or real provider is required."""

import json
from os import environ
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx

from aix.adapters.provider import call_provider, InvalidProviderResponse, provider_settings
from aix.domain.usage import Message
from aix.errors import BusinessError
from tests.aix07_recovery import PROFILE


def check(settings, status):
    env = {k: v for k, v in environ.items() if not k.startswith(("AIX_", "DATABASE_URL"))}
    result = subprocess.run([sys.executable, "-B", "-m", "aix", "provider-check"],
                            capture_output=True, text=True, env={**env, **settings}, timeout=30)
    assert result.returncode == status and not result.stderr, "Unexpected exit or raw diagnostic"
    assert all(value not in result.stdout for key, value in settings.items() if key.endswith((
        "PROVIDER_URL", "PROVIDER_KEY", "PROVIDER_KEY_FILE", "PRODUCT_ID",
    )))
    report = json.loads(result.stdout)
    assert report["status"] == ("blocked" if status else "configuration_checked")
    return report["slots"]


def main():
    text = {k: v for k, v in PROFILE.items() if k.startswith("AIX_TOKEN_")}
    text.update(AIX_TOKEN_PROVIDER_URL="https://synthetic-gateway.internal/v1/chat/completions",
                AIX_TOKEN_PROVIDER_COUNTRY="SG")
    assert check(text, 0) == {"primary": []}
    assert {"PRODUCT_ID", "PROVIDER_URL", "PROVIDER_KEY", "PROVIDER_COUNTRY"} <= set(check({}, 2)["primary"])
    invalid = dict(text, AIX_TOKEN_PROVIDER_URL="https://a.example.org/v1", AIX_TOKEN_PROVIDER_KEY="one\ntwo",
                   AIX_TOKEN_PROVIDER_COUNTRY="XX", AIX_TOKEN_OUTPUT_RATE_PER_MILLION="NaN",
                   AIX_TOKEN_SECOND_PRODUCT_ID=text["AIX_TOKEN_PRODUCT_ID"])
    bad = check(invalid, 2)
    assert {"PRODUCT_ID", "PROVIDER_KEY", "PROVIDER_COUNTRY", "OUTPUT_RATE_PER_MILLION", "PROVIDER_URL"} <= set(bad["primary"])
    assert "PRODUCT_ID" in bad["secondary"]
    names = {key.replace("AIX_TOKEN_", "AIX_TOKEN_IMAGE_"): value for key, value in text.items()
             if not key.endswith(("PER_MILLION", "PROVIDER_KEY"))}
    with TemporaryDirectory() as folder:
        keyfile = Path(folder) / "private.key"
        keyfile.write_text("synthetic-image-credential\n")
        names.update(AIX_TOKEN_IMAGE_PRODUCT_ID=str(uuid4()), AIX_TOKEN_IMAGE_PROVIDER_KEY_FILE=str(keyfile),
                     AIX_TOKEN_IMAGE_PROVIDER_URL="https://synthetic-gateway.internal/v1/images/generations",
                     AIX_TOKEN_IMAGE_RATE_PER_IMAGE="0.01")
        assert check({**text, **names}, 0) == {"primary": [], "image": []}
        names.update(AIX_TOKEN_IMAGE_PROVIDER_KEY="dual-source", AIX_TOKEN_IMAGE_RATE_PER_IMAGE="0.000000001")
        assert set(check({**text, **names}, 2)["image"]) == {"PROVIDER_KEY", "RATE_PER_IMAGE"}
    print("PASS redacted offline primary, secondary and image diagnostics, duplicate SKU, rate, region and secret-file handling")

    product_id = text["AIX_TOKEN_PRODUCT_ID"]
    # Preserve platform TLS initialization while excluding all real provider and database settings.
    env = {k: v for k, v in environ.items() if not k.startswith(("AIX_", "DATABASE_URL"))}
    with patch.dict(environ, {**env, **text, "AIX_REQUIRE_VERIFIED_REGIONS": "1"}, clear=True):
        for url in ("https://api.invalid", "https://a.example.net", "https://sub.localhost",
                    "https://127.0.0.2", "https://[::1]", "https://127.0.0.1", "https://api.test",
                    "https://bad name.internal/path", "https://host.internal:0", "https://host.internal:65536",
                    "https://127.1/path", "https://bad..internal", "https://provider.internal/v1?",
                    "https://provider.internal/path#"):
            with patch.dict(environ, AIX_TOKEN_PROVIDER_URL=url):
                try:
                    provider_settings(product_id)
                except BusinessError:
                    continue
                raise AssertionError("Placeholder accepted in strict mode")
        config = provider_settings(product_id)
        assert config.key not in repr(config) and str(config.endpoint) not in repr(config)
        data = {"id": "synthetic-upstream-01", "model": config.model, "choices": [
            {"message": {"role": "assistant", "content": "QA only"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}}

        def transport(req):
            assert req.method == "POST" and req.url == config.endpoint
            assert req.headers["Authorization"] == f"Bearer {config.key}"
            assert json.loads(req.content) == {"model": config.model, "messages": [{"role": "user", "content": "QA"}],
                                               "stream": False, "max_tokens": 8}
            return httpx.Response(200, json=data)

        with patch.object(httpx.HTTPTransport, "handle_request", side_effect=transport) as send:
            msg = Message(role="user", content="QA")
            assert call_provider(config, [msg], 8).usage.total_tokens == 13
            data["model"] = "another-model"
            try:
                call_provider(config, [msg], 8)
            except InvalidProviderResponse as error:
                assert error.request_id == data["id"]
            else:
                raise AssertionError("Incorrect model accepted")
            assert send.call_count == 2
    print("PASS strict placeholders and actual HTTP adapter payload, authentication, tokens and mismatch via mock transport")


if __name__ == "__main__":
    main()
