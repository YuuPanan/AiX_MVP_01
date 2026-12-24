"""Published offers and non-binding purchasing estimates. No order writes here."""

from collections import defaultdict
from datetime import UTC, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy import and_, exists, func, literal, select

from .audit import audit
from .db import utcnow
from .dependencies import CurrentUser, DB, PriceBound
from .domain.catalog import Currency, Industry, Market, MarketInfo, Name, ProductView, RateUnit, Region, RIGHTS_KIND
from .domain.compute import free_cards
from .domain.regions import COUNTRIES, RegionCode
from .models import AuditLog, Order, Organization, Product, Resource, RFQ, Supplier, SupplierEvidence
from .services.catalog import (
    filtered_products, managed_product, monthly_estimate, preferred_products, price_group, published_products,
)
from .services.metrics import compute_metrics, ObservationWindow, token_metrics, WINDOW_DAYS
from .services.regions import annotate_regions
from .services.reservations import occupied_periods

router = APIRouter(tags=["Market"])
Volume = Annotated[int | None, Query(ge=0, le=999_999_999_999_999)]
Sort = Literal["name", "supplier", "price_asc", "price_desc", "estimate_asc", "estimate_desc"]


class Offer(ProductView):
    monthly_estimate: str | None = None
    registered_gpus: int | None = None
    available_gpus: int | None = None


@router.patch("/suppliers/{supplier_id}/products/{product_id}/market-info", response_model=ProductView)
def edit_market_info(supplier_id: str, product_id: str, body: MarketInfo, db: DB, user: CurrentUser) -> Product:
    product = managed_product(db, user, supplier_id, product_id, writing=True)
    # Omitted keys keep their last value. Only an explicit null clears a published field.
    fields = {**(product.market_info or {}), **body.model_dump(mode="json", exclude_unset=True)}
    info = MarketInfo.model_validate(fields)
    product.market_info = info.for_product(product.market, product.unit, product.specification.get("api_type"))
    audit(db, user, "product", product.id, "product.market_info_updated")
    db.commit()
    return product


def annotate_capacity(db, rows, start, end, now):
    products = {p.id: p for p in rows}
    if not products:
        return
    for row in rows:
        row.registered_gpus = 0
        if start and row.unit == "GPU_HOUR":
            row.available_gpus = 0
    assets = db.execute(
        select(Resource.id, Resource.product_id, Resource.gpu_count, Resource.verified_at,
               Resource.rights_valid_until, SupplierEvidence.valid_until)
        .join(Product, Product.id == Resource.product_id)
        .join(SupplierEvidence, SupplierEvidence.id == Product.publication_evidence_id)
        .where(Resource.product_id.in_(products), Resource.product_version == Product.version)
    )
    eligible = {}
    for asset in assets:
        product = products[asset.product_id]
        product.registered_gpus += asset.gpu_count
        if (product.available_gpus is not None and asset.verified_at and asset.rights_valid_until >= end
                and asset.valid_until and asset.valid_until >= end):
            eligible[asset.id] = asset
    if not eligible:
        return
    periods = defaultdict(list)
    for row in occupied_periods(db, list(eligible), start, end, now):
        periods[row.resource_id].append(row)
    for asset in eligible.values():
        # An order is allocated to one resource, never the sum of disjoint pools.
        free = free_cards(asset.gpu_count, start, end, periods[asset.id])
        product = products[asset.product_id]
        product.available_gpus = max(product.available_gpus, free)


@router.get("/market/offers")
def offers(
    db: DB, user: CurrentUser, market: Market,
    service_region: Region | None = None, physical_region: Region | None = None,
    gpu_model: Name | None = None, api_type: Literal["TEXT", "IMAGE"] | None = None,
    currency: Currency | None = None, unit: Annotated[str | None, Query(max_length=16)] = None,
    rate_unit: RateUnit | None = None, min_price: PriceBound = None, max_price: PriceBound = None,
    monthly_input: Volume = None, monthly_output: Volume = None, sort: Sort = "name",
    starts_at: AwareDatetime | None = None, duration_hours: Annotated[int | None, Query(ge=1, le=2160)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None, industry: Industry | None = None,
    supplier_id: Annotated[str | None, Query(max_length=36)] = None,
    mapped_only: bool = False, required_deployment_country: RegionCode | None = None,
    ids: Annotated[str | None, Query(max_length=250)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25, offset: Annotated[int, Query(ge=0)] = 0,
):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    query = filtered_products(market, service_region, physical_region, gpu_model, currency, unit,
                              min_price, max_price, sort, q)
    query = preferred_products(query, user)
    if ids is not None:
        query = query.where(Product.id.in_(ids.split(",")))
    if supplier_id:
        query = query.where(Product.supplier_id == supplier_id)
    if industry:
        query = query.where(Product.market_info["industry"].as_string() == industry)
    now = utcnow()
    end = None
    estimate = literal(None)
    unmapped = 0
    if mapped_only:
        if market != "COMPUTE":
            raise HTTPException(422, "Map view requires a compute product")
        latitude = Product.market_info["map_latitude"].as_integer()
        missing = query.where(latitude.is_(None)).order_by(None).with_only_columns(func.count(), maintain_column_froms=True)
        unmapped = db.scalar(missing)
        query = query.where(latitude.is_not(None))
    if (monthly_input is None) != (monthly_output is None):
        raise HTTPException(422, "Specify both monthly token volumes")
    if market == "TOKEN_API":
        if gpu_model or starts_at or duration_hours:
            raise HTTPException(422, "GPU filters require a compute product")
        if api_type:
            query = query.where(Product.specification["api_type"].as_string() == api_type)
        if rate_unit:
            query = query.where(Product.market_info["rate_unit"].as_string() == rate_unit)
        if monthly_input is not None:
            estimate = monthly_estimate(monthly_input, monthly_output)
    else:
        if api_type or rate_unit or monthly_input is not None:
            raise HTTPException(422, "API filters require a model product")
        if (starts_at is None) != (duration_hours is None):
            raise HTTPException(422, "Specify both rental start and duration")
        if starts_at:
            try:
                starts_at = starts_at.astimezone(UTC)
                end = starts_at + timedelta(hours=duration_hours)
            except OverflowError:
                raise HTTPException(422, "Compute schedule exceeds the supported date range") from None
            if starts_at <= now:
                raise HTTPException(422, "Compute schedule must start in the future")
    if sort == "supplier":
        query = query.order_by(Supplier.name, Supplier.id)
    if sort.startswith("estimate_"):
        if currency is None or monthly_input is None or rate_unit is None:
            raise HTTPException(422, "Estimate sorting requires currency, rate basis and both volumes")
        order = estimate.asc() if sort == "estimate_asc" else estimate.desc()
        query = query.order_by(*price_group(), order.nulls_last())
    query = query.add_columns(estimate, func.count().over()).order_by(Product.name, Product.id)
    data = db.execute(query.limit(limit).offset(offset)).all()
    total = data[0][2] if data else 0
    if offset and not data:
        total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = []
    annotate_regions(db, user, [row[0] for row in data], required_deployment_country)
    for product, cost, _ in data:
        item = Offer.model_validate(product)
        if cost is not None:
            item.monthly_estimate = format(cost, ".2f")
        rows.append(item)
    if market == "COMPUTE":
        annotate_capacity(db, rows, starts_at, end, now)
    return {"total": total, "items": rows, "unmapped": unmapped}


@router.get("/market/suppliers")
def supplier_cards(
    db: DB, user: CurrentUser, supplier_id: Annotated[str | None, Query(max_length=36)] = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=12)] = 3,
):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    now = utcnow()
    visible = preferred_products(published_products(now), user)
    if supplier_id:
        visible = visible.where(Product.supplier_id == supplier_id)
    products = visible.with_only_columns(
        Product.id, Product.supplier_id, Product.version, Product.service_region, Product.has_cover.label("cover"),
    ).subquery()
    query = select(
        Supplier.id, Supplier.name, Supplier.market, Supplier.introduction, Organization.registration_country,
        func.count().label("products"), func.min(products.c.id).filter(products.c.cover).label("cover_id"),
        func.array_agg(func.distinct(products.c.service_region)).label("regions"), func.count().over(),
    ).join(Organization, Organization.id == Supplier.organization_id).join(
        products, products.c.supplier_id == Supplier.id,
    ).group_by(Supplier.id, Organization.id).order_by(Supplier.name, Supplier.id)
    rows = db.execute(query.limit(limit).offset(offset)).all()
    window = ObservationWindow(start=now - timedelta(days=WINDOW_DAYS), end=now)
    cards = []
    for row in rows:
        # Use the same observation definitions as Trust, scoped to currently public versions.
        scope = (Order.supplier_id == row.id, exists(select(products.c.id).where(
            products.c.id == Order.snapshot["product_id"].as_string(),
            products.c.version == Order.snapshot["product_version"].as_integer(),
        )))
        measure = compute_metrics if row.market == "COMPUTE" else token_metrics
        _, _, metrics = measure(db, scope, window)
        cards.append({
            "id": row.id, "name": row.name, "market": row.market,
            "registration_country": row.registration_country if row.registration_country in COUNTRIES else None,
            "service_regions": sorted(row.regions), "product_count": row.products, "cover_id": row.cover_id,
            "evidence": RIGHTS_KIND[row.market], "window_days": WINDOW_DAYS,
            "metrics": {m.key: m.value for m in metrics},
        })
    if supplier_id and cards:
        cards[0]["introduction"] = rows[0].introduction
        # Aggregate verified capacity by public location. Never expose resource IDs or evidence references.
        if cards[0]["market"] == "COMPUTE":
            pools = select(Resource.physical_region.label("region"), Resource.gpu_model.label("model"),
                           func.sum(Resource.gpu_count).label("cards")).join(products, and_(
                               products.c.id == Resource.product_id, products.c.version == Resource.product_version,
                           )).where(Resource.verified_at.is_not(None), Resource.rights_valid_until > now
                           ).group_by(Resource.physical_region, Resource.gpu_model).order_by(
                               Resource.physical_region, Resource.gpu_model)
            cards[0]["locations"] = [dict(row) for row in db.execute(pools).mappings()]
        else:
            region = Product.market_info["deployment_region"].as_string()
            locations = visible.with_only_columns(region.label("region")).where(region.is_not(None)).distinct()
            cards[0]["locations"] = [{"region": name} for name in sorted(db.scalars(locations))]
    return {"items": cards, "total": rows[0][-1] if rows else 0}


@router.get("/market/directory")
def directory(db: DB, user: CurrentUser, market: Market | None = None):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    visible = preferred_products(published_products(), user)
    if market:
        visible = visible.where(Product.market == market)
    spec = Product.specification
    info = Product.market_info
    base = visible.with_only_columns(
        Supplier.id.label("supplier"), Supplier.name, Product.market, Product.service_region,
        func.coalesce(spec["physical_region"].as_string(), info["deployment_region"].as_string()).label("region"),
        spec["gpu_model"].as_string().label("gpu"), Product.currency, Product.unit, Product.unit_price,
    ).subquery()
    vendors = db.execute(select(base.c.supplier, base.c.name, base.c.market).distinct()
                         .order_by(base.c.name, base.c.supplier))
    regions = db.execute(select(base.c.service_region, base.c.region, base.c.gpu).distinct()).all()
    prices = db.execute(select(base.c.currency, base.c.unit, func.min(base.c.unit_price), func.max(base.c.unit_price))
                        .group_by(base.c.currency, base.c.unit))
    return {
        "supplier_regions": user.supplier_regions,
        "deployment_countries": COUNTRIES,
        "suppliers": [{"id": sid, "name": name, "market": kind} for sid, name, kind in vendors],
        "service_regions": sorted({s for s, _, _ in regions if s}),
        "physical_regions": sorted({r for _, r, _ in regions if r}),
        "gpu_models": sorted({g for _, _, g in regions if g}),
        "prices": {currency + "/" + unit: [format(lo, "f"), format(hi, "f")] for currency, unit, lo, hi in prices},
    }


@router.get("/market/featured", response_model=list[ProductView])
def featured(db: DB, user: CurrentUser, tab: Literal["popular", "low", "performance", "latest"]):
    if user.workspace != "buyer":
        raise HTTPException(403, "Buyer workspace required")
    query = preferred_products(published_products(), user)
    if tab == "popular":
        recent = select(RFQ.product_id, func.count().label("requests")).where(
            RFQ.created_at >= utcnow() - timedelta(days=30)
        ).group_by(RFQ.product_id).subquery()
        query = query.join(recent, recent.c.product_id == Product.id).order_by(recent.c.requests.desc())
    elif tab == "latest":
        first = select(AuditLog.entity_id, func.min(AuditLog.created_at).label("published")).where(
            AuditLog.entity_type == "product", AuditLog.action == "product.published"
        ).group_by(AuditLog.entity_id).subquery()
        query = query.join(first, first.c.entity_id == Product.id).order_by(first.c.published.desc())
    else:
        # Rank within comparable groups. Interleave groups by rank, never by raw price across currencies.
        if tab == "low":
            group = price_group()
            value = Product.unit_price.asc()
        else:
            group = (Product.market,)
            capacity = func.coalesce(Product.specification["vram_gb"].as_integer(),
                                     Product.market_info["context_window"].as_integer())
            query = query.where(capacity.is_not(None))
            value = capacity.desc()
        rank = func.row_number().over(partition_by=group, order_by=(value, Product.id))
        query = query.order_by(rank, *group)
    products = list(db.scalars(query.order_by(Product.name, Product.id).limit(4)))
    annotate_regions(db, user, products)
    return products
