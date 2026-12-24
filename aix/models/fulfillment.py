from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, false, ForeignKey, Index, JSON, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, utcnow


class Resource(Base):
    __tablename__ = "compute_resources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    product_version: Mapped[int]
    physical_region: Mapped[str] = mapped_column(String(200))
    gpu_model: Mapped[str] = mapped_column(String(200))
    gpu_count: Mapped[int]
    vram_gb: Mapped[int]
    ownership_reference: Mapped[str] = mapped_column(String(1000))
    rights_valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    benchmark_reference: Mapped[str] = mapped_column(String(1000))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))


class Provision(Base):
    __tablename__ = "compute_provisions"
    __table_args__ = (Index("ix_compute_provision_resource_period", "resource_id", "starts_at", "ends_at"),)

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey("compute_resources.id"))
    gpu_count: Mapped[int]
    instance_reference: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_owner: Mapped[str | None] = mapped_column(String(200))
    opening_attachment_id: Mapped[str | None] = mapped_column(ForeignKey("attachments.id"))


class Reservation(Base):
    __tablename__ = "compute_reservations"
    __table_args__ = (
        CheckConstraint("gpu_count > 0", name="ck_compute_reservation_gpu_count"),
        CheckConstraint("starts_at < ends_at", name="ck_compute_reservation_period"),
        CheckConstraint("expires_at <= starts_at", name="ck_compute_reservation_expiry"),
        CheckConstraint(
            "status IN ('HELD', 'CONFIRMED', 'RELEASED', 'PROVISIONED')",
            name="ck_compute_reservation_status",
        ),
        Index("ix_compute_reservation_resource_period", "resource_id", "starts_at", "ends_at"),
    )

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey("compute_resources.id"))
    gpu_count: Mapped[int]
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12))


class SLAEvent(Base):
    __tablename__ = "compute_sla_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("compute_provisions.order_id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence_ref: Mapped[str] = mapped_column(String(1000))
    notes: Mapped[str] = mapped_column(String(2000))


class Usage(Base):
    __tablename__ = "token_usage"
    __table_args__ = (UniqueConstraint("order_id", "idempotency_key", name="uq_token_usage_idempotency"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(20))
    requested_model: Mapped[str] = mapped_column(String(200))
    provider_model: Mapped[str | None] = mapped_column(String(200))
    provider_request_id: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    upstream_usage: Mapped[dict | None] = mapped_column(JSON)
    unit: Mapped[str] = mapped_column(String(30))
    units: Mapped[int | None]
    billable_units: Mapped[int | None]
    amount: Mapped[Decimal | None] = mapped_column(Numeric(29, 8))
    currency: Mapped[str] = mapped_column(String(3))
    provider_cost: Mapped[Decimal | None] = mapped_column(Numeric(28, 14))
    provider_currency: Mapped[str] = mapped_column(String(3))
    provider_input_rate: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    provider_output_rate: Mapped[Decimal] = mapped_column(Numeric(16, 8))
    gateway_profile: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    review_reason: Mapped[str | None] = mapped_column(String(24))
    streamed: Mapped[bool] = mapped_column(default=False, server_default=false())
    upstream_headers_ms: Mapped[int | None]
    first_content_ms: Mapped[int | None]
    elapsed_ms: Mapped[int | None]
    reconciliation_reference: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def provider_rate_per_image(self) -> Decimal | None:
        return self.provider_output_rate if self.unit == "IMAGE" else None
