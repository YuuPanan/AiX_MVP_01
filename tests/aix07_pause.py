"""Verify operator pause controls and preserved settlement in isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from os import environ
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import create_app
from tests.aix02_authorization import create_company, credentials, funded_order, issue_quote, login, request, rfq_body
from tests.aix03_trade import mock_provider, product, queue, upload, verify_statement
from tests.aix04_gateway import chat, usage
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit, reservation
from tests.aix06_after_sales import confirmation, paid_compute, refund_confirmation, refund_request, review, verify_ledger
from tests.scratch import verify_scratch


INTAKE = "/admin/intake"
REASON = "AIX-07 synthetic pause rehearsal"


def change_pause(client, path, auth, paused, *, status=200):
    return request(client, "PATCH", path, auth, status=status, json={"paused": paused, "reason": REASON})


def assert_intake_blocked(response):
    assert response.json() == {"detail": "Pilot intake is paused"}


def verify_targeted_pauses(client, token, rfq, quote, buyer, operator, sku, compute):
    target = f"/admin/products/{sku['id']}/pause"
    product_path = f"/products/{sku['id']}"
    quote_path = f"/quotes/{quote['id']}"
    order_path = f"/orders/{token['id']}"
    filter_ = {"q": sku["name"]}
    assert len(request(client, "GET", "/products", params=filter_).json()) == 1
    change_pause(client, target, buyer, True, status=403)
    paused = change_pause(client, target, operator, True).json()
    assert paused["paused_at"] and paused["version"] == sku["version"]
    replay = change_pause(client, target, operator, True).json()
    assert datetime.fromisoformat(replay.pop("paused_at")) == datetime.fromisoformat(paused.pop("paused_at"))
    assert replay == paused
    assert request(client, "GET", "/products", params=filter_).json() == []
    request(client, "GET", product_path, status=404)
    request(client, "POST", "/rfqs", buyer, status=404, json=rfq)
    request(client, "POST", f"{quote_path}/accept", buyer, status=409)
    request(client, "GET", quote_path, buyer)
    request(client, "GET", f"/products/{compute['id']}")
    historical = verify_statement(client, token, buyer, "FULFILLING", token["amount"])
    attachment_id = historical["contract"]["evidence_ref"].split(":")[1]
    assert request(client, "GET", f"{order_path}/attachments/{attachment_id}", buyer).content.startswith(b"%PDF-")
    assert historical["contract"]["payment_instructions"] is None
    queue(client, operator, token, "AUTHORIZATION_REVIEW")
    resumed = change_pause(client, target, operator, False).json()
    assert resumed["paused_at"] is None and resumed["version"] == paused["version"]
    print(f"PASS product pause {sku['id']}: listing/link/RFQ blocked (404), old quote accept 409, unrelated Compute and historical attachment/CSV readable")

    supplier_path = f"/admin/suppliers/{sku['supplier_id']}/review"
    request(client, "POST", supplier_path, buyer, status=403, json={"decision": "SUSPENDED", "reason": REASON})
    request(client, "POST", supplier_path, operator, json={"decision": "SUSPENDED", "reason": REASON})
    request(client, "GET", product_path, status=404)
    request(client, "POST", f"{quote_path}/accept", buyer, status=409)
    assert request(client, "GET", order_path, buyer).json()["contract"]["payment_instructions"] is None
    request(client, "POST", supplier_path, operator, json={"decision": "APPROVED", "reason": REASON})
    request(client, "GET", product_path)
    queue(client, operator, token, "AUTHORIZATION_REVIEW", present=False)
    print(f"PASS supplier pause {sku['supplier_id']}: operator-only, old quote accept 409, existing order retained, valid rights restored coverage")


def verify_global_pause(client, token, buyer, seller, operator, rfq, quote, compute):
    route = f"/orders/{token['id']}"
    compute_route = f"/orders/{compute['id']}"
    request(client, "GET", INTAKE, buyer, status=403)
    change_pause(client, INTAKE, buyer, True, status=403)
    request(client, "PATCH", INTAKE, operator, status=422, json={"paused": True, "reason": " "})
    assert request(client, "GET", INTAKE, operator).json()["paused"] is False

    started, finish = Event(), Event()

    def paused_during_request(*args):
        started.set()
        assert finish.wait(15)
        return mock_provider(*args)

    key = str(uuid4())
    with patch("aix.token.call_provider", side_effect=paused_during_request) as adapter, ThreadPoolExecutor(1) as pool:
        call = pool.submit(chat, client, token, buyer, key)
        try:
            assert started.wait(10)
            changed = change_pause(client, INTAKE, operator, True)
            state = changed.json()
            assert state["paused"] and state["reason"] == REASON and state["updated_at"]
        finally:
            finish.set()
        response = call.result(timeout=10)
        usage_id = response.json()["usage"]["id"]
        repeated = chat(client, token, buyer, key, status=409)
        assert repeated.headers["X-AIX-Usage-ID"] == usage_id
        assert_intake_blocked(chat(client, token, buyer, str(uuid4()), status=409))
        assert adapter.call_count == 1 and usage(client, token, buyer)[0]["status"] == "RECORDED"
    with TestClient(create_app()) as restarted:
        saved = request(restarted, "GET", INTAKE, operator).json()
        assert datetime.fromisoformat(saved.pop("updated_at")) == datetime.fromisoformat(state.pop("updated_at"))
        assert saved == state
    request(client, "GET", f"/products/{rfq['product_id']}")
    assert_intake_blocked(request(client, "POST", "/rfqs", buyer, status=409, json=rfq))
    seen = request(client, "GET", f"/rfqs/{quote['rfq_id']}", seller).json()
    assert_intake_blocked(request(client, "POST", f"/rfqs/{seen['id']}/quotes", seller, status=409, json={
        "unit_price": "5.00", "terms": "Synthetic test", "expires_at": quote["expires_at"],
    }))
    assert_intake_blocked(request(client, "POST", f"/quotes/{quote['id']}/accept", buyer, status=409))
    prior = request(client, "POST", f"/quotes/{token['quote_id']}/accept", buyer).json()
    assert prior["id"] == token["id"]
    assert request(client, "GET", route, buyer).json()["contract"]["payment_instructions"] is None
    proof = upload(client, route, "DELIVERY", seller)
    assert_intake_blocked(request(client, "POST", f"{route}/delivery-evidences", seller, status=409, json={
        "evidence_ref": proof["reference"], "summary": "Synthetic delivery withheld during pause",
    }))
    held = reservation(client, compute, buyer)
    opening = upload(client, compute_route, "DELIVERY", operator)
    provision_path = f"/compute{compute_route}/provisioning"
    provision = {"resource_id": held["resource_id"], "starts_at": held["starts_at"], "ends_at": held["ends_at"],
                 "instance_reference": f"synthetic-local-{uuid4()}", "opened_at": datetime.now(UTC).isoformat(),
                 "delivery_owner": "AIX-07 synthetic operator", "opening_attachment_id": opening["id"]}
    assert_intake_blocked(request(client, "POST", provision_path, operator, status=409, json=provision))
    print(f"PASS durable intake pause {changed.headers['X-Request-ID']}: RFQ, quote, new order, delivery, GPU opening and new Token 409; committed Token usage {usage_id} settled once; browse and accepted quote retry work")
    return changed.headers["X-Request-ID"], provision_path, provision


def verify_finance(client, token, pending, buyer, operator):
    path = f"/orders/{pending['id']}"
    assert request(client, "GET", path, buyer).json()["contract"]["payment_instructions"] is None
    receipt, credit = independent_credit(client, pending, buyer, operator)
    request(client, "POST", receipt, operator, json=credit)
    verify_statement(client, pending, buyer, "PAID", pending["amount"])
    assert_intake_blocked(request(client, "POST", f"{path}/start-fulfillment", operator, status=409))
    refund = refund_request(client, token, buyer, token["amount"])
    assert review(client, refund, operator)["state"] == "APPROVED"
    proof = upload(client, f"/orders/{token['id']}", "REFUND", operator)
    payload = confirmation(str(uuid4()), proof, token["amount"], token["currency"])
    assert refund_confirmation(client, refund, operator, payload)["state"] == "PROCESSED"
    verify_ledger(client, token, buyer, "CANCELLED", token["amount"], token["amount"], "REFUNDED")
    print(f"PASS paused settlement: late credit {pending['id']} independently verified, new start 409, refund {token['id']} independently verified and detail/list/CSV agree")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    account = credentials()
    with Session(engine()) as db:
        operator_id = create_operator(db, **account).id
        db.commit()
    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("Live upstream blocked")),
          TestClient(create_app()) as client):
        operator = login(client, account)
        buyer_company, buyer = create_company(client, operator, "AIX-07 synthetic pause buyer")
        seller_company, seller = create_company(client, operator, "AIX-07 synthetic pause supplier")
        sku = product(client, seller_company, seller, operator, "TOKEN_API")
        compute = product(client, seller_company, seller, operator, "COMPUTE")
        environ["AIX_TOKEN_PRODUCT_ID"] = sku["id"]
        rfq = rfq_body(buyer_company, sku["id"])
        existing = issue_quote(client, rfq, buyer, seller)
        path, _, _ = funded_order(client, existing, buyer_company, seller_company, buyer, seller, operator)
        token = request(client, "GET", path, buyer).json()
        quote = issue_quote(client, rfq, buyer, seller)
        pending_quote = issue_quote(client, rfq, buyer, seller)
        pending = request(client, "POST", f"/quotes/{pending_quote['id']}/accept", buyer).json()
        request(client, "POST", f"/orders/{pending['id']}/contract", operator, json=contract_payload(client, pending, operator))
        confirm_contract(client, pending, buyer, seller)
        gpu = paid_compute(client, compute["id"], buyer_company, buyer, seller, operator, datetime.now(UTC) + timedelta(hours=3))
        request(client, "POST", f"/orders/{gpu['id']}/start-fulfillment", operator)
        verify_targeted_pauses(client, token, rfq, quote, buyer, operator, sku, compute)
        resumed = None
        try:
            request_id, provision_path, provision = verify_global_pause(client, token, buyer, seller, operator, rfq, quote, gpu)
            verify_finance(client, token, pending, buyer, operator)
        finally:
            if request(client, "GET", INTAKE, operator).json()["paused"]:
                resumed = change_pause(client, INTAKE, operator, False)
        assert resumed is not None and resumed.json()["paused"] is False
        request(client, "POST", provision_path, operator, status=201, json=provision)
        request(client, "POST", f"/quotes/{quote['id']}/accept", buyer)
        with Session(engine()) as db:
            actions = {event.action: event for event in db.scalars(select(AuditLog).where(
                AuditLog.actor_id == operator_id, AuditLog.entity_type.in_(("pilot_intake", "product", "supplier")),
            ))}
            assert {"product.paused", "product.resumed", "supplier.reviewed", "pilot.intake_paused",
                    "pilot.intake_resumed"}.issubset(actions)
            assert actions["pilot.intake_paused"].request_id == request_id
            assert actions["pilot.intake_resumed"].request_id == resumed.headers["X-Request-ID"]
            assert actions["product.paused"].details == {"reason": REASON}
        print(f"PASS resume and audit {resumed.headers['X-Request-ID']}: GPU opening and old valid quote work; actor, reason and request IDs recorded")
    print("AIX-07 pause regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
