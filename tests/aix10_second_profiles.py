"""Check the optional second model's startup configuration on scratch PostgreSQL."""

from argparse import ArgumentParser
from decimal import Decimal
from os import environ
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from aix.main import create_app
from aix.adapters.provider import provider_settings
from aix.errors import BusinessError
from tests.scratch import verify_scratch


def settings_with(config, changes):
    return {key: value for key, value in {**config, **changes}.items() if value is not None}


def expect_start(config):
    with patch.dict(environ, config, clear=True), TestClient(create_app()) as client:
        assert client.get("/readyz").json()["status"] == "ok"


def expect_rejection(config, label):
    with patch.dict(environ, config, clear=True):
        try:
            with TestClient(create_app()):
                raise AssertionError(f"Pilot started with {label}")
        except RuntimeError as error:
            assert str(error) == "Pilot requires a valid model provider configuration", (label, str(error))
    print(f"PASS startup refuses {label}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    output = parser.parse_args().output_dir.resolve()
    root = Path(__file__).resolve().parents[1]
    if output.drive.casefold() != root.drive.casefold() or output.is_relative_to(root):
        parser.error("Place test artifacts outside the worktree on the project drive")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    primary = {key: value for key, value in environ.items() if not key.startswith("AIX_TOKEN_SECOND_")}
    primary_id = primary["AIX_TOKEN_PRODUCT_ID"]
    second_id = str(uuid4())
    second = {
        "AIX_TOKEN_SECOND_PRODUCT_ID": second_id,
        "AIX_TOKEN_SECOND_PROVIDER_URL": "https://aix-second-profile.invalid/v1/chat/completions",
        "AIX_TOKEN_SECOND_PROVIDER_MODEL": "synthetic-second-model",
        "AIX_TOKEN_SECOND_PROVIDER_ID": "synthetic-second-provider",
        "AIX_TOKEN_SECOND_PROVIDER_MODEL_VERSION": "secondary-v2",
        "AIX_TOKEN_SECOND_PROVIDER_REGION": "synthetic-second-region",
        "AIX_TOKEN_SECOND_PROVIDER_RATE_VERSION": "secondary-rates-v2",
        "AIX_TOKEN_SECOND_PROVIDER_CURRENCY": "CNY",
        "AIX_TOKEN_SECOND_INPUT_RATE_PER_MILLION": "7.125",
        "AIX_TOKEN_SECOND_OUTPUT_RATE_PER_MILLION": "13.75",
    }
    output.mkdir(parents=True, exist_ok=True)
    key_file = output / f"{second_id}.synthetic-secret"
    key_file.write_text("synthetic-secondary-initial\n", encoding="utf-8")
    second["AIX_TOKEN_SECOND_PROVIDER_KEY_FILE"] = str(key_file)
    dual = {**primary, **second}
    failures = (
        ("the initial staging key on a non-fixture route", settings_with(primary, {
            "AIX_TOKEN_PROVIDER_URL": "https://provider.example/v1/chat/completions",
            "AIX_TOKEN_PROVIDER_KEY": "staging-bootstrap-only",
        })),
        ("a partial second profile", {**primary, "AIX_TOKEN_SECOND_PROVIDER_MODEL": "partial"}),
        ("duplicate product IDs", settings_with(dual, {"AIX_TOKEN_SECOND_PRODUCT_ID": primary_id})),
        ("a noncanonical second UUID", settings_with(dual, {"AIX_TOKEN_SECOND_PRODUCT_ID": f"{{{second_id}}}"})),
        ("a missing second endpoint", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_URL": None})),
        ("a missing second key", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_KEY_FILE": None})),
        ("a second key and key file together", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_KEY": "shadow-key"})),
        ("a missing second key file", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_KEY_FILE": str(key_file) + ".missing"})),
        ("a sandbox secondary endpoint", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_URL": "https://secondary.sandbox.invalid"})),
        ("an invalid secondary currency", settings_with(dual, {"AIX_TOKEN_SECOND_PROVIDER_CURRENCY": "EUR"})),
        ("an invalid secondary rate", settings_with(dual, {"AIX_TOKEN_SECOND_OUTPUT_RATE_PER_MILLION": "NaN"})),
        ("an incomplete primary with a valid second profile", settings_with(dual, {"AIX_TOKEN_PROVIDER_MODEL": None})),
    )
    blocked = AssertionError("Startup must not contact an upstream")
    try:
        with (patch.object(httpx.HTTPTransport, "handle_request", side_effect=blocked),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=blocked)):
            expect_start(primary)
            print("PASS unchanged primary-only profile starts without provider traffic")
            expect_start(dual)
            with patch.dict(environ, dual, clear=True):
                first = provider_settings(primary_id)
                other = provider_settings(second_id)
                assert other.key == "synthetic-secondary-initial"
                assert other.key not in repr(other) and first.key not in repr(first)
                terms = other.usage_terms()
                assert not hasattr(terms, "key") and not hasattr(terms, "endpoint")
                assert other.key not in repr(terms) and str(other.endpoint) not in repr(terms)
                assert (terms.model, terms.input_rate) == (other.model, other.input_rate)
                assert other.endpoint.host == "aix-second-profile.invalid" and other.model_version == "secondary-v2"
                assert (other.currency, other.input_rate, other.output_rate) == ("CNY", Decimal("7.125"), Decimal("13.75"))
                key_file.write_text("synthetic-secondary-rotated\n", encoding="utf-8")
                assert provider_settings(second_id).key == "synthetic-secondary-rotated"
                assert provider_settings(primary_id) == first and first.key != other.key
                try:
                    provider_settings(str(uuid4()))
                except BusinessError as error:
                    assert error.status_code == 503
                else:
                    raise AssertionError("Unassigned product unexpectedly resolved to a provider")
            print("PASS dual startup, independent key-file rotation, and no fallback for an unassigned product")
            for label, config in failures:
                expect_rejection(config, label)
    finally:
        key_file.unlink()
    print(f"AIX-10 two-profile startup regression: {len(failures) + 2} passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
