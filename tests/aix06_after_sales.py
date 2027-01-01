"""Run dispute and refund regression against independent PostgreSQL and scanned synthetic evidence."""

from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from os import environ
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import create_company, credentials, login, request
from tests.aix03_trade import MONEY_FIELDS, product, queue, upload
from tests.aix04_gateway import buy_model, chat
from tests.aix05_compute import contract_payload, confirm_contract, create_order, independent_credit, reservation
from tests.scratch import verify_scratch


def verify_ledger(client, order, buyer, state, paid, refunded, status):
    path = f"/orders/{order['id']}"
    scope = {"organization_id": order["buyer_organization_id"]}
    detail = request(client, "GET", path, buyer, params=scope).json()
    bills = request(client, "GET", "/billing/statements", buyer, params=scope).json()
    bill, = (item for item in bills if item["order_id"] == order["id"])
    csv, = DictReader(StringIO(request(client, "GET", f"{path}/statement.csv", buyer, params=scope).text))
    assert detail["statement"] == bill == csv
    assert detail["state"] == csv["order_state"] == state and csv["currency"] == order["currency"]
    assert csv["payment_status"] == status
    assert tuple(Decimal(csv[field]) for field in MONEY_FIELDS) == (
        Decimal(order["amount"]), Decimal("0.00"), Decimal(paid), Decimal(refunded),
    )
    return detail


def paid_compute(client, sku, company, buyer, seller, operator, starts_at):
    order = create_order(client, sku, company, buyer, seller, starts_at)
    path = f"/orders/{order['id']}"
    request(client, "POST", f"{path}/contract", operator, json=contract_payload(client, order, operator))
    confirm_contract(client, order, buyer, seller)
    review, credit = independent_credit(client, order, buyer, operator)
    request(client, "POST", review, operator, json=credit)
    order = request(client, "GET", path, buyer).json()
    assert order["state"] == "PAID" and reservation(client, order, buyer)["status"] == "CONFIRMED"
    return order


def open_gpu(client, order, buyer, seller, operator):
    path = f"/orders/{order['id']}"
    request(client, "POST", f"{path}/start-fulfillment", operator)
    held = reservation(client, order, buyer)
    proof = upload(client, path, "DELIVERY", operator)
    opening = request(client, "POST", f"/compute{path}/provisioning", operator, status=201, json={
        "resource_id": held["resource_id"], "starts_at": held["starts_at"], "ends_at": held["ends_at"],
        "opened_at": datetime.now(UTC).isoformat(), "instance_reference": f"synthetic-gpu-{uuid4()}",
        "delivery_owner": "Synthetic operations owner", "opening_attachment_id": proof["id"],
    }).json()
    handover = upload(client, path, "DELIVERY", seller)
    return opening, handover


def delivery(client, path, seller, proof):
    request(client, "POST", f"{path}/delivery-evidences", seller,
            json={"evidence_ref": proof["reference"], "summary": "Synthetic GPU handover"})


def refund_request(client, order, buyer, amount):
    path = f"/orders/{order['id']}/refund-requests"
    refund = request(client, "POST", path, buyer, status=201, json={
        "amount": amount, "reason": "Synthetic after-sales refund test",
    }).json()
    assert refund["state"] == "REQUESTED" and not refund["external_reference"]
    return f"{path}/{refund['id']}"


def review(client, path, operator, *, status=200, decision="APPROVE"):
    return request(client, "POST", f"{path}/review", operator, status=status, json={
        "decision": decision, "note": "Synthetic operations review",
    }).json()


def confirmation(reference, attachment, amount, currency):
    return {"external_reference": reference, "evidence_ref": attachment["reference"],
            "amount": str(amount), "currency": currency, "received_at": datetime.now(UTC).isoformat()}


def refund_confirmation(client, path, operator, proof, *, status=200):
    return request(client, "POST", f"{path}/confirm", operator, status=status, json=proof).json()


def archive_overlap(client, order, operator, *, status):
    request(client, "POST", f"/orders/{order['id']}/contract", operator, status=status,
            json=contract_payload(client, order, operator))
    return order


def verify_partial_then_full(client, order, other, overlap, buyer, operator):
    path = f"/orders/{order['id']}"
    other_path = f"/orders/{other['id']}"
    total = Decimal(order["amount"])
    part = Decimal("3.25")
    refund = refund_request(client, order, buyer, str(part))
    reference = str(uuid4())
    proof = confirmation(reference, upload(client, path, "REFUND", operator), part, order["currency"])
    wrong_kind = upload(client, path, "CONTRACT", operator)
    other_proof = upload(client, other_path, "REFUND", operator)
    verify_ledger(client, order, buyer, "PAID", total, "0.00", "REFUND_REQUESTED")
    queue(client, operator, order, "PENDING_REFUND")
    pending = request(client, "POST", f"{path}/refund-requests", buyer, status=409, json={
        "amount": "1.00", "reason": "Synthetic duplicate pending refund",
    })
    assert pending.headers["X-AIX-Error-Code"] == "error.refund_pending"
    refund_confirmation(client, refund, operator, proof, status=409)
    review(client, refund, buyer, status=403)
    approved = review(client, refund, operator)
    assert approved["state"] == "APPROVED" and approved["confirmed_at"] is None
    verify_ledger(client, order, buyer, "PAID", total, "0.00", "REFUND_APPROVED")
    request(client, "POST", f"{refund}/confirm", operator, status=422,
            json={key: value for key, value in proof.items() if key != "evidence_ref"})
    for invalid in ("synthetic-unscanned-refund", wrong_kind["reference"], other_proof["reference"]):
        refund_confirmation(client, refund, operator, {**proof, "evidence_ref": invalid}, status=422)
    for mismatch in ({"amount": "1.00"}, {"currency": "USD"}):
        refund_confirmation(client, refund, operator, {**proof, **mismatch}, status=422)
    verify_ledger(client, order, buyer, "PAID", total, "0.00", "REFUND_APPROVED")
    assert reservation(client, order, buyer)["status"] == "CONFIRMED"
    confirmed = refund_confirmation(client, refund, operator, proof)
    assert confirmed["state"] == "PROCESSED" and confirmed["confirmed_at"] and confirmed["capacity_review"] is None
    assert refund_confirmation(client, refund, operator, proof) == confirmed
    verify_ledger(client, order, buyer, "PAID", total, part, "PARTIALLY_REFUNDED")
    assert reservation(client, order, buyer)["status"] == "CONFIRMED"
    queue(client, operator, order, "PENDING_REFUND", present=False)
    print(f"PASS refund approval and actual payment are separate ({order['id']}): invalid evidence 422, "
          f"event replay safe, partial CNY {part} recorded without releasing the pool; detail/list/CSV agree")

    remaining = total - part
    excess = request(client, "POST", f"{path}/refund-requests", buyer, status=422,
                     json={"amount": str(remaining + Decimal('0.01')), "reason": "Synthetic excessive amount"})
    assert excess.headers["X-AIX-Error-Code"] == "error.refund_excess"
    final_refund = refund_request(client, order, buyer, str(remaining))
    assert review(client, final_refund, operator)["state"] == "APPROVED"
    verify_ledger(client, order, buyer, "PAID", total, part, "REFUND_APPROVED")
    new_proof = confirmation(str(uuid4()), upload(client, path, "REFUND", operator), remaining, order["currency"])
    refund_confirmation(client, final_refund, operator, {**new_proof, "external_reference": reference}, status=409)
    archive_overlap(client, overlap, operator, status=409)
    recorded = refund_confirmation(client, final_refund, operator, new_proof)
    assert recorded["state"] == "PROCESSED" and recorded["capacity_review"] is None
    verify_ledger(client, order, buyer, "CANCELLED", total, total, "REFUNDED")
    assert reservation(client, order, buyer)["status"] == "RELEASED"
    new_order = archive_overlap(client, overlap, operator, status=200)
    assert reservation(client, new_order, buyer)["status"] == "HELD"
    timeline = request(client, "GET", f"{path}/timeline", buyer).json()
    assert sum(event["action"] == "refund.verified" for event in timeline) == 2
    print(f"PASS excess amount and reused flow blocked; cumulative CNY {total} refund "
          f"released pre-opening reservation {order['id']} and allowed overlapping order {new_order['id']}")
    return reference


def exercise_dispute(client, order, buyer, seller, operator):
    path = f"/orders/{order['id']}"
    case_path = f"{path}/disputes"
    payload = {"reason": "Synthetic GPU delivery failure"}
    request(client, "POST", case_path, seller, status=404, json=payload)
    case = request(client, "POST", case_path, buyer, status=201, json=payload).json()
    request(client, "POST", case_path, buyer, status=409, json=payload)
    disputed = {**order, "state": "DISPUTED"}
    assert queue(client, operator, disputed, "OPEN_DISPUTE")["record_id"] == case["id"]
    request(client, "POST", f"{path}/acceptance", buyer, status=409, json={"note": "Premature synthetic acceptance"})
    evidence_path = f"{case_path}/{case['id']}/evidences"
    resolution_path = f"{case_path}/{case['id']}/resolve"
    request(client, "POST", evidence_path, buyer, status=422, json={
        "evidence_ref": "synthetic-unscanned-dispute-evidence", "summary": "Synthetic diagnosis",
    })
    attached = upload(client, path, "DISPUTE", buyer)
    request(client, "POST", evidence_path, buyer, status=204, json={
        "evidence_ref": attached["reference"], "summary": "Synthetic scanned delivery-failure report",
    })
    outcome = {"decision": "Synthetic review of delivery evidence", "redeliver": True}
    request(client, "POST", resolution_path, buyer, status=403, json=outcome)
    resolved = request(client, "POST", resolution_path, operator, json=outcome).json()
    assert resolved["resolved_at"] and resolved["decision"] == outcome["decision"]
    request(client, "POST", resolution_path, operator, status=409, json=outcome)
    queue(client, operator, disputed, "OPEN_DISPUTE", present=False)
    verify_ledger(client, order, buyer, "FULFILLING", order["amount"], "0.00", "PAID")
    timeline = request(client, "GET", f"{path}/timeline", buyer).json()
    assert sum(event["action"] == "dispute.opened" for event in timeline) == 1
    assert any(event["action"] == "dispute.evidence_added" and event["details"]["evidence_ref"] == attached["reference"]
               for event in timeline)
    print(f"PASS disputed delivery {order['id']} blocks acceptance; actor, unique open case and scanned evidence "
          "checked, operator re-delivery closes the queue item")


def verify_manual_capacity_review(client, order, opening, overlap, buyer, operator, duplicate):
    path = f"/orders/{order['id']}"
    total = Decimal(order["amount"])
    dispute = request(client, "POST", f"{path}/disputes", buyer, status=201, json={
        "reason": "Synthetic delivery could not be restored",
    }).json()
    resolution = f"{path}/disputes/{dispute['id']}/resolve"
    refund = refund_request(client, order, buyer, str(total))
    assert review(client, refund, operator)["state"] == "APPROVED"
    redelivery = {"decision": "Synthetic re-delivery proposal", "redeliver": True}
    request(client, "POST", resolution, operator, status=409, json=redelivery)
    verify_ledger(client, order, buyer, "DISPUTED", total, "0.00", "REFUND_APPROVED")
    proof = confirmation(str(uuid4()), upload(client, path, "REFUND", operator), total, order["currency"])
    refund_confirmation(client, refund, operator, {**proof, "external_reference": duplicate}, status=409)
    verify_ledger(client, order, buyer, "DISPUTED", total, "0.00", "REFUND_APPROVED")
    recorded = refund_confirmation(client, refund, operator, proof)
    assert recorded["state"] == "PROCESSED" and recorded["capacity_review"] == "PENDING"
    verify_ledger(client, order, buyer, "CANCELLED", total, total, "REFUNDED")
    assert reservation(client, order, buyer)["status"] == "PROVISIONED"
    assert request(client, "GET", f"/compute{path}/provisioning", buyer).json() == opening
    cancelled = {**order, "state": "CANCELLED"}
    assert queue(client, operator, cancelled, "GPU_REFUND_REVIEW")["record_id"] == recorded["id"]
    request(client, "POST", resolution, operator, status=409, json=redelivery)
    closed = request(client, "POST", resolution, operator, json={
        "decision": "Synthetic dispute settled by the verified refund", "redeliver": False,
    }).json()
    assert closed["resolved_at"]
    queue(client, operator, cancelled, "OPEN_DISPUTE", present=False)
    archive_overlap(client, overlap, operator, status=409)
    manual = f"{refund}/capacity-review"
    disposition = upload(client, path, "DELIVERY", operator)
    opening_download = request(client, "GET", f"{path}/attachments/{opening['opening_attachment_id']}", operator)
    copied_opening = upload(client, path, "DELIVERY", operator, opening_download.content)
    submitted = {"evidence_ref": disposition["reference"], "note": "Synthetic post-opening capacity disposition"}
    request(client, "POST", manual, buyer, status=403, json=submitted)
    for invalid in ("synthetic-unscanned-capacity-review", proof["evidence_ref"], copied_opening["reference"]):
        request(client, "POST", manual, operator, status=422, json={**submitted, "evidence_ref": invalid})
    done = request(client, "POST", manual, operator, json=submitted).json()
    assert done["capacity_review"] == "RESOLVED" and done["state"] == "PROCESSED"
    queue(client, operator, cancelled, "GPU_REFUND_REVIEW", present=False)
    assert reservation(client, order, buyer)["status"] == "PROVISIONED"
    archive_overlap(client, overlap, operator, status=409)
    verify_ledger(client, order, buyer, "CANCELLED", total, total, "REFUNDED")
    print(f"PASS closed refund {order['id']} with opened GPU: shared reference rejected; CNY {total} actual refund "
          "posted and evidenced manual review clears its task while overlapping capacity stays blocked")


def verify_unresolved_usage(client, operator):
    order, buyer = buy_model(client, operator)
    with patch("aix.token.call_provider", side_effect=httpx.ReadTimeout("Synthetic operator follow-up")):
        usage_id = chat(client, order, buyer, str(uuid4()), status=504).headers["x-aix-usage-id"]
    total = Decimal(order["amount"])
    refund = refund_request(client, order, buyer, str(total))
    assert queue(client, operator, order, "TOKEN_REVIEW")["record_id"] == usage_id
    review(client, refund, operator, status=409)
    verify_ledger(client, order, buyer, "FULFILLING", total, "0.00", "REFUND_REQUESTED")
    path = f"/orders/{order['id']}"
    reconcile = request(client, "POST", f"/admin/token/usage/{usage_id}/reconciliation", operator, json={
        "outcome": "NO_CHARGE", "evidence_ref": "synthetic-upstream-reconciliation",
    }).json()
    assert reconcile["status"] == "NO_CHARGE"
    queue(client, operator, order, "TOKEN_REVIEW", present=False)
    assert review(client, refund, operator)["state"] == "APPROVED"
    verify_ledger(client, order, buyer, "FULFILLING", total, "0.00", "REFUND_APPROVED")
    proof = confirmation(str(uuid4()), upload(client, path, "REFUND", operator), total, order["currency"])
    refund_confirmation(client, refund, operator, proof)
    verify_ledger(client, order, buyer, "CANCELLED", total, total, "REFUNDED")
    print(f"PASS Token usage {usage_id}: unresolved review blocks approval, explicit no-charge reconciliation "
          f"unblocks refund with proof, USD {total} reflected in detail/list/CSV")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    operator_account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **operator_account)
    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("External upstream is forbidden")),
          TestClient(app) as client):
        operator = login(client, operator_account)
        buyer_company, buyer = create_company(client, operator, "AIX-06 synthetic buyer")
        seller_company, seller = create_company(client, operator, "AIX-06 synthetic supplier")
        sku = product(client, seller_company, seller, operator, "COMPUTE")["id"]
        starts_at = datetime.now(UTC) + timedelta(hours=1)
        opened_at = starts_at + timedelta(hours=2)
        # Create both competitors while the pool is free. Their archiving races with the paid orders below.
        first = create_order(client, sku, buyer_company, buyer, seller, starts_at)
        second = create_order(client, sku, buyer_company, buyer, seller, opened_at)
        booked = paid_compute(client, sku, buyer_company, buyer, seller, operator, starts_at)
        opened = paid_compute(client, sku, buyer_company, buyer, seller, operator, opened_at)
        used_reference = verify_partial_then_full(client, booked, opened, first, buyer, operator)
        opening, proof = open_gpu(client, opened, buyer, seller, operator)
        path = f"/orders/{opened['id']}"
        delivery(client, path, seller, proof)
        exercise_dispute(client, opened, buyer, seller, operator)
        delivery(client, path, seller, proof)
        verify_manual_capacity_review(client, opened, opening, second, buyer, operator, used_reference)
        verify_unresolved_usage(client, operator)
    print("AIX-06 after-sales regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
