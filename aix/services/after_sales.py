"""Coordinate disputes, verified refunds and capacity review on the locked order."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.trade import (
    DisputeInput, DisputeResolution, RefundCapacityReview, RefundConfirmation, RefundInput,
    RefundReview,
)
from ..errors import BusinessError
from ..models import Attachment, AuditLog, Dispute, Order, Payment, Provision, Refund, Reservation, User
from .accounts import require_role
from .billing import order_refunds, require_verified_credit, statement
from .documents import require_order_attachment
from .orders import (
    BUYERS, get_order, require_no_approved_refund, require_order_authorization, require_order_state,
    require_token_calls_settled, transition,
)
from .reservations import (
    ComputeCapacityUnavailable, release_compute_reservation, require_confirmed_compute_capacity,
)


def open_dispute(db: Session, user: User, order_id: str, payload: DisputeInput) -> Dispute:
    order = get_order(db, user, order_id, lock=True)
    require_role(db, user, order.buyer_organization_id, *BUYERS)
    require_order_state(order, "PAID", "FULFILLING", "DELIVERED", "ACCEPTED")
    dispute = Dispute(order_id=order.id, previous_order_state=order.state, reason=payload.reason)
    db.add(dispute)
    db.flush()
    transition(db, user, order, "DISPUTED", "dispute.opened", {"dispute_id": dispute.id})
    db.commit()
    return dispute


def get_dispute(db: Session, order: Order, dispute_id: str) -> Dispute:
    dispute = db.get(Dispute, dispute_id)
    if dispute is None or dispute.order_id != order.id:
        raise BusinessError(404, "Dispute not found")
    if dispute.resolved_at is not None:
        raise BusinessError(409, "Dispute already resolved")
    return dispute


def add_dispute_evidence(
    db: Session, user: User, order_id: str, dispute_id: str, evidence_ref: str, summary: str,
) -> None:
    order = get_order(db, user, order_id, lock=True)
    if not user.is_operator:
        require_role(db, user, user.organization_id)
    get_dispute(db, order, dispute_id)
    if require_order_attachment(db, order, evidence_ref, "DISPUTE") is None:
        raise BusinessError(422, "Upload a dispute attachment before submitting evidence")
    audit(db, user, "order", order.id, "dispute.evidence_added", {
        "evidence_ref": evidence_ref, "summary": summary, "dispute_id": dispute_id,
    })
    db.commit()


def resolve_dispute(
    db: Session, user: User, order_id: str, dispute_id: str, payload: DisputeResolution,
) -> Dispute:
    order = get_order(db, user, order_id, lock=True)
    dispute = get_dispute(db, order, dispute_id)
    require_order_state(order, "DISPUTED", "CANCELLED")
    if payload.redeliver:
        if order.state == "CANCELLED":
            raise BusinessError(409, "A cancelled order cannot be redelivered")
        require_no_approved_refund(db, order)
    if payload.redeliver and order.market == "TOKEN_API" and any(
        refund.state in ("APPROVED", "PROCESSED") for refund in order_refunds(db, order.id)
    ):
        raise BusinessError(409, "The original Token entitlement cannot be reopened after refund approval")
    if payload.redeliver:
        require_verified_credit(db, order)
        require_order_authorization(db, order)

        if "compute_schedule" in order.snapshot and db.get(Provision, order.id) is None:
            try:
                require_confirmed_compute_capacity(db, order)
            except ComputeCapacityUnavailable:
                raise BusinessError(409, "Recheck the original Compute capacity before redelivery") from None
    dispute.decision = payload.decision
    dispute.resolved_at = utcnow()
    state = order.state if order.state == "CANCELLED" else (
        "FULFILLING" if payload.redeliver else dispute.previous_order_state
    )
    transition(db, user, order, state, "dispute.resolved", {"dispute_id": dispute_id})
    db.commit()
    return dispute


def request_refund(db: Session, user: User, order_id: str, payload: RefundInput) -> Refund:
    order = get_order(db, user, order_id, lock=True)
    require_role(db, user, order.buyer_organization_id, *BUYERS, "FINANCE")
    payment = db.get(Payment, order.id)
    if payment is None:
        raise BusinessError(409, "Refund requires a verified payment")
    refunds = order_refunds(db, order.id)
    if any(refund.state in ("REQUESTED", "APPROVED") for refund in refunds):
        raise BusinessError(409, "Order already has a pending refund request")
    refunded = statement(order, payment, refunds).verified_refunded
    if payload.amount > payment.amount - refunded:
        raise BusinessError(422, "Refund exceeds the remaining paid amount")
    refund = Refund(order_id=order.id, **payload.model_dump())
    db.add(refund)
    db.flush()
    audit(db, user, "order", order.id, "refund.requested", {"refund_id": refund.id, "amount": str(refund.amount)})
    db.commit()
    return refund


def get_refund(db: Session, order: Order, refund_id: str) -> Refund:
    refund = db.get(Refund, refund_id)
    if refund is None or refund.order_id != order.id:
        raise BusinessError(404, "Refund not found")
    return refund


def review_refund(db: Session, user: User, order_id: str, refund_id: str, payload: RefundReview) -> Refund:
    order = get_order(db, user, order_id, lock=True)
    refund = get_refund(db, order, refund_id)
    if payload.decision == "APPROVE":
        if refund.state != "REQUESTED":
            raise BusinessError(409, "Only a requested refund can be approved")
        require_token_calls_settled(db, order)
        if order.market == "TOKEN_API" and order.state not in ("DELIVERED", "ACCEPTED", "COMPLETED"):
            payment = db.get(Payment, order.id)
            refunded = statement(order, payment, order_refunds(db, order.id)).verified_refunded
            if refund.amount + refunded < payment.amount:
                raise BusinessError(409, "A partial Token refund requires completed delivery")
        refund.state = "APPROVED"
    else:
        if refund.state not in ("REQUESTED", "APPROVED"):
            raise BusinessError(409, "Only a pending refund can be rejected")
        refund.state = "REJECTED"
    audit(db, user, "order", order.id, "refund.reviewed", {
        "refund_id": refund_id, "state": refund.state, "note": payload.note, "review_duty": user.operator_duty,
    })
    db.commit()
    return refund


def verify_refund(
    db: Session, user: User, order_id: str, refund_id: str, payload: RefundConfirmation,
) -> Refund:
    order = get_order(db, user, order_id, lock=True)
    refund = get_refund(db, order, refund_id)
    if payload.amount != refund.amount or payload.currency != order.currency:
        raise BusinessError(422, "External refund must match the approved amount and order currency")
    if (refund.state == "PROCESSED" and refund.external_reference == payload.external_reference
            and refund.evidence_ref == payload.evidence_ref and refund.received_at == payload.received_at):
        return refund
    if refund.state != "APPROVED":
        raise BusinessError(409, "Only an approved refund can be confirmed")
    # Changing duties must not turn the same reviewer into an independent verifier.
    approval = db.scalar(select(AuditLog).where(
        AuditLog.entity_type == "order", AuditLog.entity_id == order.id, AuditLog.action == "refund.reviewed",
        AuditLog.details["refund_id"].as_string() == refund.id, AuditLog.details["state"].as_string() == "APPROVED",
    ).order_by(AuditLog.id.desc()).limit(1))
    if user.operator_duty == "finance" and (not approval or not approval.actor_id):
        raise BusinessError(409, "Refund approval record is missing")
    if approval and approval.actor_id == user.id and (user.operator_duty or approval.details.get("review_duty")):
        raise BusinessError(403, "Refund confirmation requires a different reviewer")
    if payload.external_reference.casefold().startswith("aix-sandbox"):
        raise BusinessError(422, "Sandbox payment references are unavailable in the pilot")
    attachment = require_order_attachment(db, order, payload.evidence_ref, "REFUND")
    if attachment is None:
        raise BusinessError(422, "Upload a refund attachment before confirming external payment")
    require_token_calls_settled(db, order)
    payment = db.get(Payment, order.id)
    paid_at = (payment.bank_credited_at or payment.verified_at).replace(microsecond=0)
    if payload.received_at is None or not paid_at <= payload.received_at <= utcnow():
        raise BusinessError(422, "Refund receipt date must be between payment and now")
    refunded = statement(order, payment, order_refunds(db, order.id)).verified_refunded + refund.amount
    if refunded > payment.amount:
        raise BusinessError(422, "Refund exceeds the remaining paid amount")
    refund.state = "PROCESSED"
    refund.external_reference = payload.external_reference
    refund.evidence_ref = attachment.reference
    refund.received_at = payload.received_at
    refund.confirmed_at = utcnow()
    try:
        details = {"refund_id": refund.id, "amount": str(refund.amount)}
        if refunded == payment.amount:
            if order.market == "COMPUTE":
                reservation = db.get(Reservation, order.id)
                if db.get(Provision, order.id) or (reservation and reservation.status == "PROVISIONED"):
                    refund.capacity_review = "PENDING"
                    audit(db, user, "order", order.id, "GPU_REFUND_REVIEW", {"refund_id": refund.id})
                else:
                    release_compute_reservation(db, order, user)
            transition(db, user, order, "CANCELLED", "refund.verified", details)
        else:
            audit(db, user, "order", order.id, "refund.verified", details)
        db.commit()
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) != "order_refunds_external_reference_key":
            raise
        db.rollback()
        raise BusinessError(409, "Refund reference already linked to another refund") from None
    return refund


def resolve_refund_capacity_review(
    db: Session, user: User, order_id: str, refund_id: str, payload: RefundCapacityReview,
) -> Refund:
    order = get_order(db, user, order_id, lock=True)
    refund = get_refund(db, order, refund_id)
    if refund.state != "PROCESSED" or refund.capacity_review != "PENDING":
        raise BusinessError(409, "Refund is not awaiting GPU capacity review")
    proof = require_order_attachment(db, order, payload.evidence_ref, "DELIVERY")
    if proof is None:
        raise BusinessError(422, "Upload a GPU disposition attachment before closing this review")
    provision = db.get(Provision, order.id)
    opening = db.get(Attachment, provision.opening_attachment_id) if provision and provision.opening_attachment_id else None
    if opening and opening.sha256 == proof.sha256:
        raise BusinessError(422, "GPU disposition proof must differ from the opening proof")
    refund.capacity_review = "RESOLVED"
    audit(db, user, "order", order.id, "GPU_REFUND_REVIEW_RESOLVED", {
        "refund_id": refund.id, "evidence_ref": proof.reference, "note": payload.note,
    })
    db.commit()
    return refund
