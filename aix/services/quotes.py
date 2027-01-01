"""Issue RFQs and quotations, then create at most one order under the RFQ lock."""

from decimal import Decimal

from sqlalchemy import DateTime, or_, select, update
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.trade import (
    ComputeScheduleInput, quote_totals, QuoteInput, ReorderInput, require_future_schedule,
    rfq_quantity_and_schedule, RFQDeclineInput, RFQInput, validate_quantity,
)
from ..errors import BusinessError
from ..models import Order, Organization, Product, Quote, RFQ, Supplier, SupplierEvidence, User
from .accounts import require_independent_personal, require_role
from ..settings import processing_country
from .catalog import get_published_product, require_open_intake
from .orders import BUYERS, get_order, get_rfq, require_order_state, SELLERS
from .regions import require_regions
from .reservations import check_compute_window, ensure_compute_reservation


def open_rfq_window(now):
    """SQL counterpart of require_future_schedule for the awaiting-quote queue."""
    start = RFQ.compute_schedule["starts_at"].as_string().cast(DateTime(timezone=True))
    return or_(RFQ.compute_schedule.is_(None), start > now)


def transaction_snapshot(product: Product, supplier: Supplier, buyer: Organization, seller: Organization,
                         rfq: RFQ, payload: QuoteInput, evidence: SupplierEvidence,
                         subtotal: Decimal, fees: Decimal) -> dict:
    snapshot = {
        "product_id": product.id,
        "product_version": product.version,
        "publication_evidence_id": evidence.id,
        "publication_evidence_valid_until": evidence.valid_until.isoformat(),
        "name": product.name,
        "market": product.market,
        "specification": product.specification,
        "service_region": product.service_region,
        "unit": product.unit,
        "unit_price": str(payload.unit_price),
        "quantity": str(rfq.quantity),
        "currency": product.currency,
        "tax_and_fees": str(fees),
        "buyer_organization_id": buyer.id,
        "buyer_organization_name": buyer.name,
        "buyer_account_type": "PERSONAL" if buyer.personal_owner_id is not None else "COMPANY",
        "buyer_registration_country": buyer.registration_country,
        "supplier_organization_id": seller.id,
        "supplier_organization_name": supplier.name if seller.personal_owner_id is not None else seller.name,
        "supplier_registration_country": seller.registration_country,
        "supplier_id": supplier.id,
        "requirements": rfq.requirements,
        "terms": payload.terms,
    }
    # A missing key identifies a legacy aggregate. An empty list means explicitly no extra fees.
    if payload.fee_items is not None:
        snapshot["subtotal"] = str(subtotal)
        snapshot["fee_items"] = [
            {"name": row.name, "purpose": row.purpose, "amount": format(row.amount, ".2f")}
            for row in payload.fee_items
        ]
    if product.region_scope and product.region_scope.get("deployment_country"):
        snapshot["deployment_country"] = product.region_scope["deployment_country"]
        if product.market == "TOKEN_API" and processing_country(product.id) == snapshot["deployment_country"]:
            snapshot["processing_country"] = snapshot["deployment_country"]
    if rfq.required_deployment_country:
        snapshot["required_deployment_country"] = rfq.required_deployment_country
    if rfq.compute_schedule is not None:
        snapshot["compute_schedule"] = rfq.compute_schedule
    return snapshot


def buyer_subject(db: Session, user: User, organization_id: str) -> Organization:
    if organization_id != user.organization_id:
        raise BusinessError(404, "Organization not found")
    subject = db.get(Organization, organization_id)
    if subject is None:
        raise BusinessError(404, "Organization not found")
    if subject.personal_owner_id is None:
        # Enterprise role changes take this row lock before updating membership.
        db.refresh(subject, with_for_update={"read": True, "key_share": True})
    require_role(db, user, organization_id, *BUYERS)
    return subject


def submit_rfq(db: Session, user: User, payload: RFQInput) -> RFQ:
    require_independent_personal(db, buyer_subject(db, user, payload.organization_id))
    product = get_published_product(db, payload.product_id, lock=True)
    require_open_intake(db, product.market)
    return create_rfq(db, user, payload, product)


def create_rfq(db: Session, user: User, payload: RFQInput, product: Product, *, source: Order | None = None) -> RFQ:
    quantity, schedule = rfq_quantity_and_schedule(payload, product.market, product.unit, utcnow())
    require_regions(db, product, payload.organization_id, payload.required_deployment_country, user)
    supplier = db.get(Supplier, product.supplier_id)
    if supplier.organization_id == payload.organization_id:
        raise BusinessError(409, "Buyer and supplier must be different organizations")
    if source is not None and schedule is not None:
        check_compute_window(db, product, schedule)
    rfq = RFQ(
        buyer_organization_id=payload.organization_id, supplier_organization_id=supplier.organization_id,
        product_id=product.id, quantity=quantity, requirements=payload.requirements or "", compute_schedule=schedule,
        required_deployment_country=payload.required_deployment_country,
        reorder_of_order_id=source.id if source is not None else None,
    )
    db.add(rfq)
    db.flush()
    audit(db, user, "rfq", rfq.id, "rfq.submitted", {"reorder_of_order_id": source.id} if source is not None else None)
    db.commit()
    return rfq


def require_matching_reorder_product(source: Order, product: Product) -> None:
    if (
        product.id != source.snapshot.get("product_id", product.id) or product.market != source.market
        or product.supplier_id != source.supplier_id
        or product.supplier.organization_id != source.supplier_organization_id or product.currency != source.currency
        or product.specification != source.snapshot.get("specification") or product.unit != source.snapshot.get("unit")
        or product.service_region != source.snapshot.get("service_region")
    ):
        raise BusinessError(409, "Historical product specifications no longer match")


def reorder(db: Session, user: User, order_id: str, payload: ReorderInput) -> RFQ:
    source = get_order(db, user, order_id, organization_id=payload.organization_id)
    if source.buyer_organization_id != payload.organization_id:
        raise BusinessError(404, "Order not found")
    require_independent_personal(db, buyer_subject(db, user, source.buyer_organization_id))
    require_order_state(source, "COMPLETED")
    prior = db.get(RFQ, source.rfq_id)
    product = get_published_product(db, prior.product_id, lock=True)
    require_open_intake(db, product.market)
    require_matching_reorder_product(source, product)
    historical_schedule = source.snapshot.get("compute_schedule")
    schedule = None
    if source.market == "COMPUTE":
        if historical_schedule is None:
            raise BusinessError(409, "Historical order has no reusable Compute schedule")
        if payload.starts_at is None:
            raise BusinessError(422, "Compute renewal requires a new start time")
        schedule = ComputeScheduleInput(
            gpu_count=historical_schedule["gpu_count"], duration_hours=historical_schedule["duration_hours"],
            starts_at=payload.starts_at,
        )
    elif payload.starts_at is not None:
        raise BusinessError(422, "Start time is only accepted for Compute renewal")
    return create_rfq(db, user, RFQInput(
        organization_id=source.buyer_organization_id, product_id=product.id, quantity=prior.quantity,
        requirements=prior.requirements, compute_schedule=schedule, required_deployment_country=prior.required_deployment_country,
    ), product, source=source)


def decline_rfq(db: Session, user: User, rfq_id: str, payload: RFQDeclineInput) -> RFQ:
    rfq = get_rfq(db, user, rfq_id, lock=True)
    if not user.is_operator:
        require_role(db, user, rfq.supplier_organization_id, *SELLERS)
    if rfq.state != "SUBMITTED":
        raise BusinessError(409, "Only an unanswered RFQ can be declined")
    rfq.state = "REJECTED"
    audit(db, user, "rfq", rfq.id, "rfq.declined", {
        "reason": payload.reason, "from_state": "SUBMITTED", "to_state": rfq.state,
    })
    db.commit()
    return rfq


def issue_quote(db: Session, user: User, rfq_id: str, payload: QuoteInput) -> Quote:
    rfq = get_rfq(db, user, rfq_id, lock=True)
    if not user.is_operator:
        require_role(db, user, rfq.supplier_organization_id, *SELLERS)
    if rfq.state not in ("SUBMITTED", "QUOTED"):
        raise BusinessError(409, "RFQ cannot be quoted")
    product = get_published_product(db, rfq.product_id, lock=True)
    require_open_intake(db, product.market)
    require_regions(db, product, rfq.buyer_organization_id, rfq.required_deployment_country)
    validate_quantity(rfq.quantity, product.unit)
    require_future_schedule(rfq.compute_schedule, utcnow())
    if rfq.reorder_of_order_id is not None:
        require_matching_reorder_product(db.get(Order, rfq.reorder_of_order_id), product)
        if rfq.compute_schedule is not None:
            check_compute_window(db, product, rfq.compute_schedule)
    if payload.expires_at <= utcnow():
        raise BusinessError(422, "Quote expiration must be in the future")
    supplier = db.get(Supplier, product.supplier_id)
    evidence = db.get(SupplierEvidence, product.publication_evidence_id)
    buyer = db.get(Organization, rfq.buyer_organization_id)
    seller = db.get(Organization, rfq.supplier_organization_id)
    subtotal, fees, amount = quote_totals(payload, rfq.quantity)
    quote = Quote(rfq_id=rfq.id, amount=amount, expires_at=payload.expires_at,
                  snapshot=transaction_snapshot(product, supplier, buyer, seller, rfq, payload, evidence, subtotal, fees))
    rfq.state = "QUOTED"
    db.add(quote)
    db.flush()
    audit(db, user, "rfq", rfq.id, "quote.sent", {"quote_id": quote.id})
    db.commit()
    return quote


def accept_quote(db: Session, user: User, quote_id: str) -> Order:
    rfq_id = db.scalar(select(Quote.rfq_id).where(Quote.id == quote_id))
    if rfq_id is None:
        raise BusinessError(404, "Quote not found")
    rfq = get_rfq(db, user, rfq_id, lock=True)
    buyer = buyer_subject(db, user, rfq.buyer_organization_id)
    existing = db.scalar(select(Order).where(Order.rfq_id == rfq.id))
    if existing is not None:
        if existing.quote_id == quote_id:
            return existing
        raise BusinessError(409, "A different quote was accepted")
    require_independent_personal(db, buyer)
    quote = db.get(Quote, quote_id)
    try:
        product = get_published_product(db, rfq.product_id, lock=True)
    except BusinessError as error:
        if error.status_code == 404:
            raise BusinessError(409, "Quote cannot be accepted because product authorization is no longer valid") from None
        raise
    require_open_intake(db, product.market)
    if rfq.state != "QUOTED" or quote.state != "SENT" or quote.expires_at <= utcnow():
        raise BusinessError(409, "Quote is no longer available")
    regions = require_regions(db, product, buyer.id, rfq.required_deployment_country, user)
    seller = db.get(Organization, rfq.supplier_organization_id)
    route_country = processing_country(product.id) if product.market == "TOKEN_API" else None
    if quote.snapshot.get("processing_country") and quote.snapshot["processing_country"] != route_country:
        raise BusinessError(409, "Regional restriction: processing")
    if (
        quote.snapshot.get("deployment_country") != regions["deployment_country"]
        or quote.snapshot.get("supplier_registration_country", seller.registration_country) != seller.registration_country
        or quote.snapshot.get("buyer_registration_country", buyer.registration_country) != buyer.registration_country
    ):
        raise BusinessError(409, "Product changed after the quote was issued")
    require_future_schedule(quote.snapshot.get("compute_schedule"), utcnow())
    if (
        product.version != quote.snapshot["product_version"]
        or product.publication_evidence_id != quote.snapshot.get("publication_evidence_id", product.publication_evidence_id)
    ):
        raise BusinessError(409, "Product changed after the quote was issued")
    if rfq.reorder_of_order_id is not None:
        require_matching_reorder_product(db.get(Order, rfq.reorder_of_order_id), product)
    elif schedule := quote.snapshot.get("compute_schedule"):
        # Standard RFQs can negotiate before stock is available. Reorders reserve below.
        # Recheck again at archive: another contract may claim these cards meanwhile.
        check_compute_window(db, product, schedule)
    snapshot = {**quote.snapshot, "quote_id": quote.id, "buyer_accepted_by": user.id, "amount": str(quote.amount)}
    # A gateway may have been assigned since quotation. Preserve the binding for future calls.
    if product.market == "TOKEN_API" and regions["deployment_country"]:
        if route_country:
            snapshot["processing_country"] = route_country
        elif (buyer.procurement_regions or {}).get("deployment_countries") is not None:
            snapshot["required_deployment_country"] = regions["deployment_country"]
    order = Order(buyer_organization_id=rfq.buyer_organization_id, supplier_organization_id=rfq.supplier_organization_id,
                  supplier_id=product.supplier_id, rfq_id=rfq.id, quote_id=quote.id, market=product.market,
                  snapshot=snapshot, currency=snapshot["currency"], amount=quote.amount)
    db.add(order)
    rfq.state = "ACCEPTED"
    quote.state = "ACCEPTED"
    db.execute(update(Quote).where(Quote.rfq_id == rfq.id, Quote.id != quote.id, Quote.state == "SENT")
               .values(state="DECLINED"))
    db.flush()
    audit(db, user, "rfq", rfq.id, "quote.accepted", {"quote_id": quote.id, "order_id": order.id})
    audit(db, user, "order", order.id, "order.created", {"quote_id": quote.id, "to_state": order.state})
    if rfq.reorder_of_order_id is not None and rfq.compute_schedule is not None:
        ensure_compute_reservation(db, order, user)
    db.commit()
    return order
