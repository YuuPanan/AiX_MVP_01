"""Read-only local checks. Passing these never grants commercial approval."""

from os import environ

from sqlalchemy import exists, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .adapters.provider import provider_product_prefixes, read_provider_settings
from .adapters.scanner import scan_file
from .db import engine, utcnow, verify_runtime_role, verify_schema
from .domain.regions import COUNTRIES, scope_changed
from .domain.usage import supports_gateway
from .errors import BusinessError
from .models import Organization, Product, Resource, Supplier, User
from .release import release_identity, schema_head
from .services.catalog import paused_markets, published_products
from .settings import IMAGE_PROVIDER_PREFIX, verified_regions_required


def configured_routes():
    routes = {}
    for product_id, prefix in provider_product_prefixes().items():
        provider = read_provider_settings(prefix)
        host = provider.endpoint.host.rstrip(".").lower()
        placeholder = host.endswith((".invalid", ".test", ".example", ".localhost")) or host in (
            "localhost", "127.0.0.1", "::1", "example.com", "example.org", "example.net",
        )
        if placeholder or not provider.country or provider.key.strip() == "staging-bootstrap-only":
            continue
        routes[product_id] = (provider.country, provider.model_version, "IMAGE" if prefix == IMAGE_PROVIDER_PREFIX else "TEXT")
    return routes


def market_checks(db, blockers):
    now = utcnow()
    paused = paused_markets(db)
    markets = {key: {"paused": key in paused, "published": 0, "matched": 0} for key in ("COMPUTE", "TOKEN_API")}
    routes = {}
    if len(paused) == len(markets):
        blockers.append("all_paused")
    if "TOKEN_API" not in paused:
        try:
            routes = configured_routes()
        except BusinessError:
            pass
        if not routes:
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
        scope = product.region_scope or {}
        country = scope.get("deployment_country")
        if (row["paused"] or registration not in COUNTRIES or country not in COUNTRIES
                or not scope.get("service_countries") or scope_changed(product, registration, verified_only=verified_regions_required())):
            continue
        if product.market == "TOKEN_API":
            route = routes.get(product.id)
            if not route or route[0] != country or not supports_gateway(product.specification, product.unit, *route[1:]):
                continue
        elif not pool:
            continue
        row["matched"] += 1
    if any(not row["paused"] and not row["matched"] for row in markets.values()):
        blockers.append("catalog")
    return markets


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
    duties = set(db.scalars(select(User.operator_duty).where(User.is_operator.is_(True)).distinct()))
    if not {"operations", "finance"} <= duties:
        blockers.append("staff")
    if None in duties:
        blockers.append("unrestricted_staff")
    markets = market_checks(db, blockers)
    return {**release, "schema": schema, "status": "blocked" if blockers else "site_review_required",
            "blockers": blockers, "markets": markets}


def run_checks() -> dict:
    with Session(engine()) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return system_checks(db, schema_head())
