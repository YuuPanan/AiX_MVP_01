from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import NamedTuple

from pydantic import AwareDatetime, BaseModel

from .catalog import Currency
from .compute import ComputeReservationSummary
from .trade import ZERO


class WalletDocument(BaseModel):
    id: str
    filename: str
    kind: str


class WalletEntry(BaseModel):
    order_id: str
    product_name: str | None
    market: str
    occurred_at: AwareDatetime
    kind: str
    amount: Decimal
    by_confirmation: bool
    document: WalletDocument | None
    compute_reservation: ComputeReservationSummary | None = None


class WalletDay(BaseModel):
    day: date
    net: Decimal


class WalletReport(BaseModel):
    month: str
    currency: Currency
    paid: Decimal = ZERO
    refunded: Decimal = ZERO
    by_confirmation: Decimal = ZERO
    pending: Decimal = ZERO
    verifying: Decimal = ZERO
    net: Decimal = ZERO
    composition: dict[str, Decimal]
    items: list[WalletEntry]
    total: int = 0
    trend: list[WalletDay]


class WalletEvent(NamedTuple):
    order_id: str
    occurred_at: datetime
    kind: str
    amount: Decimal
    by_confirmation: bool
    market: str
    product_name: str | None
    document_id: str | None
    filename: str | None
    document_kind: str | None
    compute_reservation: ComputeReservationSummary | None = None


def build_wallet(
    month: str, currency: Currency, events: Iterable[WalletEvent], *, offset: int, limit: int,
) -> WalletReport:
    """Summarize the entire month in one pass, keeping only the requested page of receipts."""
    report = WalletReport(month=month, currency=currency, items=[], trend=[],
                          composition={"COMPUTE": ZERO, "TOKEN_API": ZERO})
    daily: dict[date, Decimal] = {}
    for event in events:
        if offset <= report.total < offset + limit:
            document = None
            if event.document_id:
                document = WalletDocument(id=event.document_id, filename=event.filename, kind=event.document_kind)
            report.items.append(WalletEntry(
                order_id=event.order_id, product_name=event.product_name, market=event.market,
                occurred_at=event.occurred_at, kind=event.kind, amount=event.amount,
                by_confirmation=event.by_confirmation, document=document, compute_reservation=event.compute_reservation,
            ))
        report.total += 1
        if event.kind == "PENDING":
            report.pending += event.amount
        elif event.kind == "VERIFYING":
            report.verifying += event.amount
        elif event.by_confirmation:
            # A legacy confirmation locates the proof but cannot establish the month of receipt.
            report.by_confirmation += event.amount
        else:
            day = event.occurred_at.astimezone(UTC).date()
            if event.kind == "PAID":
                report.paid += event.amount
                value = event.amount
            elif event.kind == "REFUNDED":
                report.refunded += event.amount
                value = -event.amount
            else:
                raise ValueError("Unknown wallet event")
            report.composition[event.market] += value
            daily[day] = daily.get(day, ZERO) + value
    for day in sorted(daily):
        report.net += daily[day]
        report.trend.append(WalletDay(day=day, net=report.net))
    return report
