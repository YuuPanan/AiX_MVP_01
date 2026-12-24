from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator


CHAT_UNITS = {"INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "REQUEST"}


def supports_gateway(spec: dict, unit: str, version: str, modality: str) -> bool:
    return (spec.get("model_version") == version and spec.get("api_type") == modality
            and unit in (CHAT_UNITS if modality == "TEXT" else {"IMAGE"}))


Units = Annotated[int, Field(strict=True, ge=0, le=10_000_000)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200,
                                              pattern=r"^[^\x00-\x1f\x7f]+$")]


reference_value = TypeAdapter(Reference)
ReviewReason = Literal["TIMEOUT", "INVALID_RESPONSE", "UPSTREAM_ERROR", "INTERRUPTED", "CLIENT_DISCONNECT"]
USAGE_ID_HEADER = "X-AIX-Usage-ID"


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: Annotated[str, Field(min_length=1, max_length=8000)]


class ProviderUsage(BaseModel):
    prompt_tokens: Units
    completion_tokens: Units
    total_tokens: Annotated[int, Field(strict=True, ge=0, le=20_000_000)] | None = None

    @model_validator(mode="after")
    def check_total(self):
        if self.total_tokens is not None and self.total_tokens != self.prompt_tokens + self.completion_tokens:
            raise ValueError("Upstream total tokens must equal input plus output tokens")
        return self


class ImageUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    images: Annotated[int, Field(strict=True, ge=1, le=1)]


class ProviderChoice(BaseModel):
    message: Message
    finish_reason: str | None = None


class ProviderChat(BaseModel):
    id: Reference
    model: Reference
    choices: Annotated[list[ProviderChoice], Field(min_length=1, max_length=1)]
    usage: ProviderUsage


class GatewayProfile(BaseModel):
    supplier_id: str
    provider_id: str
    upstream_model: str
    model_version: str
    service_region: str
    processing_region: str
    rate_version: str
    unit_price: Decimal


class UsageView(BaseModel):
    id: str
    order_id: str
    idempotency_key: str | None
    status: str
    requested_model: str
    provider_model: str | None
    provider_request_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    upstream_usage: ProviderUsage | ImageUsage | None
    unit: str
    units: int | None
    billable_units: int | None
    amount: Decimal | None
    currency: str
    streamed: bool
    upstream_headers_ms: int | None
    first_content_ms: int | None
    elapsed_ms: int | None
    reconciliation_reference: str | None
    gateway_profile: GatewayProfile | None
    review_reason: ReviewReason | None
    created_at: AwareDatetime
    settled_at: AwareDatetime | None


def response_identifier(value: object) -> str | None:
    try:
        return reference_value.validate_python(value, strict=True)
    except ValueError:
        return None


@dataclass(frozen=True)
class UsageTerms:
    """The provider information needed to reserve usage, without credentials or a URL."""

    model: str
    currency: str
    input_rate: Decimal
    output_rate: Decimal
    provider_id: str
    model_version: str
    region: str
    rate_version: str
    endpoint_digest: str
    country: str | None = None
