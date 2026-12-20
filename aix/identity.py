import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints, field_validator
from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .audit import audit
from .db import Base, DB, utcnow


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("email", name="uq_users_email"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(100))
    is_operator: Mapped[bool] = mapped_column(default=False)


class LoginSession(Base):
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    organization_id: Mapped[str | None] = mapped_column(String(36))
    workspace: Mapped[str | None] = mapped_column(String(20))


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("personal_owner_id", name="uq_organizations_personal_owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    registration_country: Mapped[str | None] = mapped_column(String(2))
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


Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]
MemberRole = Literal["BUYER", "FINANCE", "SUPPLIER"]
OrganizationName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00]*$"),
]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
DUMMY_HASH = f"{'0' * 32}:{'0' * 64}"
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


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    is_operator: bool


class ProfileView(UserView):
    personal_organization_id: str | None


class SessionView(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime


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


class WorkspaceState(BaseModel):
    user: UserView
    options: list[Workspace]
    current: Workspace | None


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


class OrganizationInput(BaseModel):
    name: OrganizationName
    registration_country: Country | None = None


class OrganizationCreate(OrganizationInput):
    model_config = ConfigDict(extra="forbid")

    owner_email: EmailStr


class OrganizationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: OrganizationName | None = None
    registration_country: Country | None = None

    @field_validator("name")
    @classmethod
    def name_cannot_be_cleared(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Organization name cannot be null")
        return value


class OrganizationView(OrganizationInput):
    id: str
    role: Literal["OWNER", "BUYER", "FINANCE", "SUPPLIER"]


class RoleInput(BaseModel):
    role: MemberRole


class InvitationInput(RoleInput):
    email: EmailStr


class InvitationView(BaseModel):
    invitation_code: str
    expires_at: datetime


class InvitationSummary(InvitationInput):
    model_config = ConfigDict(from_attributes=True)

    expires_at: datetime


InvitationCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


class InvitationAcceptance(BaseModel):
    invitation_code: InvitationCode


class Registration(Credentials):
    model_config = ConfigDict(extra="forbid")

    # Older clients registered individual purchasers without a choice.
    intent: Literal["buyer", "supplier", "join"] = "buyer"
    invitation_code: InvitationCode | None = None


class MemberView(BaseModel):
    user_id: str
    email: str
    role: Literal["OWNER", "BUYER", "FINANCE", "SUPPLIER"]


class AcceptedInvitationView(MemberView):
    organization_id: str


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


def add_user(db: Session, credentials: Credentials, *, is_operator: bool = False) -> User:
    email = credentials.email.lower()
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(409, "Account already exists")
    user = User(
        id=str(uuid4()), email=email, is_operator=is_operator,
        password_hash=hash_password(credentials.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "uq_users_email":
            raise HTTPException(409, "Account already exists") from None
        raise
    return user


def create_operator(db: Session, email: str, password: str) -> User:
    user = add_user(db, Credentials(email=email, password=password), is_operator=True)
    audit(db, None, "user", user.id, "operator.created")
    return user


bearer = HTTPBearer(auto_error=False)


def token_digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def session_key(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
    if auth and len(auth.credentials) == 43 and auth.credentials.isascii():
        return token_digest(auth.credentials)
    raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})


def load_session(db: Session, key: str, *, edit: bool = False) -> LoginSession:
    session = db.get(LoginSession, key, with_for_update={"read": not edit}, populate_existing=True)
    if session is None or session.expires_at <= utcnow():
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return session


def active_session(db: DB, key: Annotated[str, Depends(session_key)]) -> LoginSession:
    return load_session(db, key)


def editing_session(db: DB, key: Annotated[str, Depends(session_key)]) -> LoginSession:
    return load_session(db, key, edit=True)


ActiveSession = Annotated[LoginSession, Depends(active_session)]
EditingSession = Annotated[LoginSession, Depends(editing_session)]


def account_user(db: DB, session: ActiveSession) -> User:
    user = db.get(User, session.user_id)
    if user is None or user.email.casefold().endswith(SANDBOX_EMAIL_SUFFIX):
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return user


AccountUser = Annotated[User, Depends(account_user)]


def workspace_options(db: Session, user: User) -> list[Workspace]:
    from .catalog import Supplier
    from .procurement import RFQ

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


def scoped_user(db: Session, session: LoginSession, request: Request | None = None) -> User:
    user = account_user(db, session)
    current = find_workspace(workspace_options(db, user), session.organization_id, session.workspace)
    if current is None:
        raise HTTPException(404, "Workspace no longer available")
    if request is not None:
        expected = request.headers.get("X-AIX-Workspace")
        if expected is not None and expected != f"{current.organization_id or ''}:{current.mode}":
            raise HTTPException(403, "Workspace changed")
        if not user.is_operator and any(value != current.organization_id
                                        for value in request.query_params.getlist("organization_id")):
            raise HTTPException(404, "Organization not found")
    # These two attributes live only on this request's ORM instance.
    user.organization_id = current.organization_id
    user.workspace = current.mode
    return user


def recheck_workspace(db: Session, token_hash: str, organization_id: str | None, mode: str) -> User:
    session = load_session(db, token_hash)
    if (session.organization_id, session.workspace) != (organization_id, mode):
        raise HTTPException(403, "Workspace changed")
    return scoped_user(db, session)


def current_user(db: DB, session: ActiveSession, request: Request) -> User:
    return scoped_user(db, session, request)


CurrentUser = Annotated[User, Depends(current_user)]


def operator(user: CurrentUser) -> User:
    if not user.is_operator:
        raise HTTPException(403, "Operator access required")
    return user


Operator = Annotated[User, Depends(operator)]


def require_role(
    db: Session, user: User, organization_id: str, *roles: str, enterprise_only: bool = False,
) -> Membership:
    if organization_id != user.organization_id:
        raise HTTPException(404, "Organization not found")
    membership = db.get(Membership, (organization_id, user.id), with_for_update={"read": True},
                        populate_existing=True)
    if membership is None or (
        enterprise_only and db.get(Organization, organization_id).personal_owner_id is not None
    ):
        raise HTTPException(404, "Organization not found")
    if membership.role != "OWNER" and membership.role.lower() != user.workspace:
        raise HTTPException(404, "Workspace no longer available")
    if roles and membership.role not in roles:
        raise HTTPException(403, "Organization role is not permitted")
    # OWNER-only organization administration is shared. Business actions are side-specific.
    if roles and roles != ("OWNER",) and (user.workspace == "supplier") != ("SUPPLIER" in roles):
        raise HTTPException(403, "Organization role is not permitted")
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
        raise HTTPException(403, "New personal transactions require an unaffiliated account")


router = APIRouter(tags=["Identity"])


@router.post("/auth/register", response_model=UserView, status_code=201)
def register(body: Registration, db: DB) -> User:
    if (body.intent == "join") != bool(body.invitation_code):
        raise HTTPException(422, "Only company registration requires an invitation code")
    user = add_user(db, body)
    audit(db, user, "user", user.id, "user.registered", {"intent": body.intent})
    if body.invitation_code:
        join_by_invitation(db, user, body.invitation_code)
    else:
        personal = Organization(id=str(uuid4()), name="个人采购", personal_owner_id=user.id,
                                personal_access=body.intent)
        db.add(personal)
        db.flush()
        db.add(Membership(organization_id=personal.id, user_id=user.id, role="OWNER"))
    db.commit()
    return user


@router.post("/auth/personal/purchasing", status_code=204)
def enable_personal_purchasing(db: DB, session: EditingSession, request: Request) -> None:
    user = scoped_user(db, session, request)
    if user.workspace != "supplier":
        raise HTTPException(403, "Personal supplier access required")
    org = db.get(Organization, user.organization_id, with_for_update=True, populate_existing=True)
    if org.personal_owner_id != user.id or org.personal_access != "supplier":
        raise HTTPException(403, "Personal supplier access required")
    require_independent_personal(db, org)
    org.personal_access = "both"
    session.workspace = "buyer"
    audit(db, user, "organization", org.id, "personal.purchasing_enabled")
    db.commit()


@router.post("/auth/login")
def login(body: Credentials, db: DB, response: Response) -> SessionView:
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    observed_hash = user.password_hash if user else DUMMY_HASH
    matches = verify_password(body.password, observed_hash)
    if not matches or user is None:
        if user is not None:
            audit(db, None, "user", user.id, "auth.login_failed")
            db.commit()
        raise HTTPException(401, "Invalid login credentials")
    db.refresh(user, with_for_update=True)
    if user.password_hash != observed_hash:
        raise HTTPException(401, "Invalid login credentials")
    access_token = secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(hours=8)
    options = workspace_options(db, user)
    db.add(LoginSession(
        token_hash=token_digest(access_token),
        user_id=user.id, expires_at=expires_at,
        organization_id=options[0].organization_id if options else None,
        workspace=options[0].mode if options else None,
    ))
    audit(db, user, "user", user.id, "auth.login")
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return SessionView(access_token=access_token, expires_at=expires_at)


@router.get("/auth/workspaces")
def list_workspaces(db: DB, session: ActiveSession, user: AccountUser) -> WorkspaceState:
    options = workspace_options(db, user)
    return WorkspaceState(user=UserView.model_validate(user), options=options,
                          current=find_workspace(options, session.organization_id, session.workspace))


@router.post("/auth/workspace")
def select_workspace(body: WorkspaceSelection, db: DB, session: EditingSession) -> Workspace:
    user = account_user(db, session)
    selected = find_workspace(workspace_options(db, user), body.organization_id, body.mode)
    if selected is None:
        raise HTTPException(403, "Workspace not permitted")
    session.organization_id = selected.organization_id
    session.workspace = selected.mode
    db.commit()
    return selected


@router.post("/auth/logout", status_code=204)
def logout(db: DB, session: EditingSession) -> None:
    user = account_user(db, session)
    removed = db.execute(delete(LoginSession).where(LoginSession.token_hash == session.token_hash))
    if removed.rowcount:
        audit(db, user, "user", user.id, "auth.logout")
    db.commit()


@router.post("/auth/password/change", status_code=204)
def change_password(body: PasswordChange, db: DB, key: Annotated[str, Depends(session_key)]) -> None:
    # Lock all this account's sessions in one order before invalidating them.
    owner = select(LoginSession.user_id).where(LoginSession.token_hash == key).scalar_subquery()
    db.scalars(select(LoginSession.token_hash).where(LoginSession.user_id == owner)
               .order_by(LoginSession.token_hash).with_for_update()).all()
    user = account_user(db, load_session(db, key))
    db.refresh(user, with_for_update=True)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Invalid current password")
    if body.current_password == body.new_password:
        raise HTTPException(422, "New password must differ from the current password")
    user.password_hash = hash_password(body.new_password)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    audit(db, user, "user", user.id, "auth.password_changed")
    db.commit()


@router.get("/users/me")
def me(db: DB, user: AccountUser) -> ProfileView:
    personal_id = None if user.is_operator else db.scalar(
        select(Organization.id).where(Organization.personal_owner_id == user.id),
    )
    return ProfileView(id=user.id, email=user.email, is_operator=user.is_operator, personal_organization_id=personal_id)


def organization_view(organization: Organization, member: Membership) -> OrganizationView:
    return OrganizationView(
        id=organization.id, name=organization.name,
        registration_country=organization.registration_country, role=member.role,
    )


@router.post("/organizations", status_code=201)
def create_organization(body: OrganizationCreate, db: DB, user: Operator) -> OrganizationView:
    from .procurement import RFQ

    owner_email = body.owner_email.lower()
    if owner_email.endswith(SANDBOX_EMAIL_SUFFIX):
        raise HTTPException(404, "Owner account not found")
    owner_id = db.scalar(select(User.id).where(User.email == owner_email, User.is_operator.is_(False))
                         .with_for_update(key_share=True))
    if owner_id is None:
        raise HTTPException(404, "Owner account not found")
    organization = Organization(
        id=str(uuid4()), name=body.name, registration_country=body.registration_country,
    )
    db.add(organization)
    db.flush()
    # A first enterprise replaces the empty personal context of a newly registered owner.
    personal = select(Organization.id).where(
        Organization.personal_owner_id == owner_id,
        ~select(RFQ.id).where(RFQ.buyer_organization_id == Organization.id).exists(),
    )
    idle = select(LoginSession.token_hash).where(
        LoginSession.user_id == owner_id, LoginSession.organization_id.in_(personal),
        LoginSession.workspace == "buyer", LoginSession.expires_at > utcnow(),
    ).with_for_update(skip_locked=True)
    db.execute(update(LoginSession).where(LoginSession.token_hash.in_(idle)).values(organization_id=organization.id))
    membership = Membership(organization_id=organization.id, user_id=owner_id, role="OWNER")
    db.add(membership)
    audit(db, user, "organization", organization.id, "organization.created", {"owner_user_id": owner_id})
    db.commit()
    return organization_view(organization, membership)


@router.get("/organizations")
def list_organizations(db: DB, user: AccountUser) -> list[OrganizationView]:
    rows = db.execute(select(Organization, Membership).join(Membership).where(
        Membership.user_id == user.id, Organization.personal_owner_id.is_(None),
    ).order_by(Organization.name, Organization.id))
    return [organization_view(organization, member) for organization, member in rows]


@router.get("/organizations/{organization_id}")
def get_organization(organization_id: str, db: DB, user: CurrentUser) -> OrganizationView:
    membership = require_role(db, user, organization_id, enterprise_only=True)
    return organization_view(db.get(Organization, organization_id), membership)


@router.patch("/organizations/{organization_id}")
def update_organization(organization_id: str, body: OrganizationPatch, db: DB, user: CurrentUser) -> OrganizationView:
    membership = require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    organization = db.get(Organization, organization_id, with_for_update=True)
    changes = {
        field: value for field, value in body.model_dump(exclude_unset=True).items()
        if getattr(organization, field) != value
    }
    for field, value in changes.items():
        setattr(organization, field, value)
    view = organization_view(organization, membership)
    if changes:
        audit(db, user, "organization", organization_id, "organization.updated", {"fields": sorted(changes)})
        db.commit()
    return view


@router.get("/organizations/{organization_id}/members")
def list_members(organization_id: str, db: DB, user: CurrentUser) -> list[MemberView]:
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    rows = db.execute(select(Membership, User.email).join(User, User.id == Membership.user_id).where(
        Membership.organization_id == organization_id,
    ).order_by(User.email))
    return [MemberView(user_id=member.user_id, email=email, role=member.role) for member, email in rows]


def active_invitations(organization_id: str, now: datetime):
    return (
        OrganizationInvitation.organization_id == organization_id,
        OrganizationInvitation.accepted_at.is_(None),
        OrganizationInvitation.revoked_at.is_(None),
        OrganizationInvitation.expires_at > now,
    )


def revoke_pending_invitations(db: Session, organization_id: str, email: str, now: datetime) -> int:
    return db.execute(update(OrganizationInvitation).where(
        *active_invitations(organization_id, now), OrganizationInvitation.email == email,
    ).values(revoked_at=now)).rowcount


@router.get("/organizations/{organization_id}/invitations", response_model=list[InvitationSummary])
def list_invitations(organization_id: str, db: DB, user: CurrentUser):
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    return db.scalars(select(OrganizationInvitation)
        .where(*active_invitations(organization_id, utcnow()))
        .distinct(OrganizationInvitation.email)
        .order_by(OrganizationInvitation.email, OrganizationInvitation.expires_at.desc(), OrganizationInvitation.token_hash)
    ).all()


@router.post("/organizations/{organization_id}/invitations", status_code=201)
def create_invitation(
    organization_id: str, body: InvitationInput, db: DB, user: CurrentUser, response: Response,
) -> InvitationView:
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    db.get(Organization, organization_id, with_for_update=True)
    email = body.email.lower()
    if db.scalar(select(Membership.user_id).join(User, User.id == Membership.user_id).where(
        Membership.organization_id == organization_id, User.email == email,
    )) is not None:
        raise HTTPException(409, "Account is already a member")
    now = utcnow()
    revoke_pending_invitations(db, organization_id, email, now)
    code = secrets.token_urlsafe(32)
    expires_at = now + timedelta(hours=48)
    db.add(OrganizationInvitation(
        token_hash=token_digest(code), organization_id=organization_id,
        email=email, role=body.role, expires_at=expires_at,
    ))
    audit(db, user, "organization", organization_id, "membership.invited", {"role": body.role})
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return InvitationView(invitation_code=code, expires_at=expires_at)


@router.delete("/organizations/{organization_id}/invitations", status_code=204)
def revoke_invitation(organization_id: str, email: EmailStr, db: DB, user: CurrentUser) -> None:
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    db.get(Organization, organization_id, with_for_update=True)
    count = revoke_pending_invitations(db, organization_id, email.lower(), utcnow())
    if not count:
        raise HTTPException(404, "Active invitation not found")
    audit(db, user, "organization", organization_id, "membership.invitation_revoked")
    db.commit()


def join_by_invitation(db: Session, user: User, code: str) -> AcceptedInvitationView:
    if user.is_operator:
        raise HTTPException(403, "Operator cannot join a business workspace")
    digest = token_digest(code)
    organization_id = db.scalar(select(OrganizationInvitation.organization_id).where(
        OrganizationInvitation.token_hash == digest, OrganizationInvitation.email == user.email,
    ))
    if organization_id is None:
        raise HTTPException(404, "Invitation not found or expired")
    db.scalar(select(User.id).where(User.id == user.id).with_for_update(key_share=True))
    organization = db.get(Organization, organization_id, with_for_update=True)
    if organization.personal_owner_id is not None:
        raise HTTPException(404, "Invitation not found or expired")
    now = utcnow()
    invitation = db.scalar(select(OrganizationInvitation).where(
        *active_invitations(organization_id, now), OrganizationInvitation.email == user.email,
    ).order_by(OrganizationInvitation.expires_at.desc(), OrganizationInvitation.token_hash).limit(1).with_for_update())
    if invitation is None or invitation.token_hash != digest:
        raise HTTPException(404, "Invitation not found or expired")
    if db.get(Membership, (organization_id, user.id)) is not None:
        raise HTTPException(409, "Account is already a member")
    invitation.accepted_at = now
    revoke_pending_invitations(db, organization_id, user.email, now)
    db.add(Membership(organization_id=organization_id, user_id=user.id, role=invitation.role))
    audit(db, user, "organization", organization_id, "membership.accepted", {"role": invitation.role})
    return AcceptedInvitationView(
        user_id=user.id, email=user.email, role=invitation.role, organization_id=organization_id,
    )


@router.post("/organization-invitations/accept", status_code=201)
def accept_invitation(body: InvitationAcceptance, db: DB, session: EditingSession) -> AcceptedInvitationView:
    view = join_by_invitation(db, account_user(db, session), body.invitation_code)
    session.organization_id = view.organization_id
    session.workspace = view.role.lower()
    db.commit()
    return view


@router.patch("/organizations/{organization_id}/members/{member_id}")
def change_role(organization_id: str, member_id: str, body: RoleInput, db: DB, user: CurrentUser) -> MemberView:
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    db.get(Organization, organization_id, with_for_update=True)
    member = db.get(Membership, (organization_id, member_id), with_for_update=True)
    if member is None:
        raise HTTPException(404, "Member not found")
    if member.role == "OWNER":
        raise HTTPException(403, "The owner's role cannot be changed")
    member.role = body.role
    audit(db, user, "organization", organization_id, "membership.changed", {
        "user_id": member_id, "role": body.role,
    })
    view = MemberView(user_id=member_id, email=db.get(User, member_id).email, role=member.role)
    db.commit()
    return view


@router.delete("/organizations/{organization_id}/members/{member_id}", status_code=204)
def remove_member(organization_id: str, member_id: str, db: DB, user: CurrentUser) -> None:
    require_role(db, user, organization_id, "OWNER", enterprise_only=True)
    db.get(Organization, organization_id, with_for_update=True)
    member = db.get(Membership, (organization_id, member_id), with_for_update=True)
    if member is None:
        raise HTTPException(404, "Member not found")
    if member.role == "OWNER":
        raise HTTPException(403, "The owner cannot be removed")
    revoke_pending_invitations(db, organization_id, db.get(User, member_id).email, utcnow())
    db.delete(member)
    audit(db, user, "organization", organization_id, "membership.removed", {
        "user_id": member_id, "role": member.role,
    })
    db.commit()
