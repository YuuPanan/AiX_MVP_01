import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from os import environ
from time import monotonic
from uuid import UUID

import httpx

from ..domain.regions import COUNTRIES
from ..domain.usage import Message, ProviderChat, UsageTerms, reference_value, response_identifier
from ..errors import BusinessError
from ..settings import IMAGE_PROVIDER_PREFIX, PRIMARY_PROVIDER_PREFIX, SECOND_PROVIDER_PREFIX, secret


@dataclass(frozen=True)
class ProviderConfig:
    endpoint: httpx.URL = field(repr=False)
    key: str = field(repr=False)
    model: str
    currency: str
    input_rate: Decimal
    output_rate: Decimal
    provider_id: str
    model_version: str
    region: str
    rate_version: str
    country: str | None = None

    def usage_terms(self) -> UsageTerms:
        return UsageTerms(
            model=self.model, currency=self.currency, input_rate=self.input_rate, output_rate=self.output_rate,
            provider_id=self.provider_id, model_version=self.model_version, region=self.region,
            rate_version=self.rate_version, country=self.country, endpoint_digest=sha256(str(self.endpoint).encode()).hexdigest(),
        )


def provider_product_prefixes() -> dict[str, str]:
    prefixes = [PRIMARY_PROVIDER_PREFIX]
    for optional in (SECOND_PROVIDER_PREFIX, IMAGE_PROVIDER_PREFIX):
        if any(name.startswith(optional) for name in environ):
            prefixes.append(optional)
    products = {}
    try:
        for prefix in prefixes:
            product_id = environ[f"{prefix}PRODUCT_ID"]
            if str(UUID(product_id)) != product_id or product_id in products:
                raise ValueError
            products[product_id] = prefix
    except (KeyError, ValueError):
        raise BusinessError(503, "Pilot provider product IDs are incomplete or invalid") from None
    return products


def read_provider_settings(prefix: str) -> ProviderConfig:
    try:
        endpoint = httpx.URL(environ[f"{prefix}PROVIDER_URL"])
        key = secret(f"{prefix}PROVIDER_KEY")
        model = reference_value.validate_python(environ[f"{prefix}PROVIDER_MODEL"])
        provider_id = reference_value.validate_python(environ[f"{prefix}PROVIDER_ID"])
        version = reference_value.validate_python(environ[f"{prefix}PROVIDER_MODEL_VERSION"])
        region = reference_value.validate_python(environ[f"{prefix}PROVIDER_REGION"])
        country = environ.get(f"{prefix}PROVIDER_COUNTRY")
        if country is not None and country not in COUNTRIES:
            raise ValueError
        rate_version = reference_value.validate_python(environ[f"{prefix}PROVIDER_RATE_VERSION"])
        currency = environ[f"{prefix}PROVIDER_CURRENCY"]
        if prefix == IMAGE_PROVIDER_PREFIX:
            input_rate = Decimal(0)
            output_rate = Decimal(environ[f"{prefix}RATE_PER_IMAGE"])
        else:
            input_rate = Decimal(environ[f"{prefix}INPUT_RATE_PER_MILLION"])
            output_rate = Decimal(environ[f"{prefix}OUTPUT_RATE_PER_MILLION"])
        host = endpoint.host.rstrip(".").casefold()
        if (
            endpoint.scheme != "https" or not endpoint.host or endpoint.userinfo or endpoint.fragment
            or endpoint.query or not key.strip()
            or (key.strip().casefold() == "staging-bootstrap-only" and not host.endswith(".invalid"))
            or host == "sandbox.invalid" or host.endswith(".sandbox.invalid")
            or key.strip().casefold() == "local-only" or model.casefold() == "aix-sandbox-text"
            or currency not in {"USD", "CNY"}
            or any(
                not rate.is_finite() or not 0 <= rate < Decimal("100000000")
                or rate != rate.quantize(Decimal("0.00000001"))
                for rate in (input_rate, output_rate)
            )
        ):
            raise ValueError
    except (KeyError, ValueError, InvalidOperation, httpx.InvalidURL):
        raise BusinessError(503, "Pilot provider configuration is incomplete or invalid") from None
    return ProviderConfig(endpoint, key, model, currency, input_rate, output_rate, provider_id, version, region, rate_version, country)


def validate_provider_settings() -> None:
    for prefix in provider_product_prefixes().values():
        read_provider_settings(prefix)


def provider_settings(product_id: str) -> ProviderConfig:
    prefix = provider_product_prefixes().get(product_id)
    if prefix is None or prefix == IMAGE_PROVIDER_PREFIX:
        raise BusinessError(503, "No pilot provider configured for this product")
    return read_provider_settings(prefix)


def image_provider_settings(product_id: str) -> ProviderConfig:
    if provider_product_prefixes().get(product_id) != IMAGE_PROVIDER_PREFIX:
        raise BusinessError(503, "No pilot image provider configured for this product")
    return read_provider_settings(IMAGE_PROVIDER_PREFIX)


class InvalidProviderResponse(ValueError):
    def __init__(self, request_id: str | None):
        self.request_id = request_id


def call_provider(
    config: ProviderConfig, messages: list[Message], max_tokens: int
) -> ProviderChat:
    started = monotonic()
    payload = {
        "model": config.model,
        "messages": [message.model_dump() for message in messages],
        "max_tokens": max_tokens,
        "stream": False,
    }
    with httpx.stream(
        "POST", config.endpoint, headers={"Authorization": f"Bearer {config.key}", "Accept-Encoding": "identity"},
        json=payload, timeout=10, trust_env=False, follow_redirects=False,
    ) as response:
        response.raise_for_status()
        request_id = response_identifier(response.headers.get("X-Request-ID"))
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 512_000 or monotonic() - started > 45:
                raise InvalidProviderResponse(request_id)
    try:
        payload = json.loads(data)
        if isinstance(payload, dict):
            request_id = response_identifier(payload.get("id")) or request_id
        result = ProviderChat.model_validate(payload)
    except ValueError:
        raise InvalidProviderResponse(request_id) from None
    if (result.model != config.model or result.choices[0].message.role != "assistant"
            or result.usage.completion_tokens > max_tokens):
        raise InvalidProviderResponse(request_id)
    return result
