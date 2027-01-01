from datetime import datetime
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .audit import audit
from .dependencies import ActiveSession, CurrentUser, DB, DutyUser, recheck_workspace
from .models import Attachment, MAX_BYTES as MAX_BYTES, Order, User
from .services.accounts import require_role
from .services.catalog import check_supplier_access, get_supplier
from .services.documents import OrderKind, archived_contract, attachment_use
from .services.orders import BUYERS, get_order, may_read_private_order_docs, SELLERS
from .uploads import FILE_TYPES, read_file, scan_file as scan_file, Scanner

router = APIRouter(tags=["Attachments"])
Kind = Literal[OrderKind, "SUPPLIER_EVIDENCE"]
PRIVATE_ORDER_KINDS = ("PAYMENT", "REFUND")


class AttachmentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str | None
    supplier_id: str | None
    kind: Kind
    filename: str
    content_type: str
    size: int
    sha256: str
    uploaded_by: str
    created_at: datetime
    reference: str
    use_status: Literal["LINKED", "UNLINKED", "PENDING", "APPROVED", "REJECTED"] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )


Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


def authorize_upload(
    db: Session, user: User, kind: Kind, order_id: str | None, supplier_id: str | None, *, lock: bool = False,
) -> None:
    if order_id is None:
        supplier = get_supplier(db, supplier_id, lock=lock)
        check_supplier_access(db, user, supplier)
        return
    order = get_order(db, user, order_id, lock=lock)
    if user.is_operator:
        financial = kind in ("BANK_CREDIT", "REFUND")
        if user.operator_duty is not None and (user.operator_duty == "finance") != financial:
            raise HTTPException(403, "Operator duty does not allow this attachment")
        return
    if kind in ("CONTRACT", "REFUND", "BANK_CREDIT"):
        raise HTTPException(403, "Operator access required")
    if kind == "PAYMENT":
        if not may_read_private_order_docs(order, user):
            raise HTTPException(403, "Only the buying team can upload payment evidence")
        require_role(db, user, order.buyer_organization_id, *BUYERS, "FINANCE")
    elif kind == "DELIVERY":
        require_role(db, user, order.supplier_organization_id, *SELLERS)
    else:
        require_role(db, user, user.organization_id)


async def receive_attachment(
    db: Session, user: User, token_hash: str, request: Request, scanner: Scanner, kind: Kind,
    *, order_id: str | None = None, supplier_id: str | None = None,
) -> AttachmentView:
    await run_in_threadpool(authorize_upload, db, user, kind, order_id, supplier_id)
    organization_id, mode = user.organization_id, user.workspace
    await run_in_threadpool(db.rollback)
    filename, content_type, content = await read_file(request)
    await run_in_threadpool(scanner, content)
    digest = sha256(content).hexdigest()

    def persist() -> AttachmentView:
        actor = recheck_workspace(db, token_hash, organization_id, mode)
        authorize_upload(db, actor, kind, order_id, supplier_id, lock=True)
        attachment = Attachment(
            id=str(uuid4()), order_id=order_id, supplier_id=supplier_id, kind=kind,
            filename=filename, content_type=content_type, size=len(content), sha256=digest,
            data=content, uploaded_by=actor.id,
        )
        db.add(attachment)
        db.flush()
        audit(db, actor, "attachment", attachment.id, "attachment.uploaded", {
            "kind": kind, "order_id": order_id, "supplier_id": supplier_id,
        })
        view = AttachmentView.model_validate(attachment)
        db.commit()
        return view

    return await run_in_threadpool(persist)


@router.post("/orders/{order_id}/attachments", response_model=AttachmentView, status_code=201)
async def upload_order_attachment(order_id: UUID, kind: OrderKind, request: Request, db: DB, user: DutyUser,
                                  session: ActiveSession, scanner: Scanner):
    return await receive_attachment(db, user, session.token_hash, request, scanner, kind, order_id=str(order_id))


@router.post("/suppliers/{supplier_id}/attachments", response_model=AttachmentView, status_code=201)
async def upload_supplier_attachment(supplier_id: UUID, request: Request, db: DB, user: CurrentUser,
                                     session: ActiveSession, scanner: Scanner):
    return await receive_attachment(db, user, session.token_hash, request, scanner, "SUPPLIER_EVIDENCE",
                                    supplier_id=str(supplier_id))


def visible_order_attachments(order: Order, user: User):
    """Apply the same restrictions before pagination and before serving file bytes."""
    query = select(Attachment).where(Attachment.order_id == order.id)
    if not user.is_operator or user.operator_duty == "operations":
        query = query.where(Attachment.kind != "BANK_CREDIT")
    if not may_read_private_order_docs(order, user):
        query = query.where(Attachment.kind.not_in(PRIVATE_ORDER_KINDS))
    # Upload and archive are separate transactions. Only the archiving team can inspect drafts.
    if not user.is_operator or user.operator_duty == "finance":
        query = query.where(or_(Attachment.kind != "CONTRACT", archived_contract(order.id)))
    return query


@router.get("/orders/{order_id}/attachments", response_model=list[AttachmentView])
def list_order_attachments(
    order_id: UUID, db: DB, user: CurrentUser, limit: Limit = 50, offset: Offset = 0, organization_id: str | None = None,
    with_status: bool = False,
):
    order = get_order(db, user, str(order_id), organization_id=organization_id)
    query = visible_order_attachments(order, user).order_by(
        Attachment.created_at.desc(), Attachment.id.desc(),
    ).limit(limit).offset(offset)
    if not with_status:
        return db.scalars(query).all()
    return [
        AttachmentView.model_validate(file).model_copy(update={"use_status": status})
        for file, status in db.execute(query.add_columns(attachment_use(order.id)))
    ]


@router.get("/suppliers/{supplier_id}/attachments", response_model=list[AttachmentView])
def list_supplier_attachments(supplier_id: UUID, db: DB, user: CurrentUser, limit: Limit = 50, offset: Offset = 0):
    supplier = get_supplier(db, str(supplier_id))
    check_supplier_access(db, user, supplier)
    query = select(Attachment).where(Attachment.supplier_id == supplier.id)
    return db.scalars(query.order_by(Attachment.created_at.desc(), Attachment.id.desc()).limit(limit).offset(offset)).all()


def download(db: Session, user: User, attachment: Attachment) -> Response:
    content = attachment.data
    content_type = attachment.content_type
    extension = FILE_TYPES[content_type][0][0]
    filename = quote(attachment.filename, safe="")
    audit(db, user, "attachment", attachment.id, "attachment.downloaded", {
        "kind": attachment.kind, "order_id": attachment.order_id, "supplier_id": attachment.supplier_id,
    })
    db.commit()
    return Response(content, media_type=content_type, headers={
        "Content-Disposition": f"attachment; filename=\"attachment.{extension}\"; filename*=UTF-8''{filename}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/orders/{order_id}/attachments/{file_id}")
def get_order_attachment(order_id: UUID, file_id: UUID, db: DB, user: CurrentUser, organization_id: str | None = None):
    order = get_order(db, user, str(order_id), organization_id=organization_id)
    attachment = db.scalar(visible_order_attachments(order, user).where(Attachment.id == str(file_id)))
    if attachment is None:
        raise HTTPException(404, "Attachment not found")
    return download(db, user, attachment)


@router.get("/suppliers/{supplier_id}/attachments/{file_id}")
def get_supplier_attachment(supplier_id: UUID, file_id: UUID, db: DB, user: CurrentUser):
    supplier = get_supplier(db, str(supplier_id))
    check_supplier_access(db, user, supplier)
    attachment = db.get(Attachment, str(file_id))
    if attachment is None or attachment.supplier_id != supplier.id:
        raise HTTPException(404, "Attachment not found")
    return download(db, user, attachment)
