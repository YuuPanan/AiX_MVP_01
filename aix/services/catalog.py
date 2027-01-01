from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import Numeric, case, exists, func, or_, select
from sqlalchemy.orm import Session, contains_eager, undefer

from ..audit import audit
from ..db import utcnow
from ..domain.catalog import COMPUTE_UNITS, RIGHTS_KIND, TOKEN_UNITS
from ..errors import BusinessError
from ..models import MarketIntake, Organization, PilotIntake, Product, Resource, Supplier, SupplierEvidence, User
from ..settings import enabled_markets
from .accounts import require_independent_personal, require_role


def get_intake(db: Session, *, lock: Literal["shared", "exclusive"] | None = None) -> PilotIntake:
    intake = db.get(PilotIntake, 1, with_for_update={"read": lock == "shared"} if lock else None)
    if intake is None:
        raise BusinessError(503, "Pilot intake settings are unavailable")
    return intake


def market_settings(db: Session) -> dict[str, MarketIntake]:
    rows = {row.market: row for row in db.scalars(select(MarketIntake).execution_options(populate_existing=True))}
    if set(rows) != {"TOKEN_API", "COMPUTE"}:
        raise BusinessError(503, "Pilot intake settings are unavailable")
    return rows


def paused_markets(db: Session) -> set[str]:
    settings = market_settings(db)
    if get_intake(db).paused:
        return set(settings)
    enabled = enabled_markets()
    return {market for market, row in settings.items() if row.paused or market not in enabled}


def require_open_intake(db: Session, market: str) -> None:
    # Both types of pause take the singleton exclusively. Keep this shared lock through commit.
    if get_intake(db, lock="shared").paused:
        raise BusinessError(409, "Pilot intake is paused")
    setting = db.get(MarketIntake, market, populate_existing=True)
    if setting is None:
        raise BusinessError(503, "Pilot intake settings are unavailable")
    if setting.paused or market not in enabled_markets():
        raise BusinessError(409, "Market intake is paused")


def get_supplier(db: Session, supplier_id: str, *, lock: bool = False) -> Supplier:
    supplier = db.get(Supplier, supplier_id, with_for_update=lock)
    if supplier is None:
        raise BusinessError(404, "Supplier not found")
    return supplier


def check_supplier_access(db: Session, user: User, supplier: Supplier) -> None:
    if user.operator_duty == "finance":
        raise BusinessError(403, "Operations duty required")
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


def ownership_limit(db, supplier_id, reference, now):
    # Direct legacy uploads have no evidence record. Where one exists, a withdrawn or lapsed
    # right must not be restored by reusing its attachment or entering a later expiry.
    count, latest = db.execute(select(
        func.count(), func.max(SupplierEvidence.valid_until).filter(
            SupplierEvidence.revoked_at.is_(None), SupplierEvidence.reviewed_at.is_not(None),
        ),
    ).where(SupplierEvidence.supplier_id == supplier_id, SupplierEvidence.kind == "COMPUTE_RIGHTS",
            SupplierEvidence.reference == reference)).one()
    return (latest or now) if count else None


def restrict_resource_rights(db, user, evidence):
    """The supplier is locked by the caller. Retain prior verification, orders and holds."""
    db.flush()
    until = ownership_limit(db, evidence.supplier_id, evidence.reference, evidence.revoked_at)
    cutoff = max(evidence.revoked_at, until)
    for pool in db.scalars(select(Resource).where(
        Resource.product_id.in_(select(Product.id).where(Product.supplier_id == evidence.supplier_id)),
        Resource.ownership_reference == evidence.reference, Resource.rights_valid_until > cutoff,
    ).order_by(Resource.id).with_for_update()):
        audit(db, user, "compute_resource", pool.id, "RIGHTS_RESTRICTED", {
            "evidence_id": evidence.id, "previous_expiry": pool.rights_valid_until.isoformat(),
            "effective_expiry": cutoff.isoformat(),
        })
        pool.rights_valid_until = cutoff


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


def preferred_products(query, user):
    if user and user.workspace == "buyer" and user.supplier_regions is not None:
        query = query.where(Supplier.organization_id.in_(
            select(Organization.id).where(Organization.registration_country.in_(user.supplier_regions))
        ))
    return query


def get_published_product(db: Session, product_id: str, *, lock: bool = False) -> Product:
    if lock:
        supplier_id = db.scalar(select(Product.supplier_id).where(Product.id == product_id))
        if supplier_id is None:
            raise BusinessError(404, "Product not available")
        get_supplier(db, supplier_id, lock=True)
    query = published_products().where(Product.id == product_id)
    if lock:
        query = query.with_for_update(of=Product)
    product = db.scalar(query)
    if product is None:
        raise BusinessError(404, "Product not available")
    return product


def price_group():
    spec, info = Product.specification, Product.market_info
    # A GPU-hour price is per card. A fixed package also depends on its card count.
    return (
        Product.market, Product.currency, Product.unit,
        spec["gpu_model"].as_string(), spec["vram_gb"].as_integer(),
        case((Product.unit != "GPU_HOUR", spec["gpu_count"].as_integer())),
        spec["model"].as_string(), spec["model_version"].as_string(), spec["api_type"].as_string(),
        info["context_window"].as_integer(), info["rate_unit"].as_string(),
        case(((spec["api_type"].as_string() == "TEXT") & info["context_window"].as_integer().is_(None), Product.id)),
    )


def filtered_products(market, service_region, physical_region, gpu_model, currency, unit,
                      min_price, max_price, sort, q):
    if unit is not None and unit not in TOKEN_UNITS + COMPUTE_UNITS:
        raise BusinessError(422, "Unknown billing unit")
    if (min_price is not None or max_price is not None or sort in ("price_asc", "price_desc")) and (currency is None or unit is None):
        raise BusinessError(422, "Price filters and sorting require a currency and billing unit")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise BusinessError(422, "Minimum price exceeds maximum price")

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
        query = query.order_by(*price_group(), Product.unit_price.asc())
    if sort == "price_desc":
        query = query.order_by(*price_group(), Product.unit_price.desc())
    return query


def managed_product(db: Session, user: User, supplier_id: str, product_id: str, *, writing: bool) -> Product:
    supplier = get_supplier(db, supplier_id)
    # Membership changes lock this organization. Recheck after scanning under the same lock.
    org = db.get(Organization, supplier.organization_id, with_for_update={"read": True})
    require_role(db, user, org.id, "OWNER", "SUPPLIER")
    if writing:
        require_independent_personal(db, org)
    query = select(Product).where(Product.id == product_id, Product.supplier_id == supplier.id)
    product = db.scalar(query.with_for_update() if writing else query.options(undefer(Product.cover_image)))
    if product is None:
        raise BusinessError(404, "Product not found")
    return product


def monthly_estimate(inputs: int, outputs: int):
    # PostgreSQL NUMERIC handles both sorting and display. A NULL component propagates.
    info = Product.market_info
    scale = case(
        {"MILLION_TOKEN": Decimal("0.000001"), "THOUSAND_TOKEN": Decimal("0.001"), "SINGLE_TOKEN": Decimal(1)},
        value=info["rate_unit"].as_string(),
    )
    incoming = info["input_price"].as_string().cast(Numeric)
    outgoing = info["output_price"].as_string().cast(Numeric)
    total = (incoming * inputs + outgoing * outputs) * scale
    # A positive estimate below one cent is distinct from a free service.
    return case((total < Decimal("0.01"), total), else_=func.round(total, 2))
