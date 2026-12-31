from datetime import datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, computed_field, ConfigDict, Field, StringConstraints, model_validator


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ProvisionInput(BaseModel):
    resource_id: UUID
    instance_reference: Label
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    opened_at: AwareDatetime | None = None
    delivery_owner: Label | None = None
    opening_attachment_id: UUID | None = None

    @model_validator(mode="after")
    def require_complete_opening_evidence(self):
        fields = (self.opened_at, self.delivery_owner, self.opening_attachment_id)
        if any(value is None for value in fields) and any(value is not None for value in fields):
            raise ValueError("Opening time, delivery owner and opening attachment are required together")
        return self


Percent = Annotated[float, Field(ge=0, le=100)]
Measurement = Annotated[float, Field(ge=0)]


class DeviceReading(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    observed_at: AwareDatetime
    gpu_percent: Percent | None = None
    cpu_percent: Percent | None = None
    network_mbps: Measurement | None = None
    gpu_hours: Measurement | None = None


class DeviceTelemetry(DeviceReading):
    order_id: str
    resource_id: UUID
    sample: bool = False
    online_gpus: Annotated[int, Field(ge=0)] | None = None
    hourly: list[DeviceReading] = Field(default_factory=list, max_length=24)

    @computed_field
    @property
    def valid_until(self) -> datetime:
        return self.observed_at + timedelta(minutes=5)


class ServiceWindow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    starts_at: datetime
    ends_at: datetime
    opened_at: datetime | None
    gpu_count: int


class ProvisionView(ProvisionInput):
    order_id: str
    gpu_count: int
    recorded_at: AwareDatetime
    telemetry: DeviceTelemetry | None = None


class ComputeReservationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: Literal["HELD", "CONFIRMED", "EXPIRED", "RELEASED", "PROVISIONED"]
    expires_at: AwareDatetime


class ReservationView(ComputeReservationSummary):
    order_id: str
    resource_id: str
    gpu_count: int
    starts_at: AwareDatetime
    ends_at: AwareDatetime


def free_cards(count: int, starts_at: datetime, ends_at: datetime, periods) -> int:
    changes = []
    for _, start, end, cards in periods:
        changes.extend(((max(start, starts_at), cards), (min(end, ends_at), -cards)))
    occupied = peak = 0
    # At a shared boundary releases sort before additions.
    for _, change in sorted(changes):
        occupied += change
        peak = max(peak, occupied)
    return max(0, count - peak)
