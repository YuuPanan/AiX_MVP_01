from csv import writer
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO
from itertools import groupby
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import AwareDatetime, BaseModel, StringConstraints
from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .audit import audit
from .db import utcnow
from .dependencies import CurrentUser, DB
from .domain.catalog import Currency
from .domain.compute import ComputeReservationSummary
from .domain.trade import csv_cell, Fees, StatementView, ZERO
from .domain.wallet import build_wallet, WalletReport
from .models import Order, Payment, PaymentReceipt, ProcurementBudget, Refund, Reservation
from .services.accounts import require_role
from .services.billing import statement
from .services.orders import BUYERS
from .services.reservations import reservation_summary
from .services.wallet import wallet_events

router = APIRouter(prefix="/organizations/{organization_id}", tags=["Purchasing"])
Month = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
PURCHASERS = (*BUYERS, "FINANCE")


class BudgetInput(BaseModel):
    month: Month
    currency: Currency
    amount: Fees


class PriceHistory(StatementView):
    created_at: AwareDatetime
    market: str
    supplier_id: str
    supplier_name: str | None
    product_id: str | None
    product_name: str | None
    product_version: int | None
    unit: str | None
    unit_price: Decimal | None
    quantity: Decimal | None


class PriceHistoryView(PriceHistory):
    compute_reservation: ComputeReservationSummary | None


class OrderTotals(BaseModel):
    currency: str
    order_count: int = 0
    ordered_amount: Decimal = ZERO
    verified_paid: Decimal = ZERO
    verified_refunded: Decimal = ZERO
    net_spent: Decimal = ZERO

    def include(self, row: StatementView) -> None:
        self.order_count += 1
        self.ordered_amount += row.amount
        self.verified_paid += row.verified_paid
        self.verified_refunded += row.verified_refunded
        self.net_spent += row.verified_paid - row.verified_refunded


class CurrencyBudget(OrderTotals):
    budget: Decimal | None = None
    remaining_budget: Decimal | None = None


class SupplierTotals(OrderTotals):
    supplier_id: str
    supplier_name: str | None
    completed_count: int = 0


class ProcurementReport(BaseModel):
    month: Month
    currencies: list[CurrencyBudget]
    suppliers: list[SupplierTotals]
    history: list[PriceHistoryView]
    next_offset: int | None


def month_bounds(value: str | None) -> tuple[datetime, datetime]:
    if value is None:
        start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        year, month = map(int, value.split("-"))
        if not 1 <= year <= 9998:
            raise HTTPException(422, "Invalid procurement month")
        start = datetime(year, month, 1, tzinfo=UTC)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


@router.get("/wallet", response_model=WalletReport)
def read_wallet(
    organization_id: str, db: DB, user: CurrentUser, currency: Currency = "USD", month: Month | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0,
) -> WalletReport:
    require_role(db, user, organization_id, *BUYERS)
    start, end = month_bounds(month)
    events = wallet_events(db, organization_id, currency, start, end)
    return build_wallet(start.strftime("%Y-%m"), currency, events, offset=offset, limit=limit)


def history_rows(db: Session, organization_id: str, start: datetime, end: datetime):
    now = utcnow()
    query = select(Order, Payment, PaymentReceipt.amount, Refund, Reservation).select_from(Order).outerjoin(
        Payment, Payment.order_id == Order.id,
    ).outerjoin(PaymentReceipt, and_(
        PaymentReceipt.order_id == Order.id, PaymentReceipt.state == "PENDING", Order.state == "PAYMENT_PENDING",
    )).outerjoin(Refund, Refund.order_id == Order.id).outerjoin(Reservation, Reservation.order_id == Order.id).where(
        Order.buyer_organization_id == organization_id, Order.created_at >= start, Order.created_at < end,
    ).order_by(Order.created_at.desc(), Order.id)

    # The joined read keeps payment, receipts and refunds in a single database snapshot.
    for _, records in groupby(db.execute(query).yield_per(500), key=lambda row: row[0].id):
        order, payment, pending, first_refund, hold = next(records)
        refunds = [first_refund] if first_refund is not None else []
        refunds.extend(row[3] for row in records if row[3] is not None)
        bill = statement(order, payment, refunds, pending)
        snapshot = order.snapshot
        yield PriceHistoryView(
            **bill.model_dump(), compute_reservation=reservation_summary(hold, now),
            created_at=order.created_at, market=order.market, supplier_id=order.supplier_id,
            supplier_name=snapshot.get("supplier_organization_name"), product_id=snapshot.get("product_id"),
            product_name=snapshot.get("name"), product_version=snapshot.get("product_version"),
            unit=snapshot.get("unit"), unit_price=snapshot.get("unit_price"), quantity=snapshot.get("quantity"),
        )


@router.get("/procurement", response_model=ProcurementReport)
def read_procurement(
    organization_id: str, db: DB, user: CurrentUser, month: Month | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0,
) -> ProcurementReport:
    require_role(db, user, organization_id, *PURCHASERS)
    start, end = month_bounds(month)
    currencies = {
        row.currency: CurrencyBudget(currency=row.currency, budget=row.amount)
        for row in db.scalars(select(ProcurementBudget).where(
            ProcurementBudget.organization_id == organization_id, ProcurementBudget.month == start.date(),
        ))
    }
    suppliers: dict[tuple[str, str], SupplierTotals] = {}
    history = []
    count = 0
    for row in history_rows(db, organization_id, start, end):
        if offset <= count < offset + limit:
            history.append(row)
        count += 1
        if row.currency not in currencies:
            currencies[row.currency] = CurrencyBudget(currency=row.currency)
        currencies[row.currency].include(row)
        key = (row.supplier_id, row.currency)
        if key not in suppliers:
            suppliers[key] = SupplierTotals(currency=row.currency, supplier_id=row.supplier_id,
                                            supplier_name=row.supplier_name)
        suppliers[key].include(row)
        suppliers[key].completed_count += int(row.order_state == "COMPLETED")
    for total in currencies.values():
        if total.budget is not None:
            total.remaining_budget = total.budget - total.net_spent
    return ProcurementReport(
        month=start.date().isoformat()[:7], history=history,
        currencies=[currencies[key] for key in sorted(currencies)],
        suppliers=sorted(suppliers.values(), key=lambda row: (row.currency, row.supplier_name or "", row.supplier_id)),
        next_offset=offset + limit if offset + limit < count else None,
    )


@router.patch("/procurement/budgets", response_model=BudgetInput)
def set_procurement_budget(organization_id: str, payload: BudgetInput, db: DB, user: CurrentUser) -> BudgetInput:
    require_role(db, user, organization_id, "OWNER", "FINANCE", enterprise_only=True)
    start, _ = month_bounds(payload.month)
    operation = insert(ProcurementBudget).values(
        organization_id=organization_id, month=start.date(), currency=payload.currency, amount=payload.amount,
    )
    db.execute(operation.on_conflict_do_update(
        index_elements=["organization_id", "month", "currency"], set_={"amount": operation.excluded.amount},
    ))
    audit(db, user, "organization", organization_id, "procurement.budget_set", payload.model_dump(mode="json"))
    db.commit()
    return payload


@router.get(
    "/procurement.csv", response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_procurement(organization_id: str, db: DB, user: CurrentUser, month: Month | None = None) -> Response:
    require_role(db, user, organization_id, *PURCHASERS)
    start, end = month_bounds(month)
    output = StringIO(newline="")
    csv = writer(output)
    csv.writerow(PriceHistory.model_fields)
    for row in history_rows(db, organization_id, start, end):
        cells = row.model_dump(mode="json")
        for name in ("buyer_title", "supplier_name", "product_name", "unit", "product_id"):
            cells[name] = csv_cell(cells[name])
        csv.writerow(cells[key] for key in PriceHistory.model_fields)
    return Response(
        content=output.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="aix-procurement-{start.date().isoformat()[:7]}.csv"'},
    )
