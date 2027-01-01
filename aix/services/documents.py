from typing import Literal
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..errors import BusinessError
from ..models import (
    REF_PREFIX, Attachment, AuditLog, Contract, Order, Payment, PaymentReceipt, Provision, Refund, SLAEvent, Supplier,
)


OrderKind = Literal["CONTRACT", "PAYMENT", "BANK_CREDIT", "DELIVERY", "DISPUTE", "REFUND"]


def archived_contract(order_id: str):
    return select(Contract.order_id).where(
        Contract.order_id == order_id, Contract.evidence_ref == REF_PREFIX + Attachment.id,
        Contract.sha256 == Attachment.sha256,
    ).exists()


def attachment_use(order_id: str):
    """Resolve references for the visible page in one query, independent of timeline or receipt pagination."""
    ref = REF_PREFIX + Attachment.id
    receipt = select(PaymentReceipt.state).where(
        PaymentReceipt.order_id == order_id, PaymentReceipt.attachment_id == Attachment.id,
    ).order_by(PaymentReceipt.submitted_at.desc(), PaymentReceipt.id).limit(1).scalar_subquery()

    def referenced(model):
        return select(model.order_id).where(model.order_id == order_id, model.evidence_ref == ref).exists()

    def recorded(*actions):
        return select(AuditLog.id).where(
            AuditLog.entity_type == "order", AuditLog.entity_id == order_id, AuditLog.action.in_(actions),
            AuditLog.details["evidence_ref"].as_string() == ref,
        ).exists()

    opening = select(Provision.order_id).where(
        Provision.order_id == order_id, Provision.opening_attachment_id == Attachment.id,
    ).exists()
    linked = case(
        (Attachment.kind == "CONTRACT", archived_contract(order_id)),
        (Attachment.kind.in_(("PAYMENT", "BANK_CREDIT")), referenced(Payment)),
        (Attachment.kind == "REFUND", referenced(Refund)),
        (Attachment.kind == "DISPUTE", recorded("dispute.evidence_added")),
        (Attachment.kind == "DELIVERY", opening | referenced(SLAEvent) | recorded("order.delivered", "GPU_REFUND_REVIEW_RESOLVED")),
        else_=False,
    )
    status = case((linked, "LINKED"), else_="UNLINKED")
    return case((Attachment.kind == "PAYMENT", func.coalesce(receipt, status)), else_=status)


def attachment_id(reference: str) -> str | None:
    if not reference.lstrip().lower().startswith(REF_PREFIX):
        return None
    value = reference[len(REF_PREFIX):]
    try:
        if reference.startswith(REF_PREFIX) and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise BusinessError(422, "Invalid attachment reference")


def require_order_attachment(db: Session, order: Order, reference: str, kind: OrderKind) -> Attachment | None:
    key = attachment_id(reference)
    if key is None:
        return None
    attachment = db.get(Attachment, key)
    if attachment is None or attachment.order_id != order.id or attachment.kind != kind:
        raise BusinessError(422, "Attachment must belong to this order and evidence kind")
    return attachment


def require_supplier_attachment(db: Session, supplier: Supplier, reference: str) -> Attachment | None:
    key = attachment_id(reference)
    if key is None:
        return None
    attachment = db.get(Attachment, key)
    if attachment is None or attachment.supplier_id != supplier.id or attachment.kind != "SUPPLIER_EVIDENCE":
        raise BusinessError(422, "Attachment must belong to this supplier")
    return attachment
