from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from .adapters.provider import (
    call_provider, image_provider_settings as image_provider_settings, InvalidProviderResponse,
    provider_settings, ProviderConfig,
)
from .audit import audit
from .db import utcnow
from .dependencies import CurrentUser, DB, Operator
from .domain.usage import (
    ImageUsage, Message, ProviderChat, ProviderUsage, Reference, response_identifier, ReviewReason,
    USAGE_ID_HEADER, UsageView,
)
from .models import Order, Usage
from .services.orders import get_order, may_read_private_order_docs
from .services.usage import (
    gateway_allowance, lock_gateway_order, record_usage, recorded_response_exists, reserve_gateway_call,
    settle_provider_call,
)
from .token_stream import streaming_chat

router = APIRouter(tags=["token"])


class ChatInput(BaseModel):
    order_id: UUID
    messages: Annotated[list[Message], Field(min_length=1, max_length=16)]
    max_output_tokens: Annotated[int, Field(strict=True, ge=1, le=2048)] = 256
    stream: Annotated[bool, Field(strict=True)] = False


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


def provider_adapter() -> tuple[
    Callable[[str], ProviderConfig],
    Callable[[ProviderConfig, list[Message], int], ProviderChat],
]:
    return provider_settings, call_provider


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
    usage_id = reserve_gateway_call(db, user, order, key, model_alias, config.usage_terms(), streamed=body.stream)

    if body.stream:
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
