from datetime import datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import audit
from .db import utcnow
from .dependencies import CatalogUser, CurrentUser, DB, EditingSession, OperationsOperator, Operator, PriceBound, scoped_user
from .domain.catalog import Currency, Market, Name, ProductInput, ProductView, Region, RIGHTS_KIND
from .domain.operations import UtcTime
from .domain.regions import RegionCode
from .models import MarketIntake, Organization, PilotIntake, Product, Supplier, SupplierEvidence
from .services import catalog as listings
from .services.accounts import require_independent_personal, require_role
from .services.documents import require_supplier_attachment
from .services.regions import annotate_regions
from .settings import enabled_markets


SupplierStatus = Literal["DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "SUSPENDED"]
EvidenceKind = Literal["TOKEN_AUTHORIZATION", "COMPUTE_RIGHTS", "BENCHMARK"]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PILOT_TOKEN_UNITS = ("INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "REQUEST")


class SupplierInput(BaseModel):
    organization_id: str
    market: Market
    name: Name


class SupplierView(SupplierInput):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: SupplierStatus
    review_reason: str | None
    introduction: str | None = Field(default=None, exclude_if=lambda value: value is None)


class Introduction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    introduction: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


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


class PublishInput(BaseModel):
    evidence_id: str | None = None


class PauseInput(BaseModel):
    paused: Annotated[bool, Field(strict=True)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]


class IntakeChange(PauseInput):
    expected_updated_at: AwareDatetime | None = None


class MarketChange(PauseInput):
    model_config = ConfigDict(extra="forbid")

    expected_updated_at: AwareDatetime | None


class IntakeView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    paused: bool
    reason: str | None
    updated_at: AwareDatetime | None


class MarketIntakeView(IntakeView):
    updated_at: UtcTime | None
    market: Market
    enabled: bool
    effective_paused: bool


router = APIRouter(tags=["Supplier and catalog"])


@router.get("/admin/intake", response_model=IntakeView)
def read_intake(db: DB, _user: Operator) -> PilotIntake:
    return listings.get_intake(db)


@router.patch("/admin/intake", response_model=IntakeView)
def change_intake(body: IntakeChange, db: DB, user: Operator) -> IntakeView:
    intake = listings.get_intake(db, lock="exclusive")
    if "expected_updated_at" in body.model_fields_set and body.expected_updated_at != intake.updated_at:
        raise HTTPException(409, "Intake settings changed")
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


def intake_view(row: MarketIntake, global_pause: bool) -> MarketIntakeView:
    enabled = row.market in enabled_markets()
    return MarketIntakeView(
        market=row.market, enabled=enabled, effective_paused=global_pause or row.paused or not enabled,
        paused=row.paused, reason=row.reason, updated_at=row.updated_at,
    )


@router.get("/admin/intake/markets")
def read_market_intake(db: DB, _user: Operator) -> list[MarketIntakeView]:
    intake = listings.get_intake(db, lock="shared")
    settings = listings.market_settings(db)
    return [intake_view(settings[market], intake.paused) for market in ("TOKEN_API", "COMPUTE")]


@router.patch("/admin/intake/markets/{market}")
def change_market_intake(market: Market, body: MarketChange, db: DB, user: Operator) -> MarketIntakeView:
    intake = listings.get_intake(db, lock="exclusive")
    row = listings.market_settings(db)[market]
    if row.updated_at != body.expected_updated_at or market not in enabled_markets():
        raise HTTPException(409, "Intake settings changed")
    if row.paused == body.paused:
        return intake_view(row, intake.paused)
    row.paused = body.paused
    row.reason = body.reason
    row.updated_at = utcnow()
    action = "market.intake_paused" if row.paused else "market.intake_resumed"
    audit(db, user, "market_intake", market, action, {"reason": body.reason})
    result = intake_view(row, intake.paused)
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
    supplier = listings.get_supplier(db, supplier_id)
    listings.check_supplier_access(db, user, supplier)
    return supplier


@router.put("/suppliers/{supplier_id}/introduction", response_model=SupplierView)
def set_introduction(supplier_id: str, body: Introduction, db: DB, user: CurrentUser) -> Supplier:
    supplier = listings.get_supplier(db, supplier_id)
    require_role(db, user, supplier.organization_id, "OWNER", "SUPPLIER")
    organization = db.get(Organization, supplier.organization_id)
    require_independent_personal(db, organization)
    if organization.personal_owner_id and user.email.casefold() in body.introduction.casefold():
        raise HTTPException(422, "Account email cannot appear in a public introduction")
    db.refresh(supplier, with_for_update=True)
    supplier.introduction = body.introduction or None
    audit(db, user, "supplier", supplier.id, "supplier.introduction_changed")
    db.commit()
    return supplier


@router.post("/suppliers/{supplier_id}/evidences", response_model=EvidenceView, status_code=201)
def add_evidence(supplier_id: str, body: EvidenceInput, db: DB, user: CurrentUser) -> SupplierEvidence:
    supplier = listings.get_supplier(db, supplier_id, lock=True)
    listings.check_supplier_access(db, user, supplier)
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
    supplier = listings.get_supplier(db, supplier_id)
    listings.check_supplier_access(db, user, supplier)
    return list(db.scalars(select(SupplierEvidence).where(
        SupplierEvidence.supplier_id == supplier.id,
    ).order_by(SupplierEvidence.id)))


@router.post("/admin/suppliers/{supplier_id}/evidences/{evidence_id}/revoke", response_model=EvidenceView)
def revoke_evidence(supplier_id: str, evidence_id: str, body: RevokeEvidenceInput, db: DB, user: Operator):
    supplier = listings.get_supplier(db, supplier_id, lock=True)
    evidence = db.get(SupplierEvidence, evidence_id)
    if evidence is None or evidence.supplier_id != supplier.id or evidence.kind != RIGHTS_KIND[supplier.market]:
        raise HTTPException(404, "Supplier authorization evidence not found")
    if evidence.revoked_at is None:
        evidence.revoked_at = utcnow()
        if evidence.kind == "COMPUTE_RIGHTS":
            listings.restrict_resource_rights(db, user, evidence)
        audit(db, user, "supplier", supplier.id, "supplier.authorization_revoked", {
            "evidence_id": evidence.id, "reason": body.reason,
        })
        db.commit()
    return evidence


@router.post("/suppliers/{supplier_id}/submit", response_model=SupplierView)
def submit_supplier(supplier_id: str, db: DB, user: CurrentUser) -> Supplier:
    supplier = listings.get_supplier(db, supplier_id)
    listings.check_supplier_access(db, user, supplier)
    require_independent_personal(db, db.get(Organization, supplier.organization_id))
    db.refresh(supplier, with_for_update=True)
    if supplier.status not in ("DRAFT", "REJECTED", "APPROVED"):
        raise HTTPException(409, "Supplier cannot submit for review in this state")
    if db.scalar(listings.rights_evidence(supplier, utcnow()).limit(1)) is None:
        raise HTTPException(409, "Current rights evidence is required")
    supplier.status = "SUBMITTED"
    supplier.review_reason = None
    audit(db, user, "supplier", supplier.id, "supplier.submitted")
    db.commit()
    return supplier


@router.get("/admin/suppliers", response_model=list[SupplierView])
def supplier_review_queue(
    db: DB, user: OperationsOperator, status: SupplierStatus = "SUBMITTED",
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Supplier]:
    return list(db.scalars(select(Supplier).where(
        Supplier.status == status,
    ).order_by(Supplier.id).limit(limit).offset(offset)))


@router.post("/admin/suppliers/{supplier_id}/review", response_model=SupplierView)
def review_supplier(supplier_id: str, body: ReviewInput, db: DB, user: Operator) -> Supplier:
    supplier = listings.get_supplier(db, supplier_id)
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
        current_evidence = list(db.scalars(listings.rights_evidence(supplier, now)))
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
    supplier = listings.get_supplier(db, body.supplier_id)
    listings.check_supplier_access(db, user, supplier)
    require_independent_personal(db, db.get(Organization, supplier.organization_id))
    if supplier.market != body.market:
        raise HTTPException(422, "Product market must match the supplier's market")
    info = body.market_info
    product = Product(id=str(uuid4()), status="DRAFT", **body.model_dump(exclude={"market_info"}))
    if info:
        product.market_info = info.for_product(body.market, body.unit, product.specification.get("api_type"))
    db.add(product)
    audit(db, user, "product", product.id, "product.created")
    db.commit()
    return product


@router.get("/suppliers/{supplier_id}/products", response_model=list[ProductView])
def list_supplier_products(supplier_id: str, db: DB, user: CurrentUser) -> list[Product]:
    supplier = listings.get_supplier(db, supplier_id)
    listings.check_supplier_access(db, user, supplier)
    return list(db.scalars(select(Product).where(Product.supplier_id == supplier.id).order_by(Product.id)))


def lock_product_for_review(db: Session, product_id: str, *, publishing: bool = False) -> tuple[Supplier, Product]:
    supplier_id = db.scalar(select(Product.supplier_id).where(Product.id == product_id))
    if supplier_id is None:
        raise HTTPException(404, "Product not found")
    supplier = listings.get_supplier(db, supplier_id)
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
    evidence_query = listings.rights_evidence(supplier, utcnow()).where(SupplierEvidence.reviewed_at.is_not(None))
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


@router.get("/products", response_model=list[ProductView])
def list_products(
    db: DB, user: CatalogUser, market: Market | None = None, service_region: Region | None = None,
    physical_region: Region | None = None, gpu_model: Name | None = None,
    currency: Currency | None = None, unit: Annotated[str | None, Query(max_length=16)] = None,
    min_price: PriceBound = None, max_price: PriceBound = None,
    sort: Literal["name", "price_asc", "price_desc"] = "name",
    q: Annotated[str | None, Query(max_length=120, description="Product, supplier, GPU model, or API model name")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Product]:
    query = listings.filtered_products(market, service_region, physical_region, gpu_model, currency, unit,
                              min_price, max_price, sort, q)
    rows = list(db.scalars(listings.preferred_products(query, user).order_by(Product.name, Product.id).limit(limit).offset(offset)))
    annotate_regions(db, user, rows)
    return rows


@router.get("/products/{product_id}", response_model=ProductView)
def product_details(product_id: str, db: DB, user: CatalogUser, required_deployment_country: RegionCode | None = None) -> Product:
    product = db.scalar(listings.preferred_products(listings.published_products(), user).where(Product.id == product_id))
    if product is None:
        raise HTTPException(404, "Product not available")
    annotate_regions(db, user, [product], required_deployment_country)
    return product


@router.get("/suppliers/{supplier_id}/public-profile")
def public_supplier_profile(supplier_id: str, db: DB, user: CatalogUser) -> SupplierPublicView:
    product = db.scalar(listings.preferred_products(listings.published_products(), user).where(Product.supplier_id == supplier_id).limit(1))
    if product is None:
        raise HTTPException(404, "Supplier not found")
    return SupplierPublicView(id=supplier_id, name=product.supplier.name, market=product.supplier.market)
