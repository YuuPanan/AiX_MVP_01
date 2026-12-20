import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from os import environ
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator
from sqlalchemy import JSON, DateTime, ForeignKey, Numeric, String, UniqueConstraint, false, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .audit import audit
from .catalog import require_open_intake
from .db import Base, DB, utcnow
from .identity import CurrentUser, Operator, User, require_role
from .procurement import (
    Order, get_order, may_read_private_order_docs, require_no_approved_refund, require_order_authorization,
    require_order_state, require_verified_credit,
)
from .settings import secret

router = APIRouter(tags=["token"])
Units = Annotated[int, Field(strict=True, ge=0, le=10_000_000)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200,
                                              pattern=r"^[^\x00-\x1f\x7f]+$")]
reference_value = TypeAdapter(Reference)
ReviewReason = Literal["TIMEOUT", "INVALID_RESPONSE", "UPSTREAM_ERROR", "INTERRUPTED", "CLIENT_DISCONNECT"]
MILLION = Decimal(1_000_000)
CHAT_UNITS = {"INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "REQUEST"}
USAGE_ID_HEADER = "X-AIX-Usage-ID"
PRIMARY_PROVIDER_PREFIX = "AIX_TOKEN_"
SECOND_PROVIDER_PREFIX = "AIX_TOKEN_SECOND_"
IMAGE_PROVIDER_PREFIX = "AIX_TOKEN_IMAGE_"


class Usage(Base):
    __tablename__ = "token_usage"
    __table_args__ = (UniqueConstraint("order_id", "idempotency_key", name="uq_token_usage_idempotency"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(20))
    requested_model: Mapped[str] = mapped_column(String(200))
    provider_model: Mapped[str | None] = mapped_column(String(200))
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    upstream_usage: Mapped[dict | None] = mapped_column(JSON)
    unit: Mapped[str] = mapped_column(String(30))
    units: Mapped[int | None]
    billable_units: Mapped[int | None]
    amount: Mapped[Decimal | None] = mapped_column(Numeric(29, 8))
    currency: Mapped[str] = mapped_column(String(3))
    provider_cost: Mapped[Decimal | None] = mapped_column(Numeric(28, 14))
    provider_currency: Mapped[str] = mapped_column(String(3))
    provider_input_rate: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    provider_output_rate: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    gateway_profile: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    review_reason: Mapped[str | None] = mapped_column(String(24))
    streamed: Mapped[bool] = mapped_column(default=False, server_default=false())
    upstream_headers_ms: Mapped[int | None]
    first_content_ms: Mapped[int | None]
    elapsed_ms: Mapped[int | None]
    reconciliation_reference: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def provider_rate_per_image(self) -> Decimal | None:
        return self.provider_output_rate if self.unit == "IMAGE" else None


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: Annotated[str, Field(min_length=1, max_length=8000)]


class ChatInput(BaseModel):
    order_id: UUID
    messages: Annotated[list[Message], Field(min_length=1, max_length=16)]
    max_output_tokens: Annotated[int, Field(strict=True, ge=1, le=2048)] = 256
    stream: Annotated[bool, Field(strict=True)] = False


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


class OperatorUsageView(UsageView):
    provider_cost: Decimal | None
    provider_currency: str
    provider_input_rate: Decimal
    provider_output_rate: Decimal
    provider_rate_per_image: Decimal | None


class ChatView(BaseModel):
    output: Message
    finish_reason: str | None
    usage: UsageView


class Reconciliation(BaseModel):
    outcome: Literal["RECORDED", "NO_CHARGE"]
    evidence_ref: Reference
    provider_request_id: Reference | None = None
    provider_model: Reference | None = None
    usage: ProviderUsage | ImageUsage | None = None


@dataclass(frozen=True)
class ProviderConfig:
    endpoint: httpx.URL
    key: str
    model: str
    currency: str
    input_rate: Decimal
    output_rate: Decimal
    provider_id: str
    model_version: str
    region: str
    rate_version: str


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
        raise HTTPException(503, "Pilot provider product IDs are incomplete or invalid") from None
    return products


def read_provider_settings(prefix: str) -> ProviderConfig:
    try:
        endpoint = httpx.URL(environ[f"{prefix}PROVIDER_URL"])
        key = secret(f"{prefix}PROVIDER_KEY")
        model = reference_value.validate_python(environ[f"{prefix}PROVIDER_MODEL"])
        provider_id = reference_value.validate_python(environ[f"{prefix}PROVIDER_ID"])
        version = reference_value.validate_python(environ[f"{prefix}PROVIDER_MODEL_VERSION"])
        region = reference_value.validate_python(environ[f"{prefix}PROVIDER_REGION"])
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
        raise HTTPException(503, "Pilot provider configuration is incomplete or invalid") from None
    return ProviderConfig(endpoint, key, model, currency, input_rate, output_rate, provider_id, version, region, rate_version)


def validate_provider_settings() -> None:
    for prefix in provider_product_prefixes().values():
        read_provider_settings(prefix)


def provider_settings(product_id: str) -> ProviderConfig:
    prefix = provider_product_prefixes().get(product_id)
    if prefix is None or prefix == IMAGE_PROVIDER_PREFIX:
        raise HTTPException(503, "No pilot provider configured for this product")
    return read_provider_settings(prefix)


def image_provider_settings(product_id: str) -> ProviderConfig:
    if provider_product_prefixes().get(product_id) != IMAGE_PROVIDER_PREFIX:
        raise HTTPException(503, "No pilot image provider configured for this product")
    return read_provider_settings(IMAGE_PROVIDER_PREFIX)


def response_identifier(value: object) -> str | None:
    try:
        return reference_value.validate_python(value, strict=True)
    except ValueError:
        return None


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


def provider_adapter() -> tuple[
    Callable[[str], ProviderConfig],
    Callable[[ProviderConfig, list[Message], int], ProviderChat],
]:
    return provider_settings, call_provider


def consumed_units(db: Session, order: Order) -> int:
    return db.scalar(
        select(func.coalesce(func.sum(Usage.units), 0))
        .where(Usage.order_id == order.id, Usage.status == "RECORDED")
    )


def freeze_gateway_profile(db: Session, order: Order, config: ProviderConfig) -> dict:
    if order.snapshot["specification"].get("model_version") != config.model_version:
        raise HTTPException(409, "Configured model version does not match the order")
    profile = GatewayProfile(
        supplier_id=order.supplier_id, provider_id=config.provider_id, upstream_model=config.model,
        model_version=config.model_version, service_region=order.snapshot["service_region"],
        processing_region=config.region, rate_version=config.rate_version,
        unit_price=Decimal(order.snapshot["unit_price"]),
    ).model_dump(mode="json")
    # Keep the route comparison private without storing the upstream URL or credentials in usage.
    profile["endpoint_digest"] = sha256(str(config.endpoint).encode()).hexdigest()
    original = db.scalar(select(Usage).where(Usage.order_id == order.id, Usage.gateway_profile.is_not(None))
                         .order_by(Usage.created_at, Usage.id).limit(1))
    if original is not None and (
        original.gateway_profile != profile or original.provider_currency != config.currency
        or original.provider_input_rate != config.input_rate or original.provider_output_rate != config.output_rate
    ):
        raise HTTPException(409, "Configured provider profile or rates do not match the order's first call")
    return profile


def recorded_response_exists(db: Session, order_id: str, provider_id: str) -> bool:
    return db.scalar(select(Usage.id).where(
        Usage.order_id == order_id, Usage.status == "RECORDED", Usage.provider_request_id == provider_id,
    ).limit(1)) is not None


def record_usage(
    db: Session, order: Order, row: Usage, usage: ProviderUsage | ImageUsage, model: str, provider_id: str
) -> None:
    if isinstance(usage, ImageUsage):
        units = usage.images
        row.provider_cost = usage.images * row.provider_output_rate
    else:
        units = {
            "INPUT_TOKEN": usage.prompt_tokens,
            "OUTPUT_TOKEN": usage.completion_tokens,
            "TOKEN": usage.prompt_tokens + usage.completion_tokens,
            "REQUEST": 1,
        }[row.unit]
        row.input_tokens = usage.prompt_tokens
        row.output_tokens = usage.completion_tokens
        row.provider_cost = (
            usage.prompt_tokens * row.provider_input_rate + usage.completion_tokens * row.provider_output_rate
        ) / MILLION
    remaining = max(0, int(Decimal(order.snapshot["quantity"])) - consumed_units(db, order))
    row.status = "RECORDED"
    row.provider_model = model
    row.provider_request_id = provider_id
    row.upstream_usage = usage.model_dump(exclude_none=True)
    row.units = units
    row.billable_units = min(remaining, units)
    unit_price = row.gateway_profile["unit_price"] if row.gateway_profile else order.snapshot["unit_price"]
    row.amount = row.billable_units * Decimal(unit_price)
    row.settled_at = utcnow()


def settle_provider_call(
    db: Session, user: User | None, order_id: str, usage_id: str, *,
    elapsed_ms: int | None, response_id: str | None,
    usage: ProviderUsage | ImageUsage | None = None, model: str | None = None, reason: ReviewReason | None = None,
    upstream_headers_ms: int | None = None, first_content_ms: int | None = None,
) -> tuple[Usage, bool]:
    order = db.get(Order, order_id, with_for_update=True)
    row = db.get(Usage, usage_id, with_for_update=True)
    if row.status != "PENDING":
        return row, False
    row.elapsed_ms = elapsed_ms
    row.upstream_headers_ms = upstream_headers_ms
    row.first_content_ms = first_content_ms
    if (usage is not None and model is not None and response_id is not None
            and not recorded_response_exists(db, order_id, response_id)):
        record_usage(db, order, row, usage, model, response_id)
        audit(db, user, "order", order_id, "TOKEN_USAGE_RECORDED", {"usage_id": usage_id})
    else:
        row.status = "REVIEW_REQUIRED"
        row.review_reason = reason or "INVALID_RESPONSE"
        row.provider_request_id = response_id
        audit(db, user, "order", order_id, "TOKEN_CALL_REVIEW_REQUIRED", {
            "usage_id": usage_id, "reason": row.review_reason,
        })
    db.commit()
    return row, True


def lock_gateway_order(
    db: Session, user: User, order_id: UUID, key: UUID, model_alias: str, modality: Literal["TEXT", "IMAGE"],
) -> Order:
    order = get_order(db, user, str(order_id), lock=True)
    require_role(db, user, order.buyer_organization_id, "OWNER", "BUYER")
    existing = db.scalar(select(Usage.id).where(Usage.order_id == order.id, Usage.idempotency_key == str(key)))
    if existing is not None:
        raise HTTPException(409, "Request already recorded. See the order usage records.",
                            headers={USAGE_ID_HEADER: existing})
    require_order_state(order, "FULFILLING")
    require_open_intake(db)
    spec = order.snapshot["specification"]
    units = CHAT_UNITS if modality == "TEXT" else {"IMAGE"}
    if (
        order.market != "TOKEN_API" or spec.get("api_type") != modality
        or spec.get("model") != model_alias or order.snapshot["unit"] not in units
    ):
        raise HTTPException(409, f"Order does not match this {modality.lower()} API")
    return order


def gateway_allowance(db: Session, order: Order) -> tuple[str, int]:
    product = require_order_authorization(db, order)
    unresolved = db.scalar(
        select(Usage.id).where(Usage.order_id == order.id, Usage.status.in_(("PENDING", "REVIEW_REQUIRED")))
    )
    if unresolved:
        raise HTTPException(409, "Previous request is still pending or requires reconciliation")
    require_no_approved_refund(db, order)
    require_verified_credit(db, order)
    remaining = int(Decimal(order.snapshot["quantity"])) - consumed_units(db, order)
    if remaining <= 0:
        raise HTTPException(409, "Order usage limit reached")
    return product.id, remaining


def reserve_gateway_call(
    db: Session, user: User, order: Order, key: UUID, model_alias: str, config: ProviderConfig, *, streamed: bool = False,
) -> str:
    row = Usage(
        id=str(uuid4()), order_id=order.id, idempotency_key=str(key), requested_model=model_alias,
        status="PENDING", unit=order.snapshot["unit"], currency=order.currency, provider_currency=config.currency,
        provider_input_rate=config.input_rate, provider_output_rate=config.output_rate,
        gateway_profile=freeze_gateway_profile(db, order, config), streamed=streamed,
    )
    usage_id = row.id
    db.add(row)
    audit(db, user, "order", order.id, "TOKEN_CALL_RESERVED", {"usage_id": usage_id})
    db.commit()
    return usage_id


@router.post(
    "/model-gateway/{model_alias}/chat/completions", response_model=ChatView,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def chat(
    model_alias: Reference,
    body: ChatInput,
    db: DB,
    user: CurrentUser,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    provider=Depends(provider_adapter),
):
    order = lock_gateway_order(db, user, body.order_id, key, model_alias, "TEXT")
    if sum(len(message.content) for message in body.messages) > 16_000:
        raise HTTPException(422, "Messages exceed the pilot input limit")
    product_id, remaining = gateway_allowance(db, order)
    # shortcut: input tokens are measured upstream, any overage is recorded and capped at the order quantity.
    unit = order.snapshot["unit"]
    max_tokens = min(body.max_output_tokens, remaining) if unit in {"OUTPUT_TOKEN", "TOKEN"} else body.max_output_tokens
    settings, send = provider
    config = settings(product_id)
    order_id, user_id = order.id, user.id
    usage_id = reserve_gateway_call(db, user, order, key, model_alias, config, streamed=body.stream)

    if body.stream:
        from .token_stream import streaming_chat

        db.close()
        return streaming_chat(config, body.messages, max_tokens, user_id, order_id, usage_id)

    started = monotonic()
    result = None
    reason: ReviewReason | None = None
    response_id = None
    try:
        result = send(config, body.messages, max_tokens)
    except httpx.TimeoutException:
        reason = "TIMEOUT"
    except InvalidProviderResponse as error:
        reason = "INVALID_RESPONSE"
        response_id = error.request_id
    except httpx.HTTPStatusError as error:
        reason = "UPSTREAM_ERROR"
        response_id = response_identifier(error.response.headers.get("X-Request-ID"))
    except httpx.HTTPError:
        reason = "UPSTREAM_ERROR"
    except ValueError:
        reason = "INVALID_RESPONSE"
    elapsed_ms = int((monotonic() - started) * 1000)

    row, applied = settle_provider_call(
        db, user, order_id, usage_id, elapsed_ms=elapsed_ms, response_id=result.id if result else response_id,
        usage=result.usage if result else None, model=result.model if result else None, reason=reason,
    )
    if not applied:
        raise HTTPException(409, "Request already reconciled")
    if row.status == "REVIEW_REQUIRED":
        headers = {USAGE_ID_HEADER: usage_id}
        if reason == "TIMEOUT":
            raise HTTPException(504, "Provider timed out. Reconciliation required.", headers=headers)
        raise HTTPException(502, "Provider response could not be verified. Reconciliation required.", headers=headers)
    return {"output": result.choices[0].message, "finish_reason": result.choices[0].finish_reason, "usage": row}


@router.post("/admin/token/usage/{usage_id}/reconciliation", response_model=OperatorUsageView)
def reconcile_usage(usage_id: UUID, body: Reconciliation, db: DB, user: Operator):
    row = db.get(Usage, str(usage_id))
    if row is None:
        raise HTTPException(404, "Usage record not found")
    order = db.get(Order, row.order_id, with_for_update=True)
    db.refresh(row, with_for_update=True)
    if not (
        row.status == "REVIEW_REQUIRED"
        or (row.status == "PENDING" and row.created_at < utcnow() - timedelta(minutes=2))
    ):
        raise HTTPException(409, "Usage is active or has already been settled")
    if body.outcome == "RECORDED":
        if body.usage is None or body.provider_model is None or body.provider_request_id is None:
            raise HTTPException(422, "Upstream usage, model and request ID are required")
        if isinstance(body.usage, ImageUsage) != (row.unit == "IMAGE"):
            raise HTTPException(422, "Reconciliation usage must match the reserved billing unit")
        if row.gateway_profile and body.provider_model != row.gateway_profile["upstream_model"]:
            raise HTTPException(422, "Reconciliation model does not match the reserved call")
        if recorded_response_exists(db, row.order_id, body.provider_request_id):
            raise HTTPException(409, "Upstream response is already recorded on this order")
        record_usage(db, order, row, body.usage, body.provider_model, body.provider_request_id)
    else:
        if any(value is not None for value in (body.usage, body.provider_model, body.provider_request_id)):
            raise HTTPException(422, "Usage fields must be omitted for a no-charge reconciliation")
        row.status = "NO_CHARGE"
        row.settled_at = utcnow()
    row.reconciliation_reference = body.evidence_ref
    audit(db, user, "order", order.id, "TOKEN_CALL_RECONCILED", {"usage_id": row.id, "outcome": body.outcome})
    db.commit()
    return row


@router.get("/usage/records", response_model=list[UsageView])
def usage_records(
    order_id: UUID, db: DB, user: CurrentUser,
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
    usage_id: UUID | None = None,
):
    order = get_order(db, user, str(order_id))
    query = select(Usage).where(Usage.order_id == order.id)
    if usage_id is not None:
        query = query.where(Usage.id == str(usage_id))
    records = db.scalars(
        query.order_by(Usage.created_at, Usage.id).offset(offset).limit(limit)
    ).all()
    if may_read_private_order_docs(order, user):
        return records
    private = {"idempotency_key": None, "provider_request_id": None, "reconciliation_reference": None}
    return [UsageView.model_validate(row, from_attributes=True).model_copy(update=private) for row in records]


@router.get("/admin/token/usage", response_model=list[OperatorUsageView])
def operator_usage_records(
    order_id: UUID, db: DB, user: Operator,
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
):
    return usage_records(order_id, db, user, offset, limit)


@router.get("/usage/summary")
def usage_summary(order_id: UUID, db: DB, user: CurrentUser):
    order = get_order(db, user, str(order_id))
    if order.market != "TOKEN_API":
        raise HTTPException(404, "Token order not found")
    inputs, outputs, units, billed, amount = db.execute(
        select(
            func.coalesce(func.sum(Usage.input_tokens), 0),
            func.coalesce(func.sum(Usage.output_tokens), 0),
            func.coalesce(func.sum(Usage.units), 0),
            func.coalesce(func.sum(Usage.billable_units), 0),
            func.coalesce(func.sum(Usage.amount), 0),
        ).where(Usage.order_id == order.id, Usage.status == "RECORDED")
    ).one()
    return {
        "order_id": order.id, "input_tokens": inputs, "output_tokens": outputs, "units": units,
        "billable_units": billed, "unit": order.snapshot["unit"], "usage_amount": str(amount),
        "currency": order.currency,
    }
