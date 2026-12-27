"""Read-only, organization-level checks. Personal preferences and transaction records stay private."""

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..domain.regions import COUNTRIES, eligibility, scope_changed
from ..domain.trade import rental_window
from ..domain.usage import supports_gateway
from ..errors import BusinessError
from ..models import Membership, Organization, Product, Supplier, SupplierEvidence, User
from .accounts import SANDBOX_EMAIL_SUFFIX
from .catalog import paused_markets, published_products
from .orders import BUYERS
from .reservations import capacity_snapshot


def scope_ok(product, registration, *, strict):
    scope = product.region_scope or {}
    return (
        registration in COUNTRIES and scope.get("deployment_country") in COUNTRIES
        and bool(scope.get("service_countries")) and not scope_changed(product, registration, verified_only=strict)
    )


def gateway_issue(product, route):
    if not route:
        return "route_missing"
    country, version, modality = route
    if not supports_gateway(product.specification, product.unit, version, modality):
        return "route_model"
    actual = (product.region_scope or {}).get("deployment_country")
    if actual and actual != country:
        return "route_country"
    return None


def has_buyer_access(db, org):
    members = select(User.id).join(Membership).where(
        Membership.organization_id == org.id, Membership.role.in_(BUYERS),
        User.is_operator.is_(False), ~User.email.ilike("%" + SANDBOX_EMAIL_SUFFIX),
    )
    if org.personal_owner_id:
        if org.personal_access not in ("buyer", "both") or db.scalar(select(exists().where(
            Membership.user_id == org.personal_owner_id, Membership.organization_id == Organization.id,
            Organization.personal_owner_id.is_(None),
        ))):
            return False
        members = members.where(User.id == org.personal_owner_id, Membership.role == "OWNER")
    return db.scalar(members.limit(1)) is not None


def catalog_review(db: Session, market, routes, *, q, buyer_id, required, starts_at, duration_hours, gpu_count,
                   limit, offset):
    now = utcnow()
    end = None
    if any(v is not None for v in (starts_at, duration_hours, gpu_count)):
        if market != "COMPUTE" or not all((starts_at, duration_hours, gpu_count)):
            raise BusinessError(422, "Specify a complete GPU rental window")
        starts_at, end = rental_window(starts_at, duration_hours, now)
    buyer = None
    common = []
    policy = {}
    if buyer_id:
        buyer = db.get(Organization, buyer_id)
        if buyer is None:
            raise BusinessError(404, "Organization not found")
        if not has_buyer_access(db, buyer):
            common.append("buyer_access")
        policy = buyer.procurement_regions or {}
        if policy.get("reviewed") is not True or policy.get("buyer_country") not in COUNTRIES:
            common.append("buyer_policy")

    # Keep paused and not-yet-published rows visible for remediation. Use the live catalog predicate for saleability.
    listed = Product.id.in_(published_products(now).with_only_columns(Product.id).correlate(None))
    query = (select(Product, Supplier, Organization.registration_country, SupplierEvidence.valid_until, listed)
             .join(Supplier, Supplier.id == Product.supplier_id)
             .join(Organization, Organization.id == Supplier.organization_id)
             .outerjoin(SupplierEvidence, SupplierEvidence.id == Product.publication_evidence_id)
             .where(Product.market == market))
    term = q.strip()
    if term:
        query = query.where(or_(Product.id == term, Supplier.id == term, Product.name.icontains(term, autoescape=True),
                                Supplier.name.icontains(term, autoescape=True)))
    data = db.execute(query.add_columns(func.count().over()).order_by(Product.name, Product.id)
                      .limit(limit).offset(offset)).all()
    total = data[0][-1] if data else 0
    if offset and not data:
        total = db.scalar(select(func.count()).select_from(query.subquery()))
    pools = capacity_snapshot(db, [r[0] for r in data], starts_at, end, now) if market == "COMPUTE" else {}
    items = []
    for product, supplier, registration, valid_until, published, _ in data:
        issues = common.copy()
        if product.status != "PUBLISHED":
            issues.append("unpublished")
        elif product.paused_at:
            issues.append("listing_paused")
        elif not published:
            issues.append("authorization")
        elif end and valid_until < end:
            issues.append("rights_window")
        if registration not in COUNTRIES:
            issues.append("registration")
        if buyer_id == supplier.organization_id:
            issues.append("same_party")
        if not scope_ok(product, registration, strict=True):
            issues.append("scope")
        elif buyer and "buyer_policy" not in issues:
            result = eligibility(product, registration, policy, None, required, verified_only=True)
            if not result["can_inquire"]:
                issues.append(result["code"])
        elif required and required != product.region_scope["deployment_country"]:
            issues.append("deployment")

        pool = pools.get(product.id)
        if pool:
            if end and product.unit != "GPU_HOUR":
                issues.append("unit")
            if problem := pool.issue():
                issues.append(problem)
            elif pool.available is not None and published and valid_until >= end and pool.available < gpu_count:
                issues.append("capacity")
        elif problem := gateway_issue(product, routes.get(product.id)):
            issues.append(problem)
        items.append({
            "product_id": product.id, "product_name": product.name, "version": product.version,
            "supplier_id": supplier.id, "supplier_name": supplier.name, "organization_id": supplier.organization_id,
            "published": published, "valid_until": valid_until, "issues": issues,
            "available_gpus": pool.available if pool and published else None,
            "verified_pools": pool.valid_pools if pool else None,
        })
    return {
        "market": market, "paused": market in paused_markets(db), "as_of": now,
        "buyer_id": buyer_id, "buyer_name": buyer.name if buyer and not buyer.personal_owner_id else None,
        "total": total, "items": items, "choices": COUNTRIES,
    }
