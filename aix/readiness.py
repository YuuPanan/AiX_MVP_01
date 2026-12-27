"""Read-only local checks. Passing these never grants commercial approval."""

from os import environ

from pydantic import EmailStr, TypeAdapter
from sqlalchemy import exists, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .adapters.provider import provider_review
from .adapters.scanner import scan_file
from .db import engine, utcnow, verify_runtime_role, verify_schema
from .errors import BusinessError
from .models import LoginSession, Organization, Product, Resource, Supplier, User
from .release import release_identity, schema_head
from .services.accounts import SANDBOX_EMAIL_SUFFIX, staff_counts
from .services.catalog import paused_markets, published_products
from .services.catalog_review import gateway_issue, scope_ok
from .services.operations import current_assignments, FINANCE_CASES
from .settings import verified_regions_required


def market_checks(db, blockers):
    now = utcnow()
    paused = paused_markets(db)
    markets = {key: {"paused": key in paused, "published": 0, "matched": 0, "verified_matches": 0}
               for key in ("COMPUTE", "TOKEN_API")}
    strict = verified_regions_required()
    routes, report = {}, None
    if len(paused) == len(markets):
        blockers.append("all_paused")
    if "TOKEN_API" not in paused:
        routes, report = provider_review()
        if report["status"] == "blocked":
            blockers.append("provider")

    verified_pool = exists().where(
        Resource.product_id == Product.id, Resource.product_version == Product.version,
        Resource.verified_at.is_not(None), Resource.rights_valid_until > now,
    )
    products = published_products(now).join(Organization, Organization.id == Supplier.organization_id).add_columns(
        Organization.registration_country, verified_pool,
    )
    for product, registration, pool in db.execute(products.execution_options(yield_per=100)):
        row = markets[product.market]
        row["published"] += 1
        if row["paused"] or not scope_ok(product, registration, strict=strict):
            continue
        if product.market == "TOKEN_API":
            if gateway_issue(product, routes.get(product.id)):
                continue
        elif not pool:
            continue
        row["matched"] += 1
        if strict or scope_ok(product, registration, strict=True):
            row["verified_matches"] += 1
    if report is not None:
        report["unmatched_routes"] = len(routes) - markets["TOKEN_API"]["verified_matches"]
    if any(not row["paused"] and not row["matched"] for row in markets.values()):
        blockers.append("catalog")
    return markets, report


def system_checks(db: Session, schema: str, running: dict | None = None) -> dict:
    try:
        release = release_identity(schema)
        if running is not None and running != release:
            raise RuntimeError("Running release differs from the installed package")
        verify_schema(db, schema)
        verify_runtime_role(db.connection())
    except (RuntimeError, SQLAlchemyError):
        raise BusinessError(503, "Installation verification failed") from None
    blockers = []
    if not release["runtime_sha256"]:
        blockers.append("release")
    if environ.get("AIX_SCAN_MODE") != "bundled":
        blockers.append("fixture")
    try:
        scan_file(b"AIX pilot readiness scan\n")
    except BusinessError:
        blockers.append("scanner")
    if not verified_regions_required():
        blockers.append("region_policy")
    staff = staff_counts(db)
    if not staff["operations"] or not staff["finance"]:
        blockers.append("staff")
    if staff["admin"]:
        blockers.append("unrestricted_staff")
    markets, provider = market_checks(db, blockers)
    return {**release, "schema": schema, "status": "blocked" if blockers else "site_review_required",
            "blockers": blockers, "markets": markets, "staff": staff, "provider": provider}


def operator_plan(email: str, duty: str) -> dict:
    """Preview a named change on the host. Return only counts, never a directory or order data."""
    email = TypeAdapter(EmailStr).validate_python(email).lower()
    if email.endswith(SANDBOX_EMAIL_SUFFIX):
        raise ValueError("Sandbox account")
    with Session(engine()) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        user = db.scalar(select(User).where(User.email == email))
        if user and not user.is_operator:
            raise BusinessError(409, "Account belongs to a customer")
        if not user and duty == "disabled":
            raise BusinessError(404, "Operator not found")
        before = staff_counts(db)
        after = before.copy()
        current = None
        sessions = open_cases = handover = 0
        if user:
            current = user.operator_duty or "admin"
            after[current] -= 1
            now = utcnow()
            cases = current_assignments(now).subquery()
            open_cases, non_financial = db.execute(select(
                func.count(), func.count().filter(cases.c.kind.not_in(FINANCE_CASES)),
            ).where(cases.c.owner_id == user.id)).one()
            if current != duty:
                sessions = db.scalar(select(func.count()).select_from(LoginSession).where(
                    LoginSession.user_id == user.id, LoginSession.expires_at > now,
                ))
                if duty == "disabled":
                    handover = open_cases
                elif duty == "finance":
                    handover = non_financial
        after[duty] += 1
        return {
            "action": "unchanged" if current == duty else "change" if user else "create",
            "current": current, "target": duty, "before": before, "after": after,
            "sessions": sessions, "open_cases": open_cases, "handover": handover,
        }


def run_checks() -> dict:
    with Session(engine()) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return system_checks(db, schema_head())
