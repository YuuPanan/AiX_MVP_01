"""Republishing may not expose unreviewed capacity or split an existing pool in two."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.main import create_app
from aix.models import AuditLog
from tests.aix02_authorization import authorize, create_company, request
from tests.aix03_trade import product
from tests.aix05_compute import assert_shortage, contract_payload, create_order, reservation, scheduled_quote
from tests.aix_operations import staff
from tests.scratch import verify_scratch


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(create_app()) as client:
        _, ops = staff(client, "operations")
        company, buyer = create_company(client, ops, "QA buyer")
        provider, seller = create_company(client, ops, "QA supplier")
        gpu = product(client, provider, seller, ops, "COMPUTE")
        key = gpu["id"]
        resource, = request(client, "GET", "/compute/resources", ops, params={"product_id": key}).json()
        start = datetime.now(UTC) + timedelta(hours=2)

        def free(time):
            item, = request(client, "GET", "/market/offers", buyer, params={
                "ids":key, "market":"COMPUTE", "starts_at":time.isoformat(), "duration_hours":2,
            }).json()["items"]
            return item["available_gpus"]

        def archive(order, status):
            request(client, "POST", f"/orders/{order['id']}/contract", ops, status=status,
                    json=contract_payload(client, order, ops))

        assert free(start) == 1
        held = create_order(client, key, company, buyer, seller, start)
        archive(held, 200)
        previous = reservation(client, held, buyer)
        assert free(start) == 0
        later = start + timedelta(hours=3)
        assert free(later) == 1
        awaiting_archive = create_order(client, key, company, buyer, seller, later)
        renewed = authorize(client, gpu["supplier_id"], seller, ops, kind="COMPUTE_RIGHTS")
        version = request(client, "POST", f"/products/{key}/publish", ops, json={"evidence_id": renewed}).json()["version"]
        assert version == resource["product_version"] + 1
        assert free(later) == 0, "Old pool still advertised under the new publication"
        archive(awaiting_archive, 409)
        offer = scheduled_quote(client, key, company, buyer, seller, later)
        assert_shortage(client, offer, buyer, seller, 0)
        path = f"/compute/resources/{resource['id']}/verification"
        body = {"note": "Review original evidence against renewed listing"}
        request(client, "POST", path, ops, status=409, json=body)
        request(client, "POST", path, ops, status=409, json={**body, "product_version": version - 1})
        request(client, "POST", path, seller, status=403, json={**body, "product_version": version})
        reviewed = request(client, "POST", path, ops, json={**body, "product_version": version})
        assert reviewed.json()["id"] == resource["id"] and reviewed.json()["product_version"] == version
        request(client, "POST", path, ops, status=409, json={**body, "product_version": version})
        assert free(later) == 1 and free(start) == 0
        order = request(client, "POST", f"/quotes/{offer['id']}/accept", buyer).json()
        archive(order, 200)
        assert reservation(client, order, buyer)["resource_id"] == previous["resource_id"]
        assert reservation(client, held, buyer) == previous
        assert request(client, "GET", f"/orders/{held['id']}", buyer).json()["snapshot"] == held["snapshot"]
        with Session(engine()) as db:
            event = db.scalar(select(AuditLog).where(AuditLog.request_id == reviewed.headers["X-Request-ID"]))
            assert event.details["previous_version"] == version - 1 and event.details["product_version"] == version
        print("PASS republish hides stale pool, explicit recheck restores same ID, existing holds and order snapshots preserved")


if __name__ == "__main__":
    main()
