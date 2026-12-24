from contextvars import ContextVar

from sqlalchemy.orm import Session

from .models import AuditLog, User

SYSTEM_ACTIONS = (
    "COMPUTE_RESERVATION_HELD", "COMPUTE_RESERVATION_CONFIRMED", "COMPUTE_RESERVATION_RELEASED", "COMPUTE_SLA_EVENT",
    "COMPUTE_CAPACITY_REVIEW", "COMPUTE_CAPACITY_REVIEW_RESOLVED", "GPU_REFUND_REVIEW", "GPU_REFUND_REVIEW_RESOLVED",
    "TOKEN_CALL_REVIEW_REQUIRED", "TOKEN_CALL_RECONCILED",
)

request_context: ContextVar[tuple[str | None, str | None]] = ContextVar(
    "request_context", default=(None, None)
)


def audit(
    db: Session,
    actor: User | None,
    entity_type: str,
    entity_id: str,
    action: str,
    details: dict | None = None,
) -> None:
    request_id, source_ip = request_context.get()
    db.add(
        AuditLog(
            actor_id=actor.id if actor else None,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            details={} if details is None else details,
            request_id=request_id,
            source_ip=source_ip,
        )
    )
