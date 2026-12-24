from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints


UtcTime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]
ExceptionKind = Literal[
    "PENDING_CONTRACT", "PENDING_START", "PENDING_PROVISION", "PENDING_COMPLETION",
    "PENDING_RECEIPT", "EXPIRED_RESERVATION", "OPEN_DISPUTE",
    "PENDING_REFUND", "TOKEN_REVIEW", "FULFILLMENT_OVERDUE",
    "AUTHORIZATION_REVIEW", "COMPUTE_CAPACITY_REVIEW", "GPU_REFUND_REVIEW",
]


class FollowupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ExceptionKind
    record_id: UUID | None
    opened_at: UtcTime
    due_at: UtcTime
    next_step: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$")]
    expected_version: Annotated[int, Field(strict=True, ge=0)]
    take_over: Annotated[bool, Field(strict=True)] = False
