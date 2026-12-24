"""Operational work ownership and separation of finance from case resolution, loopback only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import create_app
from aix.services.accounts import change_operator_duty
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix03_trade import pdf, product, queue, upload
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit
from tests.aix06_after_sales import confirmation, refund_confirmation, refund_request, review, verify_ledger
from tests.scratch import verify_scratch


def staff(client, duty=None):
    account = credentials()
    with Session(engine()) as db:
        key = create_operator(db, **account, **({"duty": duty} if duty else {})).id
        db.commit()
    return key, login(client, account)


def check_queue(client, order, buyer, ops_id, ops, second):
    order_id = order["id"]
    item = queue(client, ops, order, "PENDING_CONTRACT")
    assert item["follow_up"] is None and item["next_action"] and item["reason"]
    path = f"/admin/orders/{order_id}/follow-up"
    due = datetime.now(UTC) + timedelta(hours=1)
    body = {key: item[key] for key in ("opened_at", "kind", "record_id")}
    body.update(expected_version=0, due_at=due.isoformat(), next_step="Check the signed copy")

    def matching(actor, assignment):
        page = request(client, "GET", "/admin/orders/exception-list", actor,
                       params={"assignment": assignment, "kind": item["kind"]}).json()
        assert page["total"] == page["counts"][item["kind"]] == page["assignments"][assignment]
        assert page["assignments"]["all"] >= page["total"]
        return [x for x in page["items"] if x["order_id"] == order_id]

    request(client, "PUT", path, buyer, status=403, json=body)
    request(client, "PUT", path, ops, status=409, json={**body, "kind": "PENDING_START"})
    request(client, "PUT", path, ops, status=409, json={**body, "record_id": str(uuid4())})
    request(client, "PUT", path, ops, status=409, json={**body, "opened_at": due.isoformat()})
    request(client, "PUT", path, ops, status=422, json={**body, "next_step": " "})
    request(client, "PUT", path, ops, status=422, json={**body, "due_at": item["opened_at"]})
    assert matching(ops, "unassigned") and not matching(ops, "mine")
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda _: client.put(f"/api/v1{path}", headers=ops, json=body), range(2)))
    assert sorted(x.status_code for x in replies) == [200, 409]
    first = next(x for x in replies if x.status_code == 200)
    record = first.json()
    assert record["owner_id"] == ops_id and record["version"] == 1
    stored = matching(ops, "mine")[0]["follow_up"]
    assert stored == record, (stored, record)
    assert not matching(second, "mine") and not matching(second, "unassigned")
    assert not matching(ops, "overdue")
    with patch("aix.operations.utcnow", return_value=due + timedelta(seconds=1)):
        assert matching(ops, "overdue")[0]["follow_up"]["overdue"]
    updated = {**body, "next_step": "Take over and archive", "expected_version": 1}
    request(client, "PUT", path, second, status=409, json=updated)
    owner = request(client, "PUT", path, second, json={**updated, "take_over": True}).json()
    assert owner["owner_id"] != ops_id and owner["version"] == 2
    assert not matching(ops, "mine") and matching(second, "mine")
    request(client, "PUT", path, ops, status=409, json=updated)
    with Session(engine()) as db:
        event = db.scalar(select(AuditLog).where(AuditLog.request_id == first.headers["X-Request-ID"]))
        assert event.actor_id == ops_id and event.entity_type == "exception" and event.entity_id == order_id
    request(client, "POST", f"/orders/{order_id}/contract", ops, json=contract_payload(client, order, ops))
    assert not matching(second, "mine")
    request(client, "PUT", path, second, status=409, json={**updated, "expected_version": 2})
    timeline = request(client, "GET", f"/orders/{order_id}/timeline", buyer).text
    assert not any(x in timeline for x in (body["next_step"], owner["owner_email"], updated["next_step"]))
    print("PASS exception ownership, stale and concurrent updates, explicit handover, overdue, resolved, private audit")


def check_duties(client, order, buyer, seller, ops, finance):
    path = f"/orders/{order['id']}"
    assert request(client, "GET", "/users/me", finance).json()["operator_duty"] == "finance"
    assert request(client, "GET", "/auth/workspaces", ops).json()["user"]["operator_duty"] == "operations"
    request(client, "PATCH", "/admin/intake", finance, status=403, json={"paused": True, "reason": "Not permitted"})
    for actor, kind in [(ops, "BANK_CREDIT"), (ops, "REFUND"), (finance, "CONTRACT"), (finance, "DELIVERY")]:
        request(client, "POST", f"{path}/attachments", {
            **actor, "X-Filename": "restricted.pdf", "Content-Type": "application/pdf",
        }, params={"kind": kind}, content=pdf("restricted"), status=403)
    confirm_contract(client, order, buyer, seller)
    receipt, credit = independent_credit(client, order, buyer, finance)
    pending = queue(client, finance, request(client, "GET", path, finance).json(), "PENDING_RECEIPT")
    assert pending["currency"] == order["currency"]
    request(client, "POST", receipt, ops, status=403, json=credit)
    request(client, "POST", receipt, finance, json=credit)
    proof_id = credit["bank_credit"]["evidence_ref"].split(":")[1]
    request(client, "GET", path + "/attachments/" + proof_id, ops, status=404)
    assert proof_id not in request(client, "GET", path + "/attachments", ops).text
    assert not request(client, "GET", path, ops).json()["payment"]["evidence_ref"]
    request(client, "GET", path + "/attachments/" + proof_id, finance)
    request(client, "POST", path + "/start-fulfillment", finance, status=403)
    refund = refund_request(client, order, buyer, order["amount"])
    review(client, refund, finance, status=403)
    reviewer = credentials()
    with Session(engine()) as db:
        create_operator(db, **reviewer, duty="operations")
        db.commit()
    assert review(client, refund, login(client, reviewer))["state"] == "APPROVED"
    proof = upload(client, path, "REFUND", finance)
    payload = confirmation(str(uuid4()), proof, order["amount"], order["currency"])
    refund_confirmation(client, refund, ops, payload, status=403)
    for duty in ("finance", "admin"):
        with Session(engine()) as db:
            change_operator_duty(db, reviewer["email"], duty, "Local separation test")
            db.commit()
        refund_confirmation(client, refund, login(client, reviewer), payload, status=403)
    assert refund_confirmation(client, refund, finance, payload)["state"] == "PROCESSED"
    assert refund_confirmation(client, refund, finance, payload)["state"] == "PROCESSED"
    verify_ledger(client, order, buyer, "CANCELLED", order["amount"], order["amount"], "REFUNDED")
    print("PASS platform duties: finance verifies separate bank credit and actual refund, operations reviews, buyer ledger matches")


def duty_change(client):
    account = credentials()
    with Session(engine()) as db:
        create_operator(db, **account, duty="operations")
        db.commit()
    ops = login(client, account)
    for duty in ("finance", "disabled", "operations"):
        subprocess.run([sys.executable, "-B", "-m", "aix", "operator-duty", account["email"], "--duty", duty,
                        "--reason", "Local duty change"], check=True)
        request(client, "GET", "/users/me", ops, status=401)
        if duty == "disabled":
            request(client, "POST", "/auth/login", status=401, json=account)
        else:
            ops = login(client, account)
            assert request(client, "GET", "/users/me", ops).json()["operator_duty"] == duty
    print("PASS local duty change revokes previous sessions, disabled login rejected, explicit reactivation works")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(create_app()) as client:
        actor, ops = staff(client)
        _, second = staff(client)
        company, buyer = create_company(client, ops, "QA buyer")
        provider, seller = create_company(client, ops, "QA provider")
        sku = product(client, provider, seller, ops, "TOKEN_API")
        quote = issue_quote(client, rfq_body(company, sku["id"]), buyer, seller)
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        _, limited = staff(client, "operations")
        _, finance = staff(client, "finance")
        queue_url = "/admin/orders/exception-list"
        assert not any(item["order_id"] == order["id"] for item in request(
            client, "GET", queue_url, finance,
        ).json()["items"])
        check_queue(client, order, buyer, actor, ops, second)
        check_duties(client, order, buyer, seller, limited, finance)
        for url in ("/admin/suppliers", f"/suppliers/{sku['supplier_id']}/attachments",
                    f"/suppliers/{sku['supplier_id']}/evidences", "/rfqs", f"/quotes/{quote['id']}"):
            request(client, "GET", url, finance, status=403)
            request(client, "GET", url, limited)
        print("PASS finance cannot read supplier documentation, bids or private conversations")
        duty_change(client)


if __name__ == "__main__":
    main()
