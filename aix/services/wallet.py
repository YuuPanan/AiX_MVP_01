from collections.abc import Iterator
from datetime import datetime

from sqlalchemy import and_, case, func, literal, select, union_all
from sqlalchemy.orm import Session

from ..db import utcnow
from ..domain.catalog import Currency
from ..domain.wallet import WalletEvent
from ..models import REF_PREFIX, Attachment, Order, Payment, PaymentReceipt, Refund, Reservation
from .reservations import reservation_summary


def wallet_events(
    db: Session, organization_id: str, currency: Currency, start: datetime, end: datetime,
) -> Iterator[WalletEvent]:
    # Independent event rows avoid multiplying a payment when an order has several refunds.
    approved = select(REF_PREFIX + PaymentReceipt.attachment_id).where(
        PaymentReceipt.order_id == Payment.order_id, PaymentReceipt.state == "APPROVED",
    ).limit(1).scalar_subquery()
    events = union_all(
        select(Payment.order_id, Payment.verified_at.label("at"), literal("PAID").label("kind"), Payment.amount,
               func.coalesce(approved, Payment.evidence_ref).label("proof"), literal(False).label("fallback"),
               Payment.order_id.label("key")).where(Payment.currency == currency),
        select(Refund.order_id, func.coalesce(Refund.received_at, Refund.confirmed_at), literal("REFUNDED"),
               Refund.amount, Refund.evidence_ref, Refund.received_at.is_(None), Refund.id
               ).where(Refund.state == "PROCESSED"),
        select(Order.id, Order.created_at, case((PaymentReceipt.id.is_(None), "PENDING"), else_="VERIFYING"),
               Order.amount, REF_PREFIX + PaymentReceipt.attachment_id, literal(False), Order.id
               ).outerjoin(PaymentReceipt, and_(PaymentReceipt.order_id == Order.id, PaymentReceipt.state == "PENDING")
               ).where(Order.state == "PAYMENT_PENDING"),
    ).subquery()
    e = events.c
    # The only eligible documents are the buyer's receipt and the confirmed refund's own file.
    rows = select(e.order_id, e.at.label("occurred_at"), e.kind, e.amount,
                  e.fallback.label("by_confirmation"), Order.market,
                  Order.snapshot["name"].as_string().label("product_name"), Attachment.id.label("document_id"),
                  Attachment.filename, Attachment.kind.label("document_kind"), Reservation
                  ).join_from(events, Order, Order.id == e.order_id).outerjoin(Attachment, and_(
                      Attachment.order_id == Order.id, REF_PREFIX + Attachment.id == e.proof,
                      Attachment.kind == case((e.kind == "REFUNDED", "REFUND"), else_="PAYMENT"),
                  )).outerjoin(Reservation, and_(
                      Reservation.order_id == Order.id, e.kind.in_(("PENDING", "VERIFYING")),
                  )).where(
                      Order.buyer_organization_id == organization_id, Order.currency == currency,
                      e.at >= start, e.at < end,
                  ).order_by(e.at.desc(), e.kind, e.key)
    now = utcnow()
    for row in db.execute(rows).yield_per(500):
        yield WalletEvent(*row[:-1], compute_reservation=reservation_summary(row[-1], now))
