from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint(
            "operator_duty IS NULL OR (is_operator AND operator_duty IN ('operations', 'finance', 'disabled'))",
            name="ck_users_operator_duty",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(100))
    supplier_regions: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    is_operator: Mapped[bool] = mapped_column(default=False)
    operator_duty: Mapped[str | None] = mapped_column(String(16))


class LoginSession(Base):
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    organization_id: Mapped[str | None] = mapped_column(String(36))
    workspace: Mapped[str | None] = mapped_column(String(20))


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        UniqueConstraint("personal_owner_id", name="uq_organizations_personal_owner_id"),
        CheckConstraint(
            "(personal_owner_id IS NULL AND personal_access IS NULL) OR "
            "(personal_owner_id IS NOT NULL AND personal_access IS NOT NULL "
            "AND personal_access IN ('buyer', 'supplier', 'both'))",
            name="ck_organizations_personal_access",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    registration_country: Mapped[str | None] = mapped_column(String(2))
    procurement_regions: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    personal_owner_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", name="fk_organizations_personal_owner_id"),
    )
    personal_access: Mapped[str | None] = mapped_column(String(8))


class Membership(Base):
    __tablename__ = "memberships"

    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(16))


class OrganizationInvitation(Base):
    __tablename__ = "organization_invitations"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
