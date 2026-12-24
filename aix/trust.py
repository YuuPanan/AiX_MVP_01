from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import utcnow
from .dependencies import DB
from .domain.catalog import Market
from .models import Order, Resource, SupplierEvidence
from .services.catalog import get_published_product
from .services.metrics import compute_metrics, ObservationWindow, ServiceMetric, token_metrics, WINDOW_DAYS


router = APIRouter(tags=["Trust"])


class ReviewedEvidence(BaseModel):
    kind: str
    status: Literal["ACTIVE", "EXPIRED", "REVOKED"]
    reviewed_at: AwareDatetime
    valid_until: AwareDatetime | None


class ProductTrust(BaseModel):
    market: Market
    product_version: int
    window: ObservationWindow
    status: Literal["Insufficient Data", "Observed"]
    sample_count: int
    sample_unit: Literal["gateway_attempt", "order_and_event"]
    updated_at: AwareDatetime | None
    evidence: list[ReviewedEvidence]
    metrics: list[ServiceMetric]


def evidence_status(valid_until: datetime | None, revoked_at: datetime | None, now: datetime):
    if revoked_at is not None:
        return "REVOKED"
    return "EXPIRED" if valid_until is not None and valid_until <= now else "ACTIVE"


def reviewed_evidence(db: Session, product, now: datetime) -> list[ReviewedEvidence]:
    reviewed = db.scalars(select(SupplierEvidence).where(
        SupplierEvidence.supplier_id == product.supplier_id, SupplierEvidence.reviewed_at.is_not(None),
    ).order_by(SupplierEvidence.reviewed_at.desc(), SupplierEvidence.id).limit(20))
    result = [
        ReviewedEvidence(kind=row.kind, reviewed_at=row.reviewed_at, valid_until=row.valid_until,
                         status=evidence_status(row.valid_until, row.revoked_at, now))
        for row in reviewed
    ]
    if product.market == "COMPUTE":
        pools = db.scalars(select(Resource).where(
            Resource.product_id == product.id, Resource.product_version == product.version,
            Resource.verified_at.is_not(None),
        ).order_by(Resource.verified_at.desc(), Resource.id).limit(20))
        for pool in pools:
            for kind in ("GPU_POOL_OWNERSHIP", "GPU_POOL_BENCHMARK"):
                result.append(ReviewedEvidence(
                    kind=kind, reviewed_at=pool.verified_at, valid_until=pool.rights_valid_until,
                    status=evidence_status(pool.rights_valid_until, None, now),
                ))
    return result


@router.get("/products/{product_id}/trust", response_model=ProductTrust)
def read_product_trust(product_id: str, db: DB) -> ProductTrust:
    now = utcnow()
    product = get_published_product(db, product_id)
    window = ObservationWindow(start=now - timedelta(days=WINDOW_DAYS), end=now)
    scope = (
        Order.market == product.market,
        Order.supplier_id == product.supplier_id,
        Order.supplier_organization_id == product.supplier.organization_id,
        Order.snapshot["product_id"].as_string() == product.id,
        Order.snapshot["product_version"].as_string() == str(product.version),
    )
    if product.market == "TOKEN_API":
        samples, updated_at, metrics = token_metrics(db, scope, window)
        unit = "gateway_attempt"
    else:
        samples, updated_at, metrics = compute_metrics(db, scope, window)
        unit = "order_and_event"
    return ProductTrust(
        market=product.market, product_version=product.version, window=window, updated_at=updated_at, sample_unit=unit,
        status="Observed" if samples else "Insufficient Data", sample_count=samples,
        evidence=reviewed_evidence(db, product, now), metrics=metrics,
    )
