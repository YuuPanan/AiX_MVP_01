from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    CheckConstraint, Date, DateTime, ForeignKey, Index, JSON, Numeric, String, text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, utcnow


class RFQ(Base):
    __tablename__ = "rfqs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    buyer_organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    supplier_organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    required_deployment_country: Mapped[str | None] = mapped_column(String(2))
    reorder_of_order_id: Mapped[str | None] = mapped_column(
        ForeignKey("orders.id", name="fk_rfqs_reorder_of_order", use_alter=True),
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    requirements: Mapped[str] = mapped_column(String(3000))
    compute_schedule: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    state: Mapped[str] = mapped_column(String(24), default="SUBMITTED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Quote(Base):
    __tablename__ = "quotes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
    snapshot: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(24), default="SENT")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    buyer_organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    supplier_organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"))
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"), unique=True)
    quote_id: Mapped[str] = mapped_column(ForeignKey("quotes.id"), unique=True)
    market: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24), default="CONTRACT_PENDING")
    snapshot: Mapped[dict] = mapped_column(JSON)
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Contract(Base):
    __tablename__ = "order_contracts"

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    version: Mapped[str] = mapped_column(String(160))
    evidence_ref: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    payment_instructions: Mapped[str] = mapped_column(String(3000))
    buyer_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supplier_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Payment(Base):
    __tablename__ = "order_payments"
    __table_args__ = (UniqueConstraint("channel", "external_reference"),)

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(160))
    external_reference: Mapped[str] = mapped_column(String(160))
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
    currency: Mapped[str] = mapped_column(String(3))
    evidence_ref: Mapped[str] = mapped_column(String(500))
    verified_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    bank_credited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    compute_capacity_review: Mapped[str | None] = mapped_column(String(32))


class PaymentReceipt(Base):
    __tablename__ = "order_payment_receipts"
    __table_args__ = (
        Index("uq_order_payment_receipts_pending", "order_id", unique=True, postgresql_where=text("state = 'PENDING'")),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    attachment_id: Mapped[str] = mapped_column(ForeignKey("attachments.id"))
    channel: Mapped[str] = mapped_column(String(160))
    external_reference: Mapped[str] = mapped_column(String(160))
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
    currency: Mapped[str] = mapped_column(String(3))
    state: Mapped[str] = mapped_column(String(16), default="PENDING")
    submitted_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(3000))

    @property
    def evidence_ref(self) -> str:
        return f"attachment:{self.attachment_id}"


class Dispute(Base):
    __tablename__ = "order_disputes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    previous_order_state: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(3000))
    decision: Mapped[str | None] = mapped_column(String(3000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Refund(Base):
    __tablename__ = "order_refunds"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
    reason: Mapped[str] = mapped_column(String(3000))
    state: Mapped[str] = mapped_column(String(24), default="REQUESTED")
    external_reference: Mapped[str | None] = mapped_column(String(160), unique=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(500))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    capacity_review: Mapped[str | None] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProcurementBudget(Base):
    __tablename__ = "procurement_budgets"
    __table_args__ = (
        CheckConstraint("currency IN ('CNY', 'USD')", name="ck_procurement_budgets_currency"),
        CheckConstraint("EXTRACT(DAY FROM month) = 1", name="ck_procurement_budgets_month"),
        CheckConstraint("amount >= 0", name="ck_procurement_budgets_amount"),
    )

    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(23, 2))
