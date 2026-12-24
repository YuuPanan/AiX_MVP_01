"""Reserve before provider I/O and settle once under the order and usage locks."""

from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.usage import CHAT_UNITS, USAGE_ID_HEADER, GatewayProfile, ImageUsage, ProviderUsage, ReviewReason, UsageTerms
from ..errors import BusinessError
from ..models import Order, Usage, User
from .accounts import require_role
from .billing import require_verified_credit
from .catalog import require_open_intake
from .orders import get_order, require_no_approved_refund, require_order_authorization, require_order_state


MILLION = Decimal(1_000_000)


def consumed_units(db: Session, order: Order) -> int:
    return db.scalar(
        select(func.coalesce(func.sum(Usage.units), 0))
        .where(Usage.order_id == order.id, Usage.status == "RECORDED")
    )


def freeze_gateway_profile(db: Session, order: Order, terms: UsageTerms) -> dict:
    required = order.snapshot.get("processing_country") or order.snapshot.get("required_deployment_country")
    actual = order.snapshot.get("deployment_country")
    if (required and required != terms.country) or (terms.country and actual and terms.country != actual):
        raise BusinessError(409, "Regional restriction: processing")
    if order.snapshot["specification"].get("model_version") != terms.model_version:
        raise BusinessError(409, "Configured model version does not match the order")
    profile = GatewayProfile(
        supplier_id=order.supplier_id, provider_id=terms.provider_id, upstream_model=terms.model,
        model_version=terms.model_version, service_region=order.snapshot["service_region"],
        processing_region=terms.region, rate_version=terms.rate_version,
        unit_price=Decimal(order.snapshot["unit_price"]),
    ).model_dump(mode="json")
    # Keep the route comparison private without storing the upstream URL or credentials in usage.
    profile["endpoint_digest"] = terms.endpoint_digest
    original = db.scalar(select(Usage).where(Usage.order_id == order.id, Usage.gateway_profile.is_not(None))
                         .order_by(Usage.created_at, Usage.id).limit(1))
    if original is not None and (
        original.gateway_profile != profile or original.provider_currency != terms.currency
        or original.provider_input_rate != terms.input_rate or original.provider_output_rate != terms.output_rate
    ):
        raise BusinessError(409, "Configured provider profile or rates do not match the order's first call")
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
    order = db.get(Order, order_id, with_for_update=True, populate_existing=True)
    row = db.scalar(select(Usage).where(
        Usage.order_id == order_id, Usage.id == usage_id,
    ).with_for_update().execution_options(populate_existing=True))
    if order is None or row is None:
        raise BusinessError(404, "Usage record not found")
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
        raise BusinessError(409, "Request already recorded. See the order usage records.",
                            headers={USAGE_ID_HEADER: existing})
    require_order_state(order, "FULFILLING")
    require_open_intake(db, order.market)
    spec = order.snapshot["specification"]
    units = CHAT_UNITS if modality == "TEXT" else {"IMAGE"}
    if (
        order.market != "TOKEN_API" or spec.get("api_type") != modality
        or spec.get("model") != model_alias or order.snapshot["unit"] not in units
    ):
        raise BusinessError(409, f"Order does not match this {modality.lower()} API")
    return order


def gateway_allowance(db: Session, order: Order) -> tuple[str, int]:
    product = require_order_authorization(db, order)
    unresolved = db.scalar(
        select(Usage.id).where(Usage.order_id == order.id, Usage.status.in_(("PENDING", "REVIEW_REQUIRED")))
    )
    if unresolved:
        raise BusinessError(409, "Previous request is still pending or requires reconciliation")
    require_no_approved_refund(db, order)
    require_verified_credit(db, order)
    remaining = int(Decimal(order.snapshot["quantity"])) - consumed_units(db, order)
    if remaining <= 0:
        raise BusinessError(409, "Order usage limit reached")
    return product.id, remaining


def reserve_gateway_call(
    db: Session, user: User, order: Order, key: UUID, model_alias: str, terms: UsageTerms, *, streamed: bool = False,
) -> str:
    row = Usage(
        id=str(uuid4()), order_id=order.id, idempotency_key=str(key), requested_model=model_alias,
        status="PENDING", unit=order.snapshot["unit"], currency=order.currency, provider_currency=terms.currency,
        provider_input_rate=terms.input_rate, provider_output_rate=terms.output_rate,
        gateway_profile=freeze_gateway_profile(db, order, terms), streamed=streamed,
    )
    usage_id = row.id
    db.add(row)
    audit(db, user, "order", order.id, "TOKEN_CALL_RESERVED", {"usage_id": usage_id})
    db.commit()
    return usage_id
