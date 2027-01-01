from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select, union_all
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import utcnow
from ..domain.compute import ComputeReservationSummary, ReservationView, free_cards
from ..errors import BusinessError
from ..models import Order, Product, Provision, Reservation, Resource, SupplierEvidence, User
from .catalog import published_products
from .orders import require_order_authorization


class ComputeCapacityUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def require_verified_compute_resource(db: Session, order: Order) -> None:
    product = require_order_authorization(db, order)
    verified = db.scalar(select(Resource.id).where(
        Resource.product_id == product.id,
        Resource.product_version == product.version,
        Resource.verified_at.is_not(None),
        Resource.rights_valid_until > utcnow(),
    ).limit(1))
    if verified is None:
        raise BusinessError(409, "Verify resource rights and benchmark before issuing the Compute contract")


def reservation_status(reservation: Reservation, now: datetime) -> str:
    if reservation.status == "HELD" and reservation.expires_at <= now:
        return "EXPIRED"
    return reservation.status


def reservation_summary(hold: Reservation | None, now: datetime) -> ComputeReservationSummary | None:
    if hold is None:
        return None
    return ComputeReservationSummary(status=reservation_status(hold, now), expires_at=hold.expires_at)


def reservation_view(db: Session, order: Order) -> ReservationView | None:
    reservation = db.get(Reservation, order.id)
    if reservation is None:
        return None
    return ReservationView.model_validate(reservation).model_copy(
        update={"status": reservation_status(reservation, utcnow())},
    )


def blocking_reservations(now: datetime):
    return or_(Reservation.status == "CONFIRMED", and_(Reservation.status == "HELD", Reservation.expires_at > now))


def occupied_periods(db: Session, resource_ids, starts_at: datetime, ends_at: datetime,
                     now: datetime, exclude_order_id: str | None = None):
    # The same overlap rule serves public previews and writers holding the resource row lock.
    def periods(model):
        query = select(model.resource_id, model.starts_at, model.ends_at, model.gpu_count).where(
            model.resource_id.in_(resource_ids), model.starts_at < ends_at, model.ends_at > starts_at,
        )
        if exclude_order_id is not None:
            query = query.where(model.order_id != exclude_order_id)
        return query

    reserved = periods(Reservation).where(blocking_reservations(now))
    return db.execute(union_all(periods(Provision), reserved))


@dataclass
class PoolSnapshot:
    available: int | None
    registered: int = 0
    total_pools: int = 0
    verified_pools: int = 0
    valid_pools: int = 0
    covered_pools: int = 0

    def issue(self):
        if not self.total_pools:
            return "pool_missing"
        if not self.registered:
            return "pool_version"
        if not self.verified_pools:
            return "pool_review"
        if not self.valid_pools:
            return "pool_expired"
        if self.available is not None and not self.covered_pools:
            return "pool_window"
        return None


def capacity_snapshot(db, rows, start, end, now):
    """Read the same single-pool availability for buyers and pre-launch checks without reserving cards."""
    pools = {p.id: PoolSnapshot(0 if start and p.unit == "GPU_HOUR" else None) for p in rows}
    if not pools:
        return pools
    assets = db.execute(
        select(Resource.id, Resource.product_id, Resource.gpu_count, Resource.verified_at,
               Resource.rights_valid_until, Resource.product_version, Product.version, SupplierEvidence.valid_until)
        .join(Product, Product.id == Resource.product_id)
        .outerjoin(SupplierEvidence, SupplierEvidence.id == Product.publication_evidence_id)
        .where(Resource.product_id.in_(pools))
    )
    eligible = {}
    for asset in assets:
        pool = pools[asset.product_id]
        pool.total_pools += 1
        if asset.product_version != asset.version:
            continue
        pool.registered += asset.gpu_count
        if not asset.verified_at:
            continue
        pool.verified_pools += 1
        if asset.rights_valid_until <= now:
            continue
        pool.valid_pools += 1
        if pool.available is not None and asset.rights_valid_until >= end:
            pool.covered_pools += 1
            if asset.valid_until and asset.valid_until >= end:
                eligible[asset.id] = asset
    if eligible:
        periods = defaultdict(list)
        for row in occupied_periods(db, list(eligible), start, end, now):
            periods[row.resource_id].append(row)
        for asset in eligible.values():
            pool = pools[asset.product_id]
            free = free_cards(asset.gpu_count, start, end, periods[asset.id])
            pool.available = max(pool.available, free)
    return pools


def scheduled_availability(db: Session, product_id: str, schedule: dict | None) -> int | None:
    """A public single-pool preview, never a reservation or a promise of capacity."""
    if not schedule:
        return None
    now = utcnow()
    start = datetime.fromisoformat(schedule["starts_at"])
    if start <= now:
        return 0
    product = db.scalar(published_products(now).where(Product.id == product_id))
    if product is None:
        return None
    end = datetime.fromisoformat(schedule["ends_at"])
    return capacity_snapshot(db, [product], start, end, now)[product_id].available


def capacity_available(db: Session, resource: Resource, starts_at: datetime, ends_at: datetime,
                       gpu_count: int, now: datetime, *, exclude_order_id: str | None = None) -> bool:
    periods = occupied_periods(db, [resource.id], starts_at, ends_at, now, exclude_order_id)
    return free_cards(resource.gpu_count, starts_at, ends_at, periods) >= gpu_count


def require_schedule_rights(db: Session, order: Order, ends_at: datetime, *, lock: bool = True) -> Product:
    product = require_order_authorization(db, order, lock=lock)
    require_window_rights(db, product, ends_at)
    return product


def require_window_rights(db: Session, product: Product, ends_at: datetime) -> None:
    evidence = db.get(SupplierEvidence, product.publication_evidence_id)
    if evidence is None or evidence.valid_until is None or evidence.valid_until < ends_at:
        raise BusinessError(409, "Supplier authorization must cover the entire scheduled window")


def available_compute_resource(
    db: Session, product: Product, starts_at: datetime, ends_at: datetime, gpu_count: int,
) -> tuple[Resource, datetime]:
    resources = db.scalars(select(Resource).where(
        Resource.product_id == product.id,
        Resource.product_version == product.version,
        Resource.verified_at.is_not(None),
        Resource.rights_valid_until >= ends_at,
        Resource.gpu_count >= gpu_count,
    ).order_by(Resource.id).with_for_update()).all()
    now = utcnow()
    if starts_at <= now:
        raise BusinessError(409, "Scheduled start has passed")
    for resource in resources:
        if capacity_available(db, resource, starts_at, ends_at, gpu_count, now):
            return resource, now
    raise BusinessError(409, "No verified capacity for the scheduled window")


def check_compute_window(db: Session, product: Product, schedule: dict) -> None:
    starts_at = datetime.fromisoformat(schedule["starts_at"])
    ends_at = datetime.fromisoformat(schedule["ends_at"])
    require_window_rights(db, product, ends_at)
    available_compute_resource(db, product, starts_at, ends_at, schedule["gpu_count"])


def verified_resource_covers(resource: Resource | None, product: Product, ends_at: datetime) -> bool:
    return (
        resource is not None and resource.product_id == product.id and resource.product_version == product.version
        and resource.verified_at is not None and resource.rights_valid_until >= ends_at
    )


def compute_reservation_allows_payment(db: Session, order: Order) -> bool:
    reservation = db.get(Reservation, order.id)
    if reservation is None or reservation_status(reservation, utcnow()) != "HELD":
        return False
    try:
        product = require_schedule_rights(db, order, reservation.ends_at, lock=False)
    except BusinessError as error:
        if error.status_code in (404, 409):
            return False
        raise
    resource = db.get(Resource, reservation.resource_id)
    now = utcnow()
    return (
        verified_resource_covers(resource, product, reservation.ends_at)
        and reservation_status(reservation, now) == "HELD"
        and capacity_available(db, resource, reservation.starts_at, reservation.ends_at, reservation.gpu_count,
                               now, exclude_order_id=order.id)
    )


def ensure_compute_reservation(db: Session, order: Order, user: User) -> None:
    schedule = order.snapshot.get("compute_schedule")
    if schedule is None:
        return
    reservation = db.get(Reservation, order.id)
    if reservation is not None and reservation.status != "HELD":
        raise BusinessError(409, "Reservation cannot be renewed in its current state")

    starts_at = datetime.fromisoformat(schedule["starts_at"])
    ends_at = datetime.fromisoformat(schedule["ends_at"])
    gpu_count = schedule["gpu_count"]
    if starts_at <= utcnow():
        raise BusinessError(409, "Scheduled start has passed")
    product = require_schedule_rights(db, order, ends_at)
    if reservation is not None and reservation_status(reservation, utcnow()) == "HELD":
        resource = db.get(Resource, reservation.resource_id, with_for_update=True)
        now = utcnow()
        if reservation_status(reservation, now) == "HELD":
            if not verified_resource_covers(resource, product, ends_at):
                raise BusinessError(409, "Verified resource must cover the entire scheduled window")
            if not capacity_available(db, resource, starts_at, ends_at, gpu_count, now, exclude_order_id=order.id):
                raise BusinessError(409, "No verified capacity for the scheduled window")
            return
    resource, now = available_compute_resource(db, product, starts_at, ends_at, gpu_count)
    if reservation is None:
        reservation = Reservation(order_id=order.id)
        db.add(reservation)
    reservation.resource_id = resource.id
    reservation.gpu_count = gpu_count
    reservation.starts_at = starts_at
    reservation.ends_at = ends_at
    reservation.expires_at = min(now + timedelta(hours=24), starts_at)
    reservation.status = "HELD"
    audit(db, user, "order", order.id, "COMPUTE_RESERVATION_HELD", {
        "resource_id": resource.id, "expires_at": reservation.expires_at.isoformat(),
    })


def require_reserved_compute_capacity(db: Session, order: Order, status: str) -> tuple[Reservation, Resource]:
    reservation = db.get(Reservation, order.id)
    if reservation is None or reservation.status != status:
        raise ComputeCapacityUnavailable("RESERVATION_MISSING")
    now = utcnow()
    if reservation_status(reservation, now) == "EXPIRED" or reservation.ends_at <= now:
        raise ComputeCapacityUnavailable("RESERVATION_EXPIRED")
    schedule = order.snapshot["compute_schedule"]
    if (reservation.starts_at, reservation.ends_at, reservation.gpu_count) != (
        datetime.fromisoformat(schedule["starts_at"]), datetime.fromisoformat(schedule["ends_at"]), schedule["gpu_count"],
    ):
        raise ComputeCapacityUnavailable("CAPACITY_UNAVAILABLE")
    try:
        product = require_schedule_rights(db, order, reservation.ends_at)
    except BusinessError as error:
        if error.status_code == 409:
            raise ComputeCapacityUnavailable("AUTHORIZATION_UNAVAILABLE") from error
        raise
    resource = db.get(Resource, reservation.resource_id, with_for_update=True)
    now = utcnow()
    if reservation_status(reservation, now) == "EXPIRED" or reservation.ends_at <= now:
        raise ComputeCapacityUnavailable("RESERVATION_EXPIRED")
    if not verified_resource_covers(resource, product, reservation.ends_at):
        raise ComputeCapacityUnavailable("RESOURCE_UNAVAILABLE")
    if not capacity_available(db, resource, reservation.starts_at, reservation.ends_at, reservation.gpu_count,
                              now, exclude_order_id=order.id):
        raise ComputeCapacityUnavailable("CAPACITY_UNAVAILABLE")
    return reservation, resource


def require_confirmed_compute_capacity(db: Session, order: Order) -> tuple[Reservation, Resource] | None:
    if order.snapshot.get("compute_schedule") is not None:
        return require_reserved_compute_capacity(db, order, "CONFIRMED")
    return None


def confirm_compute_reservation(db: Session, order: Order, user: User) -> None:
    if order.snapshot.get("compute_schedule") is None:
        return
    reservation, _ = require_reserved_compute_capacity(db, order, "HELD")
    reservation.status = "CONFIRMED"
    audit(db, user, "order", order.id, "COMPUTE_RESERVATION_CONFIRMED", {"resource_id": reservation.resource_id})


def release_compute_reservation(db: Session, order: Order, user: User) -> None:
    reservation = db.get(Reservation, order.id)
    if reservation is None or reservation.status not in ("HELD", "CONFIRMED"):
        return
    db.get(Product, order.snapshot["product_id"], with_for_update=True)
    db.get(Resource, reservation.resource_id, with_for_update=True)
    reservation.status = "RELEASED"
    audit(db, user, "order", order.id, "COMPUTE_RESERVATION_RELEASED", {"resource_id": reservation.resource_id})
