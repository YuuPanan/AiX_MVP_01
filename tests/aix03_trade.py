"""Run the AIX-03 trade contract against independent PostgreSQL and ClamAV."""

from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from os import environ
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.procurement import Order, Payment
from aix.token import ProviderChat
from tests.aix02_authorization import authorize, create_company, credentials, login, request, upload_supplier_proof
from tests.scratch import verify_scratch


INSTRUCTIONS = "AIX-03 synthetic remittance instructions for local QA only"
MONEY_FIELDS = ("amount", "pending_verification", "verified_paid", "verified_refunded")


def pdf(label):
    return f"%PDF-1.4\nSynthetic AIX-03 {label} {uuid4()}\n%%EOF\n".encode("ascii")


def upload(client, path, kind, headers, content=None):
    return request(client, "POST", f"{path}/attachments", {
        **headers, "X-Filename": f"aix03-{kind.lower()}.pdf", "Content-Type": "application/pdf",
    }, status=201, params={"kind": kind}, content=content if content is not None else pdf(kind)).json()


def queue(client, operator, order, kind, *, present=True):
    result = request(client, "GET", "/admin/orders/exception-list", operator,
                     params={"kind": kind, "limit": 100}).json()
    matches = [item for item in result["items"] if item["order_id"] == order["id"]]
    assert len(matches) == (1 if present else 0), (kind, order["id"], matches)
    if matches:
        assert matches[0]["market"] == order["market"] and matches[0]["order_state"] == order["state"]
        return matches[0]


def verify_statement(client, order, buyer, state, paid, *, pending="0"):
    params = {"organization_id": order["buyer_organization_id"]}
    path = f"/orders/{order['id']}"
    detail = request(client, "GET", path, buyer, params=params).json()
    statements = request(client, "GET", "/billing/statements", buyer, params=params).json()
    item, = [record for record in statements if record["order_id"] == order["id"]]
    row, = DictReader(StringIO(request(client, "GET", f"{path}/statement.csv", buyer, params=params).text))
    assert detail["statement"] == item == row
    assert row["order_state"] == state and detail["state"] == state and row["currency"] == order["currency"]
    assert tuple(Decimal(row[field]) for field in MONEY_FIELDS) == (
        Decimal(order["amount"]), Decimal(pending), Decimal(paid), Decimal("0.00"),
    )
    assert row["payment_status"] == ("PAID" if Decimal(paid) else "PENDING_VERIFICATION" if Decimal(pending) else "UNPAID")
    if state == "PAYMENT_PENDING":
        orders = request(client, "GET", "/orders", buyer, params={**params, "rfq_id": order["rfq_id"]}).json()
        match, = [entry for entry in orders if entry["id"] == order["id"]]
        assert match["payment_pending_verification"] == bool(Decimal(pending))
    return detail


def product(client, seller_company, seller, operator, market):
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": seller_company, "name": f"AIX-03 local {market} supplier", "market": market,
    }).json()
    compute = market == "COMPUTE"
    evidence = authorize(client, supplier["id"], seller, operator,
                         kind="COMPUTE_RIGHTS" if compute else "TOKEN_AUTHORIZATION")
    spec = {"gpu_model": "Synthetic QA GPU", "gpu_count": 1, "vram_gb": 16, "physical_region": "Local QA"} if compute else {
        "model": environ["AIX_TOKEN_PROVIDER_MODEL"], "model_version": "local-v1", "api_type": "TEXT",
    }
    sku = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier["id"], "name": f"AIX-03 local {market} SKU {uuid4()}", "market": market,
        "specification": spec, "unit": "GPU_HOUR" if compute else "REQUEST",
        "currency": "CNY" if compute else "USD", "unit_price": "7.25" if compute else "5.00",
        "service_region": "Local QA",
    }).json()
    request(client, "POST", f"/products/{sku['id']}/publish", operator, json={"evidence_id": evidence})
    if compute:
        ownership = upload_supplier_proof(client, supplier["id"], seller, "ownership")
        benchmark = upload_supplier_proof(client, supplier["id"], seller, "benchmark")
        resource = request(client, "POST", "/compute/resources", seller, status=201, json={
            **spec, "product_id": sku["id"], "ownership_reference": ownership["reference"],
            "benchmark_reference": benchmark["reference"],
            "rights_valid_until": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        }).json()
        request(client, "POST", f"/compute/resources/{resource['id']}/verification", operator,
                json={"note": "Synthetic test resource verification"})
    return sku


def race(client, paths_and_payloads):
    barrier = Barrier(len(paths_and_payloads))

    def send(call):
        path, headers, payload = call
        barrier.wait(timeout=10)
        return client.post(f"/api/v1{path}", headers=headers, json=payload)

    with ThreadPoolExecutor(max_workers=len(paths_and_payloads)) as threads:
        return list(threads.map(send, paths_and_payloads))


def accept_concurrently(client, sku, buyer_company, buyer, seller):
    rfq_body = {"organization_id": buyer_company, "product_id": sku["id"], "requirements": "Synthetic trade QA"}
    competing = sku["market"] == "COMPUTE"
    if competing:
        rfq_body["compute_schedule"] = {"gpu_count": 1, "duration_hours": 2,
                                        "starts_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}
    else:
        rfq_body["quantity"] = "2"
    rfq = request(client, "POST", "/rfqs", buyer, status=201, json=rfq_body).json()
    thread = f"/rfqs/{rfq['id']}/messages"
    message = request(client, "POST", thread, buyer, status=201, json={"body": "Synthetic RFQ question"}).json()
    assert message["sender_side"] == "BUYER"
    received, = request(client, "GET", thread, seller).json()["messages"]
    assert (received["id"], received["body"], received["sender_side"]) == (
        message["id"], "Synthetic RFQ question", "BUYER",
    )
    quote_count = 2 if competing else 1
    quotes = [request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
        "unit_price": sku["unit_price"], "tax_and_fees": "0.50", "terms": f"Synthetic offer {number}",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=20)).isoformat(),
    }).json() for number in range(quote_count)]
    calls = quotes if competing else quotes * 4
    results = race(client, [(f"/quotes/{quote['id']}/accept", buyer, None) for quote in calls])
    statuses = sorted(result.status_code for result in results)
    assert statuses == ([200, 409] if competing else [200] * 4), [(r.status_code, r.text) for r in results]
    successes = [r.json() for r in results if r.is_success]
    assert len({item["id"] for item in successes}) == 1
    order = successes[0]
    timeline = request(client, "GET", f"/orders/{order['id']}/timeline", buyer).json()
    assert sum(event["action"] == "order.created" for event in timeline) == 1
    with Session(engine()) as db:
        assert list(db.scalars(select(Order.id).where(Order.rfq_id == rfq["id"]))) == [order["id"]]
        accepted = db.scalars(select(AuditLog).where(AuditLog.entity_type == "rfq", AuditLog.entity_id == rfq["id"],
                                                      AuditLog.action == "quote.accepted")).all()
        assert len(accepted) == 1 and accepted[0].details["order_id"] == order["id"]
    current = request(client, "GET", f"/rfqs/{rfq['id']}/quotes", buyer).json()
    assert sorted(item["state"] for item in current) == (["ACCEPTED", "DECLINED"] if competing else ["ACCEPTED"])
    print(f"PASS {sku['market']} concurrent {'different' if competing else 'same'} quote acceptance: "
          f"HTTP {statuses}, one DB order and one accepted/created audit ({order['id']})")
    return order


def contract(client, order, buyer, finance, seller, operator):
    path = f"/orders/{order['id']}"
    buyer_company, seller_company = order["buyer_organization_id"], order["supplier_organization_id"]
    queue(client, operator, order, "PENDING_CONTRACT")
    assert verify_statement(client, order, buyer, "CONTRACT_PENDING", "0")["contract"] is None
    request(client, "POST", f"{path}/contract/confirm", buyer, status=409,
            json={"organization_id": buyer_company})
    file = upload(client, path, "CONTRACT", operator)
    archive = {"version": "aix03-v1", "payment_instructions": INSTRUCTIONS,
               "evidence_ref": file["reference"], "sha256": file["sha256"]}
    request(client, "POST", f"{path}/contract", operator, status=422, json={**archive, "sha256": "0" * 64})
    first_archive = request(client, "POST", f"{path}/contract", operator, json=archive).json()
    assert first_archive["payment_instructions"] is None
    assert request(client, "POST", f"{path}/contract", operator, json=archive).json() == first_archive
    queue(client, operator, order, "PENDING_CONTRACT", present=False)

    parties = ((buyer, buyer_company), (finance, buyer_company), (seller, seller_company), (operator, None))

    def verify_visibility(confirmed):
        for headers, company in parties:
            details = request(client, "GET", path, headers, params={"organization_id": company} if company else {}).json()
            expected = INSTRUCTIONS if confirmed and company != seller_company else None
            assert details["contract"]["payment_instructions"] == expected, (order["market"], confirmed, company)

    verify_visibility(False)
    order_roles = ((buyer, buyer_company), (seller, seller_company))
    if order["market"] == "COMPUTE":
        order_roles = order_roles[::-1]
    for number, (headers, company) in enumerate(order_roles):
        confirmation = request(client, "POST", f"{path}/contract/confirm", headers,
                               json={"organization_id": company}).json()
        both_confirmed = number == 1
        expected = INSTRUCTIONS if both_confirmed and company == buyer_company else None
        assert confirmation["payment_instructions"] == expected
        assert request(client, "POST", f"{path}/contract/confirm", headers,
                       json={"organization_id": company}).json() == confirmation
        verify_visibility(both_confirmed)
        if not both_confirmed:
            early = upload(client, path, "PAYMENT", buyer)
            request(client, "POST", f"{path}/payment-receipts", buyer, status=409, json={
                "channel": "local-bank-fixture", "external_reference": str(uuid4()), "amount": order["amount"],
                "currency": order["currency"], "evidence_ref": early["reference"],
            })
    timeline = request(client, "GET", f"{path}/timeline", buyer).json()
    for action, count in (("contract.archived", 1), ("contract.confirmed", 2), ("payment.awaiting_verification", 1)):
        assert sum(event["action"] == action for event in timeline) == count
    verify_statement(client, order, buyer, "PAYMENT_PENDING", "0")
    print(f"PASS {order['market']} archive and party confirmation: no early instructions or submission; "
          f"buyer/finance/operator visible after both, supplier restricted, audit 1/2/1 ({order['id']})")
    return {**order, "state": "PAYMENT_PENDING"}


def evidence_states(client, order, actor):
    rows = request(client, "GET", f"/orders/{order['id']}/attachments?with_status=true", actor).json()
    return {row["reference"]: row.get("use_status") for row in rows}


def receipt(client, order, buyer, operator, external_reference):
    path = f"/orders/{order['id']}"
    content = pdf("buyer payment")
    file = upload(client, path, "PAYMENT", buyer, content)
    payload = {"channel": "LOCAL-BANK-FIXTURE", "external_reference": external_reference,
               "amount": order["amount"], "currency": order["currency"], "evidence_ref": file["reference"]}
    for edit in ({"amount": "0.01"}, {"currency": "USD" if order["currency"] == "CNY" else "CNY"}):
        request(client, "POST", f"{path}/payment-receipts", buyer, status=422, json={**payload, **edit})
    item = request(client, "POST", f"{path}/payment-receipts", buyer, status=201, json=payload).json()
    repeated = request(client, "POST", f"{path}/payment-receipts", buyer, status=201, json=payload).json()
    assert item["id"] == repeated["id"] and item["state"] == "PENDING"
    assert evidence_states(client, order, buyer)[file["reference"]] == "PENDING"
    queued = queue(client, operator, order, "PENDING_RECEIPT")
    assert queued["record_id"] == item["id"] and queued["currency"] == order["currency"]
    assert Decimal(queued["pending_verification"]) == Decimal(order["amount"])
    verify_statement(client, order, buyer, "PAYMENT_PENDING", "0", pending=queued["pending_verification"])
    actual = upload(client, path, "BANK_CREDIT", operator)
    claimed_copy = upload(client, path, "BANK_CREDIT", operator, content)
    credit = {**payload, "channel": "local-bank-fixture", "evidence_ref": actual["reference"],
              "credited_at": datetime.now(UTC).isoformat()}
    approval = {"decision": "APPROVE", "note": "Checked synthetic bank ledger", "bank_credit": credit}
    return f"{path}/payment-receipts/{item['id']}/review", approval, file, claimed_copy


def check_bad_bank_proof(client, order, buyer, operator, prepared, other_credit):
    path, approval, buyer_file, copy = prepared
    credit = approval["bank_credit"]
    request(client, "POST", path, operator, status=422,
            json={"decision": "APPROVE", "note": "Synthetic missing independent proof"})
    for edit in ({"evidence_ref": buyer_file["reference"]}, {"evidence_ref": copy["reference"]},
                 {"evidence_ref": other_credit}, {"channel": "different-bank"},
                 {"external_reference": str(uuid4())}, {"amount": "0.01"},
                 {"currency": "USD" if order["currency"] == "CNY" else "CNY"},
                 {"credited_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
                 {"credited_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()}):
        request(client, "POST", path, operator, status=422, json={**approval, "bank_credit": {**credit, **edit}})
    assert verify_statement(client, order, buyer, "PAYMENT_PENDING", "0", pending=order["amount"])["payment"] is None
    queue(client, operator, order, "PENDING_RECEIPT")
    print(f"PASS {order['market']} missing proof and 9 invalid credit details: HTTP 422; ops/CSV pending "
          f"{order['currency']} {order['amount']}, verified_paid=0.00 ({order['id']})")


def approve_competing_receipts(client, orders, prepared, buyer, operator):
    results = race(client, [(path, operator, approval) for path, approval, _, _ in prepared])
    statuses = sorted(result.status_code for result in results)
    assert statuses == [200, 409], [(r.status_code, r.text) for r in results]
    winner = next(index for index, result in enumerate(results) if result.is_success)
    loser = 1 - winner
    duplicate_ref = prepared[winner][1]["bank_credit"]["external_reference"]
    with Session(engine()) as db:
        payments = db.scalars(select(Payment).where(Payment.order_id.in_([item["id"] for item in orders]))).all()
        assert [(item.order_id, item.external_reference) for item in payments] == [(orders[winner]["id"], duplicate_ref)]
    losing_order = orders[loser]
    assert verify_statement(client, losing_order, buyer, "PAYMENT_PENDING", "0",
                            pending=losing_order["amount"])["payment"] is None
    queue(client, operator, losing_order, "PENDING_RECEIPT")
    if losing_order["market"] == "COMPUTE":
        reservation = request(client, "GET", f"/compute/orders/{losing_order['id']}/reservation", operator).json()
        assert reservation["status"] == "HELD"
    original_credit = prepared[loser][1]["bank_credit"]
    assert evidence_states(client, losing_order, operator)[original_credit["evidence_ref"]] == "UNLINKED"
    assert original_credit["evidence_ref"] not in evidence_states(client, losing_order, buyer)
    duplicate = {key: value for key, value in original_credit.items() if key != "credited_at"}
    duplicate["evidence_ref"] = prepared[loser][2]["reference"]
    receipt_path = f"/orders/{losing_order['id']}/payment-receipts"
    replayed = request(client, "POST", receipt_path, buyer, status=201, json=duplicate).json()
    assert replayed["state"] == "PENDING" and replayed["id"] == prepared[loser][0].split("/")[-2]
    request(client, "POST", prepared[loser][0], operator,
            json={"decision": "REJECT", "note": "Synthetic duplicate reference review"})
    queue(client, operator, losing_order, "PENDING_RECEIPT", present=False)
    verify_statement(client, losing_order, buyer, "PAYMENT_PENDING", "0")
    request(client, "POST", receipt_path, buyer, status=409, json=duplicate)
    rejected = prepared[loser][2]["reference"]
    assert evidence_states(client, losing_order, buyer)[rejected] == "REJECTED"
    replacement = receipt(client, losing_order, buyer, operator, str(uuid4()))
    for position, order in enumerate(orders):
        path, approval, _, _ = replacement if position == loser else prepared[position]
        confirmed = request(client, "POST", path, operator, json=approval).json()
        assert confirmed["state"] == "APPROVED"
        evidence = evidence_states(client, order, operator)
        assert evidence[approval["bank_credit"]["evidence_ref"]] == "LINKED"
        assert evidence[confirmed["evidence_ref"]] == "APPROVED"
        if position == loser:
            assert evidence[original_credit["evidence_ref"]] == "UNLINKED"
            assert evidence[rejected] == "REJECTED"
        assert request(client, "POST", path, operator, json=approval).json() == confirmed
        queue(client, operator, order, "PENDING_RECEIPT", present=False)
        queue(client, operator, {**order, "state": "PAID"}, "PENDING_START")
        verify_statement(client, order, buyer, "PAID", order["amount"])
        audit = request(client, "GET", f"/orders/{order['id']}/timeline", buyer).json()
        assert sum(event["action"] == "payment.verified" for event in audit) == 1
    print(f"PASS conflicting bank approvals across markets: HTTP {statuses}, one credited DB row; "
          f"loser {losing_order['market']} stayed unpaid; ref reuse rejected at submission, corrected receipt approved")


def mock_provider(config, _messages, _maximum):
    return ProviderChat.model_validate({
        "id": f"aix03-synthetic-{uuid4()}", "model": config.model,
        "choices": [{"message": {"role": "assistant", "content": "Synthetic response"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def complete_trade(client, order, sku, buyer, seller, operator):
    path = f"/orders/{order['id']}"
    request(client, "POST", f"{path}/start-fulfillment", operator)
    queue(client, operator, order, "PENDING_START", present=False)
    if order["market"] == "COMPUTE":
        queue(client, operator, {**order, "state": "FULFILLING"}, "PENDING_PROVISION")
        reservation = request(client, "GET", f"/compute{path}/reservation", operator).json()
        assert reservation["status"] == "CONFIRMED"
        proof = upload(client, path, "DELIVERY", operator)
        provision = {"resource_id": reservation["resource_id"], "instance_reference": f"local-qa-{uuid4()}",
                     "starts_at": reservation["starts_at"], "ends_at": reservation["ends_at"]}
        request(client, "POST", f"/compute{path}/provisioning", operator, status=422, json=provision)
        request(client, "POST", f"/compute{path}/provisioning", operator, status=201, json={
            **provision, "opened_at": datetime.now(UTC).isoformat(), "delivery_owner": "Synthetic operator",
            "opening_attachment_id": proof["id"],
        })
        queue(client, operator, order, "PENDING_PROVISION", present=False)
    else:
        route = f"/model-gateway/{sku['specification']['model']}/chat/completions"
        headers = {**buyer, "Idempotency-Key": str(uuid4())}
        payload = {"order_id": order["id"], "messages": [{"role": "user", "content": "Synthetic QA"}]}
        response = request(client, "POST", route, headers, json=payload).json()
        assert response["usage"]["status"] == "RECORDED" and response["output"]["content"] == "Synthetic response"
        request(client, "POST", route, headers, status=409, json=payload)
        proof = upload(client, path, "DELIVERY", seller)
    request(client, "POST", f"{path}/delivery-evidences", seller,
            json={"evidence_ref": proof["reference"], "summary": "Completed synthetic delivery"})
    request(client, "POST", f"{path}/acceptance", buyer, json={"note": "Synthetic acceptance"})
    queue(client, operator, {**order, "state": "ACCEPTED"}, "PENDING_COMPLETION")
    request(client, "POST", f"{path}/complete", operator)
    queue(client, operator, order, "PENDING_COMPLETION", present=False)
    verify_statement(client, order, buyer, "COMPLETED", order["amount"])
    print(f"PASS {order['market']} completed: ops steps cleared and detail/list/CSV agree on "
          f"{order['currency']} {order['amount']} verified, zero refunds ({order['id']})")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    operator_account = credentials()
    with Session(engine()) as db:
        create_operator(db, **operator_account)
        db.commit()
    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("Live upstream blocked")),
          patch("aix.token.call_provider", side_effect=mock_provider), TestClient(app) as client):
        operator = login(client, operator_account)
        buyer_company, buyer = create_company(client, operator, "AIX-03 synthetic buyer")
        seller_company, seller = create_company(client, operator, "AIX-03 synthetic supplier")
        finance_account = credentials()
        request(client, "POST", "/auth/register", status=201, json=finance_account)
        finance = login(client, finance_account)
        invitation = request(client, "POST", f"/organizations/{buyer_company}/invitations", buyer, status=201,
                             json={"email": finance_account["email"], "role": "FINANCE"}).json()
        request(client, "POST", "/organization-invitations/accept", finance, status=201,
                json={"invitation_code": invitation["invitation_code"]})

        products = [product(client, seller_company, seller, operator, market) for market in ("TOKEN_API", "COMPUTE")]
        environ["AIX_TOKEN_PRODUCT_ID"] = products[0]["id"]
        orders = [contract(client, accept_concurrently(client, sku, buyer_company, buyer, seller),
                           buyer, finance, seller, operator) for sku in products]
        shared_reference = str(uuid4())
        pending = [receipt(client, order, buyer, operator, shared_reference) for order in orders]
        for number, order in enumerate(orders):
            check_bad_bank_proof(client, order, buyer, operator, pending[number],
                                 pending[1 - number][1]["bank_credit"]["evidence_ref"])
        approve_competing_receipts(client, orders, pending, buyer, operator)
        for order, sku in zip(orders, products, strict=True):
            complete_trade(client, order, sku, buyer, seller, operator)
    print("AIX-03 trade regression: 9 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
