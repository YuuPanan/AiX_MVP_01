"""Supplier reporting from order creation, verified billing entries and recorded usage."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, localcontext
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Date, func, literal, select

from .db import utcnow
from .dependencies import CurrentUser, DB
from .models import Order, Payment, Refund, Reservation, Usage
from .services.accounts import require_role
from .services.orders import SELLERS

router = APIRouter(prefix="/organizations/{organization_id}", tags=["Supplier monitor"])
Metric = Literal["orders", "revenue", "usage", "order_amount", "reserved_hours"]
Period = Literal["7D", "30D", "90D", "1Y"]
DAYS = {"7D": 7, "30D": 30, "90D": 90, "1Y": 365}


class DayValue(BaseModel):
    day: date
    value: Decimal


class ProductValue(BaseModel):
    id: str
    name: str
    value: Decimal


class Series(BaseModel):
    kind: Literal["orders", "verified_paid", "verified_refunded", "usage", "order_amount", "reserved_hours"]
    unit: str
    total: Decimal
    days: list[DayValue]
    products: list[ProductValue]


class Analytics(BaseModel):
    start: date
    as_of: datetime
    series: list[Series]


@router.get("/supplier-analytics")
def analytics(organization_id: str, db: DB, user: CurrentUser,
              metric: Metric = "orders", period: Period = "30D") -> Analytics:
    require_role(db, user, organization_id, *SELLERS)
    now = utcnow().astimezone(UTC)
    start = datetime.combine(now.date() - timedelta(days=DAYS[period] - 1), time.min, UTC)
    product = Order.snapshot["product_id"].as_string()
    name = Order.snapshot["name"].as_string()

    def aggregate(kind, timestamp, unit, value, source=None, *conditions):
        day = func.timezone("UTC", timestamp).cast(Date)
        query = select(literal(kind).label("kind"), unit.label("unit"), day.label("day"),
                       product.label("product"), name.label("name"), value.label("value")).select_from(Order)
        if source is not None:
            query = query.join(source, source.order_id == Order.id)
        return query.where(Order.supplier_organization_id == organization_id,
                           timestamp >= start, timestamp < now, *conditions).group_by(day, unit, product, name)

    if metric == "orders":
        query = aggregate("orders", Order.created_at, literal("ORDER"), func.count(Order.id.distinct()))
    elif metric == "order_amount":
        query = aggregate("order_amount", Order.created_at, Order.currency, func.sum(Order.amount))
    elif metric == "reserved_hours":
        # One reservation per order. Attribute its full booked window to order creation, not metered usage.
        hours = func.extract("epoch", Reservation.ends_at - Reservation.starts_at) / 3600
        query = aggregate("reserved_hours", Order.created_at, literal("GPU_HOUR"),
                          func.trim_scale(func.sum(Reservation.gpu_count * hours)), Reservation,
                          Order.market == "COMPUTE", Reservation.status.in_(("CONFIRMED", "PROVISIONED")))
    elif metric == "revenue":
        # Separate statement events. A join across payments and refunds would duplicate receipts.
        query = aggregate("verified_paid", Payment.verified_at, Payment.currency, func.sum(Payment.amount),
                          Payment).union_all(
            aggregate("verified_refunded", Refund.confirmed_at, Order.currency, func.sum(Refund.amount),
                      Refund, Refund.state == "PROCESSED"))
    else:
        query = aggregate("usage", Usage.settled_at, Usage.unit, func.sum(Usage.units), Usage,
                          Order.market == "TOKEN_API", Usage.status == "RECORDED", Usage.units >= 0,
                          Usage.unit == Order.snapshot["unit"].as_string())

    # One grouped result is the source for both totals and breakdowns, even during new activity.
    groups = {}
    with localcontext() as context:
        context.prec = 38
        for row in db.execute(query.order_by("kind", "unit", "day", "product", "name")):
            days, products = groups.setdefault((row.kind, row.unit), ({}, {}))
            days[row.day] = days.get(row.day, Decimal(0)) + row.value
            item = products.setdefault(row.product, ProductValue(id=row.product, name=row.name, value=0))
            item.name = row.name
            item.value += row.value
        series = [
            Series(kind=kind, unit=unit, total=sum(days.values()),
                   days=[DayValue(day=d, value=v) for d, v in days.items()],
                   products=sorted(products.values(), key=lambda p: (-p.value, p.id)))
            for (kind, unit), (days, products) in groups.items()
        ]
    return Analytics(start=start.date(), as_of=now, series=series)
