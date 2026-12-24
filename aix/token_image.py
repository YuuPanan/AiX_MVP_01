from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from .adapters.images import call_image_provider, ImageData
from .adapters.provider import image_provider_settings, InvalidProviderResponse
from .dependencies import CurrentUser, DB
from .domain.usage import ImageUsage, Reference, response_identifier, ReviewReason, USAGE_ID_HEADER, UsageView
from .services.usage import gateway_allowance, lock_gateway_order, reserve_gateway_call, settle_provider_call

router = APIRouter(tags=["token"])


class ImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000,
                                             pattern=r"^[^\x00]+$")]


class PngImage(ImageData):
    content_type: Literal["image/png"] = "image/png"


class ImageView(BaseModel):
    image: PngImage
    usage: UsageView


@router.post("/model-gateway/{model_alias}/images/generations", response_model=ImageView)
def generate_image(
    model_alias: Reference, body: ImageInput, db: DB, user: CurrentUser, response: Response,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
):
    order = lock_gateway_order(db, user, body.order_id, key, model_alias, "IMAGE")
    product_id, _ = gateway_allowance(db, order)
    config = image_provider_settings(product_id)
    order_id = order.id
    usage_id = reserve_gateway_call(db, user, order, key, model_alias, config.usage_terms())
    started = monotonic()
    reason: ReviewReason | None = None
    response_id = None
    encoded = None
    try:
        response_id, encoded = call_image_provider(config, body.prompt)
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

    row, applied = settle_provider_call(
        db, user, order_id, usage_id, elapsed_ms=int((monotonic() - started) * 1000),
        response_id=response_id, model=config.model, reason=reason,
        usage=ImageUsage(images=1) if encoded is not None else None,
    )
    headers = {USAGE_ID_HEADER: usage_id}
    if not applied:
        raise HTTPException(409, "Request already reconciled", headers=headers)
    if row.status == "REVIEW_REQUIRED":
        if reason == "TIMEOUT":
            raise HTTPException(504, "Provider timed out. Reconciliation required.", headers=headers)
        raise HTTPException(502, "Provider response could not be verified. Reconciliation required.", headers=headers)
    response.headers.update(headers)
    return {"image": PngImage(b64_json=encoded), "usage": row}
