from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import case, func, literal, select, union_all

from .audit import AuditLog
from .catalog import Product, Supplier, published_products
from .db import DB, utcnow
from .fulfillment import (
    Provision, ProvisionView, Reservation, ReservationView, Resource, SLAEvent, blocking_reservations, reservation_status,
)
from .identity import CurrentUser, require_role
from .procurement import Order, Payment, RFQ, SELLERS, ShortText, StatementView, order_refunds, statement

router = APIRouter(prefix="/organizations/{organization_id}", tags=["Supplier monitor"])
Category = Literal["ORDERS", "QUOTES", "SYSTEM"]
ORDER_ACTIONS = (
    "order.created", "contract.archived", "contract.confirmed", "payment.awaiting_verification",
    "payment.verified", "fulfillment.started", "COMPUTE_PROVISIONED", "order.delivered", "delivery.accepted",
    "order.completed", "dispute.opened", "dispute.resolved", "refund.requested", "refund.reviewed", "refund.verified",
)
QUOTE_ACTIONS = ("rfq.submitted", "rfq.declined", "quote.sent", "quote.accepted")
SYSTEM_ACTIONS = (
    "COMPUTE_RESERVATION_HELD", "COMPUTE_RESERVATION_CONFIRMED", "COMPUTE_RESERVATION_RELEASED", "COMPUTE_SLA_EVENT",
    "COMPUTE_CAPACITY_REVIEW", "COMPUTE_CAPACITY_REVIEW_RESOLVED", "GPU_REFUND_REVIEW", "GPU_REFUND_REVIEW_RESOLVED",
    "TOKEN_CALL_REVIEW_REQUIRED", "TOKEN_CALL_RECONCILED",
)
PageLimit = Annotated[int, Query(ge=1, le=100)]


class RentalPeriod(BaseModel):
    order_id: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    gpu_count: int
    status: Literal["HELD", "CONFIRMED", "PROVISIONED"]


class ResourceUsage(BaseModel):
    id: str
    product_name: str
    gpu_model: str
    vram_gb: int
    physical_region: str
    gpu_count: int
    status: Literal["READY", "UNVERIFIED", "EXPIRED", "OFFLINE"]
    rented: int = 0
    reserved: int = 0
    idle: int = 0
    unavailable: int = 0
    periods: list[RentalPeriod] = []


class SupplierOverview(BaseModel):
    as_of: AwareDatetime
    active_orders: int
    completed_orders: int
    pending_quotes: int
    published_products: int
    resources: list[ResourceUsage]


@router.get("/supplier-overview")
def supplier_overview(organization_id: str, db: DB, user: CurrentUser) -> SupplierOverview:
    require_role(db, user, organization_id, *SELLERS)
    now = utcnow()
    active, completed = db.execute(select(
        func.count().filter(Order.state.not_in(("COMPLETED", "CANCELLED"))),
        func.count().filter(Order.state == "COMPLETED"),
    ).where(Order.supplier_organization_id == organization_id)).one()
    pending = db.scalar(select(func.count()).select_from(RFQ).where(
        RFQ.supplier_organization_id == organization_id, RFQ.state == "SUBMITTED",
    ))
    published = set(db.scalars(published_products(now).where(
        Supplier.organization_id == organization_id,
    ).with_only_columns(Product.id)))
    resources = {}
    inventory = select(Resource, Product.name).join(Product).join(Supplier).where(
        Supplier.organization_id == organization_id, Product.market == "COMPUTE",
    ).order_by(Resource.gpu_count.desc(), Product.name, Resource.id)
    for resource, name in db.execute(inventory):
        status = "READY"
        if resource.verified_at is None:
            status = "UNVERIFIED"
        elif resource.rights_valid_until <= now:
            status = "EXPIRED"
        elif resource.product_id not in published:
            status = "OFFLINE"
        resources[resource.id] = ResourceUsage(
            id=resource.id, product_name=name, gpu_model=resource.gpu_model, vram_gb=resource.vram_gb,
            physical_region=resource.physical_region, gpu_count=resource.gpu_count, status=status,
        )

    if resources:
        # Use the same half-open windows and hold rules as the capacity check.
        def periods(model, status):
            return select(model.resource_id, model.order_id, model.starts_at, model.ends_at, model.gpu_count,
                          status.label("status")).join(Order).where(
                Order.supplier_organization_id == organization_id, model.resource_id.in_(resources.keys()),
                model.ends_at > now, model.starts_at < now + timedelta(days=7),
            )

        windows = union_all(periods(Provision, literal("PROVISIONED")),
                            periods(Reservation, Reservation.status).where(blocking_reservations(now)))
        for row in db.execute(windows.order_by("starts_at", "order_id")).mappings():
            entry = resources[row["resource_id"]]
            entry.periods.append(RentalPeriod.model_validate(row))
            if row["starts_at"] <= now:
                if row["status"] == "PROVISIONED":
                    entry.rented += row["gpu_count"]
                else:
                    entry.reserved += row["gpu_count"]
        for entry in resources.values():
            free = entry.gpu_count - entry.rented - entry.reserved
            if entry.status == "READY":
                entry.idle = free
            else:
                entry.unavailable = free
    return SupplierOverview(as_of=now, active_orders=active, completed_orders=completed, pending_quotes=pending,
                            published_products=len(published), resources=list(resources.values()))


class SupplierOrder(BaseModel):
    id: str
    rfq_id: str
    market: str
    state: str
    product_name: str
    buyer_name: str
    currency: str
    amount: Decimal
    created_at: AwareDatetime


class SupplierEvent(BaseModel):
    id: int
    action: str
    created_at: AwareDatetime
    to_state: str | None
    event_kind: str | None
    request_id: str | None


class SLAActivity(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: Literal["OUTAGE", "RECOVERY", "SLA_BREACH"]
    occurred_at: AwareDatetime


class SupplierOrderMonitor(SupplierOrder):
    reservation: ReservationView | None
    provisioning: ProvisionView | None
    statement: StatementView
    sla_events: list[SLAActivity]
    events: list[SupplierEvent]


class SupplierNotification(SupplierEvent):
    category: Category
    target_type: Literal["order", "rfq"]
    target_id: str
    product_name: str


class SupplierNotifications(BaseModel):
    items: list[SupplierNotification]
    next_before_id: int | None


def supplier_order(order: Order) -> SupplierOrder:
    return SupplierOrder(
        id=order.id, rfq_id=order.rfq_id, market=order.market, state=order.state,
        product_name=order.snapshot.get("name") or order.id,
        buyer_name=order.snapshot.get("buyer_organization_name") or order.buyer_organization_id,
        currency=order.currency, amount=order.amount, created_at=order.created_at,
    )


def event_columns():
    return (
        AuditLog.id, AuditLog.action, AuditLog.created_at, AuditLog.request_id,
        AuditLog.details["to_state"].as_string().label("to_state"),
        case(
            (AuditLog.action.in_(("TOKEN_CALL_REVIEW_REQUIRED", "COMPUTE_CAPACITY_REVIEW")),
             AuditLog.details["reason"].as_string()),
            (AuditLog.action == "TOKEN_CALL_RECONCILED", AuditLog.details["outcome"].as_string()),
            else_=AuditLog.details["kind"].as_string(),
        ).label("event_kind"),
    )


@router.get("/supplier-orders", response_model=list[SupplierOrder])
def list_supplier_orders(
    organization_id: str, db: DB, user: CurrentUser, state: ShortText | None = None,
    limit: PageLimit = 25, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    require_role(db, user, organization_id, *SELLERS)
    query = select(Order).where(Order.supplier_organization_id == organization_id)
    if state is not None:
        query = query.where(Order.state == state)
    rows = db.scalars(query.order_by(Order.created_at.desc(), Order.id).limit(limit).offset(offset))
    return [supplier_order(order) for order in rows]


@router.get("/supplier-orders/{order_id}", response_model=SupplierOrderMonitor)
def read_supplier_order(organization_id: str, order_id: UUID, db: DB, user: CurrentUser) -> SupplierOrderMonitor:
    require_role(db, user, organization_id, *SELLERS)
    row = db.execute(select(Order, Reservation, Provision, Payment)
                     .outerjoin(Reservation, Reservation.order_id == Order.id)
                     .outerjoin(Provision, Provision.order_id == Order.id)
                     .outerjoin(Payment, Payment.order_id == Order.id)
                     .where(Order.id == str(order_id), Order.supplier_organization_id == organization_id)).one_or_none()
    if row is None:
        raise HTTPException(404, "Supplier order not found")
    order, reservation, provision, payment = row
    events = db.execute(select(*event_columns()).where(
        AuditLog.entity_type == "order", AuditLog.entity_id == order.id,
        AuditLog.action.in_((*ORDER_ACTIONS, *SYSTEM_ACTIONS)),
    ).order_by(AuditLog.id.desc()).limit(25)).mappings()
    sla_events = db.scalars(select(SLAEvent).where(SLAEvent.order_id == order.id)
                           .order_by(SLAEvent.occurred_at.desc(), SLAEvent.id).limit(25))
    return SupplierOrderMonitor(
        **supplier_order(order).model_dump(),
        reservation=ReservationView.model_validate(reservation).model_copy(
            update={"status": reservation_status(reservation, utcnow())},
        ) if reservation else None,
        provisioning=ProvisionView.model_validate(provision, from_attributes=True) if provision else None,
        statement=statement(order, payment, order_refunds(db, order.id)),
        sla_events=[SLAActivity.model_validate(event) for event in sla_events],
        events=[SupplierEvent.model_validate(event) for event in events],
    )


def notification_feed(organization_id: str, category: Category | None = None):
    queries = []
    for name, actions in (("ORDERS", ORDER_ACTIONS), ("SYSTEM", SYSTEM_ACTIONS)):
        if category is None or category == name:
            queries.append(select(
                *event_columns(), literal(name).label("category"), literal("order").label("target_type"),
                Order.id.label("target_id"), func.coalesce(Order.snapshot["name"].as_string(), Order.id).label("product_name"),
            ).join(Order, Order.id == AuditLog.entity_id).where(
                AuditLog.entity_type == "order", AuditLog.action.in_(actions),
                Order.supplier_organization_id == organization_id,
            ))
    if category in (None, "QUOTES"):
        queries.append(select(
            *event_columns(), literal("QUOTES").label("category"), literal("rfq").label("target_type"),
            RFQ.id.label("target_id"), Product.name.label("product_name"),
        ).join(RFQ, RFQ.id == AuditLog.entity_id).join(Product, Product.id == RFQ.product_id).where(
            AuditLog.entity_type == "rfq", AuditLog.action.in_(QUOTE_ACTIONS),
            RFQ.supplier_organization_id == organization_id,
        ))
    return (union_all(*queries) if len(queries) > 1 else queries[0]).subquery()


@router.get("/supplier-notifications", response_model=SupplierNotifications)
def list_supplier_notifications(
    organization_id: str, db: DB, user: CurrentUser, category: Category | None = None, limit: PageLimit = 25,
    before_id: Annotated[int, Query(ge=1, le=2**31 - 1)] | None = None,
) -> SupplierNotifications:
    require_role(db, user, organization_id, *SELLERS)
    feed = notification_feed(organization_id, category)
    query = select(feed)
    if before_id is not None:
        query = query.where(feed.c.id < before_id)
    rows = db.execute(query.order_by(feed.c.id.desc()).limit(limit + 1)).mappings().all()
    return SupplierNotifications(
        items=[SupplierNotification.model_validate(row) for row in rows[:limit]],
        next_before_id=rows[limit - 1]["id"] if len(rows) > limit else None,
    )


@router.get("/supplier-notifications/{event_id}", response_model=SupplierNotification)
def read_supplier_notification(
    organization_id: str, event_id: Annotated[int, Path(ge=1, le=2**31 - 1)], db: DB, user: CurrentUser,
) -> SupplierNotification:
    require_role(db, user, organization_id, *SELLERS)
    feed = notification_feed(organization_id)
    row = db.execute(select(feed).where(feed.c.id == event_id)).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Supplier notification not found")
    return SupplierNotification.model_validate(row)
