from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import audit
from .db import utcnow
from .dependencies import CurrentUser, DB, Operator
from .domain.compute import Label, ProvisionInput, ProvisionView, ReservationView
from .models import Contract, Payment, Product, Provision, Reservation, Resource, SLAEvent, Supplier
from .services.billing import flag_compute_capacity_review, require_verified_credit
from .services.catalog import check_supplier_access, get_supplier, require_open_intake
from .services.documents import require_order_attachment, require_supplier_attachment
from .services.orders import get_order, require_no_approved_refund, require_order_authorization, require_order_state
from .services.reservations import (
    capacity_available, ComputeCapacityUnavailable, confirm_compute_reservation, ensure_compute_reservation,
    require_confirmed_compute_capacity, require_reserved_compute_capacity, reservation_view,
)

router = APIRouter(tags=["compute"])
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ResourceInput(BaseModel):
    product_id: UUID
    physical_region: Label
    gpu_model: Label
    gpu_count: Annotated[int, Field(ge=1, le=10_000)]
    vram_gb: Annotated[int, Field(ge=1, le=1024)]
    ownership_reference: Reference
    rights_valid_until: AwareDatetime
    benchmark_reference: Reference


class ResourceView(ResourceInput):
    id: str
    product_version: int
    verified_at: AwareDatetime | None
    verified_by: str | None


class VerificationInput(BaseModel):
    note: Note
    product_version: Annotated[int, Field(strict=True, ge=1)] | None = None


class SLAInput(BaseModel):
    kind: Literal["OUTAGE", "RECOVERY", "SLA_BREACH"]
    occurred_at: AwareDatetime
    evidence_ref: Reference
    notes: Note


class SLAView(SLAInput):
    id: str
    order_id: str


@router.get("/compute/orders/{order_id}/reservation", response_model=ReservationView)
def get_reservation(order_id: UUID, db: DB, user: CurrentUser):
    order = get_order(db, user, str(order_id))
    reservation = reservation_view(db, order)
    if reservation is None:
        raise HTTPException(404, "Compute reservation not found")
    return reservation


@router.post("/compute/orders/{order_id}/reservation", response_model=ReservationView)
def refresh_reservation(order_id: UUID, db: DB, user: Operator):
    order = get_order(db, user, str(order_id), lock=True)
    if order.snapshot.get("compute_schedule") is None:
        raise HTTPException(409, "Order has no Compute schedule")
    if db.get(Contract, order.id) is None:
        raise HTTPException(409, "Archive a contract before renewing a reservation")
    if order.state in ("PAID", "FULFILLING"):
        payment = db.get(Payment, order.id)
        if payment is None or payment.compute_capacity_review is None:
            raise HTTPException(409, "Order is not awaiting Compute capacity review")
        require_no_approved_refund(db, order)
        reservation = db.get(Reservation, order.id)
        try:
            if reservation is not None and reservation.status == "CONFIRMED":
                require_confirmed_compute_capacity(db, order)
            else:
                ensure_compute_reservation(db, order, user)
                db.flush()
                confirm_compute_reservation(db, order, user)
        except ComputeCapacityUnavailable as error:
            raise HTTPException(409, f"Compute capacity is unavailable: {error.reason}") from None
        payment.compute_capacity_review = None
        audit(db, user, "order", order.id, "COMPUTE_CAPACITY_REVIEW_RESOLVED")
    else:
        require_order_state(order, "CONTRACT_PENDING", "PAYMENT_PENDING")
        ensure_compute_reservation(db, order, user)
    db.flush()
    reservation = reservation_view(db, order)
    db.commit()
    return reservation


def require_resource_documents(db: Session, supplier: Supplier, ownership_reference: str, benchmark_reference: str) -> None:
    ownership = require_supplier_attachment(db, supplier, ownership_reference)
    benchmark = require_supplier_attachment(db, supplier, benchmark_reference)
    if ownership is None or benchmark is None or ownership.sha256 == benchmark.sha256:
        raise HTTPException(422, "Distinct ownership and benchmark attachments are required")


def check_resource_spec(resource: ResourceInput | Resource, product: Product) -> None:
    spec = product.specification
    if (
        resource.physical_region != spec.get("physical_region")
        or resource.gpu_model != spec["gpu_model"]
        or resource.vram_gb != spec["vram_gb"]
        or resource.gpu_count < spec["gpu_count"]
    ):
        raise HTTPException(422, "Resource must match the product specification")


@router.post("/compute/resources", response_model=ResourceView, status_code=201)
def register_resource(body: ResourceInput, db: DB, user: CurrentUser):
    product = db.get(Product, str(body.product_id))
    if product is None or product.market != "COMPUTE":
        raise HTTPException(404, "Compute product not found")
    supplier = get_supplier(db, product.supplier_id)
    check_supplier_access(db, user, supplier)
    check_resource_spec(body, product)
    if body.rights_valid_until <= utcnow():
        raise HTTPException(422, "Resource rights have expired")
    require_resource_documents(db, supplier, body.ownership_reference, body.benchmark_reference)
    row = Resource(
        id=str(uuid4()),
        product_id=product.id,
        product_version=product.version,
        **body.model_dump(exclude={"product_id"}),
    )
    db.add(row)
    audit(db, user, "compute_resource", row.id, "REGISTERED")
    db.commit()
    return row


@router.get("/compute/resources", response_model=list[ResourceView])
def list_resources(product_id: UUID, db: DB, user: CurrentUser):
    product = db.get(Product, str(product_id))
    if product is None or product.market != "COMPUTE":
        raise HTTPException(404, "Compute product not found")
    check_supplier_access(db, user, get_supplier(db, product.supplier_id))
    return db.scalars(select(Resource).where(Resource.product_id == product.id).order_by(Resource.id)).all()


@router.post("/compute/resources/{resource_id}/verification", response_model=ResourceView)
def verify_resource(resource_id: UUID, body: VerificationInput, db: DB, user: Operator):
    product_id = db.scalar(select(Resource.product_id).where(Resource.id == str(resource_id)))
    if not product_id:
        raise HTTPException(404, "Compute resource not found")
    # Lock in the same order as reservation writers. Rechecking a pool keeps its identity and existing holds.
    product = db.get(Product, product_id, with_for_update={"read": True})
    row = db.get(Resource, str(resource_id), with_for_update=True)
    prior = row.product_version
    if body.product_version != product.version and (body.product_version is not None or prior != product.version):
        raise HTTPException(409, "Resource must be reviewed against current product version")
    if row.verified_at is not None and prior == product.version:
        raise HTTPException(409, "Resource already verified")
    if row.rights_valid_until <= utcnow():
        raise HTTPException(409, "Resource rights have expired")
    check_resource_spec(row, product)
    require_resource_documents(db, get_supplier(db, product.supplier_id), row.ownership_reference, row.benchmark_reference)
    row.product_version = product.version
    row.verified_by = user.id
    row.verified_at = utcnow()
    audit(db, user, "compute_resource", row.id, "VERIFIED", {
        "note": body.note, "previous_version": prior, "product_version": product.version,
        "publication_evidence_id": product.publication_evidence_id,
    })
    db.commit()
    return row


@router.post("/compute/orders/{order_id}/provisioning", response_model=ProvisionView, status_code=201)
def provision_order(order_id: UUID, body: ProvisionInput, db: DB, user: Operator):
    """Record a supplier instance after opening. The pilot requires its opening evidence."""

    order = get_order(db, user, str(order_id), lock=True)
    require_order_state(order, "FULFILLING")
    if order.market != "COMPUTE":
        raise HTTPException(409, "Order is not for Compute")
    require_no_approved_refund(db, order)
    if db.get(Provision, order.id) is not None:
        raise HTTPException(409, "Order already provisioned")
    require_open_intake(db, order.market)
    if body.instance_reference.casefold().startswith("aix-sandbox"):
        raise HTTPException(422, "Sandbox instances are unavailable in the pilot")
    if body.opened_at is None:
        raise HTTPException(422, "Opening time, delivery owner and opening attachment are required")
    if not order.created_at <= body.opened_at <= utcnow() or body.opened_at >= body.ends_at:
        raise HTTPException(422, "Opening time must follow order creation, have elapsed, and precede the end of the window")
    require_order_attachment(db, order, f"attachment:{body.opening_attachment_id}", "DELIVERY")
    require_verified_credit(db, order)
    reservation = None
    if order.snapshot.get("compute_schedule") is not None:
        reservation = db.get(Reservation, order.id)
        if reservation is not None and (str(body.resource_id), body.starts_at, body.ends_at) != (
            reservation.resource_id, reservation.starts_at, reservation.ends_at,
        ):
            raise HTTPException(422, "Provisioning must use the confirmed resource and exact scheduled window")
        try:
            reservation, resource = require_reserved_compute_capacity(db, order, "CONFIRMED")
        except ComputeCapacityUnavailable as error:
            if error.reason == "AUTHORIZATION_UNAVAILABLE":
                require_order_authorization(db, order)
            flag_compute_capacity_review(db, user, order, error.reason)
            db.commit()
            raise HTTPException(409, f"Compute capacity is unavailable: {error.reason}") from None
    else:
        require_order_authorization(db, order)
        resource = db.get(Resource, str(body.resource_id), with_for_update=True)
    if resource is None:
        raise HTTPException(404, "Compute resource not found")
    if (
        resource.verified_at is None
        or resource.product_id != order.snapshot["product_id"]
        or resource.product_version != order.snapshot.get("product_version", resource.product_version)
    ):
        raise HTTPException(409, "A verified resource for the ordered product is required")
    if body.starts_at >= body.ends_at or body.ends_at > resource.rights_valid_until:
        raise HTTPException(422, "Provisioning period must be within the resource rights validity")
    gpu_count = reservation.gpu_count if reservation is not None else order.snapshot["specification"]["gpu_count"]
    if order.snapshot["unit"] == "GPU_HOUR":
        duration = body.ends_at - body.starts_at
        microseconds = (duration.days * 86400 + duration.seconds) * 1_000_000 + duration.microseconds
        if Decimal(microseconds) * gpu_count != Decimal(order.snapshot["quantity"]) * 3_600_000_000:
            raise HTTPException(422, "Provisioned GPU-hours must match the order")

    if reservation is not None:
        reservation.status = "PROVISIONED"
    elif not capacity_available(db, resource, body.starts_at, body.ends_at, gpu_count, utcnow()):
        raise HTTPException(409, "Insufficient capacity during the requested period")

    row = Provision(
        order_id=order.id, resource_id=resource.id, gpu_count=gpu_count,
        opening_attachment_id=str(body.opening_attachment_id) if body.opening_attachment_id else None,
        **body.model_dump(exclude={"resource_id", "opening_attachment_id"}),
    )
    db.add(row)
    audit(db, user, "order", order.id, "COMPUTE_PROVISIONED", {"resource_id": resource.id})
    db.commit()
    return row


@router.get("/compute/orders/{order_id}/provisioning", response_model=ProvisionView)
def get_provision(order_id: UUID, db: DB, user: CurrentUser):
    order = get_order(db, user, str(order_id))
    row = db.get(Provision, order.id)
    if row is None:
        raise HTTPException(404, "Compute provisioning not found")
    return row


@router.post("/compute/orders/{order_id}/sla-events", response_model=SLAView, status_code=201)
def record_sla(order_id: UUID, body: SLAInput, db: DB, user: CurrentUser):
    order = get_order(db, user, str(order_id))
    check_supplier_access(db, user, get_supplier(db, order.supplier_id))
    provision = db.get(Provision, order.id)
    if provision is None:
        raise HTTPException(404, "Compute provisioning not found")
    if not provision.starts_at <= body.occurred_at <= min(provision.ends_at, utcnow()):
        raise HTTPException(422, "Event must fall within elapsed provisioned time")
    require_order_attachment(db, order, body.evidence_ref, "DELIVERY")
    event = SLAEvent(id=str(uuid4()), order_id=order.id, **body.model_dump())
    db.add(event)
    audit(db, user, "order", order.id, "COMPUTE_SLA_EVENT", {"event_id": event.id, "kind": event.kind})
    db.commit()
    return event


@router.get("/compute/orders/{order_id}/sla-events", response_model=list[SLAView])
def list_sla(order_id: UUID, db: DB, user: CurrentUser):
    order = get_order(db, user, str(order_id))
    return db.scalars(
        select(SLAEvent).where(SLAEvent.order_id == order.id).order_by(SLAEvent.occurred_at, SLAEvent.id)
    ).all()
