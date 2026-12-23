from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_serializer, model_validator
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, LargeBinary, Numeric, String, UniqueConstraint, case, exists, func, or_, select
from sqlalchemy.orm import Mapped, Session, column_property, contains_eager, mapped_column, relationship

from .audit import audit
from .db import Base, DB, utcnow
from .identity import CurrentUser, EditingSession, Operator, Organization, User, require_independent_personal, require_role, scoped_user


Market = Literal["TOKEN_API", "COMPUTE"]
Currency = Literal["USD", "CNY"]
SupplierStatus = Literal["DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "SUSPENDED"]
EvidenceKind = Literal["TOKEN_AUTHORIZATION", "COMPUTE_RIGHTS", "BENCHMARK"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Region = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PriceBound = Annotated[Decimal | None, Query(ge=0, max_digits=20, decimal_places=8)]
RIGHTS_KIND = {"TOKEN_API": "TOKEN_AUTHORIZATION", "COMPUTE": "COMPUTE_RIGHTS"}
TOKEN_UNITS = ("INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "IMAGE", "REQUEST", "SECOND")
PILOT_TOKEN_UNITS = ("INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "REQUEST")
COMPUTE_UNITS = ("GPU_HOUR", "INSTANCE", "RESERVATION", "SERVICE")


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("organization_id", "market"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    market: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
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


class SupplierInput(BaseModel):
    organization_id: str
    market: Market
    name: Name


class SupplierView(SupplierInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: SupplierStatus
    review_reason: str | None


class SupplierPublicView(BaseModel):
    id: str
    name: str
    market: Market
    verified: Literal[True] = True


class EvidenceInput(BaseModel):
    kind: EvidenceKind
    reference: Reference
    valid_until: AwareDatetime | None = None

    @model_validator(mode="after")
    def verify_validity(self):
        if self.kind != "BENCHMARK" and self.valid_until is None:
            raise ValueError("Rights evidence requires a validity deadline")
        if self.valid_until is not None and self.valid_until <= utcnow():
            raise ValueError("Evidence validity deadline must be in the future")
        return self


class EvidenceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    supplier_id: str
    kind: EvidenceKind
    reference: str
    valid_until: datetime | None
    reviewed_at: datetime | None
    revoked_at: datetime | None


class ReviewInput(BaseModel):
    decision: Literal["APPROVED", "REJECTED", "SUSPENDED"]
    reason: Reference


class RevokeEvidenceInput(BaseModel):
    reason: Reference


class TokenSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Name
    model_version: Name
    api_type: Literal["TEXT", "IMAGE"] = "TEXT"


class ComputeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gpu_model: Name
    gpu_count: Annotated[int, Field(strict=True, gt=0, le=10_000)]
    vram_gb: Annotated[int, Field(strict=True, gt=0, le=1024)]
    physical_region: Region | None = None


RateUnit = Literal["MILLION_TOKEN", "THOUSAND_TOKEN", "SINGLE_TOKEN"]
Industry = Literal["games", "marketing", "design", "mobility", "ai", "training", "other"]
Rate = Annotated[Decimal, Field(ge=0, max_digits=24, decimal_places=12)]


class MarketInfo(BaseModel):
    """Supplier-published comparison data, never used to price or authorize a transaction."""

    model_config = ConfigDict(extra="forbid")

    industry: Industry | None = None
    deployment_region: Region | None = None
    context_window: Annotated[int, Field(strict=True, gt=0, le=1_000_000_000)] | None = None
    rate_unit: RateUnit | None = None
    input_price: Rate | None = None
    output_price: Rate | None = None
    # Coarse, explicitly public region coordinates only. Never derive them from an address.
    map_latitude: Annotated[int, Field(strict=True, ge=-90, le=90)] | None = None
    map_longitude: Annotated[int, Field(strict=True, ge=-180, le=180)] | None = None

    @field_serializer("input_price", "output_price")
    def serialize_rate(self, value: Decimal | None) -> str | None:
        return None if value is None else format(value, "f")

    def for_product(self, market: str, unit: str, api_type: str | None) -> dict | None:
        fields = self.model_dump(mode="json", exclude_none=True)
        prices = self.input_price is not None or self.output_price is not None
        if prices != (self.rate_unit is not None):
            raise HTTPException(422, "Specify a token basis with input or output prices")
        if market == "COMPUTE":
            if fields.keys() - {"industry", "map_latitude", "map_longitude"} or (
                (self.map_latitude is None) != (self.map_longitude is None)
            ):
                raise HTTPException(422, "Provide both public coordinates for a GPU listing")
        elif self.map_latitude is not None or self.map_longitude is not None or (
            prices and (api_type != "TEXT" or unit not in ("TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN"))
        ) or (self.context_window is not None and api_type != "TEXT"):
            raise HTTPException(422, "Comparison fields do not match this API product")
        return fields or None


class ProductInput(BaseModel):
    supplier_id: str
    name: Name
    market: Market
    specification: TokenSpec | ComputeSpec
    market_info: MarketInfo | None = None
    unit: str
    currency: Currency
    unit_price: Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]
    service_region: Region

    @model_validator(mode="after")
    def verify_market_fields(self):
        if self.market == "TOKEN_API" and isinstance(self.specification, TokenSpec) and self.unit in TOKEN_UNITS:
            return self
        if self.market == "COMPUTE" and isinstance(self.specification, ComputeSpec) and self.unit in COMPUTE_UNITS:
            return self
        raise ValueError("Specification and native billing unit must match the market")


class ProductView(ProductInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    supplier_name: str
    has_cover: bool
    status: Literal["DRAFT", "PUBLISHED"]
    version: int
    paused_at: AwareDatetime | None

    @field_serializer("unit_price")
    def serialize_price(self, unit_price: Decimal) -> str:
        return format(unit_price, "f")


class PublishInput(BaseModel):
    evidence_id: str | None = None


class PauseInput(BaseModel):
    paused: Annotated[bool, Field(strict=True)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]


class IntakeView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    paused: bool
    reason: str | None
    updated_at: AwareDatetime | None


def get_intake(db: Session, *, lock: Literal["shared", "exclusive"] | None = None) -> PilotIntake:
    intake = db.get(PilotIntake, 1, with_for_update={"read": lock == "shared"} if lock else None)
    if intake is None:
        raise HTTPException(503, "Pilot intake settings are unavailable")
    return intake


def require_open_intake(db: Session) -> None:
    # Hold a shared lock until commit so a pause and a new entry have a definite order.
    if get_intake(db, lock="shared").paused:
        raise HTTPException(409, "Pilot intake is paused")


def get_supplier(db: Session, supplier_id: str, *, lock: bool = False) -> Supplier:
    supplier = db.get(Supplier, supplier_id, with_for_update=lock)
    if supplier is None:
        raise HTTPException(404, "Supplier not found")
    return supplier


def check_supplier_access(db: Session, user: User, supplier: Supplier) -> None:
    if not user.is_operator:
        require_role(db, user, supplier.organization_id, "OWNER", "SUPPLIER")


def active_rights(now: datetime):
    return (SupplierEvidence.revoked_at.is_(None), SupplierEvidence.valid_until > now)


def rights_evidence(supplier: Supplier, now: datetime):
    return select(SupplierEvidence).where(
        SupplierEvidence.supplier_id == supplier.id,
        SupplierEvidence.kind == RIGHTS_KIND[supplier.market],
        *active_rights(now),
    )


def published_products(now: datetime | None = None):
    return select(Product).join(Product.supplier).options(contains_eager(Product.supplier)).where(
        Product.status == "PUBLISHED", Product.paused_at.is_(None), Supplier.status == "APPROVED",
        Product.market == Supplier.market,
        exists().where(
            SupplierEvidence.id == Product.publication_evidence_id,
            SupplierEvidence.supplier_id == Supplier.id,
            SupplierEvidence.kind == case(RIGHTS_KIND, value=Product.market),
            SupplierEvidence.reviewed_at.is_not(None),
            *active_rights(now or utcnow()),
        ),
    )


def get_published_product(db: Session, product_id: str, *, lock: bool = False) -> Product:
    if lock:
        supplier_id = db.scalar(select(Product.supplier_id).where(Product.id == product_id))
        if supplier_id is None:
            raise HTTPException(404, "Product not available")
        get_supplier(db, supplier_id, lock=True)
    query = published_products().where(Product.id == product_id)
    if lock:
        query = query.with_for_update(of=Product)
    product = db.scalar(query)
    if product is None:
        raise HTTPException(404, "Product not available")
    return product


router = APIRouter(tags=["Supplier and catalog"])


@router.get("/admin/intake", response_model=IntakeView)
def read_intake(db: DB, _user: Operator) -> PilotIntake:
    return get_intake(db)


@router.patch("/admin/intake", response_model=IntakeView)
def change_intake(body: PauseInput, db: DB, user: Operator) -> IntakeView:
    intake = get_intake(db, lock="exclusive")
    if intake.paused == body.paused:
        return IntakeView.model_validate(intake)
    intake.paused = body.paused
    intake.reason = body.reason
    intake.updated_at = utcnow()
    action = "pilot.intake_paused" if body.paused else "pilot.intake_resumed"
    audit(db, user, "pilot_intake", str(intake.id), action, {"reason": body.reason})
    result = IntakeView.model_validate(intake)
    db.commit()
    return result


@router.post("/suppliers", response_model=SupplierView, status_code=201)
def register_supplier(body: SupplierInput, db: DB, session: EditingSession, request: Request) -> Supplier:
    user = scoped_user(db, session, request)
    if body.organization_id != user.organization_id:
        raise HTTPException(404, "Organization not found")
    # Match membership changes' lock order and enforce one supplier per market.
    organization = db.get(Organization, body.organization_id, with_for_update=True)
    if user.workspace == "buyer":
        require_role(db, user, body.organization_id, "OWNER")
    else:
        require_role(db, user, body.organization_id, "OWNER", "SUPPLIER")
    require_independent_personal(db, organization)
    if organization.personal_owner_id is not None and user.email.casefold() in body.name.casefold():
        raise HTTPException(422, "Use a public supplier name without your account email")
    if user.workspace == "buyer" and (organization.personal_access == "both" or db.scalar(
        select(Supplier.id).where(Supplier.organization_id == organization.id).limit(1)
    )):
        raise HTTPException(403, "Switch to the supplier workspace")
    if db.scalar(select(Supplier.id).where(
        Supplier.organization_id == body.organization_id, Supplier.market == body.market,
    )) is not None:
        raise HTTPException(409, "A supplier already exists in this market for the organization")
    supplier = Supplier(id=str(uuid4()), status="DRAFT", **body.model_dump())
    db.add(supplier)
    if organization.personal_access == "buyer":
        organization.personal_access = "both"
    session.workspace = "supplier"
    audit(db, user, "supplier", supplier.id, "supplier.created")
    db.commit()
    return supplier


@router.get("/suppliers", response_model=list[SupplierView])
def list_suppliers(organization_id: str, db: DB, user: CurrentUser) -> list[Supplier]:
    require_role(db, user, organization_id, "OWNER", "SUPPLIER")
    return list(db.scalars(select(Supplier).where(Supplier.organization_id == organization_id).order_by(Supplier.id)))


@router.get("/suppliers/{supplier_id}", response_model=SupplierView)
def supplier_details(supplier_id: str, db: DB, user: CurrentUser) -> Supplier:
    supplier = get_supplier(db, supplier_id)
    check_supplier_access(db, user, supplier)
    return supplier


@router.post("/suppliers/{supplier_id}/evidences", response_model=EvidenceView, status_code=201)
def add_evidence(supplier_id: str, body: EvidenceInput, db: DB, user: CurrentUser) -> SupplierEvidence:
    from .attachments import require_supplier_attachment

    supplier = get_supplier(db, supplier_id, lock=True)
    check_supplier_access(db, user, supplier)
    if supplier.status == "SUBMITTED":
        raise HTTPException(409, "Submitted evidence is being reviewed")
    if body.kind != RIGHTS_KIND[supplier.market] and (supplier.market, body.kind) != ("COMPUTE", "BENCHMARK"):
        raise HTTPException(422, "Evidence kind must match the supplier market")
    require_supplier_attachment(db, supplier, body.reference)
    evidence = SupplierEvidence(id=str(uuid4()), supplier_id=supplier.id, **body.model_dump())
    db.add(evidence)
    audit(db, user, "supplier", supplier.id, "supplier.evidence_added", {
        "evidence_id": evidence.id, "kind": evidence.kind,
    })
    db.commit()
    return evidence


@router.get("/suppliers/{supplier_id}/evidences", response_model=list[EvidenceView])
def list_evidence(supplier_id: str, db: DB, user: CurrentUser) -> list[SupplierEvidence]:
    supplier = get_supplier(db, supplier_id)
    check_supplier_access(db, user, supplier)
    return list(db.scalars(select(SupplierEvidence).where(
        SupplierEvidence.supplier_id == supplier.id,
    ).order_by(SupplierEvidence.id)))


@router.post("/admin/suppliers/{supplier_id}/evidences/{evidence_id}/revoke", response_model=EvidenceView)
def revoke_evidence(supplier_id: str, evidence_id: str, body: RevokeEvidenceInput, db: DB, user: Operator):
    supplier = get_supplier(db, supplier_id, lock=True)
    evidence = db.get(SupplierEvidence, evidence_id)
    if evidence is None or evidence.supplier_id != supplier.id or evidence.kind != RIGHTS_KIND[supplier.market]:
        raise HTTPException(404, "Supplier authorization evidence not found")
    if evidence.revoked_at is None:
        evidence.revoked_at = utcnow()
        audit(db, user, "supplier", supplier.id, "supplier.authorization_revoked", {
            "evidence_id": evidence.id, "reason": body.reason,
        })
        db.commit()
    return evidence


@router.post("/suppliers/{supplier_id}/submit", response_model=SupplierView)
def submit_supplier(supplier_id: str, db: DB, user: CurrentUser) -> Supplier:
    supplier = get_supplier(db, supplier_id)
    check_supplier_access(db, user, supplier)
    require_independent_personal(db, db.get(Organization, supplier.organization_id))
    db.refresh(supplier, with_for_update=True)
    if supplier.status not in ("DRAFT", "REJECTED", "APPROVED"):
        raise HTTPException(409, "Supplier cannot submit for review in this state")
    if db.scalar(rights_evidence(supplier, utcnow()).limit(1)) is None:
        raise HTTPException(409, "Current rights evidence is required")
    supplier.status = "SUBMITTED"
    supplier.review_reason = None
    audit(db, user, "supplier", supplier.id, "supplier.submitted")
    db.commit()
    return supplier


@router.get("/admin/suppliers", response_model=list[SupplierView])
def supplier_review_queue(
    db: DB, user: Operator, status: SupplierStatus = "SUBMITTED",
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Supplier]:
    return list(db.scalars(select(Supplier).where(
        Supplier.status == status,
    ).order_by(Supplier.id).limit(limit).offset(offset)))


@router.post("/admin/suppliers/{supplier_id}/review", response_model=SupplierView)
def review_supplier(supplier_id: str, body: ReviewInput, db: DB, user: Operator) -> Supplier:
    supplier = get_supplier(db, supplier_id)
    if body.decision == "APPROVED":
        require_independent_personal(db, db.get(Organization, supplier.organization_id))
    db.refresh(supplier, with_for_update=True)
    allowed_states = {"APPROVED": ("SUBMITTED", "SUSPENDED"), "REJECTED": ("SUBMITTED",), "SUSPENDED": ("APPROVED",)}
    if supplier.status not in allowed_states[body.decision]:
        raise HTTPException(409, "Supplier review decision is not valid in this state")
    previous_status = supplier.status
    reviewed_ids = []
    if body.decision == "APPROVED":
        now = utcnow()
        current_evidence = list(db.scalars(rights_evidence(supplier, now)))
        if not current_evidence:
            raise HTTPException(409, "Current rights evidence is required")
        for evidence in current_evidence:
            evidence.reviewed_at = now
            reviewed_ids.append(evidence.id)
    supplier.status = body.decision
    supplier.review_reason = body.reason
    audit(db, user, "supplier", supplier.id, "supplier.reviewed", {
        "previous_status": previous_status, "decision": body.decision, "reason": body.reason,
        "evidence_ids": reviewed_ids,
    })
    db.commit()
    return supplier


@router.post("/products", response_model=ProductView, status_code=201)
def create_product(body: ProductInput, db: DB, user: CurrentUser) -> Product:
    supplier = get_supplier(db, body.supplier_id)
    check_supplier_access(db, user, supplier)
    require_independent_personal(db, db.get(Organization, supplier.organization_id))
    if supplier.market != body.market:
        raise HTTPException(422, "Product market must match the supplier's market")
    info = body.market_info
    product = Product(id=str(uuid4()), status="DRAFT", **body.model_dump(exclude={"market_info"}))
    if info:
        product.market_info = info.for_product(body.market, body.unit, product.specification.get("api_type"))
    if product.market == "COMPUTE" and product.specification["physical_region"] is None:
        product.specification["physical_region"] = product.service_region
    db.add(product)
    audit(db, user, "product", product.id, "product.created")
    db.commit()
    return product


@router.get("/suppliers/{supplier_id}/products", response_model=list[ProductView])
def list_supplier_products(supplier_id: str, db: DB, user: CurrentUser) -> list[Product]:
    supplier = get_supplier(db, supplier_id)
    check_supplier_access(db, user, supplier)
    return list(db.scalars(select(Product).where(Product.supplier_id == supplier.id).order_by(Product.id)))


def lock_product_for_review(db: Session, product_id: str, *, publishing: bool = False) -> tuple[Supplier, Product]:
    supplier_id = db.scalar(select(Product.supplier_id).where(Product.id == product_id))
    if supplier_id is None:
        raise HTTPException(404, "Product not found")
    supplier = get_supplier(db, supplier_id)
    if publishing:
        require_independent_personal(db, db.get(Organization, supplier.organization_id))
    db.refresh(supplier, with_for_update=True)
    product = db.get(Product, product_id, with_for_update=True)
    return supplier, product


@router.patch("/admin/products/{product_id}/pause", response_model=ProductView)
def change_product_pause(product_id: str, body: PauseInput, db: DB, user: Operator) -> ProductView:
    _, product = lock_product_for_review(db, product_id)
    if product.status != "PUBLISHED":
        raise HTTPException(409, "Publish the product before changing its pause state")
    if (product.paused_at is not None) == body.paused:
        return ProductView.model_validate(product)
    product.paused_at = utcnow() if body.paused else None
    action = "product.paused" if body.paused else "product.resumed"
    audit(db, user, "product", product.id, action, {"reason": body.reason})
    result = ProductView.model_validate(product)
    db.commit()
    return result


@router.post("/products/{product_id}/publish", response_model=ProductView)
def publish_product(product_id: str, db: DB, user: Operator, body: PublishInput | None = None) -> Product:
    supplier, product = lock_product_for_review(db, product_id, publishing=True)
    if supplier.status != "APPROVED":
        raise HTTPException(409, "Supplier approval is required")
    if product.market == "TOKEN_API":
        valid_units = {"TEXT": PILOT_TOKEN_UNITS, "IMAGE": ("IMAGE",)}
        if product.unit not in valid_units.get(product.specification.get("api_type"), ()):
            raise HTTPException(409, "The pilot supports text APIs billed by tokens or requests and image APIs billed per image")
    evidence_query = rights_evidence(supplier, utcnow()).where(SupplierEvidence.reviewed_at.is_not(None))
    if body and body.evidence_id:
        evidence_query = evidence_query.where(SupplierEvidence.id == body.evidence_id)
    verified = list(db.scalars(evidence_query.limit(2)))
    if not verified:
        raise HTTPException(409, "Active reviewed rights evidence is required")
    if len(verified) > 1:
        raise HTTPException(422, "Select the evidence covering this product")
    evidence_id = verified[0].id
    if product.status == "PUBLISHED" and product.publication_evidence_id == evidence_id:
        return product
    if product.publication_evidence_id is not None:
        product.version += 1
    product.status = "PUBLISHED"
    product.publication_evidence_id = evidence_id
    audit(db, user, "product", product.id, "product.published", {"evidence_id": evidence_id})
    db.commit()
    return product


def filtered_products(market, service_region, physical_region, gpu_model, currency, unit,
                      min_price, max_price, sort, q):
    if unit is not None and unit not in TOKEN_UNITS + COMPUTE_UNITS:
        raise HTTPException(422, "Unknown billing unit")
    if (min_price is not None or max_price is not None or sort in ("price_asc", "price_desc")) and (currency is None or unit is None):
        raise HTTPException(422, "Price filters and sorting require a currency and billing unit")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(422, "Minimum price exceeds maximum price")

    query = published_products()
    if market is not None:
        query = query.where(Product.market == market)
    if service_region is not None:
        query = query.where(Product.service_region == service_region)
    if physical_region is not None:
        physical = func.coalesce(Product.specification["physical_region"].as_string(),
                                 Product.market_info["deployment_region"].as_string())
        query = query.where(func.lower(physical) == physical_region.lower())
    if gpu_model is not None:
        query = query.where(func.lower(Product.specification["gpu_model"].as_string()) == gpu_model.lower())
    if currency is not None:
        query = query.where(Product.currency == currency)
    if unit is not None:
        query = query.where(Product.unit == unit)
    if min_price is not None:
        query = query.where(Product.unit_price >= min_price)
    if max_price is not None:
        query = query.where(Product.unit_price <= max_price)
    if q and (term := q.strip()):
        query = query.where(or_(
            Product.name.icontains(term, autoescape=True),
            Supplier.name.icontains(term, autoescape=True),
            Product.specification["gpu_model"].as_string().icontains(term, autoescape=True),
            Product.specification["model"].as_string().icontains(term, autoescape=True),
        ))

    if sort == "price_asc":
        query = query.order_by(Product.unit_price.asc())
    if sort == "price_desc":
        query = query.order_by(Product.unit_price.desc())
    return query


@router.get("/products", response_model=list[ProductView])
def list_products(
    db: DB, market: Market | None = None, service_region: Region | None = None,
    physical_region: Region | None = None, gpu_model: Name | None = None,
    currency: Currency | None = None, unit: Annotated[str | None, Query(max_length=16)] = None,
    min_price: PriceBound = None, max_price: PriceBound = None,
    sort: Literal["name", "price_asc", "price_desc"] = "name",
    q: Annotated[str | None, Query(max_length=120, description="Product, supplier, GPU model, or API model name")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Product]:
    query = filtered_products(market, service_region, physical_region, gpu_model, currency, unit,
                              min_price, max_price, sort, q)
    return list(db.scalars(query.order_by(Product.name, Product.id).limit(limit).offset(offset)))


@router.get("/products/{product_id}", response_model=ProductView)
def product_details(product_id: str, db: DB) -> Product:
    return get_published_product(db, product_id)


@router.get("/suppliers/{supplier_id}/public-profile")
def public_supplier_profile(supplier_id: str, db: DB) -> SupplierPublicView:
    product = db.scalar(published_products().where(Product.supplier_id == supplier_id).limit(1))
    if product is None:
        raise HTTPException(404, "Supplier not found")
    return SupplierPublicView(id=supplier_id, name=product.supplier.name, market=product.supplier.market)
