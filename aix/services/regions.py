from hashlib import sha256
import json

from sqlalchemy import select

from ..audit import audit
from ..domain.regions import COUNTRIES, eligibility, ProcurementRegions, RegionalReview, scope_changed, SupplyRegions
from ..domain.usage import supports_gateway
from ..errors import BusinessError
from ..models import AuditLog, Organization, User
from ..settings import processing_route, verified_regions_required
from .catalog import get_published_product, paused_markets


def check_regions(product, registration, policy, preferences, required):
    strict = verified_regions_required()
    decision = eligibility(product, registration, policy, preferences, required, verified_only=strict)
    if product.market == "TOKEN_API" and decision["can_inquire"]:
        route = processing_route(product.id)
        actual = decision["deployment_country"]
        if route:
            country, version, modality = route
            # An assigned gateway must also confirm the advertised processing country.
            if (actual and country != actual
                    or country and not supports_gateway(product.specification, product.unit, version, modality)):
                decision.update(code="processing", can_inquire=False)
        elif strict:
            decision.update(code="processing", can_inquire=False)
    return decision


def annotate_regions(db, user, products, required=None):
    if not products or not user:
        return
    paused = paused_markets(db)
    if user.workspace != "buyer":
        for product in products:
            if product.market in paused:
                product.eligibility = {"code": "market_paused", "can_inquire": False}
        return
    policy = db.get(Organization, user.organization_id).procurement_regions or {}
    ids = {p.supplier.organization_id for p in products}
    countries = dict(
        db.execute(select(Organization.id, Organization.registration_country).where(Organization.id.in_(ids))).all()
    )
    for product in products:
        country = countries[product.supplier.organization_id]
        product.eligibility = check_regions(product, country, policy, user.supplier_regions, required)
        if product.market in paused and product.eligibility["can_inquire"]:
            product.eligibility.update(code="market_paused", can_inquire=False)


def require_regions(db, product, buyer_id, required, buyer=None):
    # Lock current policy and supplier registration while the RFQ/quote/acceptance commits.
    ids = {buyer_id, product.supplier.organization_id}
    orgs = {
        org.id: org
        for org in db.scalars(
            select(Organization)
            .where(Organization.id.in_(ids))
            .order_by(Organization.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    }
    preferences = None
    if buyer:
        preferences = db.scalar(select(User.supplier_regions).where(User.id == buyer.id).with_for_update(read=True))
    decision = check_regions(
        product,
        orgs[product.supplier.organization_id].registration_country,
        orgs[buyer_id].procurement_regions or {},
        preferences,
        required,
    )
    if not decision["can_inquire"]:
        raise BusinessError(409, "Regional restriction: " + decision["code"])
    return decision


POLICY_ACTION = "organization.procurement_regions_changed"
SCOPE_ACTION = "product.region_scope_changed"


def review_state(db, entity, key, action, facts):
    previous = db.scalar(select(AuditLog).where(
        AuditLog.entity_type == entity, AuditLog.entity_id == key, AuditLog.action == action,
    ).order_by(AuditLog.id.desc()).limit(1))
    # Fingerprint both the verified facts and their source, including re-verifications of the same values.
    raw = json.dumps([facts, previous.id if previous else None], sort_keys=True).encode()
    return {
        **facts, "choices": COUNTRIES, "revision": sha256(raw).hexdigest(),
        "verified_only": verified_regions_required(),
        "reviewed_at": previous.created_at if previous else None,
        "verification_reference": previous.details.get("verification_reference") if previous else None,
    }


def verify_revision(body: RegionalReview, state):
    if (state["verified_only"] or "registration_country" in body.model_fields_set or body.expected_revision) and (
        not body.expected_revision or not body.verification_reference
    ):
        raise BusinessError(422, "Review revision and verification reference required")
    if body.expected_revision and body.expected_revision != state["revision"]:
        raise BusinessError(409, "Regional review changed")


def reviewed_fields(body: RegionalReview):
    fields = body.model_dump(exclude_none=True)
    # Old typed values alone do not prove a review. Keep the actual reference in the audit log.
    if fields and body.expected_revision and body.verification_reference:
        fields["reviewed"] = True
    return fields


def policy_state(db, organization_id, *, lock=False):
    org = db.get(Organization, organization_id, with_for_update=True if lock else None)
    if not org:
        raise BusinessError(404, "Organization not found")
    policy = org.procurement_regions or {}
    return org, review_state(db, "organization", org.id, POLICY_ACTION, {
        "organization_id": org.id, "name": org.name, "personal": org.personal_owner_id is not None,
        "registration_country": org.registration_country,
        "policy": {key: value for key, value in policy.items() if key != "reviewed"},
        "stale": bool(policy and verified_regions_required() and policy.get("reviewed") is not True),
    })


def save_policy(db, user, organization_id, body: ProcurementRegions):
    org, state = policy_state(db, organization_id, lock=True)
    verify_revision(body, state)
    if "registration_country" in body.model_fields_set:
        org.registration_country = body.registration_country
    # An update of registration alone must not remove a pre-existing business restriction.
    if "registration_country" not in body.model_fields_set or body.model_fields_set & {
        "buyer_country", "supplier_countries", "deployment_countries",
    }:
        org.procurement_regions = reviewed_fields(body) or None
    audit(db, user, "organization", org.id, POLICY_ACTION, {
        **(org.procurement_regions or {}), "registration_country": org.registration_country,
        "previous_registration_country": state["registration_country"],
        "verification_reference": body.verification_reference,
    })
    db.commit()


def scope_state(db, product_id, *, lock=False):
    product = get_published_product(db, product_id, lock=lock)
    supplier = db.get(Organization, product.supplier.organization_id, with_for_update={"read": True} if lock else None)
    scope = product.region_scope or {}
    return product, review_state(db, "product", product.id, SCOPE_ACTION, {
        "product_id": product.id, "name": product.name, "product_version": product.version, "market": product.market,
        "supplier_name": product.supplier.name, "supplier_id": product.supplier_id, "organization_id": supplier.id,
        "publication_evidence_id": product.publication_evidence_id,
        "registration_country": supplier.registration_country, "service_label": product.service_region,
        "deployment_label": (product.market_info or {}).get("deployment_region"),
        "physical_label": product.specification.get("physical_region"),
        "stale": scope_changed(product, supplier.registration_country, verified_only=verified_regions_required()),
        "scope": {field: scope.get(field) for field in ("service_countries", "deployment_country")},
    })


def save_scope(db, user, product_id, body: SupplyRegions):
    product, state = scope_state(db, product_id, lock=True)
    verify_revision(body, state)
    scope = reviewed_fields(body)
    if scope:
        scope.update({key: state[key] for key in ("registration_country", "product_version", "deployment_label")})
    product.region_scope = scope or None
    audit(db, user, "product", product.id, SCOPE_ACTION, {
        **scope, "verification_reference": body.verification_reference,
        "publication_evidence_id": product.publication_evidence_id,
    })
    db.commit()
