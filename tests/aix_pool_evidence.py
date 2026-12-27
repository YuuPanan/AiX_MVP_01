"""A supplier may replace expired evidence, never extend a customer's rental or grant capacity."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.main import create_app
from aix.models import AuditLog, Resource
from tests.aix02_authorization import create_company, request
from tests.aix03_trade import product, race
from tests.aix05_compute import supplier_file
from tests.aix_operations import staff
from tests.scratch import verify_scratch


def documents(client, supplier, seller):
    records = {}
    for kind in ("COMPUTE_RIGHTS", "BENCHMARK"):
        ref = supplier_file(client, supplier, seller, kind)
        records[kind] = request(client, "POST", f"/suppliers/{supplier}/evidences", seller, status=201, json={
            "kind": kind, "reference": ref,
            "valid_until": (datetime.now(UTC) + timedelta(days=5 if kind == "COMPUTE_RIGHTS" else 4)).isoformat(),
        }).json()
    return records["COMPUTE_RIGHTS"], records["BENCHMARK"]


def expire(resource_id):
    with Session(engine()) as db:
        row = db.get(Resource, resource_id)
        row.rights_valid_until = datetime.now(UTC) - timedelta(days=1)
        db.commit()


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(create_app()) as client:
        _, ops = staff(client, "operations")
        _, finance = staff(client, "finance")
        _, buyer = create_company(client, ops, "QA buyer")
        company, seller = create_company(client, ops, "QA inventory")
        sku = product(client, company, seller, ops, "COMPUTE")
        supplier = sku["supplier_id"]
        rights, benchmark = documents(client, supplier, seller)

        def pool():
            row, = request(client, "GET", "/compute/resources", seller, params={"product_id": sku["id"]}).json()
            return row

        def stock():
            result = request(client, "GET", "/market/offers", buyer, params={
                "market": "COMPUTE", "ids": sku["id"], "duration_hours": 2,
                "starts_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            }).json()
            return result["items"][0]["available_gpus"]

        original = pool()
        path = f"/compute/resources/{original['id']}"
        body = {"product_version": original["product_version"], "expected_valid_until": original["rights_valid_until"],
                "ownership_id": rights["id"], "benchmark_id": benchmark["id"]}

        def update(user, status, **values):
            return request(client, "POST", path + "/evidence", user, status=status, json={**body, **values})

        update(seller, 409)
        assert stock() == 1 and pool() == original
        expire(original["id"])
        assert stock() == 0
        update(seller, 409)
        prior = pool()
        body["expected_valid_until"] = prior["rights_valid_until"]
        update(ops, 403)
        update(finance, 403)
        update(buyer, 404)
        update(seller, 422, gpu_count=999)
        update(seller, 409, product_version=999)
        update(seller, 409)
        request(client, "POST", f"/suppliers/{supplier}/submit", seller)
        request(client, "POST", f"/admin/suppliers/{supplier}/review", ops,
                json={"decision": "APPROVED", "reason": "Synthetic reauthorization"})
        update(seller, 409, benchmark_id=rights["id"])
        update(seller, 409, ownership_id=str(uuid4()))
        assert pool() == prior
        responses = race(client, [(path + "/evidence", seller, body)] * 2)
        assert sorted(r.status_code for r in responses) == [200, 409]
        submitted = pool()
        assert submitted["id"] == original["id"] and submitted["gpu_count"] == 1
        assert submitted["ownership_reference"] == rights["reference"] and not submitted["verified_at"]
        assert submitted["rights_valid_until"] == benchmark["valid_until"] and stock() == 0
        verify = path + "/verification"
        note = {"product_version": original["product_version"], "note": "Manual QA review"}
        request(client, "POST", verify, seller, status=403, json=note)
        request(client, "POST", verify, finance, status=403, json=note)
        request(client, "POST", verify, ops, status=409, json={**note, "expected_valid_until": prior["rights_valid_until"]})
        request(client, "POST", verify, ops, json={**note, "expected_valid_until": submitted["rights_valid_until"]})
        assert stock() == 1
        with Session(engine()) as db:
            event, = db.scalars(select(AuditLog).where(AuditLog.entity_id == original["id"],
                                                       AuditLog.action == "EVIDENCE_REPLACED")).all()
            assert event.details["previous_ownership"] == original["ownership_reference"]
            assert event.details["previous_verifier"] == original["verified_by"]
        print("PASS expired documents only, reviewed supplier proofs, same pool ID, concurrent retry, separate review and audit")

        request(client, "POST", f"/admin/suppliers/{supplier}/evidences/{rights['id']}/revoke", ops,
                json={"reason": "Synthetic ownership withdrawal"})
        assert stock() == 0 and pool()["id"] == original["id"]
        update(seller, 409, expected_valid_until=pool()["rights_valid_until"])
        print("PASS withdrawing pool rights removes capacity even when the listing uses another authorization")
        registration = {k: original[k] for k in ("product_id", "physical_region", "gpu_model", "vram_gb")}
        registration.update(gpu_count=2, rights_valid_until=original["rights_valid_until"],
                            ownership_reference=original["ownership_reference"],
                            benchmark_reference=original["benchmark_reference"])
        headers = {**seller, "Idempotency-Key": str(uuid4())}
        path = "/compute/resources"
        replies = race(client, [(path, headers, registration)] * 2)
        assert all(r.status_code == 201 for r in replies)
        assert len({r.json()["id"] for r in replies}) == 1
        request(client, "POST", path, headers, status=409, json={**registration, "gpu_count": 3})
        assert len(request(client, "GET", path, seller, params={"product_id": sku["id"]}).json()) == 2
        print("PASS a retried registration creates one resource, changed payload conflicts")


if __name__ == "__main__":
    main()
