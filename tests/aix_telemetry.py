"""Verify device readings using an isolated collector directory, without a database."""

from datetime import UTC, datetime, timedelta
import json
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from aix.adapters.telemetry import monitored_provision
from aix.domain.compute import ProvisionView


def main():
    now = datetime(2026, 12, 31, 10, tzinfo=UTC)
    past = now - timedelta(days=2)
    opened = ProvisionView(
        order_id=str(uuid4()), resource_id=uuid4(), gpu_count=2, instance_reference="local",
        starts_at=past, ends_at=now + timedelta(days=1), recorded_at=past, opened_at=past,
        delivery_owner="QA", opening_attachment_id=uuid4(),
    )
    sample = dict(order_id=opened.order_id, resource_id=str(opened.resource_id), observed_at=now.isoformat(),
                  gpu_percent=0, cpu_percent=0, network_mbps=0, gpu_hours=0, online_gpus=0)
    point = dict(observed_at=(now - timedelta(hours=1)).isoformat(), gpu_percent=0, gpu_hours=0)
    with TemporaryDirectory() as directory, patch.dict(environ, AIX_TELEMETRY_DIR=directory):
        path = Path(directory) / (opened.order_id + ".json")

        def read(state="FULFILLING", **changes):
            provision = opened.model_copy(update=changes)
            return monitored_provision(provision, state, now).telemetry

        assert read() is None
        path.write_text(json.dumps(dict(sample, hourly=[point])), encoding="utf-8")
        result = read()
        assert result is not None and result.gpu_percent == result.cpu_percent == result.network_mbps == 0
        assert result.gpu_hours == result.online_gpus == result.hourly[0].gpu_hours == 0
        assert result.hourly[0].cpu_percent is None
        for state in ("CONTRACT_PENDING", "PAYMENT_PENDING", "PAID", "DELIVERED", "ACCEPTED",
                      "COMPLETED", "CANCELLED", "DISPUTED"):
            assert read(state) is None
        assert read(opened_at=None, opening_attachment_id=None, delivery_owner=None) is None
        assert read(opened_at=now + timedelta(seconds=1)) is None
        assert read(starts_at=now + timedelta(seconds=1)) is None
        assert read(ends_at=now) is None
        with patch.dict(environ, AIX_TELEMETRY_DIR=""):
            assert read() is None
        empty = dict(gpu_percent=None, cpu_percent=None, network_mbps=None, online_gpus=None, gpu_hours=None)
        near = dict(point, observed_at=(now - timedelta(minutes=61)).isoformat())
        for invalid in (
            empty, {"hourly": [near, point]}, {"hourly": [{"observed_at": now.isoformat()}]},
            {"hourly": [dict(point, observed_at=(now - timedelta(hours=24)).isoformat())]},
            {"gpu_hours": 97}, {"observed_at": (now - timedelta(minutes=5)).isoformat()},
            {"order_id": str(uuid4())}, {"resource_id": str(uuid4())}, {"online_gpus": 3},
            {"gpu_percent": -1}, {"cpu_percent": 101}, {"gpu_hours": -0.1}, {"gpu_percent": False},
            {"network_mbps": float("inf")}, {"gpu_percent": "80"}, {"online_gpus": 0.2}, {"sample": True},
            {"observed_at": now.replace(tzinfo=None).isoformat()},
            {"observed_at": (now - timedelta(minutes=6)).isoformat()},
            {"observed_at": (now + timedelta(seconds=1)).isoformat()},
            {"hourly": [point, point]}, {"hourly": [dict(point, observed_at=past.isoformat())]},
            {"hourly": [dict(point, gpu_hours=3)]}, {"hourly": [point] * 25},
        ):
            path.write_text(json.dumps(dict(sample, **invalid)), encoding="utf-8")
            assert read() is None, invalid
        hours = [dict(point, observed_at=(now - timedelta(hours=i)).isoformat()) for i in reversed(range(24))]
        path.write_text(json.dumps(dict(sample, **empty, hourly=hours)), encoding="utf-8")
        assert len(read().hourly) == 24
        path.write_bytes(b"bad json")
        assert read() is None
        path.write_text(json.dumps(sample) + " " * 65536, encoding="utf-8")
        assert read() is None
        path.write_text(json.dumps(dict(sample, gpu_percent=42, network_mbps=12.5)), encoding="utf-8")
        assert read().network_mbps == 12.5 and read().gpu_percent == 42
        assert not read().sample
        with patch.dict(environ, AIX_TELEMETRY_DEMO="1"):
            assert read() is None
            path.write_text(json.dumps(dict(sample, sample=True, hourly=[point])), encoding="utf-8")
            assert read().sample and read().hourly[0].gpu_percent == 0
            assert read(state="PAID") is None
            assert read(opened_at=None, opening_attachment_id=None, delivery_owner=None) is None
        assert read() is None
        with patch.dict(environ, AIX_TELEMETRY_DEMO="true"):
            assert read() is None
    print("PASS telemetry order/resource, time bounds, zero, partial, corrupt and missing readings")


if __name__ == "__main__":
    main()
