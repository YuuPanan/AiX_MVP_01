from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import String, and_, case, func, literal, or_, select, true, union_all

from .audit import AuditLog
from .catalog import Market
from .db import DB, utcnow
from .fulfillment import Provision, Reservation
from .identity import Operator
from .procurement import Contract, Dispute, Order, Payment, PaymentReceipt, Refund, order_has_active_authorization
from .token import Usage

router = APIRouter(tags=["Operations"])
ExceptionKind = Literal[
    "PENDING_CONTRACT", "PENDING_START", "PENDING_PROVISION", "PENDING_COMPLETION",
    "PENDING_RECEIPT", "EXPIRED_RESERVATION", "OPEN_DISPUTE",
    "PENDING_REFUND", "TOKEN_REVIEW", "FULFILLMENT_OVERDUE",
    "AUTHORIZATION_REVIEW", "COMPUTE_CAPACITY_REVIEW", "GPU_REFUND_REVIEW",
]


class OrderException(BaseModel):
    order_id: str
    market: Market
    product_name: str
    order_state: str
    kind: ExceptionKind
    opened_at: AwareDatetime
    record_id: str | None
    pending_verification: Decimal | None = None
    currency: str | None = None
    reason: str | None = None
    next_action: str | None = None


class OrderExceptionPage(BaseModel):
    items: list[OrderException]
    total: int
    counts: dict[ExceptionKind, int]


def exception_queue(now: datetime):
    no_record_id = literal(None, type_=String(36)).label("record_id")
    last_transition = select(func.max(AuditLog.created_at)).where(
        AuditLog.entity_type == "order", AuditLog.entity_id == Order.id,
        AuditLog.details["to_state"].as_string() == Order.state,
    ).scalar_subquery()
    state_entered_at = func.coalesce(last_transition, Order.created_at)
    order_refund = select(Refund.id).where(Refund.order_id == Order.id)
    awaiting_refund = order_refund.where(Refund.state == "APPROVED").exists()
    unprovisioned = ~select(Provision.order_id).where(Provision.order_id == Order.id).exists()
    active_authorization = order_has_active_authorization(now)
    capacity_review = select(Payment.order_id).where(
        Payment.order_id == Order.id, Payment.compute_capacity_review.is_not(None),
    ).exists()
    capacity_review_opened_at = select(func.max(AuditLog.created_at)).where(
        AuditLog.entity_type == "order", AuditLog.entity_id == Order.id, AuditLog.action == "COMPUTE_CAPACITY_REVIEW",
    ).scalar_subquery()
    return union_all(
        select(Order.id.label("order_id"), literal("PENDING_CONTRACT").label("kind"),
               Order.created_at.label("opened_at"), no_record_id)
        .where(Order.state == "CONTRACT_PENDING",
               ~select(Contract.order_id).where(Contract.order_id == Order.id).exists()),
        select(Order.id, literal("PENDING_START"), state_entered_at, no_record_id)
        .where(Order.state == "PAID", active_authorization, ~capacity_review, ~awaiting_refund),
        select(Order.id, literal("PENDING_PROVISION"), state_entered_at, no_record_id)
        .outerjoin(Reservation, Reservation.order_id == Order.id)
        .where(Order.market == "COMPUTE", Order.state == "FULFILLING", unprovisioned, active_authorization,
               ~capacity_review, ~awaiting_refund,
               or_(and_(Reservation.status == "CONFIRMED", Reservation.starts_at > now),
                   and_(Reservation.order_id.is_(None), Order.snapshot["compute_schedule"].as_string().is_(None)))),
        select(Order.id, literal("PENDING_COMPLETION"), state_entered_at, no_record_id)
        .where(Order.state == "ACCEPTED", ~order_refund.where(Refund.state.in_(("REQUESTED", "APPROVED"))).exists()),
        select(PaymentReceipt.order_id, literal("PENDING_RECEIPT").label("kind"),
               PaymentReceipt.submitted_at.label("opened_at"), PaymentReceipt.id.label("record_id"))
        .join(Order, Order.id == PaymentReceipt.order_id)
        .where(PaymentReceipt.state == "PENDING", Order.state == "PAYMENT_PENDING"),
        select(Reservation.order_id, literal("EXPIRED_RESERVATION"), Reservation.expires_at, no_record_id)
        .join(Order, Order.id == Reservation.order_id)
        .where(Reservation.status == "HELD", Reservation.expires_at <= now,
               Order.state.in_(("CONTRACT_PENDING", "PAYMENT_PENDING"))),
        select(Dispute.order_id, literal("OPEN_DISPUTE"), Dispute.created_at, Dispute.id)
        .where(Dispute.resolved_at.is_(None)),
        select(Refund.order_id, literal("PENDING_REFUND"), Refund.created_at, Refund.id)
        .where(Refund.state.in_(("REQUESTED", "APPROVED"))),
        select(Refund.order_id, literal("GPU_REFUND_REVIEW"), func.coalesce(Refund.confirmed_at, Refund.created_at), Refund.id)
        .where(Refund.capacity_review == "PENDING"),
        select(Usage.order_id, literal("TOKEN_REVIEW"), Usage.created_at, Usage.id)
        .where(or_(Usage.status == "REVIEW_REQUIRED", and_(
            Usage.status == "PENDING", Usage.created_at < now - timedelta(minutes=2),
        ))),
        select(Reservation.order_id, literal("FULFILLMENT_OVERDUE"), Reservation.starts_at, no_record_id)
        .join(Order, Order.id == Reservation.order_id)
        .where(Reservation.status == "CONFIRMED", Reservation.starts_at <= now,
               Order.market == "COMPUTE", Order.state.in_(("PAID", "FULFILLING")),
               active_authorization, ~capacity_review, ~awaiting_refund,
               ~select(Provision.order_id).where(Provision.order_id == Reservation.order_id).exists()),
        select(Order.id, literal("AUTHORIZATION_REVIEW"), state_entered_at, no_record_id)
        .where(Order.state.in_(("PAID", "FULFILLING")), ~active_authorization, ~capacity_review),
        select(Order.id, literal("COMPUTE_CAPACITY_REVIEW"), func.coalesce(capacity_review_opened_at, state_entered_at),
               no_record_id)
        .where(Order.market == "COMPUTE", Order.state.in_(("PAID", "FULFILLING")), capacity_review),
    ).cte("order_exceptions")


@router.get("/admin/orders/exception-list", response_model=OrderExceptionPage)
def list_exceptions(
    db: DB, _operator: Operator, kind: ExceptionKind | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OrderExceptionPage:
    queue = exception_queue(utcnow())
    counts = select(queue.c.kind, func.count().label("total")).group_by(queue.c.kind).subquery()
    stats = select(func.json_object_agg(counts.c.kind, counts.c.total).label("counts")).subquery()
    page = select(
        Order.id.label("order_id"), Order.market, Order.state.label("order_state"),
        func.coalesce(Order.snapshot["name"].as_string(), Order.id).label("product_name"),
        queue.c.kind, queue.c.opened_at, queue.c.record_id,
        PaymentReceipt.amount.label("pending_verification"), PaymentReceipt.currency,
        case((queue.c.kind == "PENDING_REFUND", Refund.state),
             else_=Payment.compute_capacity_review).label("reason"),
    ).join(queue, queue.c.order_id == Order.id).outerjoin(PaymentReceipt, and_(
        queue.c.kind == "PENDING_RECEIPT", queue.c.record_id == PaymentReceipt.id,
        PaymentReceipt.order_id == Order.id,
    )).outerjoin(Payment, and_(
        queue.c.kind == "COMPUTE_CAPACITY_REVIEW", Payment.order_id == Order.id,
    )).outerjoin(Refund, and_(
        queue.c.kind == "PENDING_REFUND", queue.c.record_id == Refund.id, Refund.order_id == Order.id,
    ))
    if kind is not None:
        page = page.where(queue.c.kind == kind)
    page = page.order_by(queue.c.opened_at, queue.c.order_id, queue.c.kind, queue.c.record_id).limit(limit).offset(offset).subquery()

    # The outer join keeps the counts available even when the requested page is empty.
    rows = db.execute(select(page, stats.c.counts).select_from(stats.outerjoin(page, true()))
                      .order_by(page.c.opened_at, page.c.order_id, page.c.kind, page.c.record_id)).mappings().all()
    totals = dict.fromkeys(get_args(ExceptionKind), 0)
    totals.update(rows[0]["counts"] or {})
    items = [OrderException.model_validate(row) for row in rows if row["order_id"] is not None]
    for item in items:
        if item.kind == "AUTHORIZATION_REVIEW":
            item.reason = "Product authorization expired, was revoked, changed, or is paused"
            item.next_action = "Operations must review the authorization and agree on next steps with both parties"
        elif item.kind == "COMPUTE_CAPACITY_REVIEW":
            item.next_action = "Recheck the original capacity window or review settlement with both parties"
        elif item.kind == "PENDING_REFUND":
            item.next_action = (
                "Match the external refund amount and currency to the approval and attach proof of the completed transfer"
                if item.reason == "APPROVED" else "Review the refund request, evidence and unsettled usage before approval"
            )
        elif item.kind == "GPU_REFUND_REVIEW":
            item.next_action = "Verify the disposition of the opened instance and attach the evidence. Keep recorded capacity until the original end."
        elif item.kind == "EXPIRED_RESERVATION":
            item.next_action = "Confirm whether any funds arrived and review the original capacity window"
        elif item.kind == "TOKEN_REVIEW":
            item.next_action = "Check the original upstream request and reconcile actual usage or confirmed no charge before approving a refund"
        elif item.kind in ("OPEN_DISPUTE", "FULFILLMENT_OVERDUE"):
            item.next_action = "Review the delivery evidence and agree on redelivery or settlement with both parties"
    return OrderExceptionPage(
        items=items,
        total=totals[kind] if kind else sum(totals.values()), counts=totals,
    )
