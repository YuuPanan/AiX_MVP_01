import hashlib
import secrets
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..errors import BusinessError
from ..models import LoginSession, Membership, Organization, RFQ, Supplier, User


Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]
SANDBOX_EMAIL_SUFFIX = "@aix-sandbox.example.com"


class Credentials(BaseModel):
    email: EmailStr
    password: Password

    @field_validator("email")
    @classmethod
    def reject_sample_account(cls, value: str) -> str:
        if value.casefold().endswith(SANDBOX_EMAIL_SUFFIX):
            raise ValueError("Sandbox accounts are unavailable in the pilot")
        return value


class WorkspaceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: str | None
    mode: Literal["buyer", "supplier", "finance", "operator"]


class Workspace(WorkspaceSelection):
    name: str
    role: Literal["OWNER", "BUYER", "SUPPLIER", "FINANCE", "OPERATOR"]
    personal: bool = False
    needs_supplier_profile: bool = False
    registration_country: str | None = None


def password_digest(password: str, salt: bytes) -> str:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2, dklen=32
    ).hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{password_digest(password, salt)}"


def verify_password(password: str, password_hash: str) -> bool:
    salt, expected = password_hash.split(":")
    return secrets.compare_digest(password_digest(password, bytes.fromhex(salt)), expected)


def token_digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def add_user(db: Session, credentials: Credentials, *, is_operator: bool = False) -> User:
    email = credentials.email.lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise BusinessError(409, "Account already exists")
    user = User(
        id=str(uuid4()), email=email, is_operator=is_operator,
        password_hash=hash_password(credentials.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "uq_users_email":
            raise BusinessError(409, "Account already exists") from None
        raise
    return user


OPERATOR_DUTIES = ("operations", "finance", "admin")


def create_operator(db: Session, email: str, password: str, *, duty: str = "admin") -> User:
    if duty not in OPERATOR_DUTIES:
        raise ValueError("Invalid operator duty")
    user = add_user(db, Credentials(email=email, password=password), is_operator=True)
    # Pre-existing operators retain the original administrative role.
    user.operator_duty = None if duty == "admin" else duty
    audit(db, None, "user", user.id, "operator.created", {"duty": duty})
    return user


def staff_counts(db: Session) -> dict[str, int]:
    counts = dict.fromkeys((*OPERATOR_DUTIES, "disabled"), 0)
    for duty, number in db.execute(select(User.operator_duty, func.count()).where(
        User.is_operator.is_(True), ~User.email.ilike("%" + SANDBOX_EMAIL_SUFFIX),
    ).group_by(User.operator_duty)):
        counts[duty or "admin"] = number
    return counts


def change_operator_duty(
    db: Session, email: str, duty: str, reason: str, *, expected_duty: str | None = None,
) -> None:
    if duty not in (*OPERATOR_DUTIES, "disabled") or not 1 <= len(reason.strip()) <= 500 or "\x00" in reason:
        raise ValueError("A valid duty and reason are required")
    user = db.scalar(select(User).where(User.email == email.lower(), User.is_operator.is_(True)))
    if user is None:
        raise ValueError("Operator not found")
    # Use the same lock order as password changes, and end previous sessions even on a promotion.
    db.scalars(select(LoginSession.token_hash).where(LoginSession.user_id == user.id)
               .order_by(LoginSession.token_hash).with_for_update()).all()
    db.refresh(user, with_for_update=True)
    previous = user.operator_duty or "admin"
    if expected_duty is not None and previous != expected_duty:
        raise ValueError("Operator duty changed. Repeat the duty preview.")
    if previous == duty:
        return
    user.operator_duty = None if duty == "admin" else duty
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    audit(db, None, "user", user.id, "operator.duty_changed", {
        "from": previous, "to": duty, "reason": reason.strip(),
    })


def workspace_options(db: Session, user: User) -> list[Workspace]:
    if user.is_operator:
        return [Workspace(organization_id=None, mode="operator", name="平台运营", role="OPERATOR")]
    # An automatic personal membership alone is not a second business identity.
    supplier = select(Supplier.id).where(Supplier.organization_id == Organization.id).exists()
    purchases = select(RFQ.id).where(RFQ.buyer_organization_id == Organization.id).exists()
    rows = db.execute(select(Organization, Membership.role, supplier, purchases).join(Membership).where(
        Membership.user_id == user.id,
    ).order_by(Organization.personal_owner_id.is_not(None), Organization.name, Organization.id)).all()
    affiliated = any(org.personal_owner_id is None for org, *_ in rows)
    options = []
    for org, role, has_supplier, has_purchases in rows:
        personal = org.personal_owner_id is not None
        fields = dict(organization_id=org.id, role=role, personal=personal,
                      registration_country=org.registration_country)
        if personal:
            if org.personal_owner_id != user.id or role != "OWNER":
                continue
            buyer = org.personal_access in ("buyer", "both") and (not affiliated or has_purchases)
            seller = org.personal_access in ("supplier", "both") and (not affiliated or has_supplier)
        else:
            buyer = role in ("OWNER", "BUYER")
            seller = role == "SUPPLIER" or (role == "OWNER" and has_supplier)
        if buyer:
            options.append(Workspace(mode="buyer", name=org.name, **fields))
        if seller:
            options.append(Workspace(mode="supplier", name="个人供应" if personal else org.name,
                                     needs_supplier_profile=not has_supplier, **fields))
        if role == "FINANCE":
            options.append(Workspace(mode="finance", name=org.name, **fields))
    return options


def find_workspace(options: list[Workspace], organization_id: str | None, mode: str | None) -> Workspace | None:
    return next((item for item in options if item.organization_id == organization_id and item.mode == mode), None)


def require_role(
    db: Session, user: User, organization_id: str, *roles: str, enterprise_only: bool = False,
) -> Membership:
    if organization_id != user.organization_id:
        raise BusinessError(404, "Organization not found")
    membership = db.get(Membership, (organization_id, user.id), with_for_update={"read": True},
                        populate_existing=True)
    if membership is None or (
        enterprise_only and db.get(Organization, organization_id).personal_owner_id is not None
    ):
        raise BusinessError(404, "Organization not found")
    if membership.role != "OWNER" and membership.role.lower() != user.workspace:
        raise BusinessError(404, "Workspace no longer available")
    if roles and membership.role not in roles:
        raise BusinessError(403, "Organization role is not permitted")
    # OWNER-only organization administration is shared. Business actions are side-specific.
    if roles and roles != ("OWNER",) and (user.workspace == "supplier") != ("SUPPLIER" in roles):
        raise BusinessError(403, "Organization role is not permitted")
    return membership


def require_independent_personal(db: Session, organization: Organization) -> None:
    owner_id = organization.personal_owner_id
    if owner_id is None:
        return
    # Enterprise admission and new personal business serialize on the same account row.
    db.scalar(select(User.id).where(User.id == owner_id).with_for_update(key_share=True))
    affiliation = db.scalar(select(Membership.organization_id).join(Organization).where(
        Membership.user_id == owner_id, Organization.personal_owner_id.is_(None),
    ).limit(1))
    if affiliation is not None:
        raise BusinessError(403, "New personal transactions require an unaffiliated account")
