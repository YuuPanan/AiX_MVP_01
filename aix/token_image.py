from base64 import b64decode
from collections.abc import Iterator
import json
from struct import unpack
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID
from zlib import crc32, decompressobj, error as CompressionError

import httpx
from fastapi import APIRouter, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .db import DB
from .identity import CurrentUser
from .token import (
    USAGE_ID_HEADER, ImageUsage, InvalidProviderResponse, ProviderConfig, Reference, ReviewReason, UsageView,
    gateway_allowance, image_provider_settings, lock_gateway_order, reserve_gateway_call, response_identifier,
    settle_provider_call,
)

router = APIRouter(tags=["token"])
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_BASE64_LENGTH = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
MAX_RESPONSE_BYTES = MAX_BASE64_LENGTH + 8192
MAX_DIMENSION = 2048
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_SAMPLE_COUNTS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


class ImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000,
                                             pattern=r"^[^\x00]+$")]


class ImageData(BaseModel):
    b64_json: Annotated[str, Field(min_length=1, max_length=MAX_BASE64_LENGTH)]


class ProviderImageResponse(BaseModel):
    id: Reference | None = None
    model: Reference | None = None
    data: Annotated[list[ImageData], Field(min_length=1, max_length=1)]


class PngImage(ImageData):
    content_type: Literal["image/png"] = "image/png"


class ImageView(BaseModel):
    image: PngImage
    usage: UsageView


def png_raster_layout(header: memoryview) -> tuple[list[tuple[int, int]], int]:
    width, height, depth, color, compression, filtering, interlace = unpack(">IIBBBBB", header)
    if (
        not 1 <= width <= MAX_DIMENSION or not 1 <= height <= MAX_DIMENSION
        or depth not in PNG_DEPTHS.get(color, ())
        or compression != 0 or filtering != 0 or interlace not in (0, 1)
    ):
        raise ValueError("Invalid PNG header")
    bits = PNG_SAMPLE_COUNTS[color] * depth
    layout = []
    for x, y, dx, dy in ADAM7 if interlace else ((0, 0, 1, 1),):
        columns = (width - x + dx - 1) // dx
        rows = (height - y + dy - 1) // dy
        if columns > 0 and rows > 0:
            layout.append((1 + (columns * bits + 7) // 8, rows))
    return layout, color


def png_filter_offsets(layout: list[tuple[int, int]]) -> Iterator[int]:
    offset = 0
    for row_bytes, rows in layout:
        end = offset + rows * row_bytes
        yield from range(offset, end, row_bytes)
        offset = end


def validate_png(encoded: str) -> None:
    raw = b64decode(encoded, validate=True)
    if not raw.startswith(PNG_SIGNATURE) or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Invalid PNG size or signature")
    view = memoryview(raw)
    offset = len(PNG_SIGNATURE)
    inflated = 0
    raster_size, color = None, None
    filters = iter(())
    filter_offset = None
    palette, started, finished = False, False, False
    decoder = decompressobj()
    while offset + 12 <= len(view):
        length, kind = unpack(">I4s", view[offset:offset + 8])
        start, end = offset + 8, offset + 8 + length
        if (
            not kind.isalpha() or not kind[2:3].isupper() or end + 4 > len(view)
            or crc32(view[offset + 4:end]) != unpack(">I", view[end:end + 4])[0]
        ):
            raise ValueError("Invalid PNG chunk")
        if raster_size is None:
            if kind != b"IHDR" or length != 13:
                raise ValueError("Missing PNG header")
            layout, color = png_raster_layout(view[start:end])
            raster_size = sum(row_bytes * rows for row_bytes, rows in layout)
            filters = png_filter_offsets(layout)
            filter_offset = next(filters, None)
        elif kind == b"IDAT":
            if finished or (color == 3 and not palette):
                raise ValueError("Invalid PNG image data")
            started = True
            pending = view[start:end]
            while pending:
                previous = inflated
                decoded = decoder.decompress(pending, min(65536, raster_size - inflated + 1))
                inflated += len(decoded)
                if inflated > raster_size or decoder.unused_data:
                    raise ValueError("Invalid PNG raster size")
                while filter_offset is not None and filter_offset < inflated:
                    if decoded[filter_offset - previous] > 4:
                        raise ValueError("Invalid PNG scanline filter")
                    filter_offset = next(filters, None)
                pending = decoder.unconsumed_tail
        elif kind == b"IEND":
            if length == 0 and end + 4 == len(view) and started and decoder.eof and inflated == raster_size:
                return
            raise ValueError("Invalid PNG end")
        elif kind == b"PLTE":
            if started or palette or color in (0, 4) or length % 3 or not 3 <= length <= 768:
                raise ValueError("Invalid PNG palette")
            palette = True
        else:
            if kind[:1].isupper() or kind in {b"acTL", b"fcTL", b"fdAT", b"iCCP", b"zTXt", b"iTXt"}:
                raise ValueError("Unsupported PNG chunk")
            if started:
                finished = True
        offset = end + 4
    raise ValueError("Incomplete PNG")


def call_image_provider(config: ProviderConfig, prompt: str) -> tuple[str, str]:
    started = monotonic()
    payload = {"model": config.model, "prompt": prompt, "n": 1, "response_format": "b64_json"}
    with httpx.stream(
        "POST", config.endpoint, json=payload, timeout=10, trust_env=False, follow_redirects=False,
        headers={"Authorization": f"Bearer {config.key}", "Accept-Encoding": "identity"},
    ) as response:
        response.raise_for_status()
        request_id = response_identifier(response.headers.get("X-Request-ID"))
        media = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
        if media != "application/json" or encoding != "identity":
            raise InvalidProviderResponse(request_id)
        data = bytearray()
        for chunk in response.iter_bytes():
            if monotonic() - started > 45:
                raise httpx.ReadTimeout("Image response exceeded the time limit")
            if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                raise InvalidProviderResponse(request_id)
            data.extend(chunk)
    try:
        payload = json.loads(data)
        if isinstance(payload, dict):
            request_id = response_identifier(payload.get("id")) or request_id
        result = ProviderImageResponse.model_validate(payload)
        if request_id is None or (result.model is not None and result.model != config.model):
            raise ValueError("Image provider identity does not match")
        encoded = result.data[0].b64_json
        validate_png(encoded)
    except (ValueError, CompressionError, RecursionError):
        raise InvalidProviderResponse(request_id) from None
    return request_id, encoded


@router.post("/model-gateway/{model_alias}/images/generations", response_model=ImageView)
def generate_image(
    model_alias: Reference, body: ImageInput, db: DB, user: CurrentUser, response: Response,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
):
    order = lock_gateway_order(db, user, body.order_id, key, model_alias, "IMAGE")
    product_id, _ = gateway_allowance(db, order)
    config = image_provider_settings(product_id)
    order_id = order.id
    usage_id = reserve_gateway_call(db, user, order, key, model_alias, config)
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
