from datetime import UTC, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from ..errors import BusinessError
from .catalog import Currency
from .regions import RegionCode


CENT = Decimal("0.01")
ZERO = Decimal("0.00")
DISCRETE_UNITS = {"INPUT_TOKEN", "OUTPUT_TOKEN", "TOKEN", "REQUEST", "IMAGE", "INSTANCE"}
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]+$")]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000, pattern=r"^[^\x00]+$")]
OptionalNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000, pattern=r"^[^\x00]*$")]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
UnitPrice = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=8)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=23, decimal_places=2)]
Fees = Annotated[Decimal, Field(ge=0, max_digits=23, decimal_places=2)]


class ComputeScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gpu_count: Annotated[int, Field(strict=True, ge=1, le=10_000)]
    starts_at: AwareDatetime
    duration_hours: Annotated[int, Field(strict=True, ge=1, le=2160)]


class ComputeScheduleView(ComputeScheduleInput):
    ends_at: AwareDatetime


class RFQInput(BaseModel):
    organization_id: ShortText
    product_id: ShortText
    required_deployment_country: RegionCode | None = None
    quantity: Quantity | None = None
    requirements: OptionalNotes | None = None
    compute_schedule: ComputeScheduleInput | None = None


class ReorderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: ShortText
    starts_at: AwareDatetime | None = None


class RFQDeclineInput(BaseModel):
    reason: Notes


class QuoteFee(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ShortText
    purpose: Reference
    amount: Fees


class QuoteInput(BaseModel):
    unit_price: UnitPrice
    expires_at: AwareDatetime
    terms: Notes
    tax_and_fees: Fees = ZERO
    fee_items: list[QuoteFee] | None = None


Checksum = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class ContractInput(BaseModel):
    version: ShortText
    evidence_ref: Reference
    sha256: Checksum
    payment_instructions: Notes


class ContractConfirmation(BaseModel):
    organization_id: ShortText


class PaymentInput(BaseModel):
    channel: ShortText
    external_reference: ShortText
    amount: Amount
    currency: Currency
    evidence_ref: Reference


class BankCreditInput(PaymentInput):
    model_config = ConfigDict(extra="forbid")

    credited_at: AwareDatetime


class PaymentReceiptReview(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    note: Notes
    bank_credit: BankCreditInput | None = None


class AcceptanceInput(BaseModel):
    note: Notes | None = None


class DisputeInput(BaseModel):
    reason: Notes


class DisputeResolution(BaseModel):
    decision: Notes
    redeliver: bool = False


class RefundInput(BaseModel):
    amount: Amount
    reason: Notes


class RefundReview(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    note: Notes


class RefundConfirmation(BaseModel):
    received_at: AwareDatetime | None = None
    external_reference: ShortText
    evidence_ref: Reference
    amount: Amount
    currency: Currency


class RefundCapacityReview(BaseModel):
    evidence_ref: Reference
    note: Notes


class StatementView(BaseModel):
    order_id: str
    order_state: str
    currency: str
    amount: Decimal
    verified_paid: Decimal
    verified_refunded: Decimal
    payment_status: str
    pending_verification: Decimal
    buyer_title: str | None = None


class ImageStatementView(StatementView):
    billed_images: int
    image_usage_amount: Decimal


BillingStatement = ImageStatementView | StatementView


def validate_quantity(quantity: Decimal, unit: str) -> None:
    if unit in DISCRETE_UNITS and quantity != quantity.to_integral_value():
        raise BusinessError(422, f"{unit} requires a whole number quantity")


def rental_window(starts_at: datetime, duration_hours: int, now: datetime) -> tuple[datetime, datetime]:
    try:
        start = starts_at.astimezone(UTC)
        end = start + timedelta(hours=duration_hours)
    except OverflowError:
        raise BusinessError(422, "Compute schedule exceeds the supported date range") from None
    if start <= now:
        raise BusinessError(422, "Compute schedule must start in the future")
    return start, end


def rfq_quantity_and_schedule(
    payload: RFQInput, market: str, unit: str, now: datetime,
) -> tuple[Decimal, dict | None]:
    schedule = payload.compute_schedule
    if schedule is None:
        if payload.quantity is None or not payload.requirements:
            raise BusinessError(422, "Quantity and requirements are needed without a Compute schedule")
        validate_quantity(payload.quantity, unit)
        return payload.quantity, None
    if market != "COMPUTE" or unit != "GPU_HOUR":
        raise BusinessError(422, "A Compute schedule requires a GPU-hour product")
    start, end = rental_window(schedule.starts_at, schedule.duration_hours, now)
    quantity = Decimal(schedule.gpu_count * schedule.duration_hours)
    if payload.quantity is not None and payload.quantity != quantity:
        raise BusinessError(422, "Quantity must match GPU count multiplied by duration hours")
    return quantity, ComputeScheduleView(
        gpu_count=schedule.gpu_count, starts_at=start, duration_hours=schedule.duration_hours, ends_at=end,
    ).model_dump(mode="json")


def require_future_schedule(schedule: dict | None, now: datetime) -> None:
    if schedule is not None and datetime.fromisoformat(schedule["starts_at"]) <= now:
        raise BusinessError(409, "The requested Compute schedule has already started")


def normalized_payment(payload: PaymentInput) -> PaymentInput:
    channel = payload.channel.lower()
    if len(channel) > 160:
        raise BusinessError(422, "Normalized payment channel is too long")
    if channel.startswith("aix-sandbox") or payload.external_reference.casefold().startswith("aix-sandbox"):
        raise BusinessError(422, "Sandbox payment references are unavailable in the pilot")
    return payload.model_copy(update={"channel": channel})


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def quote_totals(payload: QuoteInput, quantity: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    with localcontext() as context:
        context.prec = 34
        subtotal = (payload.unit_price * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        fees = payload.tax_and_fees
        if payload.fee_items is not None:
            fees = sum((row.amount for row in payload.fee_items), ZERO).quantize(CENT)
            if "tax_and_fees" in payload.model_fields_set and fees != payload.tax_and_fees:
                raise BusinessError(422, "Quote fee total does not match the itemized fees")
        amount = subtotal + fees
    if not Decimal("0") < amount < Decimal("1e21"):
        raise BusinessError(422, "Quote total is outside supported currency precision")
    return subtotal, fees, amount
