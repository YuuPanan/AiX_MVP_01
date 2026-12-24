from datetime import datetime
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..domain.trade import BillingStatement, ImageStatementView, PaymentInput, StatementView, ZERO, normalized_payment
from ..errors import BusinessError
from ..models import Order, Payment, PaymentReceipt, Refund, Usage, User
from .documents import require_order_attachment
from .orders import require_order_state, transition
from .reservations import ComputeCapacityUnavailable, confirm_compute_reservation


def order_refunds(db: Session, order_id: str) -> list[Refund]:
    return list(db.scalars(select(Refund).where(Refund.order_id == order_id).order_by(Refund.created_at, Refund.id)))


def statement(
    order: Order, payment: Payment | None, refunds: list[Refund], pending_amount: Decimal | None = None,
    *, image_usage: tuple[int | None, Decimal | None] | None = None,
) -> BillingStatement:
    refunded = sum((refund.amount for refund in refunds if refund.state == "PROCESSED"), ZERO)
    pending = pending_amount if pending_amount is not None and payment is None and order.state == "PAYMENT_PENDING" else ZERO
    if payment is None:
        status = "PENDING_VERIFICATION" if pending else "UNPAID"
    elif refunded == payment.amount:
        status = "REFUNDED"
    elif any(refund.state == "APPROVED" for refund in refunds):
        status = "REFUND_APPROVED"
    elif any(refund.state == "REQUESTED" for refund in refunds):
        status = "REFUND_REQUESTED"
    elif refunded:
        status = "PARTIALLY_REFUNDED"
    else:
        status = "PAID"
    fields = dict(order_id=order.id, order_state=order.state, currency=order.currency, amount=order.amount,
                  verified_paid=payment.amount if payment else ZERO, verified_refunded=refunded,
                  payment_status=status, pending_verification=pending, buyer_title=order.snapshot.get("buyer_organization_name"))
    if image_usage is not None:
        images, amount = image_usage
        return ImageStatementView(**fields, billed_images=images or 0, image_usage_amount=amount or ZERO)
    return StatementView(**fields)


def pending_receipt_amount():
    # One pending receipt per order. Only its status is needed by the lists.
    return select(PaymentReceipt.amount).where(
        PaymentReceipt.order_id == Order.id, PaymentReceipt.state == "PENDING", Order.state == "PAYMENT_PENDING",
    ).correlate(Order).scalar_subquery()


def require_pending_payment(order: Order, payload: PaymentInput) -> None:
    require_order_state(order, "PAYMENT_PENDING")
    if payload.amount != order.amount or payload.currency != order.currency:
        raise BusinessError(422, "Payment must match the order amount and currency")


def pending_payment_receipt(db: Session, order: Order) -> PaymentReceipt | None:
    return db.scalar(select(PaymentReceipt).where(PaymentReceipt.order_id == order.id, PaymentReceipt.state == "PENDING"))


def is_image_order(order: Order) -> bool:
    return order.market == "TOKEN_API" and order.snapshot.get("unit") == "IMAGE"


def image_usage_rollup(order_ids: list[str] | Select):
    return select(
        Usage.order_id,
        func.sum(Usage.billable_units).label("billed_images"),
        func.sum(Usage.amount).label("image_usage_amount"),
    ).where(Usage.order_id.in_(order_ids), Usage.status == "RECORDED", Usage.unit == "IMAGE").group_by(Usage.order_id)


def read_statement(db: Session, order: Order, payment: Payment | None, refunds: list[Refund]) -> BillingStatement:
    receipt = pending_payment_receipt(db, order) if order.state == "PAYMENT_PENDING" else None
    image_usage = None
    if is_image_order(order):
        rollup = db.execute(image_usage_rollup([order.id])).one_or_none()
        image_usage = (rollup.billed_images, rollup.image_usage_amount) if rollup is not None else (0, ZERO)
    return statement(order, payment, refunds, receipt.amount if receipt is not None else None, image_usage=image_usage)


def require_verified_credit(db: Session, order: Order) -> None:
    payment = db.get(Payment, order.id)
    if payment is None or payment.bank_credited_at is None:
        raise BusinessError(409, "Verified receiving account credit is required")
    if payment.compute_capacity_review is not None:
        raise BusinessError(409, "Compute capacity requires operations review")
    credit = normalized_payment(PaymentInput.model_validate(payment, from_attributes=True))
    receipt = db.scalar(select(PaymentReceipt).where(
        PaymentReceipt.order_id == order.id, PaymentReceipt.state == "APPROVED",
        PaymentReceipt.channel == credit.channel, PaymentReceipt.external_reference == credit.external_reference,
        PaymentReceipt.amount == credit.amount, PaymentReceipt.currency == credit.currency,
    ))
    bank_file = require_order_attachment(db, order, credit.evidence_ref, "BANK_CREDIT")
    buyer_file = require_order_attachment(db, order, receipt.evidence_ref, "PAYMENT") if receipt else None
    if bank_file is None or buyer_file is None or bank_file.sha256 == buyer_file.sha256:
        raise BusinessError(409, "Independent receiving account credit proof is required")


def record_verified_payment(
    db: Session, user: User, order: Order, payload: PaymentInput, *, bank_credited_at: datetime,
) -> None:
    require_pending_payment(order, payload)
    capacity_review = None
    if "compute_schedule" in order.snapshot:
        try:
            confirm_compute_reservation(db, order, user)
        except ComputeCapacityUnavailable as error:
            capacity_review = error.reason
    payment = Payment(order_id=order.id, verified_by=user.id, bank_credited_at=bank_credited_at,
                      compute_capacity_review=capacity_review, **payload.model_dump())
    db.add(payment)
    transition(db, user, order, "PAID", "payment.verified",
               {"channel": payload.channel, "verification": "BANK_CREDIT"})
    if capacity_review is not None:
        audit(db, user, "order", order.id, "COMPUTE_CAPACITY_REVIEW", {"reason": capacity_review})
    try:
        db.flush()
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) != "23505":
            raise
        db.rollback()
        raise BusinessError(409, "Payment reference already linked to another order") from None


def flag_compute_capacity_review(db: Session, user: User, order: Order, reason: str) -> None:
    payment = db.get(Payment, order.id)
    if payment.compute_capacity_review != reason:
        payment.compute_capacity_review = reason
        audit(db, user, "order", order.id, "COMPUTE_CAPACITY_REVIEW", {"reason": reason})
