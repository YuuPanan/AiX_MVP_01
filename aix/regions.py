"""Buyer visibility and verified transaction regions. Free text is never a country code source."""


from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select

from .audit import audit
from .dependencies import CurrentUser, DB, OperationsOperator
from .domain.regions import Codes, COUNTRIES, ProcurementRegions, SupplyRegions
from .models import Organization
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
