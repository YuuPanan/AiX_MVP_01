"""Buyer visibility and verified transaction regions. Free text is never a country code source."""


from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import or_, select

from .adapters.provider import provider_review
from .audit import audit
from .dependencies import CurrentUser, DB, OperationsOperator
from .domain.catalog import Market
from .domain.regions import Codes, COUNTRIES, ProcurementRegions, RegionCode, SupplyRegions
from .models import Organization
from .services.catalog_review import catalog_review
from .services.regions import policy_state, save_policy, save_scope, scope_state


router = APIRouter(tags=["Purchasing regions"])


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    countries: Codes | None


@router.get("/users/me/supplier-regions")
def preferences(db: DB, user: CurrentUser):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    subject = db.get(Organization, user.organization_id)
    policy = subject.procurement_regions or {}
    return {
        "countries": user.supplier_regions, "choices": COUNTRIES, "subject_id": subject.id,
        "policy": {k: policy[k] for k in ("buyer_country", "supplier_countries", "deployment_countries") if k in policy},
    }


@router.put("/users/me/supplier-regions")
def save_preferences(body: Preferences, db: DB, user: CurrentUser):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    user.supplier_regions = body.countries
    audit(db, user, "user", user.id, "user.supplier_regions_changed")
    db.commit()
    return body


@router.get("/admin/system/catalog-checks")
def check_catalog(
    db: DB, _user: OperationsOperator, market: Market, q: Annotated[str, Query(max_length=120)] = "",
    buyer_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    required_deployment_country: RegionCode | None = None, starts_at: AwareDatetime | None = None,
    duration_hours: Annotated[int | None, Query(ge=1, le=2160)] = None,
    gpu_count: Annotated[int | None, Query(ge=1, le=10_000)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    return catalog_review(
        db, market, provider_review()[0] if market == "TOKEN_API" else {}, q=q, buyer_id=buyer_id,
        required=required_deployment_country, starts_at=starts_at, duration_hours=duration_hours, gpu_count=gpu_count,
        limit=limit, offset=offset,
    )


@router.get("/admin/organizations/region-directory")
def region_directory(
    db: DB, _user: OperationsOperator, q: Annotated[str, Query(max_length=120)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    org = Organization
    rows = select(org.id, org.name, org.registration_country, org.personal_owner_id.is_not(None).label("personal"))
    if q.strip():
        rows = rows.where(or_(org.id == q.strip(), org.name.icontains(q.strip(), autoescape=True)))
    return db.execute(rows.order_by(org.name, org.id).limit(limit).offset(offset)).mappings().all()


@router.get("/admin/organizations/{organization_id}/procurement-regions")
def read_policy(organization_id: str, db: DB, _user: OperationsOperator):
    return policy_state(db, organization_id)[1]


@router.put("/admin/organizations/{organization_id}/procurement-regions")
def update_policy(organization_id: str, body: ProcurementRegions, db: DB, user: OperationsOperator):
    save_policy(db, user, organization_id, body)
    return body


@router.get("/admin/products/{product_id}/region-scope")
def read_scope(product_id: str, db: DB, _user: OperationsOperator):
    return scope_state(db, product_id)[1]


@router.put("/admin/products/{product_id}/region-scope")
def confirm_scope(product_id: str, body: SupplyRegions, db: DB, user: OperationsOperator):
    save_scope(db, user, product_id, body)
    return body
