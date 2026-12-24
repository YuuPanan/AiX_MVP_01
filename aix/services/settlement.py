"""Coordinate the bilateral contract, verified payment and delivery transitions."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.trade import (
    AcceptanceInput, ContractConfirmation, ContractInput, normalized_payment, PaymentInput,
    PaymentReceiptReview,
)
from ..errors import BusinessError
from ..models import Contract, Order, Payment, PaymentReceipt, User
from .accounts import require_role
from .billing import (
    flag_compute_capacity_review, order_refunds, pending_payment_receipt, record_verified_payment,
    require_pending_payment, require_verified_credit,
)
from .catalog import require_open_intake
from .documents import require_order_attachment
from .orders import (
    BUYERS, get_order, require_fulfillment_evidence, require_no_approved_refund, require_order_authorization,
    require_order_state, SELLERS, transition,
)
from .reservations import (
    ComputeCapacityUnavailable, ensure_compute_reservation, require_confirmed_compute_capacity,
    require_verified_compute_resource,
)


def archive_contract(db: Session, user: User, order_id: str, payload: ContractInput) -> tuple[Order, Contract]:
    order = get_order(db, user, order_id, lock=True)
    contract = db.get(Contract, order.id)
    if contract is not None:
        if ContractInput.model_validate(contract, from_attributes=True) == payload:
            return order, contract
        raise BusinessError(409, "Contract version is already fixed")
    require_order_state(order, "CONTRACT_PENDING")
    attachment = require_order_attachment(db, order, payload.evidence_ref, "CONTRACT")
    if attachment is not None and attachment.sha256 != payload.sha256:
        raise BusinessError(422, "Contract SHA-256 must match the uploaded attachment")
    if "compute_schedule" in order.snapshot:
        ensure_compute_reservation(db, order, user)
    elif order.market == "COMPUTE":
        require_verified_compute_resource(db, order)
    contract = Contract(order_id=order.id, **payload.model_dump())
    db.add(contract)
    audit(db, user, "order", order.id, "contract.archived", {"version": contract.version, "sha256": contract.sha256})
    db.commit()
    return order, contract


def confirm_contract(
    db: Session, user: User, order_id: str, payload: ContractConfirmation,
) -> tuple[Order, Contract]:
    order = get_order(db, user, order_id, lock=True, organization_id=payload.organization_id)
    if payload.organization_id == order.buyer_organization_id:
        require_role(db, user, payload.organization_id, *BUYERS)
        field = "buyer_confirmed_at"
    elif payload.organization_id == order.supplier_organization_id:
        require_role(db, user, payload.organization_id, *SELLERS)
        field = "supplier_confirmed_at"
    else:
        raise BusinessError(404, "Organization is not a party to the contract")
    contract = db.get(Contract, order.id)
    if contract is None:
        raise BusinessError(409, "Archive a contract version before confirming it")
    if getattr(contract, field) is None:
        require_order_state(order, "CONTRACT_PENDING")
        setattr(contract, field, utcnow())
        audit(db, user, "order", order.id, "contract.confirmed", {"organization_id": payload.organization_id,
                                                                   "version": contract.version})
        if contract.buyer_confirmed_at and contract.supplier_confirmed_at:
            transition(db, user, order, "PAYMENT_PENDING", "payment.awaiting_verification")
        db.commit()
    return order, contract


def submit_payment_receipt(db: Session, user: User, order_id: UUID, payload: PaymentInput) -> PaymentReceipt:
    order = get_order(db, user, str(order_id), lock=True)
    require_role(db, user, order.buyer_organization_id, *BUYERS, "FINANCE")
    payload = normalized_payment(payload)
    require_pending_payment(order, payload)
    attachment = require_order_attachment(db, order, payload.evidence_ref, "PAYMENT")
    if attachment is None:
        raise BusinessError(422, "Upload a payment attachment before submitting a receipt")
    payload = payload.model_copy(update={"evidence_ref": attachment.reference})
    receipt = pending_payment_receipt(db, order)
    if receipt is not None:
        if PaymentInput.model_validate(receipt, from_attributes=True) == payload:
            return receipt
        raise BusinessError(409, "Order already has a pending payment receipt")
    if db.scalar(select(Payment.order_id).where(
        Payment.channel == payload.channel, Payment.external_reference == payload.external_reference,
    )) is not None:
        raise BusinessError(409, "Payment reference already linked to another order")
    receipt = PaymentReceipt(
        order_id=order.id, attachment_id=attachment.id, submitted_by=user.id,
        **payload.model_dump(exclude={"evidence_ref"}),
    )
    db.add(receipt)
    db.flush()
    audit(db, user, "payment_receipt", receipt.id, "payment_receipt.submitted", {"order_id": order.id})
    db.commit()
    return receipt


def review_payment_receipt(
    db: Session, user: User, order_id: UUID, receipt_id: UUID, payload: PaymentReceiptReview,
) -> PaymentReceipt:
    order = get_order(db, user, str(order_id), lock=True)
    receipt = db.get(PaymentReceipt, str(receipt_id))
    if receipt is None or receipt.order_id != order.id:
        raise BusinessError(404, "Payment receipt not found")
    state = "APPROVED" if payload.decision == "APPROVE" else "REJECTED"
    credit = payload.bank_credit
    if state == "REJECTED" and credit is not None:
        raise BusinessError(422, "Bank credit details are only accepted for approval")
    claimed = PaymentInput.model_validate(receipt, from_attributes=True)
    actual = normalized_payment(PaymentInput(**credit.model_dump(exclude={"credited_at"}))) if credit else claimed
    credited_at = credit.credited_at if credit else None
    if receipt.state != "PENDING":
        if receipt.state == state and receipt.review_note == payload.note:
            if state == "REJECTED":
                return receipt
            payment = db.get(Payment, order.id)
            if (payment and payment.bank_credited_at == credited_at
                    and PaymentInput.model_validate(payment, from_attributes=True) == actual):
                return receipt
        raise BusinessError(409, "Payment receipt was already reviewed")
    require_order_state(order, "PAYMENT_PENDING")
    if state == "APPROVED":
        if credit is None:
            raise BusinessError(422, "Receiving account credit details and proof are required")
        if actual.model_dump(exclude={"evidence_ref"}) != claimed.model_dump(exclude={"evidence_ref"}):
            raise BusinessError(422, "Receiving account credit must match the receipt channel, reference, amount and currency")
        if not order.created_at <= credit.credited_at <= utcnow():
            raise BusinessError(422, "Receiving account credit time must be between order creation and now")
        bank_file = require_order_attachment(db, order, actual.evidence_ref, "BANK_CREDIT")
        buyer_file = require_order_attachment(db, order, claimed.evidence_ref, "PAYMENT")
        if bank_file is None or buyer_file is None or bank_file.sha256 == buyer_file.sha256:
            raise BusinessError(422, "Attach independent proof from the receiving account")
        record_verified_payment(db, user, order, actual, bank_credited_at=credit.credited_at)
    receipt.state = state
    receipt.review_note = payload.note
    receipt.reviewed_by = user.id
    receipt.reviewed_at = utcnow()
    audit(db, user, "payment_receipt", receipt.id, "payment_receipt.reviewed", {"order_id": order.id, "state": state})
    db.commit()
    return receipt


def start_fulfillment(db: Session, user: User, order_id: str) -> Order:
    order = get_order(db, user, order_id, lock=True)
    if order.state == "FULFILLING":
        require_order_authorization(db, order)
        payment = db.get(Payment, order.id)
        if payment and payment.compute_capacity_review:
            raise BusinessError(409, "Compute capacity requires operations review")
        return order
    require_order_state(order, "PAID")
    require_open_intake(db, order.market)
    require_no_approved_refund(db, order)
    require_verified_credit(db, order)
    require_order_authorization(db, order)
    try:
        require_confirmed_compute_capacity(db, order)
    except ComputeCapacityUnavailable as error:
        flag_compute_capacity_review(db, user, order, error.reason)
        db.commit()
        raise BusinessError(409, "Compute capacity requires operations review") from None
    transition(db, user, order, "FULFILLING", "fulfillment.started")
    db.commit()
    return order


def deliver_order(db: Session, user: User, order_id: str, evidence_ref: str, summary: str) -> Order:
    order = get_order(db, user, order_id, lock=True)
    if not user.is_operator:
        require_role(db, user, order.supplier_organization_id, *SELLERS)
    require_order_state(order, "FULFILLING")
    require_open_intake(db, order.market)
    require_no_approved_refund(db, order)
    require_verified_credit(db, order)
    require_order_authorization(db, order)
    require_order_attachment(db, order, evidence_ref, "DELIVERY")
    require_fulfillment_evidence(db, order)
    transition(db, user, order, "DELIVERED", "order.delivered", {"evidence_ref": evidence_ref, "summary": summary})
    db.commit()
    return order


def accept_delivery(db: Session, user: User, order_id: str, payload: AcceptanceInput) -> Order:
    order = get_order(db, user, order_id, lock=True)
    require_role(db, user, order.buyer_organization_id, *BUYERS)
    if order.state in ("ACCEPTED", "COMPLETED"):
        return order
    require_order_state(order, "DELIVERED")
    require_no_approved_refund(db, order)
    require_verified_credit(db, order)
    require_fulfillment_evidence(db, order)
    transition(db, user, order, "ACCEPTED", "delivery.accepted", payload.model_dump(exclude_none=True))
    db.commit()
    return order


def complete_order(db: Session, user: User, order_id: str) -> Order:
    order = get_order(db, user, order_id, lock=True)
    if order.state == "COMPLETED":
        return order
    require_order_state(order, "ACCEPTED")
    require_verified_credit(db, order)
    require_fulfillment_evidence(db, order)
    if any(refund.state in ("REQUESTED", "APPROVED") for refund in order_refunds(db, order.id)):
        raise BusinessError(409, "Resolve the pending refund before completing the order")
    transition(db, user, order, "COMPLETED", "order.completed")
    db.commit()
    return order
