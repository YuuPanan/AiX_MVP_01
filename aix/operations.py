from decimal import Decimal
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import and_, case, func, select, true

from .db import utcnow
from .dependencies import AnyOperator, DB, Operator
from .domain.catalog import Market
from .domain.operations import ExceptionKind, FollowupInput, UtcTime
from .models import Order, Payment, PaymentReceipt, Refund, User
from .services.operations import assigned_queue, FINANCE_CASES, save_followup

router = APIRouter(tags=["Operations"])


class FollowupView(BaseModel):
    owner_id: str
    owner_email: str
    due_at: UtcTime
    next_step: str
    updated_at: UtcTime
    version: int
    overdue: bool


@router.put("/admin/orders/{order_id}/follow-up")
def claim_exception(order_id: str, body: FollowupInput, db: DB, user: AnyOperator) -> FollowupView:
    row = save_followup(db, user, order_id, body)
    return FollowupView.model_validate({**row, "owner_email": user.email, "overdue": row["due_at"] <= utcnow()})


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
    follow_up: FollowupView | None = None


class OrderExceptionPage(BaseModel):
    items: list[OrderException]
    total: int
    counts: dict[ExceptionKind, int]
    assignments: dict[str, int]


@router.get("/admin/orders/exception-list", response_model=OrderExceptionPage)
def list_exceptions(
    db: DB, user: Operator, kind: ExceptionKind | None = None,
    assignment: Literal["mine", "unassigned", "overdue", "handover"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> OrderExceptionPage:
    now = utcnow()
    cases = assigned_queue(now, user)
    filters = {
        "mine": cases.c.owner_id == user.id,
        "unassigned": cases.c.owner_id.is_(None),
        "overdue": cases.c.due_at <= now,
        "handover": cases.c.owner_id.in_(select(User.id).where(User.operator_duty == "disabled")) | and_(
            cases.c.owner_id.in_(select(User.id).where(User.operator_duty == "finance")),
            cases.c.kind.not_in(FINANCE_CASES),
        ),
    }
    # Compute both sets of filter totals in the same snapshot, before pagination.
    totals_by_assignment = select(
        func.count().label("all"),
        *(func.count().filter(test).label(name) for name, test in filters.items()),
    ).select_from(cases)
    if kind is not None:
        totals_by_assignment = totals_by_assignment.where(cases.c.kind == kind)
    summary = totals_by_assignment.subquery()
    queue = select(cases).where(filters[assignment]).subquery() if assignment else cases
    counts = select(queue.c.kind, func.count().label("total")).group_by(queue.c.kind).subquery()
    stats = select(func.json_object_agg(counts.c.kind, counts.c.total).label("counts")).subquery()
    page = select(
        Order.id.label("order_id"), Order.market, Order.state.label("order_state"),
        func.coalesce(Order.snapshot["name"].as_string(), Order.id).label("product_name"),
        queue.c.kind, queue.c.opened_at, queue.c.record_id,
        case((queue.c.owner_id.is_not(None), func.json_build_object(
            "owner_id", queue.c.owner_id, "owner_email", User.email, "due_at", queue.c.due_at,
            "next_step", queue.c.next_step, "version", queue.c.version, "updated_at", queue.c.updated_at,
            "overdue", queue.c.due_at <= now,
        ))).label("follow_up"),
        PaymentReceipt.amount.label("pending_verification"), PaymentReceipt.currency,
        case((queue.c.kind == "PENDING_REFUND", Refund.state),
             else_=Payment.compute_capacity_review).label("reason"),
    ).join_from(Order, queue, queue.c.order_id == Order.id).outerjoin(User, User.id == queue.c.owner_id).outerjoin(PaymentReceipt, and_(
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
    rows = db.execute(select(page, stats.c.counts, summary)
                      .select_from(stats.join(summary, true()).outerjoin(page, true()))
                      .order_by(page.c.opened_at, page.c.order_id, page.c.kind, page.c.record_id)).mappings().all()
    totals = dict.fromkeys(get_args(ExceptionKind), 0)
    totals.update(rows[0]["counts"] or {})
    items = [OrderException.model_validate(row) for row in rows if row["order_id"] is not None]
    pending = {
        "PENDING_CONTRACT": ("Contract missing", "Archive the signed contract and payment instructions"),
        "PENDING_RECEIPT": ("Receipt submitted", "Match the credit against independent bank evidence"),
        "PENDING_START": ("Payment verified", "Check the agreement and start fulfillment"),
        "PENDING_PROVISION": ("Instance not yet recorded", "Verify opening and attach delivery evidence"),
        "PENDING_COMPLETION": ("Delivery accepted", "Check settlement and close the order"),
    }
    for item in items:
        item.reason = item.reason or item.kind
        if item.kind in pending:
            item.reason, item.next_action = pending[item.kind]
        elif item.kind == "AUTHORIZATION_REVIEW":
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
        assignments={key: rows[0][key] for key in ("all", *filters)},
    )
