from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .audit import AuditLog
from .catalog import Market, SupplierEvidence, get_published_product
from .db import DB, utcnow
from .fulfillment import Provision, Reservation, Resource, SLAEvent
from .procurement import Order, Payment
from .token import Usage


router = APIRouter(tags=["Trust"])
WINDOW_DAYS = 30


class ObservationWindow(BaseModel):
    start: AwareDatetime
    end: AwareDatetime
    days: Literal[30] = WINDOW_DAYS


class ReviewedEvidence(BaseModel):
    kind: str
    status: Literal["ACTIVE", "EXPIRED", "REVOKED"]
    reviewed_at: AwareDatetime
    valid_until: AwareDatetime | None


class ServiceMetric(BaseModel):
    key: str
    value: int | float | None
    sample_count: int
    definition: str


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


def metric(key: str, value: int | float | None, samples: int, definition: str) -> ServiceMetric:
    return ServiceMetric(key=key, value=value if samples else None, sample_count=samples, definition=definition)


def token_metrics(db: Session, product_scope, window: ObservationWindow):
    success = (
        (Usage.status == "RECORDED") & Usage.review_reason.is_(None) & Usage.reconciliation_reference.is_(None)
    )
    latency = success & Usage.elapsed_ms.is_not(None)
    headers_latency = success & Usage.streamed & Usage.upstream_headers_ms.is_not(None)
    first_content = success & Usage.streamed & Usage.first_content_ms.is_not(None)
    (total, successes, errors, timeouts, interruptions, latency_samples, p95,
     headers_samples, headers_p95, content_samples, content_p95, updated) = db.execute(select(
        func.count(), func.count().filter(success),
        func.count().filter(Usage.review_reason.in_(("UPSTREAM_ERROR", "INVALID_RESPONSE"))),
        func.count().filter(Usage.review_reason == "TIMEOUT"),
        func.count().filter(Usage.review_reason.in_(("INTERRUPTED", "CLIENT_DISCONNECT"))),
        func.count().filter(latency),
        func.percentile_disc(0.95).within_group(Usage.elapsed_ms).filter(latency),
        func.count().filter(headers_latency),
        func.percentile_disc(0.95).within_group(Usage.upstream_headers_ms).filter(headers_latency),
        func.count().filter(first_content),
        func.percentile_disc(0.95).within_group(Usage.first_content_ms).filter(first_content),
        func.max(func.greatest(Usage.created_at, Usage.settled_at)),
    ).join(Order, Order.id == Usage.order_id).where(
        *product_scope, Usage.created_at.between(window.start, window.end),
    )).one()
    return total, updated, [
        metric("token_attempts", total, total, "网关已登记的上游尝试。鉴权拒绝、输入不合规和幂等重放不计。"),
        metric("token_successes", successes, total, "首次上游响应通过校验并记录用量的次数。"),
        metric("token_success_rate", round(100 * successes / total, 2) if total else None, total,
               "首次响应成功的次数 ÷ 已登记尝试次数 × 100%。错误、超时、中断和未判定尝试均计入分母。"),
        metric("token_errors", errors, total, "上游返回错误、连接失败或响应校验失败。对账结案后仍计入。"),
        metric("token_timeouts", timeouts, total, "上游超时。对账结案后仍计入。"),
        metric("token_interruptions", interruptions, total, "调用未取得有效流式终态或客户端断开。对账结案后仍计入。"),
        metric("token_unknown", total - successes - errors - timeouts - interruptions, total,
               "未留下可判定的首次调用结果，含仍在处理的尝试。"),
        metric("token_success_p95_ms", p95, latency_samples, "仅使用记录了耗时的成功响应，取第 95 百分位（毫秒）。"),
        metric("token_stream_headers_p95_ms", headers_p95, headers_samples,
               "成功流式调用中，从网关开始请求上游到收到响应头的第 95 百分位（毫秒）。"),
        metric("token_stream_first_content_p95_ms", content_p95, content_samples,
               "成功流式调用中，从网关开始请求上游到收到首段文本的第 95 百分位（毫秒）。"),
    ]


def compute_metrics(db: Session, product_scope, window: ObservationWindow):
    observed_at = func.coalesce(Provision.recorded_at, Reservation.starts_at)
    opening_proven = Provision.opened_at.is_not(None) & Provision.opening_attachment_id.is_not(None)
    acceptance_at = select(func.max(AuditLog.created_at)).where(
        AuditLog.entity_type == "order", AuditLog.entity_id == Order.id, AuditLog.action == "delivery.accepted",
        AuditLog.created_at <= window.end,
    ).correlate(Order).scalar_subquery()
    orders = select(
        observed_at.label("observed_at"), opening_proven.label("opening_proven"), acceptance_at.label("accepted_at"),
    ).select_from(Order).join(Payment, Payment.order_id == Order.id).outerjoin(
        Reservation, Reservation.order_id == Order.id,
    ).outerjoin(Provision, Provision.order_id == Order.id).where(
        *product_scope, Payment.bank_credited_at.is_not(None), observed_at.between(window.start, window.end),
    ).subquery()
    openings, proved, accepted, opening_updated = db.execute(select(
        func.count(), func.count().filter(orders.c.opening_proven),
        func.count().filter(orders.c.accepted_at.is_not(None)),
        func.max(func.greatest(orders.c.observed_at, orders.c.accepted_at)),
    )).one()
    sla_count, outages, breaches, recoveries, sla_updated = db.execute(select(
        func.count(),
        func.count().filter(SLAEvent.kind == "OUTAGE"),
        func.count().filter(SLAEvent.kind == "SLA_BREACH"),
        func.count().filter(SLAEvent.kind == "RECOVERY"),
        func.max(SLAEvent.occurred_at),
    ).join(Order, Order.id == SLAEvent.order_id).where(
        *product_scope, SLAEvent.occurred_at.between(window.start, window.end),
    )).one()
    reviews, review_updated = db.execute(select(func.count(), func.max(AuditLog.created_at)).join(
        Order, Order.id == AuditLog.entity_id,
    ).where(
        *product_scope, AuditLog.entity_type == "order", AuditLog.action == "COMPUTE_CAPACITY_REVIEW",
        AuditLog.created_at.between(window.start, window.end),
    )).one()
    updated = max((time for time in (opening_updated, sla_updated, review_updated) if time is not None), default=None)
    return openings + sla_count + reviews, updated, [
        metric("compute_opening_orders", openings, openings, "已独立核验到账，开通登记或预留开始落在统计窗口内的订单。"),
        metric("compute_opened_orders", proved, openings, "上述订单中已登记开通时间与开通附件的数量。"),
        metric("compute_opening_rate", round(100 * proved / openings, 2) if openings else None, openings,
               "有开通证据的订单数 ÷ 统计窗口内的已到账开通观察订单数 × 100%。"),
        metric("compute_accepted_orders", accepted, openings, "上述订单中有买家验收事件的数量。"),
        metric("compute_capacity_reviews", reviews, reviews, "进入算力容量复核的审计事件。重复发生和已解决的复核仍计入。"),
        metric("compute_outages", outages, sla_count, "已登记的服务中断事件。"),
        metric("compute_sla_breaches", breaches, sla_count, "已登记的 SLA 未达标事件。"),
        metric("compute_recoveries", recoveries, sla_count, "已登记的恢复事件。"),
    ]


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
