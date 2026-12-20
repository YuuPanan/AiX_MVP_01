"""One sanitized product image, independent of supplier and order evidence."""

from hashlib import sha256
from io import BytesIO
from struct import error as StructError

from fastapi import APIRouter, HTTPException, Request, Response
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer
from starlette.concurrency import run_in_threadpool

from .attachments import Scanner, read_file
from .audit import audit
from .catalog import Product, get_supplier, published_products
from .db import DB, utcnow
from .identity import ActiveSession, CurrentUser, LoginSession, Organization, User, require_independent_personal, require_role


router = APIRouter(tags=["Product covers"])
MANAGEMENT_PATH = "/suppliers/{supplier_id}/products/{product_id}/cover"
FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG"}


def normalize_cover(data: bytes, content_type: str) -> bytes:
    fmt = FORMATS[content_type]
    try:
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            if max(image.size) > 8192 or image.width * image.height > 16_000_000:
                raise HTTPException(422, "Cover dimensions exceed the limit")
            if getattr(image, "is_animated", False):
                raise HTTPException(422, "Only single-frame covers are supported")
            image.verify()

        # verify() checks PNG chunks but does not decode pixels or check JPEG termination.
        end = b"\xff\xd9" if fmt == "JPEG" else b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
        if not data.endswith(end):
            raise ValueError
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            image.load()
            image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(image, in_place=True)
            clean = Image.new("RGB", image.size, "white")
            if image.has_transparency_data:
                rgba = image.convert("RGBA")
                clean.paste(rgba, mask=rgba.getchannel("A"))
            else:
                clean.paste(image)
            out = BytesIO()
            clean.save(out, "JPEG", quality=85, optimize=True)
            return out.getvalue()
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, StructError):
        raise HTTPException(422, "Invalid or damaged cover image") from None


def managed_product(db: Session, user: User, supplier_id: str, product_id: str, *, writing: bool) -> Product:
    supplier = get_supplier(db, supplier_id)
    # Membership changes lock this organization. Recheck after scanning under the same lock.
    org = db.get(Organization, supplier.organization_id, with_for_update={"read": True})
    require_role(db, user, org.id, "OWNER", "SUPPLIER")
    if writing:
        require_independent_personal(db, org)
    query = select(Product).where(Product.id == product_id, Product.supplier_id == supplier.id)
    product = db.scalar(query.with_for_update() if writing else query.options(undefer(Product.cover_image)))
    if product is None:
        raise HTTPException(404, "Product not found")
    return product


@router.post(MANAGEMENT_PATH, status_code=204)
async def upload_cover(supplier_id: str, product_id: str, request: Request, db: DB, user: CurrentUser,
                       session: ActiveSession, scanner: Scanner):
    await run_in_threadpool(managed_product, db, user, supplier_id, product_id, writing=True)
    token_hash = session.token_hash
    await run_in_threadpool(db.rollback)
    if request.headers.get("content-type", "").strip().lower() not in FORMATS:
        raise HTTPException(415, "Only JPEG and PNG covers are supported")
    _, content_type, data = await read_file(request)
    await run_in_threadpool(scanner, data)
    cover = await run_in_threadpool(normalize_cover, data, content_type)

    def persist():
        login = db.get(LoginSession, token_hash, with_for_update={"read": True})
        if login is None or login.expires_at <= utcnow():
            raise HTTPException(401, "Valid bearer token required")
        actor = db.get(User, login.user_id)
        product = managed_product(db, actor, supplier_id, product_id, writing=True)
        product.cover_image = cover
        audit(db, actor, "product", product.id, "product.cover_uploaded", {
            "size": len(cover), "sha256": sha256(cover).hexdigest(),
        })
        db.commit()

    await run_in_threadpool(persist)


def cover_response(product: Product | None) -> Response:
    if product is None or not product.cover_image:
        raise HTTPException(404, "Cover not found")
    return Response(product.cover_image, media_type="image/jpeg", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get(MANAGEMENT_PATH)
def preview_cover(supplier_id: str, product_id: str, db: DB, user: CurrentUser):
    return cover_response(managed_product(db, user, supplier_id, product_id, writing=False))


@router.get("/products/{product_id}/cover")
def public_cover(product_id: str, db: DB):
    query = published_products().where(Product.id == product_id).options(undefer(Product.cover_image))
    return cover_response(db.scalar(query))
