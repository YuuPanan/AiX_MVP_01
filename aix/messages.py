from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, case, func, literal, select, tuple_, union_all,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, mapped_column

from .audit import AuditLog
from .catalog import Product, Supplier
from .db import Base, DB, utcnow
from .identity import CurrentUser, Organization, require_role
from .procurement import BUYERS, SELLERS, Order, RFQ, ShortText, get_rfq

router = APIRouter(tags=["RFQ messages"])
SenderSide = Literal["BUYER", "SUPPLIER", "OPERATOR"]
MAX_CURSOR = 2**63 - 1
SYSTEM_ACTIONS = (
    "COMPUTE_RESERVATION_HELD", "COMPUTE_RESERVATION_CONFIRMED", "COMPUTE_RESERVATION_RELEASED", "COMPUTE_SLA_EVENT",
    "COMPUTE_CAPACITY_REVIEW", "COMPUTE_CAPACITY_REVIEW_RESOLVED", "GPU_REFUND_REVIEW", "GPU_REFUND_REVIEW_RESOLVED",
    "TOKEN_CALL_REVIEW_REQUIRED", "TOKEN_CALL_RECONCILED",
)

ReadKind = Literal["message", "system"]


class InboxRead(Base):
    __tablename__ = "inbox_reads"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    workspace: Mapped[str] = mapped_column(String(8), primary_key=True)
    kind: Mapped[str] = mapped_column(String(7), primary_key=True)
    item_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


def unread(user, kind: ReadKind, item_id):
    return ~select(InboxRead.item_id).where(
        InboxRead.user_id == user.id, InboxRead.organization_id == user.organization_id,
        InboxRead.workspace == user.workspace, InboxRead.kind == kind, InboxRead.item_id == item_id,
    ).exists()


def incoming(user):
    return (RFQMessage.sender_side != user.workspace.upper()) & unread(user, "message", RFQMessage.id)


class RFQMessage(Base):
    __tablename__ = "rfq_messages"
    __table_args__ = (
        CheckConstraint("char_length(body) BETWEEN 1 AND 2000", name="ck_rfq_message_body_length"),
        CheckConstraint("sender_side IN ('BUYER', 'SUPPLIER', 'OPERATOR')", name="ck_rfq_message_sender_side"),
        Index("ix_rfq_messages_thread_cursor", "rfq_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"))
    sender_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    sender_side: Mapped[str] = mapped_column(String(8))
    sender_name: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=2000, pattern=r"^[^\x00]*$"),
    ]


class MessageView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    body: str
    sender_side: SenderSide
    sender_name: str
    created_at: datetime


class SupplierThread(BaseModel):
    buyer_name: str | None
    product_name: str
    order_id: str | None


class MessagePage(BaseModel):
    messages: list[MessageView]
    next_before_id: int | None
    can_send: bool
    personal_buyer: bool
    supplier_thread: SupplierThread | None = None


class ConversationMessage(MessageView):
    rfq_id: str
    unread: bool


class ConversationContext(BaseModel):
    rfq_id: str
    product_name: str
    order_id: str | None
    state: str


class ConversationPage(MessagePage):
    messages: list[ConversationMessage]
    contexts: list[ConversationContext]
    peer_name: str | None


def party_name(selling):
    # Personal purchasers remain anonymous. Personal suppliers use their public shop name.
    return case((Organization.personal_owner_id.is_(None), Organization.name),
                else_=None if selling else Supplier.name)


def conversation(db, user, rfq, before_id, limit):
    selling = user.workspace == "supplier"
    require_role(db, user, user.organization_id, *(SELLERS if selling else BUYERS))
    same_pair = (RFQ.buyer_organization_id == rfq.buyer_organization_id,
                 RFQ.supplier_organization_id == rfq.supplier_organization_id)
    peer = RFQ.buyer_organization_id if selling else RFQ.supplier_organization_id
    contexts = db.execute(select(
        RFQ.id.label("rfq_id"), RFQ.state, Product.name.label("product_name"), Order.id.label("order_id"),
        party_name(selling).label("peer_name"),
    ).select_from(RFQ).join(Product, Product.id == RFQ.product_id).join(Supplier, Supplier.id == Product.supplier_id)
        .join(Organization, Organization.id == peer).outerjoin(Order, Order.rfq_id == RFQ.id)
        .where(*same_pair).order_by((RFQ.id == rfq.id).desc(), RFQ.created_at.desc(), RFQ.id)).mappings().all()
    query = select(RFQMessage, incoming(user)).join(RFQ, RFQ.id == RFQMessage.rfq_id).where(*same_pair)
    if before_id is not None:
        query = query.where(RFQMessage.id < before_id)
    rows = db.execute(query.order_by(RFQMessage.id.desc()).limit(limit + 1)).all()
    return ConversationPage(
        messages=[ConversationMessage(**MessageView.model_validate(row).model_dump(), rfq_id=row.rfq_id, unread=is_new)
                  for row, is_new in reversed(rows[:limit])],
        next_before_id=rows[limit - 1][0].id if len(rows) > limit else None, can_send=True,
        personal_buyer=db.get(Organization, rfq.buyer_organization_id).personal_owner_id is not None,
        contexts=[ConversationContext.model_validate(row) for row in contexts], peer_name=contexts[0]["peer_name"],
    )


@router.get("/rfqs/{rfq_id}/messages", response_model=ConversationPage | MessagePage, response_model_exclude_unset=True)
def list_messages(
    rfq_id: str, db: DB, user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(ge=1, le=MAX_CURSOR)] = None,
    organization_id: str | None = None, combined: bool = False,
):
    rfq = get_rfq(db, user, rfq_id, organization_id=organization_id)
    if combined:
        if user.workspace not in ("buyer", "supplier"):
            raise HTTPException(403, "Organization role is not permitted")
        return conversation(db, user, rfq, before_id, limit)
    query = select(RFQMessage).where(RFQMessage.rfq_id == rfq.id)
    if before_id is not None:
        query = query.where(RFQMessage.id < before_id)
    rows = db.scalars(query.order_by(RFQMessage.id.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    buyer = db.get(Organization, rfq.buyer_organization_id)
    result = MessagePage(
        messages=[MessageView.model_validate(row) for row in reversed(page)],
        next_before_id=page[-1].id if len(rows) > limit else None,
        can_send=user.is_operator or user.workspace in ("buyer", "supplier"),
        personal_buyer=buyer.personal_owner_id is not None,
    )
    if user.workspace == "supplier" and user.organization_id == rfq.supplier_organization_id:
        result.supplier_thread = SupplierThread(
            buyer_name=None if result.personal_buyer else buyer.name,
            product_name=db.scalar(select(Product.name).where(Product.id == rfq.product_id)),
            order_id=db.scalar(select(Order.id).where(Order.rfq_id == rfq.id)),
        )
    return result


@router.post("/rfqs/{rfq_id}/messages", response_model=MessageView, status_code=201)
def send_message(rfq_id: str, payload: MessageInput, db: DB, user: CurrentUser, organization_id: str | None = None):
    # Serialize inserts within a thread so a newer cursor cannot commit before an older one.
    rfq = get_rfq(db, user, rfq_id, lock=True, organization_id=organization_id)
    if user.is_operator:
        side, organization_id = "OPERATOR", None
    elif user.workspace == "buyer":
        side, organization_id = "BUYER", rfq.buyer_organization_id
        require_role(db, user, organization_id, *BUYERS)
    elif user.workspace == "supplier":
        side, organization_id = "SUPPLIER", rfq.supplier_organization_id
        require_role(db, user, organization_id, *SELLERS)
    else:
        raise HTTPException(403, "Only the buying team, supplying team or operator may send messages")
    organization = db.get(Organization, organization_id) if organization_id is not None else None
    name = organization.name if organization is not None else "运营"
    if side == "SUPPLIER" and organization.personal_owner_id is not None:
        name = db.get(Product, rfq.product_id).supplier.name
    message = RFQMessage(
        rfq_id=rfq.id, sender_user_id=user.id, sender_side=side, sender_name=name, body=payload.body,
    )
    db.add(message)
    db.flush()
    view = MessageView.model_validate(message)
    db.commit()
    return view


class ReadItems(BaseModel):
    kind: ReadKind
    ids: list[Annotated[int, Field(strict=True, ge=1, le=MAX_CURSOR)]] = Field(min_length=1, max_length=100)


def require_inbox(db, user, organization_id):
    if user.workspace not in ("buyer", "supplier"):
        raise HTTPException(403, "Organization role is not permitted")
    selling = user.workspace == "supplier"
    require_role(db, user, organization_id, *(SELLERS if selling else BUYERS))
    return selling


def system_entries(user):
    owner = Order.supplier_organization_id if user.workspace == "supplier" else Order.buyer_organization_id
    return (select(
        AuditLog.id, AuditLog.action, AuditLog.created_at, Order.id.label("order_id"),
        func.coalesce(Order.snapshot["name"].as_string(), Order.id).label("product_name"),
        case((AuditLog.action == "COMPUTE_SLA_EVENT", AuditLog.details["kind"].as_string())).label("event_kind"),
        unread(user, "system", AuditLog.id).label("unread"),
    ).select_from(AuditLog).join(Order, Order.id == AuditLog.entity_id)
        .where(AuditLog.entity_type == "order", AuditLog.action.in_(SYSTEM_ACTIONS), owner == user.organization_id))


@router.post("/organizations/{organization_id}/inbox/read", status_code=204)
def mark_read(organization_id: str, payload: ReadItems, db: DB, user: CurrentUser) -> None:
    selling = require_inbox(db, user, organization_id)
    ids = set(payload.ids)
    if payload.kind == "message":
        owner = RFQ.supplier_organization_id if selling else RFQ.buyer_organization_id
        query = select(RFQMessage.id).join(RFQ, RFQ.id == RFQMessage.rfq_id).where(
            owner == organization_id, RFQMessage.sender_side != user.workspace.upper(), RFQMessage.id.in_(ids),
        )
    else:
        query = system_entries(user).with_only_columns(AuditLog.id).where(AuditLog.id.in_(ids))
    # Only acknowledge delivered entries, never a time range which might include a racing insert.
    if set(db.scalars(query)) != ids:
        raise HTTPException(404, "Message not found")
    db.execute(insert(InboxRead).values([
        dict(user_id=user.id, organization_id=organization_id, workspace=user.workspace,
             kind=payload.kind, item_id=item_id) for item_id in sorted(ids)
    ]).on_conflict_do_nothing())
    db.commit()


class SystemMessage(BaseModel):
    id: int
    action: str
    event_kind: str | None
    order_id: str
    product_name: str
    created_at: AwareDatetime
    unread: bool


class SystemPage(BaseModel):
    items: list[SystemMessage]
    next_before_id: int | None


@router.get("/organizations/{organization_id}/inbox/system")
def system_history(organization_id: str, db: DB, user: CurrentUser,
                   limit: Annotated[int, Query(ge=1, le=100)] = 25,
                   before_id: Annotated[int | None, Query(ge=1, le=MAX_CURSOR)] = None) -> SystemPage:
    require_inbox(db, user, organization_id)
    query = system_entries(user)
    if before_id is not None:
        query = query.where(AuditLog.id < before_id)
    rows = db.execute(query.order_by(AuditLog.id.desc()).limit(limit + 1)).mappings().all()
    return SystemPage(items=[SystemMessage.model_validate(row) for row in rows[:limit]],
                      next_before_id=rows[limit - 1]["id"] if len(rows) > limit else None)


class InboxItem(BaseModel):
    key: str
    updated_at: AwareDatetime
    product_name: str
    order_id: str | None
    rfq_id: str | None
    peer_name: str | None
    body: str | None
    event_id: int | None
    action: str | None
    event_kind: str | None
    unread_count: int


class InboxCursor(BaseModel):
    as_of: AwareDatetime
    before_at: AwareDatetime
    before_key: str


class InboxPage(BaseModel):
    items: list[InboxItem]
    next: InboxCursor | None


def peer_rows(user, selling, cutoff, orders_only):
    owner, peer = RFQ.supplier_organization_id, RFQ.buyer_organization_id
    if not selling:
        owner, peer = peer, owner
    # Group before pagination. An empty new RFQ must not displace a real message.
    rank = func.row_number().over(partition_by=peer, order_by=(
        RFQMessage.id.desc().nulls_last(), RFQ.created_at.desc(), RFQ.id,
    ))
    count = func.count(RFQMessage.id).filter(incoming(user)).over(partition_by=peer)
    rows = (select(
        (literal("thread/") + peer).label("key"),
        func.coalesce(RFQMessage.created_at, RFQ.created_at).label("updated_at"),
        Product.name.label("product_name"), Order.id.label("order_id"), RFQ.id.label("rfq_id"),
        party_name(selling).label("peer_name"), RFQMessage.body,
        literal(None).cast(BigInteger).label("event_id"), literal(None).label("action"), literal(None).label("event_kind"),
        count.label("unread_count"), rank.label("rank"),
    ).select_from(RFQ).join(Organization, Organization.id == peer)
        .join(Product, Product.id == RFQ.product_id).join(Supplier, Supplier.id == Product.supplier_id)
        .outerjoin(RFQMessage, (RFQMessage.rfq_id == RFQ.id) & (RFQMessage.created_at <= cutoff))
        .outerjoin(Order, (Order.rfq_id == RFQ.id) & (Order.created_at <= cutoff))
        .where(owner == user.organization_id, RFQ.created_at <= cutoff))
    if orders_only:
        rows = rows.where(Order.id.is_not(None))
    ranked = rows.subquery().c
    return select(*(ranked[k] for k in InboxItem.model_fields)).where(ranked.rank == 1)


@router.get("/organizations/{organization_id}/{workspace}-inbox")
def inbox(organization_id: str, workspace: Literal["buyer", "supplier"], db: DB, user: CurrentUser,
          category: Literal["ALL", "BUYERS", "SUPPLIERS", "ORDERS", "SYSTEM"] = "ALL",
          limit: Annotated[int, Query(ge=1, le=100)] = 25, as_of: AwareDatetime | None = None,
          before_at: AwareDatetime | None = None, before_key: ShortText | None = None) -> InboxPage:
    selling = require_inbox(db, user, organization_id)
    if workspace != user.workspace:
        raise HTTPException(403, "Organization role is not permitted")
    if (before_at is None) != (before_key is None):
        raise HTTPException(422, "Incomplete inbox cursor")
    now = utcnow()
    cutoff = min(as_of, now) if as_of else now
    queries = []
    if category != "SYSTEM":
        queries.append(peer_rows(user, selling, cutoff, category == "ORDERS"))
    if category in ("ALL", "SYSTEM"):
        events = system_entries(user).where(AuditLog.created_at <= cutoff).subquery().c
        latest = (select(
            literal("system").label("key"), events.created_at.label("updated_at"),
            events.product_name, events.order_id, literal(None).label("rfq_id"),
            literal(None).label("peer_name"), literal(None).label("body"), events.id.label("event_id"),
            events.action, events.event_kind, func.count().filter(events.unread).over().label("unread_count"),
        ).order_by(events.id.desc()).limit(1)).subquery()
        queries.append(select(latest))
    feed = (union_all(*queries) if len(queries) > 1 else queries[0]).subquery()
    query = select(feed)
    if before_at is not None:
        query = query.where(tuple_(feed.c.updated_at, feed.c.key) < tuple_(before_at, before_key))
    rows = db.execute(query.order_by(feed.c.updated_at.desc(), feed.c.key.desc()).limit(limit + 1)).mappings().all()
    items = [InboxItem.model_validate(row) for row in rows[:limit]]
    cursor = InboxCursor(as_of=cutoff, before_at=items[-1].updated_at, before_key=items[-1].key) if len(rows) > limit else None
    return InboxPage(items=items, next=cursor)
