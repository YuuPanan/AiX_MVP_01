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
from ..settings import (
    IMAGE_PROVIDER_PREFIX, PRIMARY_PROVIDER_PREFIX, SECOND_PROVIDER_PREFIX, placeholder_destination,
    secret, verified_regions_required,
)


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


def provider_bindings() -> dict[str, str]:
    prefixes = [PRIMARY_PROVIDER_PREFIX]
    for optional in (SECOND_PROVIDER_PREFIX, IMAGE_PROVIDER_PREFIX):
        if any(name.startswith(optional) for name in environ):
            prefixes.append(optional)
    bindings = {prefix: environ.get(f"{prefix}PRODUCT_ID", "") for prefix in prefixes}
    ids = list(bindings.values())
    for prefix, product_id in bindings.items():
        try:
            if str(UUID(product_id)) != product_id or ids.count(product_id) != 1:
                bindings[prefix] = ""
        except ValueError:
            bindings[prefix] = ""
    return bindings


def provider_product_prefixes() -> dict[str, str]:
    bindings = provider_bindings()
    if not all(bindings.values()):
        raise BusinessError(503, "Pilot provider product IDs are incomplete or invalid")
    return {product_id: prefix for prefix, product_id in bindings.items()}


def inspect_profile(prefix: str, *, commercial: bool) -> tuple[ProviderConfig | None, list[str]]:
    """One parser for startup, live calls and offline diagnostics. Only field names may leave the host."""
    errors = []

    def reference(field):
        try:
            return reference_value.validate_python(environ[prefix + field])
        except (KeyError, ValueError):
            errors.append(field)

    def rate(field):
        try:
            value = Decimal(environ[prefix + field])
            if value.is_finite() and 0 <= value < Decimal("100000000") and value == value.quantize(Decimal("0.00000001")):
                return value
        except (KeyError, ValueError, InvalidOperation):
            pass
        errors.append(field)

    host = ""
    try:
        raw = environ[prefix + "PROVIDER_URL"]
        endpoint = httpx.URL(raw)
        host = endpoint.host.rstrip(".").casefold()
        if (endpoint.scheme != "https" or not host or endpoint.userinfo or endpoint.fragment or endpoint.query
                or host == "sandbox.invalid" or host.endswith(".sandbox.invalid")
                or commercial and placeholder_destination(raw)):
            errors.append("PROVIDER_URL")
    except (KeyError, ValueError, httpx.InvalidURL):
        errors.append("PROVIDER_URL")
    try:
        key = secret(prefix + "PROVIDER_KEY")
        if (not key.isascii() or not key.isprintable() or " " in key or key.casefold() == "local-only"
                or key.casefold() == "staging-bootstrap-only" and (commercial or not host.endswith(".invalid"))):
            errors.append("PROVIDER_KEY")
    except ValueError:
        errors.append("PROVIDER_KEY")
    model = reference("PROVIDER_MODEL")
    if model and model.casefold() == "aix-sandbox-text":
        errors.append("PROVIDER_MODEL")
    provider_id = reference("PROVIDER_ID")
    version = reference("PROVIDER_MODEL_VERSION")
    region = reference("PROVIDER_REGION")
    country = environ.get(prefix + "PROVIDER_COUNTRY")
    if (commercial or country is not None) and country not in COUNTRIES:
        errors.append("PROVIDER_COUNTRY")
    rate_version = reference("PROVIDER_RATE_VERSION")
    currency = environ.get(prefix + "PROVIDER_CURRENCY")
    if currency not in {"USD", "CNY"}:
        errors.append("PROVIDER_CURRENCY")
    if prefix == IMAGE_PROVIDER_PREFIX:
        input_rate, output_rate = Decimal(0), rate("RATE_PER_IMAGE")
    else:
        input_rate, output_rate = rate("INPUT_RATE_PER_MILLION"), rate("OUTPUT_RATE_PER_MILLION")
    if errors:
        return None, errors
    return ProviderConfig(
        endpoint, key, model, currency, input_rate, output_rate, provider_id, version, region, rate_version, country,
    ), []


def provider_review():
    slots, routes = {}, {}
    names = {PRIMARY_PROVIDER_PREFIX: "primary", SECOND_PROVIDER_PREFIX: "secondary", IMAGE_PROVIDER_PREFIX: "image"}
    for prefix, product_id in provider_bindings().items():
        provider, errors = inspect_profile(prefix, commercial=True)
        if not product_id:
            errors.insert(0, "PRODUCT_ID")
        slots[names[prefix]] = errors
        if not errors:
            modality = "IMAGE" if prefix == IMAGE_PROVIDER_PREFIX else "TEXT"
            routes[product_id] = (provider.country, provider.model_version, modality)
    return routes, {"status": "blocked" if any(slots.values()) else "configuration_checked", "slots": slots}


def read_provider_settings(prefix: str) -> ProviderConfig:
    provider, _ = inspect_profile(prefix, commercial=False)
    if provider is None:
        raise BusinessError(503, "Pilot provider configuration is incomplete or invalid")
    return provider


def validate_provider_settings() -> None:
    for prefix in provider_product_prefixes().values():
        read_provider_settings(prefix)


def call_settings(prefix: str) -> ProviderConfig:
    config = read_provider_settings(prefix)
    if verified_regions_required() and placeholder_destination(environ[prefix + "PROVIDER_URL"]):
        raise BusinessError(503, "Pilot provider configuration is incomplete or invalid")
    return config


def provider_settings(product_id: str) -> ProviderConfig:
    prefix = provider_product_prefixes().get(product_id)
    if prefix is None or prefix == IMAGE_PROVIDER_PREFIX:
        raise BusinessError(503, "No pilot provider configured for this product")
    return call_settings(prefix)


def image_provider_settings(product_id: str) -> ProviderConfig:
    if provider_product_prefixes().get(product_id) != IMAGE_PROVIDER_PREFIX:
        raise BusinessError(503, "No pilot image provider configured for this product")
    return call_settings(IMAGE_PROVIDER_PREFIX)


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
