"""Verify concurrent bank-credit and refund confirmations on a live scratch API."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from time import perf_counter
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.procurement import Order, Payment, PaymentReceipt, Refund
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix03_trade import product, queue, receipt, upload, verify_statement
from tests.aix05_compute import confirm_contract, contract_payload, create_order, reservation
from tests.aix06_after_sales import confirmation, refund_request, review, verify_ledger
from tests.scratch import verify_scratch


def confirmation_burst(client, operator, workers, name, cases):
    released = 0.0

    def mark_release():
        nonlocal released
        released = perf_counter()

    gate = Barrier(workers, action=mark_release, timeout=10)
    choices = [index % len(cases) for index in range(workers)]

    def send(index):
        path, payload = cases[index]
        gate.wait(timeout=10)
        start = perf_counter()
        response = client.post(f"/api/v1{path}", headers=operator, json=payload, timeout=25)
        return start, perf_counter(), response

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(send, choices))
    responses = [response for _, _, response in outcomes]
    winners = {index for index, response in zip(choices, responses, strict=True) if response.status_code == 200}
    status_codes = [response.status_code for response in responses]
    assert len(winners) == 1, (name, status_codes)
    winner, = winners
    assert status_codes == [200 if index == winner else 409 for index in choices], (name, status_codes)
    for response in responses:
        if response.status_code == 409:
            assert "reference already linked" in response.json()["detail"], (name, response.text)
    successes = [response for response in responses if response.status_code == 200]
    result = successes[0].json()
    assert all(response.json() == result for response in successes), name
    request_ids = {response.headers["X-Request-ID"] for response in successes}
    assert len(request_ids) == len(successes), name
    metrics = {"name": name, "elapsed_s": round(max(end for _, end, _ in outcomes) - released, 6),
               "requests": [{"status": response.status_code, "latency_ms": round((end - start) * 1000, 3),
                             "request_id": response.headers["x-request-id"]}
                            for start, end, response in outcomes]}
    return winner, result, request_ids, metrics


def audit_rows(db, entity_type, entity_id, action):
    return db.scalars(select(AuditLog).where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id,
                                            AuditLog.action == action)).all()


def check_payments(client, orders, prepared, buyer, operator, winner, result, request_ids):
    for index, (order, (path, approval, _, _)) in enumerate(zip(orders, prepared, strict=True)):
        order_id = order["id"]
        credited = index == winner
        state = "PAID" if credited else "PAYMENT_PENDING"
        credit = approval["bank_credit"]
        receipt_id = path.split("/")[-2]
        with Session(engine()) as db:
            assert db.get(Order, order_id).state == state
            payment = db.get(Payment, order_id)
            claim = db.get(PaymentReceipt, receipt_id)
            assert claim.order_id == order_id and claim.state == ("APPROVED" if credited else "PENDING")
            assert len(audit_rows(db, "payment_receipt", receipt_id, "payment_receipt.submitted")) == 1
            reviewed = audit_rows(db, "payment_receipt", receipt_id, "payment_receipt.reviewed")
            verified = audit_rows(db, "order", order_id, "payment.verified")
            assert len(reviewed) == len(verified) == int(credited)
            if credited:
                assert result["id"] == receipt_id and result["state"] == "APPROVED"
                assert reviewed[0].request_id == verified[0].request_id and reviewed[0].request_id in request_ids
                assert payment.external_reference == credit["external_reference"] and payment.evidence_ref == credit["evidence_ref"]
                assert payment.amount == Decimal(order["amount"]) and payment.currency == order["currency"]
                assert payment.bank_credited_at == datetime.fromisoformat(credit["credited_at"])
                matching = db.scalars(select(Payment.order_id).where(
                    Payment.channel == payment.channel, Payment.external_reference == credit["external_reference"],
                )).all()
                assert matching == [order_id]
            else:
                assert payment is None and claim.reviewed_at is None
        queue(client, operator, {**order, "state": state}, "PENDING_RECEIPT", present=not credited)
        if order["market"] == "COMPUTE":
            assert reservation(client, order, buyer)["status"] == ("CONFIRMED" if credited else "HELD")
    return [verify_statement(client, order, buyer, "PAID" if index == winner else "PAYMENT_PENDING",
                             order["amount"] if index == winner else "0",
                             pending="0" if index == winner else order["amount"])["statement"]
            for index, order in enumerate(orders)]


def check_refunds(client, orders, cases, buyer, operator, winner, result, request_ids):
    statements = []
    for index, (order, (path, proof)) in enumerate(zip(orders, cases, strict=True)):
        order_id, refund_id = order["id"], path.split("/")[-2]
        confirmed = index == winner
        state = "CANCELLED" if confirmed else "PAID"
        with Session(engine()) as db:
            refund = db.get(Refund, refund_id)
            assert db.get(Order, order_id).state == state and refund.order_id == order_id
            assert refund.amount == Decimal(order["amount"]) and refund.state == ("PROCESSED" if confirmed else "APPROVED")
            verified = audit_rows(db, "order", order_id, "refund.verified")
            assert len(verified) == int(confirmed)
            if confirmed:
                assert result["id"] == refund_id and result["state"] == "PROCESSED"
                assert refund.external_reference == proof["external_reference"] and refund.evidence_ref == proof["evidence_ref"]
                assert refund.confirmed_at is not None and verified[0].request_id in request_ids
                assert verified[0].details["refund_id"] == refund_id
                assert db.scalars(select(Refund.id).where(Refund.external_reference == proof["external_reference"])).all() == [refund_id]
            else:
                assert refund.external_reference is None and refund.evidence_ref is None and refund.confirmed_at is None
            if order["market"] == "COMPUTE":
                assert len(audit_rows(db, "order", order_id, "COMPUTE_RESERVATION_RELEASED")) == int(confirmed)
        queue(client, operator, {**order, "state": state}, "PENDING_REFUND", present=not confirmed)
        if order["market"] == "COMPUTE":
            assert reservation(client, order, buyer)["status"] == ("RELEASED" if confirmed else "CONFIRMED")
        statement = verify_ledger(client, order, buyer, state, order["amount"], order["amount"] if confirmed else "0",
                                  "REFUNDED" if confirmed else "REFUND_APPROVED")
        statements.append(statement["statement"])
    return statements


def money_race(client, workers: int) -> dict:
    if not __debug__ or not 2 <= workers <= 16 or client.base_url.host != "127.0.0.1":
        raise ValueError("Run 2 to 16 workers with an assertion-enabled loopback QA client")
    if engine().url != verify_scratch("DATABASE_URL", "aix", "aix_regression"):
        raise ValueError("QA app engine must point to the verified scratch database")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    operator = login(client, account)
    company, buyer = create_company(client, operator, "AIX concurrent money synthetic buyer")
    supplier, seller = create_company(client, operator, "AIX concurrent money synthetic supplier")
    token = product(client, supplier, seller, operator, "TOKEN_API")
    compute = product(client, supplier, seller, operator, "COMPUTE")

    token_orders = []
    for _ in range(2):
        offer = issue_quote(client, rfq_body(company, token["id"]), buyer, seller)
        token_orders.append(request(client, "POST", f"/quotes/{offer['id']}/accept", buyer).json())
    compute_order = create_order(client, compute["id"], company, buyer, seller, datetime.now(UTC) + timedelta(hours=2))
    groups = ([token_orders[0]], [token_orders[1], compute_order])
    for order in (*token_orders, compute_order):
        request(client, "POST", f"/orders/{order['id']}/contract", operator, json=contract_payload(client, order, operator))
        confirm_contract(client, order, buyer, seller)
        order["state"] = "PAYMENT_PENDING"

    bursts, evidence = [], {}
    for suffix, orders in zip(("same_order", "cross_order"), groups, strict=True):
        name = f"payment_{suffix}"
        reference = str(uuid4())
        prepared = [receipt(client, order, buyer, operator, reference) for order in orders]
        winner, result, request_ids, metrics = confirmation_burst(client, operator, workers, name,
                                                                  [(path, approval) for path, approval, _, _ in prepared])
        statements = check_payments(client, orders, prepared, buyer, operator, winner, result, request_ids)
        bursts.append(metrics)
        evidence[name] = {"winner": orders[winner]["id"], "committed_receipt": result["id"], "statements": statements}
        if len(orders) == 2:
            loser = 1 - winner
            request(client, "POST", prepared[loser][0], operator, json={"decision": "REJECT", "note": "Synthetic duplicate"})
            new_path, new_approval, _, _ = receipt(client, orders[loser], buyer, operator, str(uuid4()))
            request(client, "POST", new_path, operator, json=new_approval)
    for suffix, orders in zip(("same_order", "cross_order"), groups, strict=True):
        name = f"refund_{suffix}"
        reference = str(uuid4())
        cases = []
        for order in orders:
            path = refund_request(client, order, buyer, order["amount"])
            assert review(client, path, operator)["state"] == "APPROVED"
            proof = upload(client, f"/orders/{order['id']}", "REFUND", operator)
            cases.append((f"{path}/confirm", confirmation(reference, proof, order["amount"], order["currency"])))
        winner, result, request_ids, metrics = confirmation_burst(client, operator, workers, name, cases)
        statements = check_refunds(client, orders, cases, buyer, operator, winner, result, request_ids)
        bursts.append(metrics)
        evidence[name] = {"winner": orders[winner]["id"], "committed_refund": result["id"], "statements": statements}
    return {"bursts": bursts, "evidence": evidence}
