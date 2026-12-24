"""Check image-provider startup and credential isolation on marked PostgreSQL."""

from argparse import ArgumentParser
from os import environ
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from aix.adapters.provider import image_provider_settings, provider_settings
from aix.errors import BusinessError
from tests.aix10_second_profiles import expect_rejection, expect_start, settings_with
from tests.scratch import verify_scratch


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    output = parser.parse_args().output_dir.resolve()
    root = Path(__file__).resolve().parents[1]
    if output.drive.casefold() != root.drive.casefold() or output.is_relative_to(root):
        parser.error("Place test artifacts outside the worktree on the project drive")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    primary = {key: value for key, value in environ.items()
               if not key.startswith(("AIX_TOKEN_SECOND_", "AIX_TOKEN_IMAGE_"))}
    product_a = primary["AIX_TOKEN_PRODUCT_ID"]
    product_b, image_id = str(uuid4()), str(uuid4())
    second = {key.replace("AIX_TOKEN_", "AIX_TOKEN_SECOND_", 1): value for key, value in primary.items()
              if key.startswith("AIX_TOKEN_")}
    second.update(AIX_TOKEN_SECOND_PRODUCT_ID=product_b, AIX_TOKEN_SECOND_PROVIDER_KEY="synthetic-second-text-key")
    output.mkdir(parents=True, exist_ok=True)
    key_file = output / f"{image_id}.synthetic-secret"
    key_file.write_text("synthetic-image-initial\n", encoding="utf-8")
    image = {
        "AIX_TOKEN_IMAGE_PRODUCT_ID": image_id,
        "AIX_TOKEN_IMAGE_PROVIDER_URL": "https://aix-image-profile.invalid/v1/images/generations",
        "AIX_TOKEN_IMAGE_PROVIDER_KEY_FILE": str(key_file),
        "AIX_TOKEN_IMAGE_PROVIDER_MODEL": "synthetic-image-model",
        "AIX_TOKEN_IMAGE_PROVIDER_ID": "synthetic-image-provider",
        "AIX_TOKEN_IMAGE_PROVIDER_MODEL_VERSION": "synthetic-image-v1",
        "AIX_TOKEN_IMAGE_PROVIDER_REGION": "synthetic-image-region",
        "AIX_TOKEN_IMAGE_PROVIDER_RATE_VERSION": "synthetic-image-price-v1",
        "AIX_TOKEN_IMAGE_PROVIDER_CURRENCY": "CNY",
        "AIX_TOKEN_IMAGE_RATE_PER_IMAGE": "0.18",
    }
    texts = {**primary, **second}
    both = {**texts, **image}
    failures = (
        ("a partial image profile", {**texts, "AIX_TOKEN_IMAGE_PROVIDER_MODEL": "partial"}),
        ("an image SKU also assigned to the primary text profile",
         settings_with(both, {"AIX_TOKEN_IMAGE_PRODUCT_ID": product_a})),
        ("an image SKU also assigned to the second text profile",
         settings_with(both, {"AIX_TOKEN_IMAGE_PRODUCT_ID": product_b})),
        ("a missing image key", settings_with(both, {"AIX_TOKEN_IMAGE_PROVIDER_KEY_FILE": None})),
        ("an image key and a key file together", settings_with(both, {"AIX_TOKEN_IMAGE_PROVIDER_KEY": "shadow-key"})),
        ("a sandbox image endpoint", settings_with(both, {"AIX_TOKEN_IMAGE_PROVIDER_URL": "https://image.sandbox.invalid"})),
        ("an invalid image rate", settings_with(both, {"AIX_TOKEN_IMAGE_RATE_PER_IMAGE": "-0.18"})),
        ("token rates substituted for a missing image rate", settings_with(both, {
            "AIX_TOKEN_IMAGE_RATE_PER_IMAGE": None, "AIX_TOKEN_IMAGE_INPUT_RATE_PER_MILLION": "1",
            "AIX_TOKEN_IMAGE_OUTPUT_RATE_PER_MILLION": "2",
        })),
    )
    blocked = AssertionError("Startup must not contact an upstream")
    try:
        with (patch.object(httpx.HTTPTransport, "handle_request", side_effect=blocked),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=blocked)):
            expect_start(texts)
            print("PASS existing two text profiles start without an image profile or provider traffic")
            expect_start({**primary, **image})
            expect_start(both)
            with patch.dict(environ, both, clear=True):
                first, other = provider_settings(product_a), provider_settings(product_b)
                assert image_provider_settings(image_id).key == "synthetic-image-initial"
                key_file.write_text("synthetic-image-rotated\n", encoding="utf-8")
                assert image_provider_settings(image_id).key == "synthetic-image-rotated"
                assert provider_settings(product_a) == first and provider_settings(product_b) == other
                for lookup, wrong_modality in ((provider_settings, image_id), (image_provider_settings, product_a)):
                    try:
                        lookup(wrong_modality)
                    except BusinessError as error:
                        assert error.status_code == 503
                    else:
                        raise AssertionError("Provider unexpectedly resolved across model types")
            print("PASS image starts independently with either one or two text profiles; image key rotation stays isolated")
            for label, settings in failures:
                expect_rejection(settings, label)
    finally:
        key_file.unlink()
    print(f"AIX-10 image configuration regression: {len(failures) + 2} passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
