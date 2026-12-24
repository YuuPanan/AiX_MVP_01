from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from ..errors import BusinessError
from ..models import REF_PREFIX, Attachment, Order, Supplier


OrderKind = Literal["CONTRACT", "PAYMENT", "BANK_CREDIT", "DELIVERY", "DISPUTE", "REFUND"]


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
