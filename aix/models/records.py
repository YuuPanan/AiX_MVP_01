from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, JSON, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base, utcnow


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    request_id: Mapped[str | None] = mapped_column(String(36))
    source_ip: Mapped[str | None] = mapped_column(String(45))


MAX_BYTES = 5 * 1024 * 1024
REF_PREFIX = "attachment:"


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (
        CheckConstraint(
            "(order_id IS NOT NULL AND supplier_id IS NULL AND "
            "kind IN ('CONTRACT', 'PAYMENT', 'DELIVERY', 'DISPUTE', 'REFUND', 'BANK_CREDIT')) OR "
            "(order_id IS NULL AND supplier_id IS NOT NULL AND kind = 'SUPPLIER_EVIDENCE')",
            name="ck_attachment_scope_kind",
        ),
        CheckConstraint(
            f"size BETWEEN 1 AND {MAX_BYTES} AND octet_length(data) = size",
            name="ck_attachment_size",
        ),
        CheckConstraint(
            "content_type IN ('application/pdf', 'image/png', 'image/jpeg')",
            name="ck_attachment_content_type",
        ),
        Index("ix_attachments_order_created", "order_id", "created_at", "id"),
        Index("ix_attachments_supplier_created", "supplier_id", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id"))
    supplier_id: Mapped[str | None] = mapped_column(ForeignKey("suppliers.id"))
    kind: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(120))
    content_type: Mapped[str] = mapped_column(String(32))
    size: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)

    @property
    def reference(self) -> str:
        return f"{REF_PREFIX}{self.id}"


class InboxRead(Base):
    __tablename__ = "inbox_reads"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    workspace: Mapped[str] = mapped_column(String(8), primary_key=True)
    kind: Mapped[str] = mapped_column(String(7), primary_key=True)
    item_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class RFQMessage(Base):
    __tablename__ = "rfq_messages"
    __table_args__ = (
        CheckConstraint("char_length(body) BETWEEN 1 AND 2000", name="ck_rfq_message_body_length"),
        CheckConstraint("sender_side IN ('BUYER', 'SUPPLIER', 'OPERATOR')", name="ck_rfq_message_sender_side"),
        Index("ix_rfq_messages_thread_cursor", "rfq_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rfq_id: Mapped[str] = mapped_column(ForeignKey("rfqs.id"))
    sender_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    sender_side: Mapped[str] = mapped_column(String(8))
    sender_name: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExceptionFollowup(Base):
    __tablename__ = "exception_followups"
    __table_args__ = (
        CheckConstraint("version > 0 AND length(btrim(next_step)) > 0", name="ck_exception_followups_version_step"),
    )

    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(36), primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    # A state transition has no separate receipt, usage, refund or dispute ID.
    record_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_step: Mapped[str] = mapped_column(String(500))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int]
