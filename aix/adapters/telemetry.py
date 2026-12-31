"""Read optional collector snapshots after the caller authorizes the order."""

from datetime import datetime, timedelta
from os import environ
from pathlib import Path
from uuid import UUID

from ..domain.compute import DeviceReading, DeviceTelemetry, ProvisionView


def has_measurement(row: DeviceReading) -> bool:
    return any(value is not None for value in (row.gpu_percent, row.cpu_percent, row.network_mbps, row.gpu_hours))


def monitored_provision(row, state: str, now: datetime) -> ProvisionView:
    view = ProvisionView.model_validate(row, from_attributes=True)
    directory = environ.get("AIX_TELEMETRY_DIR")
    if not directory or state != "FULFILLING" or not view.opened_at:
        return view
    start = max(view.starts_at, view.opened_at)
    if not start <= now < view.ends_at:
        return view

    # A collector publishes a whole file atomically. Bad input must never block an order.
    try:
        path = Path(directory) / f"{UUID(view.order_id)}.json"
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            return view
        with path.open("rb") as stream:
            data = stream.read(65537)
        if len(data) > 65536:
            return view
        snapshot = DeviceTelemetry.model_validate_json(data)
    except (OSError, ValueError):
        return view
    # Demo snapshots require explicit opt-in by both the collector and the isolated instance.
    if environ.get("AIX_TELEMETRY_DEMO", "0") != ("1" if snapshot.sample else "0"):
        return view
    if snapshot.order_id != view.order_id or snapshot.resource_id != view.resource_id:
        return view
    if not start <= snapshot.observed_at <= now or now >= snapshot.valid_until:
        return view
    if snapshot.online_gpus is not None and snapshot.online_gpus > view.gpu_count:
        return view
    if not snapshot.hourly and snapshot.online_gpus is None and not has_measurement(snapshot):
        return view
    hour = timedelta(hours=1)
    if snapshot.gpu_hours is not None and snapshot.gpu_hours > view.gpu_count * ((snapshot.observed_at - start) / hour):
        return view

    # One value per trailing hour. Missing intervals are gaps, not zeros.
    previous_bucket = 24
    for point in snapshot.hourly:
        bucket = (snapshot.observed_at - point.observed_at) // hour
        if not 0 <= bucket < previous_bucket or point.observed_at < start or not has_measurement(point):
            return view
        if point.gpu_hours is not None and point.gpu_hours > view.gpu_count:
            return view
        previous_bucket = bucket
    return view.model_copy(update={"telemetry": snapshot})
