"""Exercise the pilot GPU pool workflow on isolated PostgreSQL and ClamAV."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.fulfillment import Provision, Reservation, Resource
from aix.identity import create_operator
from aix.main import app
from aix.procurement import Payment
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request
from tests.aix03_trade import pdf, queue, race, upload, verify_statement
from tests.scratch import verify_scratch


INSTRUCTIONS = "AIX-05 synthetic remittance instructions for local QA only"


def supplier_file(client, supplier, seller, label, content=None):
    return request(client, "POST", f"/suppliers/{supplier}/attachments", {
        **seller, "X-Filename": f"aix05-{label}.pdf", "Content-Type": "application/pdf",
    }, status=201, content=pdf(label) if content is None else content).json()["reference"]


def prepare_pool(client, company, seller, operator, buyer_company, buyer):
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": company, "market": "COMPUTE", "name": "AIX-05 synthetic supplier",
    }).json()["id"]
    rights_content = pdf("ownership")
    rights = supplier_file(client, supplier, seller, "ownership", rights_content)
    benchmark = supplier_file(client, supplier, seller, "benchmark")
    expiry = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    evidence = request(client, "POST", f"/suppliers/{supplier}/evidences", seller, status=201, json={
        "kind": "COMPUTE_RIGHTS", "reference": rights, "valid_until": expiry,
    }).json()
    request(client, "POST", f"/suppliers/{supplier}/evidences", seller, status=201, json={
        "kind": "BENCHMARK", "reference": benchmark,
    })
    request(client, "POST", f"/suppliers/{supplier}/submit", seller)
    request(client, "POST", f"/admin/suppliers/{supplier}/review", operator,
            json={"decision": "APPROVED", "reason": "Synthetic rights review in isolated QA"})
    specification = {"gpu_model": "Synthetic QA GPU", "gpu_count": 1, "vram_gb": 16, "physical_region": "Local QA"}
    sku = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier, "market": "COMPUTE", "name": "AIX-05 synthetic pool", "specification": specification,
        "unit": "GPU_HOUR", "currency": "CNY", "unit_price": "5.00", "service_region": "Local QA",
    }).json()["id"]
    request(client, "POST", f"/products/{sku}/publish", operator, json={"evidence_id": evidence["id"]})
    bad = {**specification, "product_id": sku, "ownership_reference": f"attachment:{uuid4()}",
           "benchmark_reference": benchmark, "rights_valid_until": expiry}
    request(client, "POST", "/compute/resources", seller, status=422, json=bad)
    duplicate = supplier_file(client, supplier, seller, "duplicate", rights_content)
    request(client, "POST", "/compute/resources", seller, status=422,
            json={**bad, "ownership_reference": rights, "benchmark_reference": duplicate})
    resource = request(client, "POST", "/compute/resources", seller, status=201,
                       json={**bad, "ownership_reference": rights}).json()
    assert resource["verified_at"] is None and resource["gpu_count"] == 1
    window = datetime.now(UTC) + timedelta(hours=1)
    unverified = scheduled_quote(client, sku, buyer_company, buyer, seller, window)
    assert_shortage(client, unverified, buyer, seller, 0)
    verification = f"/compute/resources/{resource['id']}/verification"
    note = {"note": "Reviewed the two scanned synthetic PDF files"}
    request(client, "POST", verification, seller, status=403, json=note)
    reviewed = request(client, "POST", verification, operator, json=note).json()
    assert reviewed["verified_by"] and reviewed["verified_at"]
    oversized = scheduled_quote(client, sku, buyer_company, buyer, seller, window, count=2)
    assert_shortage(client, oversized, buyer, seller, 1)
    assert reviewed["ownership_reference"] == rights and reviewed["benchmark_reference"] == benchmark
    print(f"PASS pool {resource['id']} distinct uploaded rights and benchmark reviewed by operations; "
          "unscoped attachment and equal SHA 422, supplier self-review 403, zero and insufficient capacity blocked before order creation")
    return sku, resource["id"]


def assert_shortage(client, offer, buyer, seller, available):
    blocked = request(client, "POST", f"/quotes/{offer['id']}/accept", buyer, status=409)
    assert blocked.headers["X-AIX-Error-Code"] == "error.capacity_short"
    for auth in (buyer, seller):
        rfq = request(client, "GET", f"/rfqs/{offer['rfq_id']}", auth).json()
        assert rfq["available_gpus"] == available and rfq["state"] == "QUOTED"
        assert not request(client, "GET", "/orders", auth, params={"rfq_id": rfq["id"]}).json()


def scheduled_quote(client, sku, company, buyer, seller, starts_at, count=1):
    return issue_quote(client, {
        "organization_id": company, "product_id": sku, "requirements": "AIX-05 synthetic single GPU window",
        "compute_schedule": {"gpu_count": count, "starts_at": starts_at.isoformat(), "duration_hours": 2},
    }, buyer, seller)


def create_order(client, sku, company, buyer, seller, starts_at):
    offer = scheduled_quote(client, sku, company, buyer, seller, starts_at)
    return request(client, "POST", f"/quotes/{offer['id']}/accept", buyer).json()


def contract_payload(client, order, operator):
    file = upload(client, f"/orders/{order['id']}", "CONTRACT", operator)
    return {"version": "aix05-fixture", "payment_instructions": INSTRUCTIONS,
            "evidence_ref": file["reference"], "sha256": file["sha256"]}


def confirm_contract(client, order, buyer, seller):
    path = f"/orders/{order['id']}/contract/confirm"
    for auth, company in ((seller, order["supplier_organization_id"]), (buyer, order["buyer_organization_id"])):
        result = request(client, "POST", path, auth, json={"organization_id": company}).json()
    assert result["payment_instructions"] == INSTRUCTIONS


def reservation(client, order, headers, *, status=200):
    return request(client, "GET", f"/compute/orders/{order['id']}/reservation", headers, status=status).json()


def exercise_reservation_race(client, sku, resource, company, buyer, seller, operator):
    starts_at = datetime.now(UTC) + timedelta(hours=30)
    orders = [create_order(client, sku, company, buyer, seller, starts_at) for _ in range(2)]
    payloads = [contract_payload(client, order, operator) for order in orders]
    results = race(client, [(f"/orders/{order['id']}/contract", operator, payload)
                            for order, payload in zip(orders, payloads, strict=True)])
    statuses = [result.status_code for result in results]
    assert sorted(statuses) == [200, 409], [(result.status_code, result.text) for result in results]
    first = statuses.index(200)
    winner, loser = orders[first], orders[1 - first]
    failed = payloads[1 - first]["evidence_ref"]
    path = f"/orders/{loser['id']}/attachments"
    for headers in (buyer, seller):
        assert request(client, "GET", path, headers).json() == []
        request(client, "GET", path + "/" + failed.split(":")[1], headers, status=404)
    assert request(client, "GET", path, operator).json()[0]["reference"] == failed
    for auth in (operator, buyer, seller):
        stale = request(client, "GET", f"/orders/{loser['id']}", auth).json()
        assert stale["available_gpus"] == 0 and stale["contract"] is None
    retry = request(client, "POST", f"/quotes/{winner['quote_id']}/accept", buyer).json()
    assert retry["id"] == winner["id"]
    assert_shortage(client, scheduled_quote(client, sku, company, buyer, seller, starts_at), buyer, seller, 0)
    current = reservation(client, winner, buyer)
    assert current["status"] == "HELD" and current["gpu_count"] == 1 and current["resource_id"] == resource
    reservation(client, loser, buyer, status=404)
    with Session(engine()) as db:
        assert db.scalars(select(Reservation.order_id).where(Reservation.resource_id == resource)).all() == [winner["id"]]
    adjacent = create_order(client, sku, company, buyer, seller, starts_at + timedelta(hours=2))
    request(client, "POST", f"/orders/{adjacent['id']}/contract", operator,
            json=contract_payload(client, adjacent, operator))
    next_hold = reservation(client, adjacent, buyer)
    assert datetime.fromisoformat(next_hold["starts_at"]) == datetime.fromisoformat(current["ends_at"])
    assert next_hold["resource_id"] == resource
    print(f"PASS concurrent archive HTTP {statuses}; one reservation {winner['id']} on one-GPU pool {resource}; "
          f"adjacent {adjacent['id']} starts at winner end {current['ends_at']}")
    return winner, loser, payloads[1 - first], adjacent


def independent_credit(client, order, buyer, operator):
    path = f"/orders/{order['id']}"
    receipt_file = upload(client, path, "PAYMENT", buyer)
    credit_file = upload(client, path, "BANK_CREDIT", operator)
    payment = {"channel": "aix05-test-ledger", "external_reference": str(uuid4()),
               "amount": order["amount"], "currency": order["currency"]}
    receipt = request(client, "POST", f"{path}/payment-receipts", buyer, status=201,
                      json={**payment, "evidence_ref": receipt_file["reference"]}).json()
    return f"{path}/payment-receipts/{receipt['id']}/review", {
        "decision": "APPROVE", "note": "Matched separate synthetic receipt and bank-credit PDF",
        "bank_credit": {**payment, "evidence_ref": credit_file["reference"],
                        "credited_at": datetime.now(UTC).isoformat()},
    }


def expire_hold(order):
    with Session(engine()) as db, db.begin():
        hold = db.get(Reservation, order["id"], with_for_update=True)
        assert hold.status == "HELD"
        hold.expires_at = datetime.now(UTC) - timedelta(seconds=1)


def expire_and_verify_credit(client, winner, loser, loser_contract, buyer, seller, operator):
    confirm_contract(client, winner, buyer, seller)
    before = verify_statement(client, winner, buyer, "PAYMENT_PENDING", "0")
    assert before["contract"]["payment_instructions"] == INSTRUCTIONS

    def check_lists(expected, pending=False):
        supplier_path = f"/organizations/{winner['supplier_organization_id']}/supplier-orders"
        for endpoint, auth in (("/orders", buyer), (supplier_path, seller)):
            items = request(client, "GET", endpoint, auth, params={"state": "PAYMENT_PENDING"}).json()
            item, = [row for row in items if row["id"] == winner["id"]]
            assert set(item["compute_reservation"]) == {"status", "expires_at"}
            assert item["compute_reservation"]["status"] == expected
            assert item["payment_pending_verification"] is pending
            assert "payment_instructions" not in item and "resource_id" not in item

        for auth in (buyer, seller):
            bills = request(client, "GET", "/billing/statements", auth, params={"with_reservation": True}).json()
            row, = [line for line in bills if line["order_id"] == winner["id"]]
            assert row["compute_reservation"] == item["compute_reservation"]
        company = winner["buyer_organization_id"]
        query = {"month": winner["created_at"][:7], "currency": winner["currency"]}
        ledger = request(client, "GET", f"/organizations/{company}/wallet", buyer, params=query).json()
        event, = [line for line in ledger["items"] if line["order_id"] == winner["id"]]
        assert event["kind"] == ("VERIFYING" if pending else "PENDING")
        assert event["compute_reservation"] == item["compute_reservation"]
        report = request(client, "GET", f"/organizations/{company}/procurement", buyer,
                         params={"month": query["month"]}).json()
        price, = [line for line in report["history"] if line["order_id"] == winner["id"]]
        assert price["compute_reservation"] == item["compute_reservation"]

    check_lists("HELD")
    expire_hold(winner)
    check_lists("EXPIRED")
    expired = reservation(client, winner, buyer)
    assert expired["status"] == "EXPIRED"
    path = f"/orders/{winner['id']}"
    assert request(client, "GET", path, buyer).json()["contract"]["payment_instructions"] is None
    assert request(client, "GET", path, operator).json()["contract"]["payment_instructions"] is None
    queue(client, operator, {**winner, "state": "PAYMENT_PENDING"}, "EXPIRED_RESERVATION")
    request(client, "POST", f"/orders/{loser['id']}/contract", operator, json=loser_contract)
    other = contract_payload(client, loser, operator)
    endpoint = f"/orders/{loser['id']}"
    request(client, "POST", endpoint + "/contract", operator, json=loser_contract)
    request(client, "POST", endpoint + "/contract", operator, json={**other, "version": "v2"}, status=409)
    for auth in (buyer, seller):
        file, = request(client, "GET", endpoint + "/attachments", auth).json()
        assert file["reference"] == loser_contract["evidence_ref"]
        request(client, "GET", endpoint + "/attachments/" + file["id"], auth)
        request(client, "GET", endpoint + "/attachments/" + other["evidence_ref"].split(":")[1], auth, status=404)
    reused = reservation(client, loser, buyer)
    assert reused["resource_id"] == expired["resource_id"] and reused["starts_at"] == expired["starts_at"]
    print(f"PASS expired {winner['id']} hides buyer payment instructions; full window taken by {loser['id']}")

    review_path, credit = independent_credit(client, winner, buyer, operator)
    verify_statement(client, winner, buyer, "PAYMENT_PENDING", "0", pending=winner["amount"])
    check_lists("EXPIRED", pending=True)
    result = request(client, "POST", review_path, operator, json=credit).json()
    assert result["state"] == "APPROVED"
    assert request(client, "POST", review_path, operator, json=credit).json() == result
    paid = verify_statement(client, winner, buyer, "PAID", winner["amount"])
    assert paid["payment"]["bank_credited_at"] is not None and paid["contract"]["payment_instructions"] is None
    assert paid["compute_capacity_review"] == "RESERVATION_EXPIRED", paid["compute_capacity_review"]
    queue(client, operator, {**winner, "state": "PAID"}, "COMPUTE_CAPACITY_REVIEW")
    queue(client, operator, {**winner, "state": "PAID"}, "PENDING_START", present=False)
    request(client, "POST", f"{path}/start-fulfillment", operator, status=409)
    request(client, "GET", f"/compute{path}/provisioning", operator, status=404)
    assert request(client, "GET", f"/compute{path}/provisioning?allow_unprovisioned=true", operator).json() is None
    route = f"/compute{path}/reservation"
    request(client, "POST", route, operator, status=409)
    queue(client, operator, {**winner, "state": "PAID"}, "COMPUTE_CAPACITY_REVIEW")
    expire_hold(loser)
    restored = request(client, "POST", route, operator).json()
    assert restored["status"] == "CONFIRMED", restored
    assert datetime.fromisoformat(restored["starts_at"]) == datetime.fromisoformat(expired["starts_at"])
    assert verify_statement(client, winner, buyer, "PAID", winner["amount"])["compute_capacity_review"] is None
    queue(client, operator, {**winner, "state": "PAID"}, "COMPUTE_CAPACITY_REVIEW", present=False)
    queue(client, operator, {**winner, "state": "PAID"}, "PENDING_START")
    with Session(engine()) as db:
        saved = db.get(Payment, winner["id"])
        assert saved.amount == Decimal(winner["amount"]) and saved.evidence_ref == credit["bank_credit"]["evidence_ref"]
        assert db.get(Provision, winner["id"]) is None
    print(f"PASS capacity lost after synthetic credit {winner['id']}: approved proof stored once, "
          f"{winner['currency']} {winner['amount']} credited, capacity queue active and opening blocked; "
          "explicit restoration cleared the review without new credit or auto-fulfillment")


def verify_post_credit_capacity_loss(client, order, buyer, operator, held):
    path = f"/orders/{order['id']}"
    with Session(engine()) as db, db.begin():
        resource = db.get(Resource, held["resource_id"], with_for_update=True)
        original_rights = resource.rights_valid_until
        resource.rights_valid_until = datetime.now(UTC) - timedelta(seconds=1)
    request(client, "POST", f"{path}/start-fulfillment", operator, status=409)
    detail = verify_statement(client, order, buyer, "PAID", order["amount"])
    assert detail["compute_capacity_review"] == "RESOURCE_UNAVAILABLE", detail["compute_capacity_review"]
    queue(client, operator, {**order, "state": "PAID"}, "COMPUTE_CAPACITY_REVIEW")
    request(client, "GET", f"/compute{path}/provisioning", operator, status=404)
    with Session(engine()) as db, db.begin():
        db.get(Resource, held["resource_id"], with_for_update=True).rights_valid_until = original_rights
    restored = request(client, "POST", f"/compute{path}/reservation", operator).json()
    assert restored["status"] == "CONFIRMED", restored
    assert datetime.fromisoformat(restored["starts_at"]) == datetime.fromisoformat(held["starts_at"])
    assert verify_statement(client, order, buyer, "PAID", order["amount"])["compute_capacity_review"] is None
    queue(client, operator, {**order, "state": "PAID"}, "COMPUTE_CAPACITY_REVIEW", present=False)
    print(f"PASS confirmed reservation resource rights changed after credit {order['id']}: start 409, "
          "RESOURCE_UNAVAILABLE review, original credit preserved, explicit same-window recovery")


def open_and_accept(client, order, buyer, seller, operator):
    path = f"/orders/{order['id']}"
    confirm_contract(client, order, buyer, seller)
    review_path, credit = independent_credit(client, order, buyer, operator)
    request(client, "POST", review_path, operator, json=credit)
    held = reservation(client, order, buyer)
    assert held["status"] == "CONFIRMED"
    verify_post_credit_capacity_loss(client, order, buyer, operator, held)
    request(client, "POST", f"{path}/start-fulfillment", operator)
    request(client, "POST", f"{path}/acceptance", buyer, status=409, json={"note": "Synthetic premature acceptance"})
    proof = upload(client, path, "DELIVERY", operator)
    window = {"resource_id": held["resource_id"], "starts_at": held["starts_at"], "ends_at": held["ends_at"],
              "instance_reference": f"synthetic-instance-{uuid4()}"}
    route = f"/compute{path}/provisioning"
    request(client, "POST", route, operator, status=422, json=window)
    opening = {**window, "opened_at": datetime.now(UTC).isoformat(), "delivery_owner": "Synthetic QA operator",
               "opening_attachment_id": proof["id"]}
    request(client, "POST", route, operator, status=422, json={**opening, "opening_attachment_id": str(uuid4())})
    request(client, "POST", route, operator, status=422,
            json={**opening, "opened_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()})
    request(client, "POST", route, operator, status=422,
            json={**opening, "ends_at": (datetime.fromisoformat(held["ends_at"]) + timedelta(minutes=1)).isoformat()})
    opened = request(client, "POST", route, operator, status=201, json=opening).json()
    assert opened["opening_attachment_id"] == proof["id"] and opened["delivery_owner"] == opening["delivery_owner"]
    assert reservation(client, order, buyer)["status"] == "PROVISIONED"
    handover = upload(client, path, "DELIVERY", seller)
    request(client, "POST", f"{path}/delivery-evidences", seller,
            json={"evidence_ref": handover["reference"], "summary": "Synthetic GPU handover"})
    request(client, "POST", f"{path}/acceptance", buyer, json={"note": "Synthetic buyer acceptance"})
    request(client, "POST", f"{path}/complete", operator)
    verify_statement(client, order, buyer, "COMPLETED", order["amount"])
    timeline = request(client, "GET", f"{path}/timeline", buyer).json()
    for action in ("COMPUTE_PROVISIONED", "order.delivered", "delivery.accepted", "order.completed"):
        assert sum(row["action"] == action for row in timeline) == 1
    print(f"PASS GPU opening evidence, window, handover and acceptance {order['id']}: missing/wrong evidence "
          f"and mismatched window rejected; exact window provisioned; {order['currency']} {order['amount']} detail/list/CSV agree")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    operator_account = credentials()
    with Session(engine()) as db:
        create_operator(db, **operator_account)
        db.commit()
    with patch("httpx.stream", side_effect=AssertionError("External upstream is forbidden")), TestClient(app) as client:
        operator = login(client, operator_account)
        buyer_company, buyer = create_company(client, operator, "AIX-05 synthetic buyer")
        seller_company, seller = create_company(client, operator, "AIX-05 synthetic seller")
        sku, pool = prepare_pool(client, seller_company, seller, operator, buyer_company, buyer)
        winner, loser, loser_contract, adjacent = exercise_reservation_race(
            client, sku, pool, buyer_company, buyer, seller, operator,
        )
        expire_and_verify_credit(client, winner, loser, loser_contract, buyer, seller, operator)
        open_and_accept(client, adjacent, buyer, seller, operator)
    print("AIX-05 Compute regression: 6 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
