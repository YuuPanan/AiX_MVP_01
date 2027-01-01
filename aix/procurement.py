from csv import writer
from datetime import datetime
from decimal import Decimal
from io import StringIO
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from .db import utcnow
from .dependencies import CurrentUser, DB, FinanceOperator, Operator
from .domain.compute import ComputeReservationSummary, ServiceWindow
from .domain.trade import (
    AcceptanceInput, BillingStatement, ComputeScheduleView, ContractConfirmation, ContractInput, csv_cell,
    DisputeInput, DisputeResolution, ImageStatementView, Notes, PaymentInput,
    PaymentReceiptReview, QuoteInput, Reference, RefundCapacityReview, RefundConfirmation, RefundInput,
    RefundReview, ReorderInput, RFQDeclineInput, RFQInput, ShortText, StatementView,
)
from .models import (
    AuditLog, Contract, Dispute, Order, Payment, PaymentReceipt, Product, Provision, Quote, Refund, Reservation, RFQ,
    Supplier,
)
from .services import after_sales, quotes, settlement
from .services.accounts import require_role
from .services.billing import (
    image_usage_rollup, is_image_order, order_refunds, pending_receipt_amount, read_statement, statement,
)
from .services.catalog import paused_markets, published_products
from .services.orders import get_order, get_rfq, may_read_private_order_docs, visible_to
from .services.reservations import compute_reservation_allows_payment, reservation_summary, scheduled_availability

router = APIRouter(tags=["procurement"])
RFQState = Literal["SUBMITTED", "QUOTED", "ACCEPTED", "REJECTED"]


class RFQOverview(BaseModel):
    status: str
    quoted_until: datetime | None
    supplier_name: str
    product_name: str
    market: str
    unit: str
    total: int


class RFQView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    buyer_organization_id: str
    supplier_organization_id: str
    product_id: str
    required_deployment_country: str | None = Field(default=None, exclude_if=lambda value: value is None)
    quantity: Decimal
    requirements: str
    compute_schedule: ComputeScheduleView | None
    state: str
    created_at: datetime
    available_gpus: int | None = Field(default=None, exclude_if=lambda value: value is None)
    overview: RFQOverview | None = Field(default=None, exclude_if=lambda value: value is None)


class QuoteView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    rfq_id: str
    amount: Decimal
    snapshot: dict
    state: str
    expires_at: datetime
    created_at: datetime


class OrderView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    buyer_organization_id: str
    supplier_organization_id: str
    supplier_id: str
    rfq_id: str
    quote_id: str
    market: str
    state: str
    snapshot: dict
    currency: str
    amount: Decimal
    created_at: datetime


class OrderListItem(OrderView):
    compute_reservation: ComputeReservationSummary | None
    payment_pending_verification: bool
    service_window: ServiceWindow | None
    contract_version: str | None
    has_cover: bool


class ContractView(ContractInput):
    model_config = ConfigDict(from_attributes=True)

    payment_instructions: Notes | None
    buyer_confirmed_at: datetime | None
    supplier_confirmed_at: datetime | None


class PaymentView(PaymentInput):
    model_config = ConfigDict(from_attributes=True)

    external_reference: ShortText | None
    evidence_ref: Reference | None
    verified_by: str
    verified_at: datetime
    bank_credited_at: datetime | None


class PaymentReceiptView(PaymentInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    attachment_id: str
    state: Literal["PENDING", "APPROVED", "REJECTED"]
    submitted_by: str
    submitted_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None


class EvidenceInput(BaseModel):
    evidence_ref: Reference
    summary: Notes


class DisputeView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    reason: str
    decision: str | None
    created_at: datetime
    resolved_at: datetime | None


class RefundView(RefundInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    state: str
    external_reference: str | None
    evidence_ref: str | None
    created_at: datetime
    confirmed_at: datetime | None
    received_at: datetime | None = Field(default=None, exclude_if=lambda value: value is None)
    capacity_review: Literal["PENDING", "RESOLVED"] | None


class StatementListItem(StatementView):
    # Omit unset fields so legacy statement records still match the machine CSV exactly.
    billed_images: int | None = None
    image_usage_amount: Decimal | None = None
    buyer_account_type: str | None = None
    compute_reservation: ComputeReservationSummary | None = None


class OrderDetail(OrderView):
    available_gpus: int | None = Field(default=None, exclude_if=lambda value: value is None)
    contract: ContractView | None
    payment: PaymentView | None
    statement: BillingStatement
    disputes: list[DisputeView]
    refunds: list[RefundView]
    compute_reservation: ComputeReservationSummary | None
    compute_capacity_review: str | None


class TimelineEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_id: str | None
    action: str
    details: dict | None
    created_at: datetime
    request_id: str | None


def quote_view(quote: Quote) -> QuoteView:
    result = QuoteView.model_validate(quote)
    now = utcnow()
    schedule = quote.snapshot.get("compute_schedule")
    if result.state == "SENT" and (
        quote.expires_at <= now or (schedule and datetime.fromisoformat(schedule["starts_at"]) <= now)
    ):
        result.state = "EXPIRED"
    return result


@router.post("/rfqs", response_model=RFQView, status_code=201)
def submit_rfq(payload: RFQInput, db: DB, user: CurrentUser):
    return quotes.submit_rfq(db, user, payload)


@router.post("/orders/{order_id}/reorder", response_model=RFQView, status_code=201)
def reorder(order_id: str, payload: ReorderInput, db: DB, user: CurrentUser) -> RFQ:
    return quotes.reorder(db, user, order_id, payload)


@router.get("/rfqs", response_model=list[RFQView])
def list_rfqs(db: DB, user: CurrentUser, organization_id: str | None = None, state: RFQState | None = None,
              product_id: ShortText | None = None, supplier_id: ShortText | None = None,
              open_window: bool = False, rfq_id: ShortText | None = None,
              buyer_status: Literal["ALL", "SUBMITTED", "QUOTED", "ACCEPTED", "REJECTED", "EXPIRED"] | None = None,
              limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0):
    query = visible_to(select(RFQ), RFQ, user, organization_id)
    if product_id is not None:
        query = query.where(RFQ.product_id == product_id)
    if supplier_id is not None:
        query = query.where(RFQ.product_id.in_(select(Product.id).where(Product.supplier_id == supplier_id)))
    if state is not None:
        query = query.where(RFQ.state == state)
    if rfq_id is not None:
        query = query.where(RFQ.id == rfq_id)
    now = utcnow()
    if open_window:
        query = query.where(quotes.open_rfq_window(now))
    query = query.order_by(RFQ.created_at.desc(), RFQ.id)
    if buyer_status is None:
        return db.scalars(query.limit(limit).offset(offset)).all()
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")

    # Filter before paging. One expired version must not hide another valid offer.
    deadline = (select(func.max(Quote.expires_at))
                .where(Quote.rfq_id == RFQ.id, Quote.state == "SENT").scalar_subquery())
    expired = or_(
        and_(RFQ.state.in_(("SUBMITTED", "QUOTED")), ~quotes.open_rfq_window(now)),
        and_(RFQ.state == "QUOTED", or_(deadline.is_(None), deadline <= now)),
    )
    effective = case((expired, "EXPIRED"), else_=RFQ.state)
    if buyer_status != "ALL":
        query = query.where(effective == buyer_status)
    query = (query.join(Product, Product.id == RFQ.product_id).join(Supplier, Supplier.id == Product.supplier_id)
             .add_columns(effective, deadline, Supplier.name, Product.name, Product.market, Product.unit, func.count().over()))
    return [
        RFQView.model_validate(rfq).model_copy(update={
            "overview": RFQOverview(status=label, quoted_until=until, supplier_name=supplier,
                                    product_name=name, market=market, unit=unit, total=total)
        })
        for rfq, label, until, supplier, name, market, unit, total in db.execute(query.limit(limit).offset(offset))
    ]


@router.get("/rfqs/{rfq_id}", response_model=RFQView)
def read_rfq(rfq_id: str, db: DB, user: CurrentUser, organization_id: str | None = None):
    rfq = get_rfq(db, user, rfq_id, organization_id=organization_id)
    view = RFQView.model_validate(rfq)
    if rfq.state in ("SUBMITTED", "QUOTED"):
        view.available_gpus = scheduled_availability(db, rfq.product_id, rfq.compute_schedule)
    return view


@router.post("/rfqs/{rfq_id}/decline", response_model=RFQView)
def decline_rfq(rfq_id: str, payload: RFQDeclineInput, db: DB, user: CurrentUser):
    return quotes.decline_rfq(db, user, rfq_id, payload)


@router.post("/rfqs/{rfq_id}/quotes", response_model=QuoteView, status_code=201)
def issue_quote(rfq_id: str, payload: QuoteInput, db: DB, user: CurrentUser):
    return quote_view(quotes.issue_quote(db, user, rfq_id, payload))


@router.get("/rfqs/{rfq_id}/quotes", response_model=list[QuoteView])
def list_quotes(rfq_id: str, db: DB, user: CurrentUser,
                limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0):
    get_rfq(db, user, rfq_id)
    query = select(Quote).where(Quote.rfq_id == rfq_id).order_by(Quote.created_at.desc(), Quote.id)
    quotes = db.scalars(query.limit(limit).offset(offset)).all()
    return [quote_view(quote) for quote in quotes]


@router.get("/quotes/{quote_id}", response_model=QuoteView)
def read_quote(quote_id: str, db: DB, user: CurrentUser):
    quote = db.get(Quote, quote_id)
    if quote is None:
        raise HTTPException(404, "Quote not found")
    get_rfq(db, user, quote.rfq_id)
    return quote_view(quote)


@router.post("/quotes/{quote_id}/accept", response_model=OrderView)
def accept_quote(quote_id: str, db: DB, user: CurrentUser):
    return quotes.accept_quote(db, user, quote_id)


@router.get("/orders", response_model=list[OrderListItem])
def list_orders(db: DB, user: CurrentUser, organization_id: str | None = None, state: ShortText | None = None,
                limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
                rfq_id: ShortText | None = None):
    cover = published_products().where(
        Product.id == Order.snapshot["product_id"].as_string(),
        Product.version == Order.snapshot["product_version"].as_integer(), Product.has_cover,
    ).exists()
    query = (select(Order, pending_receipt_amount().is_not(None), Provision, Contract.version, cover, Reservation)
             .select_from(Order)
             .outerjoin(Provision, Provision.order_id == Order.id)
             .outerjoin(Contract, Contract.order_id == Order.id)
             .outerjoin(Reservation, Reservation.order_id == Order.id))
    query = visible_to(query, Order, user, organization_id)
    if rfq_id is not None:
        query = query.where(Order.rfq_id == rfq_id)
    if state is not None:
        query = query.where(Order.state == state)
    rows = db.execute(query.order_by(Order.created_at.desc(), Order.id).limit(limit).offset(offset))
    now = utcnow()
    return [{**OrderView.model_validate(order).model_dump(), "payment_pending_verification": pending,
             "compute_reservation": reservation_summary(hold, now),
             "service_window": provision, "contract_version": version, "has_cover": has_cover}
            for order, pending, provision, version, has_cover, hold in rows]


def compute_reservation_summary(db: Session, order: Order) -> ComputeReservationSummary | None:
    if "compute_schedule" not in order.snapshot:
        return None

    return reservation_summary(db.get(Reservation, order.id), utcnow())


def visible_contract(
    db: Session, order: Order, contract: Contract | None,
    reservation: ComputeReservationSummary | None, *, may_read_payment: bool,
) -> ContractView | None:
    if contract is None:
        return None
    view = ContractView.model_validate(contract)
    if not may_read_payment or contract.buyer_confirmed_at is None or contract.supplier_confirmed_at is None:
        view.payment_instructions = None
        return view
    product_paused = select(Product.id).join(Product.supplier).where(
        Product.id == order.snapshot.get("product_id"),
        or_(Product.paused_at.is_not(None), Supplier.status == "SUSPENDED"),
    ).exists()
    if order.market in paused_markets(db) or db.scalar(select(product_paused)):
        view.payment_instructions = None
        return view
    if "compute_schedule" not in order.snapshot:
        return view
    payment = db.get(Payment, order.id)
    if (order.state != "CANCELLED" and reservation is not None
            and (payment is None or payment.compute_capacity_review is None)):
        if reservation.status in ("CONFIRMED", "PROVISIONED"):
            return view
        if reservation.status == "HELD":
            if compute_reservation_allows_payment(db, order):
                return view
    view.payment_instructions = None
    return view


@router.get("/orders/{order_id}", response_model=OrderDetail)
def read_order(order_id: str, db: DB, user: CurrentUser, organization_id: str | None = None):
    # Read the order, receipt and balances before any concurrent payment transition can change them.
    order = get_order(db, user, order_id, lock=True, organization_id=organization_id)
    contract = db.get(Contract, order.id)
    reservation = compute_reservation_summary(db, order)
    payment = db.get(Payment, order.id)
    refunds = order_refunds(db, order.id)
    disputes = db.scalars(select(Dispute).where(Dispute.order_id == order.id)
                          .order_by(Dispute.created_at, Dispute.id)).all()
    may_read_payment = may_read_private_order_docs(order, user)
    visible_payment = payment
    visible_refunds = refunds
    if not may_read_payment:
        redacted_references = {"external_reference": None, "evidence_ref": None}
        if payment:
            visible_payment = PaymentView.model_validate(payment).model_copy(update=redacted_references)
        visible_refunds = [
            RefundView.model_validate(refund).model_copy(update=redacted_references)
            for refund in refunds
        ]
    elif payment and payment.bank_credited_at is not None and (not user.is_operator or user.operator_duty == "operations"):
        visible_payment = PaymentView.model_validate(payment).model_copy(update={"evidence_ref": None})
    return {
        **OrderView.model_validate(order).model_dump(),
        "available_gpus": scheduled_availability(db, order.snapshot.get("product_id"), order.snapshot.get("compute_schedule"))
        if order.state == "CONTRACT_PENDING" and not contract and not reservation else None,
        "contract": visible_contract(db, order, contract, reservation, may_read_payment=may_read_payment),
        "payment": visible_payment,
        "statement": read_statement(db, order, payment, refunds),
        "disputes": disputes,
        "refunds": visible_refunds,
        "compute_reservation": reservation,
        "compute_capacity_review": payment.compute_capacity_review if payment else None,
    }


@router.get("/orders/{order_id}/timeline", response_model=list[TimelineEvent])
def order_timeline(order_id: str, db: DB, user: CurrentUser,
                   limit: Annotated[int, Query(ge=1, le=100)] = 50,
                   after_id: Annotated[int, Query(ge=0)] = 0, organization_id: str | None = None,
                   include_receipts: bool = False):
    order = get_order(db, user, order_id, organization_id=organization_id)
    private = may_read_private_order_docs(order, user)
    source = and_(AuditLog.entity_type == "order", AuditLog.entity_id == order_id)
    if include_receipts and private:
        # Receipt reviews are separate audit entities. Keep the same cursor and event order.
        receipts = select(PaymentReceipt.id).where(PaymentReceipt.order_id == order.id)
        source = or_(source, and_(AuditLog.entity_type == "payment_receipt", AuditLog.entity_id.in_(receipts),
                                  AuditLog.action.in_(("payment_receipt.submitted", "payment_receipt.reviewed"))))
    events = db.scalars(select(AuditLog).where(source, AuditLog.id > after_id).order_by(AuditLog.id).limit(limit)).all()
    if private:
        return events
    return [
        TimelineEvent.model_validate(event).model_copy(update={"details": None})
        if event.action.startswith(("payment.", "refund.")) else event
        for event in events
    ]


@router.get(
    "/orders/{order_id}/statement.csv", response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_order_statement(order_id: str, db: DB, user: CurrentUser, organization_id: str | None = None) -> Response:
    # Keep the export consistent with concurrent payment and refund transitions.
    order = get_order(db, user, order_id, lock=True, organization_id=organization_id)
    record = read_statement(db, order, db.get(Payment, order.id), order_refunds(db, order.id))
    output = StringIO(newline="")
    rows = writer(output)
    columns = ("order_id", "order_state", "currency", "amount", "verified_paid", "verified_refunded",
               "payment_status", "pending_verification", "buyer_title")
    values = (record.order_id, record.order_state, record.currency, format(record.amount, "f"),
              format(record.verified_paid, "f"), format(record.verified_refunded, "f"), record.payment_status,
              format(record.pending_verification, "f"), csv_cell(record.buyer_title))
    if isinstance(record, ImageStatementView):
        columns += ("billed_images", "image_usage_amount")
        values += (str(record.billed_images), format(record.image_usage_amount, "f"))
    rows.writerow(columns)
    rows.writerow(values)
    return Response(
        content=output.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="aix-statement-{order.id}.csv"'},
    )


@router.post("/orders/{order_id}/contract", response_model=ContractView)
def archive_contract(order_id: str, payload: ContractInput, db: DB, user: Operator):
    order, contract = settlement.archive_contract(db, user, order_id, payload)
    return visible_contract(db, order, contract, compute_reservation_summary(db, order),
                            may_read_payment=True)


@router.post("/orders/{order_id}/contract/confirm", response_model=ContractView)
def confirm_contract(order_id: str, payload: ContractConfirmation, db: DB, user: CurrentUser):
    order, contract = settlement.confirm_contract(db, user, order_id, payload)
    return visible_contract(db, order, contract, compute_reservation_summary(db, order),
                            may_read_payment=may_read_private_order_docs(order, user))


@router.post("/orders/{order_id}/payment-receipts", response_model=PaymentReceiptView, status_code=201)
def submit_payment_receipt(order_id: UUID, payload: PaymentInput, db: DB, user: CurrentUser):
    return settlement.submit_payment_receipt(db, user, order_id, payload)


@router.get("/orders/{order_id}/payment-receipts", response_model=list[PaymentReceiptView])
def list_payment_receipts(
    order_id: UUID, db: DB, user: CurrentUser, organization_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
):
    order = get_order(db, user, str(order_id), organization_id=organization_id)
    if not may_read_private_order_docs(order, user):
        raise HTTPException(404, "Payment receipts not found")
    rows = select(PaymentReceipt).where(PaymentReceipt.order_id == order.id)
    return db.scalars(rows.order_by(PaymentReceipt.submitted_at.desc(), PaymentReceipt.id).limit(limit).offset(offset)).all()


@router.post("/orders/{order_id}/payment-receipts/{receipt_id}/review", response_model=PaymentReceiptView)
def review_payment_receipt(
    order_id: UUID, receipt_id: UUID, payload: PaymentReceiptReview, db: DB, user: FinanceOperator,
):
    return settlement.review_payment_receipt(db, user, order_id, receipt_id, payload)


@router.post("/orders/{order_id}/start-fulfillment", response_model=OrderView)
def start_fulfillment(order_id: str, db: DB, user: Operator):
    return settlement.start_fulfillment(db, user, order_id)


@router.post("/orders/{order_id}/delivery-evidences", response_model=OrderView)
def deliver_order(order_id: str, payload: EvidenceInput, db: DB, user: CurrentUser):
    return settlement.deliver_order(db, user, order_id, payload.evidence_ref, payload.summary)


@router.post("/orders/{order_id}/acceptance", response_model=OrderView)
def accept_delivery(order_id: str, payload: AcceptanceInput, db: DB, user: CurrentUser):
    return settlement.accept_delivery(db, user, order_id, payload)


@router.post("/orders/{order_id}/complete", response_model=OrderView)
def complete_order(order_id: str, db: DB, user: Operator):
    return settlement.complete_order(db, user, order_id)


@router.post("/orders/{order_id}/disputes", response_model=DisputeView, status_code=201)
def open_dispute(order_id: str, payload: DisputeInput, db: DB, user: CurrentUser):
    return after_sales.open_dispute(db, user, order_id, payload)


@router.post("/orders/{order_id}/disputes/{dispute_id}/evidences", status_code=204)
def add_dispute_evidence(order_id: str, dispute_id: str, payload: EvidenceInput, db: DB, user: CurrentUser):
    return after_sales.add_dispute_evidence(db, user, order_id, dispute_id, payload.evidence_ref, payload.summary)


@router.post("/orders/{order_id}/disputes/{dispute_id}/resolve", response_model=DisputeView)
def resolve_dispute(order_id: str, dispute_id: str, payload: DisputeResolution, db: DB, user: Operator):
    return after_sales.resolve_dispute(db, user, order_id, dispute_id, payload)


@router.post("/orders/{order_id}/refund-requests", response_model=RefundView, status_code=201)
def request_refund(order_id: str, payload: RefundInput, db: DB, user: CurrentUser):
    return after_sales.request_refund(db, user, order_id, payload)


@router.post("/orders/{order_id}/refund-requests/{refund_id}/review", response_model=RefundView)
def review_refund(order_id: str, refund_id: str, payload: RefundReview, db: DB, user: Operator):
    return after_sales.review_refund(db, user, order_id, refund_id, payload)


@router.post("/orders/{order_id}/refund-requests/{refund_id}/confirm", response_model=RefundView)
def verify_refund(order_id: str, refund_id: str, payload: RefundConfirmation, db: DB, user: FinanceOperator):
    return after_sales.verify_refund(db, user, order_id, refund_id, payload)


@router.post("/orders/{order_id}/refund-requests/{refund_id}/capacity-review", response_model=RefundView)
def resolve_refund_capacity_review(order_id: str, refund_id: str, payload: RefundCapacityReview, db: DB, user: Operator):
    return after_sales.resolve_refund_capacity_review(db, user, order_id, refund_id, payload)


@router.get("/billing/statements", response_model=list[StatementListItem], response_model_exclude_unset=True)
def billing_statements(db: DB, user: CurrentUser, organization_id: str | None = None,
                       limit: Annotated[int, Query(ge=1, le=100)] = 50,
                       offset: Annotated[int, Query(ge=0)] = 0, with_buyer_type: bool = False,
                       with_reservation: bool = False):
    if organization_id is not None and not user.is_operator:
        require_role(db, user, organization_id)
    page = visible_to(select(Order.id), Order, user, organization_id).order_by(
        Order.created_at.desc(), Order.id,
    ).limit(limit).offset(offset).cte()
    image_usage = image_usage_rollup(select(page.c.id)).subquery()
    # Fetch the page, refunds and metered usage in one snapshot.
    query = select(Order, Payment, PaymentReceipt.amount, Refund, image_usage.c.billed_images,
                   image_usage.c.image_usage_amount, Reservation).select_from(Order).join(
        page, page.c.id == Order.id,
    ).outerjoin(Payment, Payment.order_id == Order.id).outerjoin(PaymentReceipt, and_(
        PaymentReceipt.order_id == Order.id, PaymentReceipt.state == "PENDING", Order.state == "PAYMENT_PENDING",
    )).outerjoin(Refund, Refund.order_id == Order.id).outerjoin(
        image_usage, image_usage.c.order_id == Order.id,
    ).outerjoin(Reservation, Reservation.order_id == Order.id).order_by(Order.created_at.desc(), Order.id)
    entries = {}
    now = utcnow()
    for order, payment, pending, refund, images, usage_amount, hold in db.execute(query):
        totals = (images, usage_amount) if is_image_order(order) else None
        _, _, _, refunds, _, _ = entries.setdefault(order.id, (order, payment, pending, [], totals, hold))
        if refund is not None:
            refunds.append(refund)
    result = []
    for order, payment, pending, refunds, totals, hold in entries.values():
        row = statement(order, payment, refunds, pending, image_usage=totals).model_dump()
        if with_reservation:
            row["compute_reservation"] = reservation_summary(hold, now)
        if with_buyer_type:
            row["buyer_account_type"] = order.snapshot.get("buyer_account_type")
        result.append(row)
    return result
