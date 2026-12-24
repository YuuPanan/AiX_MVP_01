from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..audit import audit
from ..errors import BusinessError
from ..models import Membership, Order, Product, Provision, RFQ, Refund, Usage, User
from .catalog import get_published_product, published_products
from .documents import require_order_attachment


BUYERS = ("OWNER", "BUYER")
SELLERS = ("OWNER", "SUPPLIER")


def tenant_scope(model: type[Order] | type[RFQ], user: User, organization_id: str | None = None):
    if not user.organization_id or organization_id not in (None, user.organization_id):
        raise BusinessError(404, "Organization not found")
    # Recheck membership in the same statement that selects the resource.
    active = select(Membership.organization_id).where(
        Membership.user_id == user.id, Membership.organization_id == user.organization_id,
    )
    if user.workspace == "buyer":
        return model.buyer_organization_id.in_(active.where(Membership.role.in_(BUYERS)))
    if user.workspace == "supplier":
        return model.supplier_organization_id.in_(active.where(Membership.role.in_(SELLERS)))
    if user.workspace == "finance":
        finance = active.where(Membership.role == "FINANCE")
        return or_(model.buyer_organization_id.in_(finance), model.supplier_organization_id.in_(finance))
    raise BusinessError(403, "Organization role is not permitted")


def visible_to(query, model: type[Order] | type[RFQ], user: User, organization_id: str | None = None):
    if not user.is_operator:
        return query.where(tenant_scope(model, user, organization_id))
    if model is RFQ and user.operator_duty == "finance":
        raise BusinessError(403, "Operations duty required")
    if organization_id is not None:
        query = query.where(or_(
            model.buyer_organization_id == organization_id,
            model.supplier_organization_id == organization_id,
        ))
    return query


def get_rfq(
    db: Session, user: User, rfq_id: str, *, lock: bool = False, organization_id: str | None = None,
) -> RFQ:
    query = visible_to(select(RFQ).where(RFQ.id == rfq_id), RFQ, user, organization_id)
    rfq = db.scalar(query.with_for_update() if lock else query)
    if rfq is None:
        raise BusinessError(404, "RFQ not found")
    return rfq


def get_order(
    db: Session, user: User, order_id: str, *, lock: bool = False, organization_id: str | None = None,
) -> Order:
    query = visible_to(select(Order).where(Order.id == order_id), Order, user, organization_id)
    order = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    if order is None:
        raise BusinessError(404, "Order not found")
    return order


def may_read_private_order_docs(order: Order, user: User) -> bool:
    return user.is_operator or (
        user.workspace in ("buyer", "finance") and user.organization_id == order.buyer_organization_id
    )


def require_order_state(order: Order, *states: str) -> None:
    if order.state not in states:
        raise BusinessError(409, f"Action unavailable in order state {order.state}")


def require_order_authorization(db: Session, order: Order, *, lock: bool = True) -> Product:
    try:
        product = get_published_product(db, order.snapshot["product_id"], lock=lock)
    except BusinessError as error:
        if error.status_code == 404:
            raise BusinessError(409, "Order authorization requires operations review") from None
        raise
    if (
        product.supplier_id != order.supplier_id or product.market != order.market
        or product.version != order.snapshot.get("product_version", product.version)
        or product.publication_evidence_id != order.snapshot.get("publication_evidence_id", product.publication_evidence_id)
    ):
        raise BusinessError(409, "Order authorization requires operations review")
    return product


def order_has_active_authorization(now: datetime):
    version = Order.snapshot["product_version"].as_integer()
    evidence_id = Order.snapshot["publication_evidence_id"].as_string()
    return published_products(now).where(
        Product.id == Order.snapshot["product_id"].as_string(), Product.supplier_id == Order.supplier_id,
        Product.market == Order.market, or_(version.is_(None), Product.version == version),
        or_(evidence_id.is_(None), Product.publication_evidence_id == evidence_id),
    ).exists()


def transition(db: Session, user: User, order: Order, to_state: str, action: str, details: dict | None = None) -> None:
    previous = order.state
    order.state = to_state
    audit(db, user, "order", order.id, action, {**(details or {}), "from_state": previous, "to_state": to_state})


def require_no_approved_refund(db: Session, order: Order) -> None:
    if db.scalar(select(Refund.id).where(Refund.order_id == order.id, Refund.state == "APPROVED")) is not None:
        raise BusinessError(409, "An approved refund is awaiting external confirmation")


def require_token_calls_settled(db: Session, order: Order) -> None:
    if order.market != "TOKEN_API":
        return

    if db.scalar(select(Usage.id).where(
        Usage.order_id == order.id, Usage.status.in_(("PENDING", "REVIEW_REQUIRED"))
    ).limit(1)) is not None:
        raise BusinessError(409, "Reconcile unresolved Token calls before refunding the order")


def require_fulfillment_evidence(db: Session, order: Order) -> None:
    if order.market == "COMPUTE":
        provision = db.get(Provision, order.id)
        if (
            provision is None or provision.opened_at is None or not provision.delivery_owner
            or provision.opening_attachment_id is None or provision.instance_reference.casefold().startswith("aix-sandbox")
        ):
            raise BusinessError(409, "Verified Compute provisioning with opening proof is required")
        require_order_attachment(db, order, f"attachment:{provision.opening_attachment_id}", "DELIVERY")
        return

    states = set(db.scalars(select(Usage.status).where(Usage.order_id == order.id).distinct()))
    if "RECORDED" not in states or states.intersection({"PENDING", "REVIEW_REQUIRED"}):
        raise BusinessError(409, "Settled Token usage evidence is required")
