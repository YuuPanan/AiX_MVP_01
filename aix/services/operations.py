from datetime import datetime, timedelta

from sqlalchemy import String, and_, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.operations import FollowupInput
from ..errors import BusinessError
from ..models import (
    AuditLog, Contract, Dispute, ExceptionFollowup, Order, Payment, PaymentReceipt, Provision, Refund, Reservation, Usage, User,
)
from .orders import get_order, order_has_active_authorization


FINANCE_CASES = ("PENDING_RECEIPT", "PENDING_REFUND")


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


def current_assignments(now: datetime):
    queue = exception_queue(now)
    follow = ExceptionFollowup
    return select(
        queue, follow.owner_id, follow.due_at, follow.next_step, follow.updated_at, follow.version,
    ).outerjoin(follow, and_(
        follow.order_id == queue.c.order_id, follow.kind == queue.c.kind, follow.opened_at == queue.c.opened_at,
        follow.record_id == func.coalesce(queue.c.record_id, ""),
    ))


def assigned_queue(now: datetime, actor: User):
    rows = current_assignments(now)
    if actor.operator_duty == "finance":
        rows = rows.where(rows.selected_columns.kind.in_(FINANCE_CASES))
    return rows.cte("assigned_queue")


def save_followup(db: Session, actor: User, order_id: str, body: FollowupInput) -> dict:
    if actor.operator_duty == "finance" and body.kind not in FINANCE_CASES:
        raise BusinessError(403, "Operations duty required")
    # Serialize against order transitions and the first claim, when there is no follow-up row yet.
    get_order(db, actor, order_id, lock=True)
    now = utcnow()
    if body.due_at <= now:
        raise BusinessError(422, "Follow-up must be due in the future")
    queue = exception_queue(now)
    record = str(body.record_id) if body.record_id else None
    active = select(queue.c.order_id).where(
        queue.c.order_id == order_id, queue.c.kind == body.kind,
        queue.c.opened_at == body.opened_at, queue.c.record_id == record,
    )
    if db.scalar(active) is None:
        raise BusinessError(409, "Order exception is no longer current")
    key = dict(order_id=order_id, kind=body.kind, opened_at=body.opened_at, record_id=record or "")
    row = db.get(ExceptionFollowup, key)
    if body.expected_version != (row.version if row else 0):
        raise BusinessError(409, "Follow-up changed")
    prior = row.owner_id if row else None
    if prior and prior != actor.id and not body.take_over:
        raise BusinessError(409, "Explicit handover required")
    if not row:
        row = ExceptionFollowup(**key)
        db.add(row)
    row.owner_id = actor.id
    row.version = body.expected_version + 1
    row.due_at = body.due_at
    row.next_step = body.next_step
    row.updated_at = now
    audit(db, actor, "exception", order_id, "exception.followed_up", {
        "kind": row.kind, "record_id": record, "opened_at": row.opened_at.isoformat(), "prior_owner": prior,
        "due_at": row.due_at.isoformat(), "next_step": row.next_step, "version": row.version,
    })
    result = dict(owner_id=row.owner_id, due_at=row.due_at, next_step=row.next_step, version=row.version, updated_at=now)
    db.commit()
    return result
