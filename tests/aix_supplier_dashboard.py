"""Supplier dashboard regression using only synthetic compute orders on loopback."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request
from tests.aix03_trade import upload
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit, reservation, supplier_file
from tests.scratch import verify_scratch


def seed(client, account):
    admin = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **admin)
    operator = login(client, admin)
    org, owner = create_company(client, operator, "星桥算力 · 合成演示")
    invitation = request(client, "POST", f"/organizations/{org}/invitations", owner, status=201,
                         json={"email": account["email"], "role": "SUPPLIER"}).json()
    request(client, "POST", "/auth/register", status=201,
            json={**account, "intent": "join", "invitation_code": invitation["invitation_code"]})
    seller = login(client, account)
    customer, buyer = create_company(client, operator, "合成采购企业")
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": org, "market": "COMPUTE", "name": "星桥算力 · 演示",
    }).json()["id"]
    rights = supplier_file(client, supplier, seller, "ownership")
    benchmark = supplier_file(client, supplier, seller, "benchmark")
    expiry = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    evidence = request(client, "POST", f"/suppliers/{supplier}/evidences", seller, status=201, json={
        "kind": "COMPUTE_RIGHTS", "reference": rights, "valid_until": expiry,
    }).json()
    request(client, "POST", f"/suppliers/{supplier}/evidences", seller, status=201,
            json={"kind": "BENCHMARK", "reference": benchmark})
    request(client, "POST", f"/suppliers/{supplier}/submit", seller)
    request(client, "POST", f"/admin/suppliers/{supplier}/review", operator,
            json={"decision": "APPROVED", "reason": "Synthetic QA documents"})
    products = []
    for model, memory, region, count in (("H100", 80, "华东 · 上海", 32), ("A100", 80, "华北 · 北京", 16),
                                          ("L40S", 48, "华南 · 深圳", 12), ("H800", 80, "西南 · 成都", 4)):
        spec = {"gpu_model": model, "vram_gb": memory, "physical_region": region}
        product = request(client, "POST", "/products", seller, status=201, json={
            "supplier_id": supplier, "name": f"{model} 算力池 · 演示", "market": "COMPUTE",
            "unit": "GPU_HOUR", "unit_price": "5.00", "currency": "CNY", "service_region": region,
            "specification": {**spec, "gpu_count": 1},
        }).json()["id"]
        products.append(product)
        request(client, "POST", f"/products/{product}/publish", operator, json={"evidence_id": evidence["id"]})
        resource = request(client, "POST", "/compute/resources", seller, status=201, json={
            **spec, "gpu_count": count, "product_id": product, "ownership_reference": rights,
            "benchmark_reference": benchmark, "rights_valid_until": expiry,
        }).json()
        if model != "H800":
            request(client, "POST", f"/compute/resources/{resource['id']}/verification", operator,
                    json={"note": "Synthetic equipment"})

    start = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=1)
    for pool, count, offset, duration, state in (
        (0, 24, 0, 96, "opened"), (1, 16, 0, 52, "opened"), (0, 8, 0, 24, "confirmed"),
        (2, 6, 18, 80, "confirmed"), (1, 8, 72, 60, "confirmed"), (0, 12, 120, 36, "hold"),
        (2, 4, 32, 12, "inquiry"),
    ):
        body = {"organization_id": customer, "product_id": products[pool], "requirements": "隔离演示 · 合成排期",
                "compute_schedule": {"starts_at": (start + timedelta(hours=offset)).isoformat(),
                                     "duration_hours": duration, "gpu_count": count}}
        if state == "inquiry":
            request(client, "POST", "/rfqs", buyer, status=201, json=body)
            continue
        quote = issue_quote(client, body, buyer, seller)
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        path = f"/orders/{order['id']}"
        request(client, "POST", path + "/contract", operator, json=contract_payload(client, order, operator))
        if state == "hold":
            continue
        confirm_contract(client, order, buyer, seller)
        review, credit = independent_credit(client, order, buyer, operator)
        request(client, "POST", review, operator, json=credit)
        if state == "opened":
            request(client, "POST", path + "/start-fulfillment", operator)
            window = reservation(client, order, buyer)
            proof = upload(client, path, "DELIVERY", operator)
            request(client, "POST", "/compute" + path + "/provisioning", operator, status=201, json={
                "resource_id": window["resource_id"], "instance_reference": "demo-" + uuid4().hex,
                "starts_at": window["starts_at"], "ends_at": window["ends_at"],
                "delivery_owner": "合成演示", "opening_attachment_id": proof["id"],
                "opened_at": datetime.now(UTC).isoformat(),
            })
    return org, seller, buyer, owner, customer, start


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(app) as client:
        org, seller, buyer, owner, other, start = seed(client, credentials())
        path = f"/organizations/{org}/supplier-overview"
        request(client, "GET", path, buyer, status=404)
        request(client, "GET", path, owner, status=403)
        request(client, "GET", f"/organizations/{other}/supplier-overview", seller, status=404)
        print("PASS buyer, wrong workspace and other organization blocked")

        def overview(at):
            with patch("aix.supplier_monitor.utcnow", return_value=at):
                return request(client, "GET", path, seller).json()

        report = overview(start)
        assert report["active_orders"] == 6 and report["pending_quotes"] == 1
        assert report["published_products"] == 4
        rows = {row["gpu_model"]: row for row in report["resources"]}
        assert set(rows) == {"H100", "A100", "L40S", "H800"}
        assert rows["H100"]["rented"] == 24 and rows["H100"]["reserved"] == 8
        assert rows["A100"]["rented"] == 16 and rows["L40S"]["idle"] == 12
        assert rows["H800"]["unavailable"] == 4
        assert sum(len(row["periods"]) for row in rows.values()) == 6
        assert all(row["gpu_count"] == sum(row[k] for k in ("rented", "reserved", "idle", "unavailable"))
                   for row in rows.values())
        assert not any(k in str(report) for k in ("ownership_reference", "instance_reference", "buyer_organization",
                                                  "delivery_owner", "external_reference", "attachment_id"))
        print("PASS active, reserved, idle, unavailable, one window per lease, no private fields")
        for at in (start - timedelta(seconds=1), start + timedelta(hours=96)):
            assert sum(r["rented"] for r in overview(at)["resources"]) == 0
        later = overview(start + timedelta(hours=24))
        assert all(w["status"] != "HELD" for r in later["resources"] for w in r["periods"])
        assert sum(r["reserved"] for r in later["resources"]) == 6
        print("PASS future provisioning and end boundaries, expired holds and future bookings")
        expired = overview(start + timedelta(days=31))
        assert expired["published_products"] == 0
        assert sum(row["unavailable"] for row in expired["resources"]) == 64
        assert all(not row["periods"] for row in expired["resources"])
        print("PASS expired equipment rights excluded from idle capacity")


if __name__ == "__main__":
    main()
