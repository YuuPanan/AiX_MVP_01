"""Run with python -B -m tests.aix02_permissions against the local regression cluster."""

from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from secrets import token_urlsafe
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.procurement import Order, Payment, Refund
from tests.scratch import verify_scratch


API = "/api/v1"


def request(client, method, path, auth=None, *, status=200, **kwargs):
    response = client.request(method, API + path, headers=auth, **kwargs)
    assert response.status_code == status, (method, path, status, response.status_code, response.text)
    if response.content and response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    return response


def credentials(label, run_id):
    return {"email": f"aix02-{label}-{run_id}@example.com", "password": token_urlsafe(24)}


def login(client, account):
    session = request(client, "POST", "/auth/login", json=account)
    return {"Authorization": "Bearer " + session["access_token"]}


def select_workspace(client, auth, org, mode, status=200):
    return request(client, "POST", "/auth/workspace", auth, status=status,
                   json={"organization_id": org, "mode": mode})


def register(client, label, run_id):
    account = credentials(label, run_id)
    user = request(client, "POST", "/auth/register", status=201, json=account)
    return user, login(client, account)


def verify_organization_permissions(client, op, run_id):
    owner_user, owner = register(client, "enterprise-owner", run_id)
    member_account = credentials("enterprise-member", run_id)
    outsider_user, outsider = register(client, "enterprise-outsider", run_id)
    body = {"name": "QA Enterprise " + run_id, "owner_email": owner_user["email"].upper()}
    request(client, "POST", "/organizations", status=401, json=body)
    request(client, "POST", "/organizations", owner, status=403, json=body)
    request(client, "POST", "/organizations", op, status=422, json={"name": body["name"]})
    request(client, "POST", "/organizations", op, status=404,
            json={**body, "owner_email": credentials("missing-owner", run_id)["email"]})
    assert request(client, "GET", "/organizations", owner) == []
    org = request(client, "POST", "/organizations", op, status=201, json=body)
    assert set(org) == {"id", "name", "registration_country", "role"}
    assert org["role"] == "OWNER" and request(client, "GET", "/organizations", owner) == [org]
    assert request(client, "GET", "/organizations", op) == []

    path = f"/organizations/{org['id']}"
    roster, invites = path + "/members", path + "/invitations"
    payload = {"email": member_account["email"], "role": "BUYER"}
    outsider_org = request(client, "POST", "/organizations", op, status=201,
                           json={"name": "QA Outsider " + run_id, "owner_email": outsider_user["email"]})
    assert [company["id"] for company in request(client, "GET", "/organizations", outsider)] == [outsider_org["id"]]
    for nonmember in (op, outsider):
        for url in (path, roster, invites):
            request(client, "GET", url, nonmember, status=404)
        request(client, "POST", invites, nonmember, status=404, json=payload)
    request(client, "POST", "/organizations", owner, status=403, json=body)

    def issue():
        return request(client, "POST", invites, owner, status=201, json=payload)

    acceptance = "/organization-invitations/accept"
    revoked_code = {"invitation_code": issue()["invitation_code"]}
    request(client, "POST", acceptance, status=401, json=revoked_code)
    request(client, "POST", acceptance, outsider, status=404, json=revoked_code)
    future_member = request(client, "POST", "/auth/register", status=201, json=member_account)
    member = login(client, member_account)
    request(client, "DELETE", invites, owner, status=204, params={"email": payload["email"]})
    request(client, "POST", acceptance, member, status=404, json=revoked_code)
    replaced_code = {"invitation_code": issue()["invitation_code"]}
    issued = issue()
    active_code = {"invitation_code": issued["invitation_code"]}
    request(client, "POST", acceptance, member, status=404, json=replaced_code)
    pending, = request(client, "GET", invites, owner)
    assert datetime.fromisoformat(pending.pop("expires_at")) == datetime.fromisoformat(issued["expires_at"])
    assert pending == payload

    simultaneous = Barrier(2, timeout=10)

    def accept_once():
        simultaneous.wait()
        return client.post(API + acceptance, headers=member, json=active_code).status_code

    with ThreadPoolExecutor(max_workers=2) as attempts:
        first, second = attempts.submit(accept_once), attempts.submit(accept_once)
        assert sorted((first.result(timeout=15), second.result(timeout=15))) == [201, 404]
    assert request(client, "GET", path, member) == {**org, "role": "BUYER"}
    for url in (roster, invites):
        request(client, "GET", url, member, status=403)
    request(client, "POST", invites, member, status=403, json=payload)
    members = client.get(API + roster, headers=owner)
    assert members.status_code == 200 and members.headers["cache-control"] == "no-store"
    assert {(item["email"], item["role"]) for item in members.json()} == {
        (owner_user["email"], "OWNER"), (future_member["email"], "BUYER"),
    }
    assert request(client, "GET", invites, owner) == []
    print("PASS operator-appointed enterprise owner, tenant-only roster, private email and one-use email-bound invitations")


def invite(client, owner, org, member, auth, role):
    invitation = request(client, "POST", f"/organizations/{org}/invitations", owner, status=201,
                         json={"email": member["email"], "role": role})
    accepted = request(client, "POST", "/organization-invitations/accept", auth, status=201,
                       json={"invitation_code": invitation["invitation_code"]})
    assert accepted["role"] == role


def product(client, seller, seller_org, op, run_id):
    supplier = request(client, "POST", "/suppliers", seller, status=201,
                       json={"name": f"QA supplier {run_id}", "organization_id": seller_org, "market": "TOKEN_API"})
    supplier_path = f"/suppliers/{supplier['id']}"
    rights = request(client, "POST", supplier_path + "/evidences", seller, status=201, json={
        "kind": "TOKEN_AUTHORIZATION", "reference": f"fixtures/rights/{run_id}",
        "valid_until": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    })
    request(client, "POST", supplier_path + "/submit", seller)
    request(client, "POST", "/admin" + supplier_path + "/review", op,
            json={"decision": "APPROVED", "reason": "AIX-02 test data"})
    draft = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier["id"], "market": "TOKEN_API", "name": f"QA text {run_id}",
        "specification": {"model": "qa-text", "model_version": "1", "api_type": "TEXT"},
        "unit": "REQUEST", "currency": "USD", "unit_price": "5", "service_region": "US",
    })
    return request(client, "POST", f"/products/{draft['id']}/publish", op,
                   json={"evidence_id": rights["id"]})["id"]


def rfq_payload(org, product_id):
    return {"organization_id": org, "product_id": product_id, "quantity": "2", "requirements": "QA text requests"}


def order(client, buyer, buyer_org, seller, product_id):
    rfq = request(client, "POST", "/rfqs", buyer, status=201, json=rfq_payload(buyer_org, product_id))
    quote = request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
        "terms": "AIX-02 synthetic order", "unit_price": "5",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    })
    return request(client, "POST", f"/quotes/{quote['id']}/accept", buyer)


def upload(client, path, auth, kind):
    return request(client, "POST", path + "/attachments", {
        **auth, "Content-Type": "application/pdf", "X-Filename": f"qa-{kind.lower()}.pdf",
    }, status=201, params={"kind": kind}, content=f"%PDF-1.4\nAIX-02 {kind}\n%%EOF\n".encode())


def verify_permissions(client, op, operator_id, run_id):
    owner_a, buyer_a = register(client, "buyer-a", run_id)
    owner_b, buyer_b = register(client, "buyer-b", run_id)
    seller_owner, seller = register(client, "supplier", run_id)
    member, dual_role = register(client, "dual-role", run_id)
    finance, finance_auth = register(client, "finance", run_id)
    org_a, org_b, seller_org = [
        request(client, "POST", "/organizations", op, status=201,
                json={"name": label + run_id, "registration_country": "US", "owner_email": owner["email"]})["id"]
        for owner, label in ((owner_a, "QA Buyer A "), (owner_b, "QA Buyer B "), (seller_owner, "QA Supplier "))
    ]
    invite(client, buyer_a, org_a, member, dual_role, "BUYER")
    invite(client, seller, seller_org, member, dual_role, "SUPPLIER")
    invite(client, buyer_a, org_a, finance, finance_auth, "FINANCE")
    product_id = product(client, seller, seller_org, op, run_id)
    first = order(client, buyer_a, org_a, seller, product_id)
    second = order(client, buyer_b, org_b, seller, product_id)
    path = f"/orders/{first['id']}"
    buyer_scope = f"?organization_id={org_a}"
    seller_scope = f"?organization_id={seller_org}"
    feed = f"/organizations/{seller_org}/supplier-notifications"

    contract = upload(client, path, op, "CONTRACT")
    proof = upload(client, path, finance_auth, "PAYMENT")
    instructions = f"Private buyer instructions {run_id}"
    request(client, "POST", path + "/contract", op, json={
        "version": "qa-v1", "evidence_ref": contract["reference"], "sha256": contract["sha256"],
        "payment_instructions": instructions,
    })
    vendor_confirmation = request(client, "POST", path + "/contract/confirm", seller,
                                  json={"organization_id": seller_org})
    vendor_instructions = vendor_confirmation["payment_instructions"]
    request(client, "POST", path + "/contract/confirm", buyer_a, json={"organization_id": org_a})
    request(client, "POST", path + "/payment-receipts", finance_auth, status=201, json={
        "channel": "qa-wire", "external_reference": "qa-receipt-" + run_id, "amount": first["amount"],
        "currency": first["currency"], "evidence_ref": proof["reference"],
    })

    # Recreate a pre-proof historical record in the disposable QA database to check legacy redaction.
    with Session(engine()) as db, db.begin():
        db.get(Order, first["id"]).state = "COMPLETED"
        db.add(Payment(order_id=first["id"], channel="qa-wire", external_reference="qa-paid-" + run_id,
                       amount=Decimal(first["amount"]), currency="USD", evidence_ref="legacy/buyer-wire",
                       verified_by=operator_id))
        db.add(Refund(order_id=first["id"], amount=Decimal("1"), reason="QA partial adjustment", state="PROCESSED",
                      evidence_ref="legacy/buyer-refund", external_reference="qa-refund-" + run_id))

    shared = (path, path + "/timeline", path + f"/attachments/{contract['id']}", path + "/statement.csv")
    private_path = path + f"/attachments/{proof['id']}"
    request(client, "GET", private_path + buyer_scope, dual_role, status=404)
    select_workspace(client, dual_role, org_a, "buyer")
    for auth in (buyer_a, dual_role, finance_auth, op):
        for url in (*shared, private_path):
            request(client, "GET", url + buyer_scope, auth)
    for url in shared:
        request(client, "GET", url + seller_scope, seller)
    expected_ids = {first["id"], second["id"], first["rfq_id"], second["rfq_id"]}
    assert {item["target_id"] for item in request(client, "GET", feed, seller)["items"]} == expected_ids
    request(client, "GET", feed, dual_role, status=404)
    select_workspace(client, dual_role, seller_org, "supplier")
    assert {item["target_id"] for item in request(client, "GET", feed, dual_role)["items"]} == expected_ids
    report = request(client, "GET", path + "/statement.csv" + buyer_scope, finance_auth)
    row, = list(DictReader(StringIO(report.text)))
    assert row["order_id"] == first["id"] and row["verified_paid"] == "10.00" and row["verified_refunded"] == "1.00"
    print("PASS authorized buyer, finance, supplier and operations read history and scoped CSV")

    for url in (*shared, private_path):
        request(client, "GET", url, buyer_b, status=404)
        request(client, "GET", url + buyer_scope, buyer_b, status=404)
    request(client, "GET", feed, buyer_b, status=404)
    request(client, "GET", "/billing/statements" + buyer_scope, buyer_b, status=404)
    second_bill, = request(client, "GET", "/billing/statements", buyer_b)
    assert second_bill["order_id"] == second["id"]
    print("PASS cross-enterprise detail, timeline, attachment, notification, CSV and scoped billing: HTTP 404")

    assert vendor_instructions is None
    request(client, "GET", private_path, seller, status=404)
    request(client, "GET", path + "/payment-receipts" + seller_scope, dual_role, status=404)
    for auth, scope in ((seller, ""), (dual_role, seller_scope)):
        summary = request(client, "GET", path + scope, auth)
        assert summary["contract"]["payment_instructions"] is None
        for record in (summary["payment"], summary["refunds"][0]):
            assert record["external_reference"] is None and record["evidence_ref"] is None
    history = request(client, "GET", path + buyer_scope, finance_auth)
    assert history["contract"]["payment_instructions"] == instructions
    assert history["payment"]["evidence_ref"] == "legacy/buyer-wire"
    print("PASS payment and refund details and attachments restricted to authorized buyer and operations")

    member_url = f"/organizations/{org_a}/members/{member['id']}"
    select_workspace(client, dual_role, org_a, "buyer")
    request(client, "PATCH", member_url, buyer_a, json={"role": "FINANCE"})
    request(client, "GET", path + "/statement.csv" + buyer_scope, dual_role, status=404)
    select_workspace(client, dual_role, org_a, "finance")
    request(client, "POST", "/rfqs", dual_role, status=403, json=rfq_payload(org_a, product_id))
    request(client, "GET", path + "/statement.csv" + buyer_scope, dual_role)
    print("PASS old session honors downgrade to finance: new RFQ HTTP 403, scoped CSV HTTP 200")

    request(client, "DELETE", member_url, buyer_a, status=204)
    for url in (*shared, private_path, path + "/payment-receipts", "/billing/statements"):
        request(client, "GET", url + buyer_scope, dual_role, status=404)
    select_workspace(client, dual_role, seller_org, "supplier")
    request(client, "GET", path + seller_scope, dual_role)
    request(client, "DELETE", f"/organizations/{seller_org}/members/{member['id']}", seller, status=204)
    for url in (*shared, private_path, feed):
        request(client, "GET", url, dual_role, status=404)
    request(client, "GET", "/users/me", dual_role)
    for auth in (buyer_a, finance_auth, op):
        request(client, "GET", path + "/statement.csv" + buyer_scope, auth)
    request(client, "GET", feed, seller)
    print("PASS removed buyer/supplier memberships reject old links with original bearer: HTTP 404")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")

    run_id = uuid4().hex[:10]
    operator_credentials = credentials("operator", run_id)
    with TestClient(app) as client:
        with Session(engine()) as db, db.begin():
            operator = create_operator(db, **operator_credentials)
            operator_id = operator.id
        op = login(client, operator_credentials)
        verify_organization_permissions(client, op, run_id)
        verify_permissions(client, op, operator_id, run_id)
    print("AIX-02 permissions: 6 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
