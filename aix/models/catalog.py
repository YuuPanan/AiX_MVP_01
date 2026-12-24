from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, LargeBinary, Numeric, String, UniqueConstraint
from sqlalchemy.orm import column_property, Mapped, mapped_column, relationship

from ..db import Base


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("organization_id", "market"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    market: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    introduction: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), index=True)
    review_reason: Mapped[str | None] = mapped_column(String(500))


class SupplierEvidence(Base):
    __tablename__ = "supplier_evidence"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    reference: Mapped[str] = mapped_column(String(500))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    market: Mapped[str] = mapped_column(String(16))
    specification: Mapped[dict] = mapped_column(JSON)
    market_info: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    region_scope: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    unit: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    service_region: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(default=1)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publication_evidence_id: Mapped[str | None] = mapped_column(ForeignKey("supplier_evidence.id"))
    cover_image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    has_cover = column_property(cover_image.is_not(None))
    supplier: Mapped[Supplier] = relationship()

    @property
    def supplier_name(self) -> str:
        return self.supplier.name


class PilotIntake(Base):
    __tablename__ = "pilot_intake"
    __table_args__ = (CheckConstraint("id = 1", name="ck_pilot_intake_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    paused: Mapped[bool]
    reason: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MarketIntake(Base):
    __tablename__ = "market_intake"
    __table_args__ = (CheckConstraint("market IN ('TOKEN_API', 'COMPUTE')", name="ck_market_intake_market"),)

    market: Mapped[str] = mapped_column(String(16), primary_key=True)
    paused: Mapped[bool]
    reason: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
