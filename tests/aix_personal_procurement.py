"""Run personal and enterprise procurement against an isolated migrated PostgreSQL."""

import json
from argparse import ArgumentParser
from datetime import UTC, datetime, timedelta
from os import environ
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import credentials, login, request, upload_supplier_proof
from tests.aix02_permissions import select_workspace
from tests.aix03_trade import upload
from tests.scratch import verify_scratch


def register(client):
    account = credentials()
    request(client, "POST", "/auth/register", status=201, json=account)
    headers = login(client, account)
    user = request(client, "GET", "/users/me", headers).json()
    assert str(UUID(user["personal_organization_id"])) == user["personal_organization_id"]
    assert request(client, "GET", "/organizations", headers).json() == []
    return account, headers, user["personal_organization_id"]


def enterprise(client, operator, owner, name):
    return request(client, "POST", "/organizations", operator, status=201,
                   json={"name": name, "owner_email": owner["email"], "registration_country": "CN"}).json()


def join(client, company, owner, invited_account, invited_auth, role):
    invitation = request(client, "POST", f"/organizations/{company}/invitations", owner, status=201,
                         json={"email": invited_account["email"], "role": role}).json()
    joined = request(client, "POST", "/organization-invitations/accept", invited_auth, status=201,
                     json={"invitation_code": invitation["invitation_code"]}).json()
    assert joined["role"] == role
    assert request(client, "GET", f"/organizations/{company}", invited_auth).json()["role"] == role


def listing(client, operator, seller, seller_account, seller_subject, buyer, buyer_subject):
    supplier_input = {"organization_id": seller_subject, "market": "COMPUTE", "name": "Local QA supplier"}
    request(client, "POST", "/suppliers", seller, status=422, json={**supplier_input, "name": seller_account["email"]})
    supplier = request(client, "POST", "/suppliers", seller, status=201, json=supplier_input).json()
    profile = f"/suppliers/{supplier['id']}"
    assert supplier["status"] == "DRAFT"
    request(client, "POST", f"{profile}/submit", seller, status=409)
    rights = upload_supplier_proof(client, supplier["id"], seller, "personal supplier rights")
    evidence = request(client, "POST", f"{profile}/evidences", seller, status=201, json={
        "kind": "COMPUTE_RIGHTS", "reference": rights["reference"],
        "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
    }).json()
    sku = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier["id"], "market": "COMPUTE", "unit": "SERVICE", "currency": "CNY",
        "name": f"Synthetic compute service {uuid4().hex[:8]}", "unit_price": "31.00", "service_region": "CN",
        "specification": {"gpu_model": "Synthetic QA GPU", "gpu_count": 1, "vram_gb": 16, "physical_region": "CN"},
    }).json()
    publish = f"/products/{sku['id']}/publish"
    publish_body = {"evidence_id": evidence["id"]}
    request(client, "POST", publish, seller, status=403, json=publish_body)
    request(client, "POST", publish, operator, status=409, json=publish_body)
    request(client, "GET", f"/products/{sku['id']}", buyer, status=404)
    request(client, "POST", "/rfqs", buyer, status=404, json=rfq_input(buyer_subject, sku["id"]))
    submitted = request(client, "POST", f"{profile}/submit", seller).json()
    assert submitted["status"] == "SUBMITTED"
    review = f"/admin/suppliers/{supplier['id']}/review"
    decision = {"decision": "APPROVED", "reason": "Verified disposable synthetic rights evidence"}
    request(client, "POST", review, seller, status=403, json=decision)
    assert request(client, "POST", review, operator, json=decision).json()["status"] == "APPROVED"
    assert request(client, "POST", publish, operator, json=publish_body).json()["status"] == "PUBLISHED"
    assert request(client, "GET", f"/products/{sku['id']}", buyer).json()["id"] == sku["id"]
    assert request(client, "GET", f"{profile}/public-profile", buyer).json()["name"] == supplier_input["name"]
    benchmark = upload_supplier_proof(client, supplier["id"], seller, "personal supplier benchmark")
    resource = request(client, "POST", "/compute/resources", seller, status=201, json={
        **sku["specification"], "product_id": sku["id"], "ownership_reference": rights["reference"],
        "benchmark_reference": benchmark["reference"],
        "rights_valid_until": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }).json()
    request(client, "POST", f"/compute/resources/{resource['id']}/verification", operator,
            json={"note": "Verification of distinct synthetic resource documents"})
    print("PASS independent supplier evidence, review, listing and pre-approval access restrictions")
    return sku, evidence["id"]


def leave_drafts_before_joining(client, seller, seller_subject, sku):
    product_input = {key: sku[key] for key in (
        "supplier_id", "market", "unit", "currency", "unit_price", "service_region", "specification",
    )}
    product_input["name"] = "Synthetic personal draft left before joining a company"
    draft = request(client, "POST", "/products", seller, status=201, json=product_input).json()
    applicant = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": seller_subject, "market": "TOKEN_API", "name": "Synthetic personal pending applicant",
    }).json()
    path = f"/suppliers/{applicant['id']}"
    proof = upload_supplier_proof(client, applicant["id"], seller, "pending personal rights")
    request(client, "POST", path + "/evidences", seller, status=201, json={
        "kind": "TOKEN_AUTHORIZATION", "reference": proof["reference"],
        "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
    })
    assert request(client, "POST", path + "/submit", seller).json()["status"] == "SUBMITTED"
    return product_input, draft["id"], applicant["id"]


def rfq_input(subject, product):
    return {"organization_id": subject, "product_id": product, "quantity": "1", "requirements": "Synthetic local procurement"}


def quote(client, product, buyer, buyer_subject, seller, seller_subject):
    buyer_scope = {"organization_id": buyer_subject}
    seller_scope = {"organization_id": seller_subject}
    rfq = request(client, "POST", "/rfqs", buyer, status=201, json=rfq_input(buyer_subject, product)).json()
    assert rfq["buyer_organization_id"] == buyer_subject and rfq["supplier_organization_id"] == seller_subject
    path = f"/rfqs/{rfq['id']}"
    body = {"body": "Synthetic cross-account RFQ conversation"}
    message = request(client, "POST", path + "/messages", buyer, status=201, params=buyer_scope, json=body).json()
    assert message["sender_side"] == "BUYER"
    messages = request(client, "GET", path + "/messages", seller, params=seller_scope).json()["messages"]
    assert [(item["id"], item["body"]) for item in messages] == [(message["id"], body["body"])]
    offer = request(client, "POST", path + "/quotes", seller, status=201, json={
        "unit_price": "31.00", "tax_and_fees": "0.00", "terms": "Synthetic offer",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }).json()
    return rfq, f"/quotes/{offer['id']}/accept"


def accepted(client, path, buyer, subject, title, account_type):
    order = request(client, "POST", path, buyer).json()
    assert order["buyer_organization_id"] == subject and order["state"] == "CONTRACT_PENDING"
    assert order["snapshot"]["buyer_account_type"] == account_type
    scope = {"organization_id": subject}
    detail = request(client, "GET", f"/orders/{order['id']}", buyer, params=scope).json()
    statements = request(client, "GET", "/billing/statements", buyer, params=scope).json()
    statement, = [record for record in statements if record["order_id"] == order["id"]]
    assert statement == detail["statement"] and statement["buyer_title"] == title
    display = request(client, "GET", "/billing/statements", buyer, params={**scope, "with_buyer_type": True}).json()
    row, = [record for record in display if record["order_id"] == order["id"]]
    assert row.pop("buyer_account_type") == account_type and row == statement
    thread = request(client, "GET", f"/rfqs/{order['rfq_id']}/messages", buyer, params=scope).json()
    assert thread["personal_buyer"] == (account_type == "PERSONAL")
    return order


def inaccessible(client, rfq, order, excluded_user, excluded_scope):
    for scope in ({}, {"organization_id": excluded_scope}):
        rfq_path = f"/rfqs/{rfq['id']}"
        for path in (rfq_path, rfq_path + "/messages", rfq_path + "/quotes", f"/orders/{order['id']}"):
            request(client, "GET", path, excluded_user, status=404, params=scope)
        for path, resource in (("/rfqs", rfq), ("/orders", order)):
            response = request(client, "GET", path, excluded_user, params=scope, status=404 if scope else 200)
            if not scope:
                assert not any(item["id"] == resource["id"] for item in response.json())


def continue_existing_order(client, operator, order, buyer, seller, buyer_subject, seller_subject):
    path = f"/orders/{order['id']}"
    proof = upload(client, path, "CONTRACT", operator)
    request(client, "POST", path + "/contract", operator, json={
        "version": "qa-personal-existing", "payment_instructions": "Synthetic QA data; no remittance",
        "evidence_ref": proof["reference"], "sha256": proof["sha256"],
    })
    for party, subject in ((buyer, buyer_subject), (seller, seller_subject)):
        request(client, "POST", path + "/contract/confirm", party, json={"organization_id": subject})
    final = request(client, "GET", path, buyer, params={"organization_id": buyer_subject}).json()
    assert final["state"] == "PAYMENT_PENDING" and final["statement"]["buyer_title"] == "个人采购"


def run(legacy, fixture):
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    assert environ["AIX_ENV"] == "pilot" and environ["AIX_TOKEN_PROVIDER_URL"].startswith("https://aix-regression.invalid/")
    with engine().connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM public.alembic_version")) == "0020"
    operator_account = credentials()
    with Session(engine()) as session:
        create_operator(session, operator_account["email"], operator_account["password"])
        session.commit()
    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 200
        operator = login(client, operator_account)
        assert request(client, "GET", "/users/me", operator).json()["personal_organization_id"] is None
        legacy_actor = login(client, {k: legacy[k] for k in ("email", "password")})
        legacy_user = request(client, "GET", "/users/me", legacy_actor).json()
        legacy_subject = legacy_user["personal_organization_id"]
        assert legacy_user["id"] == legacy["user_id"] and str(UUID(legacy_subject)) == legacy_subject
        assert request(client, "GET", "/organizations", legacy_actor).json() == []
        buyer_account, buyer, buyer_subject = register(client)
        seller_account, seller, seller_subject = register(client)
        owner_account, owner, _ = register(client)
        member_account, member, member_subject = register(client)
        outsider_account, outsider, outsider_subject = register(client)
        independent_account, _, _ = register(client)
        assert len({legacy_subject, buyer_subject, seller_subject, member_subject, outsider_subject}) == 5
        for path in (f"/organizations/{buyer_subject}", f"/organizations/{buyer_subject}/members"):
            request(client, "GET", path, buyer, status=404)
        request(client, "POST", f"/organizations/{buyer_subject}/invitations", buyer, status=404,
                json={"email": outsider_account["email"], "role": "BUYER"})
        request(client, "POST", "/organizations", buyer, status=403,
                json={"name": "Unauthorized synthetic company", "owner_email": buyer_account["email"]})
        print("PASS new independent and migrated legacy scopes; personal identity hidden from company administration")

        sku, rights_id = listing(client, operator, seller, seller_account, seller_subject, buyer, buyer_subject)
        product_input, supplier_draft, supplier_pending = leave_drafts_before_joining(client, seller, seller_subject, sku)
        product = sku["id"]
        personal_rfq, personal_quote = quote(client, product, buyer, buyer_subject, seller, seller_subject)
        personal_order = accepted(client, personal_quote, buyer, buyer_subject, "个人采购", "PERSONAL")
        _, outstanding = quote(client, product, buyer, buyer_subject, seller, seller_subject)
        _, legacy_quote = quote(client, product, legacy_actor, legacy_subject, seller, seller_subject)
        accepted(client, legacy_quote, legacy_actor, legacy_subject, "个人采购", "PERSONAL")

        company = enterprise(client, operator, owner_account, "Synthetic enterprise purchasing")
        company_id = company["id"]
        outsider_company = enterprise(client, operator, outsider_account, "Synthetic unrelated enterprise")["id"]
        join(client, company_id, owner, buyer_account, buyer, "BUYER")
        join(client, company_id, owner, member_account, member, "FINANCE")
        join(client, outsider_company, outsider, seller_account, seller, "SUPPLIER")
        request(client, "POST", "/products", seller, status=404, json=product_input)
        select_workspace(client, seller, seller_subject, "supplier")
        request(client, "POST", "/products", seller, status=403, json=product_input)
        request(client, "POST", f"/products/{supplier_draft}/publish", operator, status=403,
                json={"evidence_id": rights_id})
        request(client, "POST", f"/admin/suppliers/{supplier_pending}/review", operator, status=403,
                json={"decision": "APPROVED", "reason": "Synthetic approval attempted after affiliation"})
        assert request(client, "GET", f"/products/{product}").json()["status"] == "PUBLISHED"
        print("PASS affiliated personal seller cannot create, publish or gain new approval; prior product remains listed")
        assert [org["id"] for org in request(client, "GET", "/organizations", buyer).json()] == [company_id]
        assert request(client, "GET", "/users/me", buyer).json()["personal_organization_id"] == buyer_subject
        request(client, "GET", f"/orders/{personal_order['id']}", buyer, status=404)
        select_workspace(client, buyer, buyer_subject, "buyer")
        select_workspace(client, member, member_subject, "buyer", 403)
        request(client, "POST", "/rfqs", member, status=404, json=rfq_input(member_subject, product))
        for actor, scope in ((buyer, buyer_subject), (member, company_id)):
            request(client, "POST", "/rfqs", actor, status=403, json=rfq_input(scope, product))
        request(client, "POST", "/rfqs", buyer, status=404, json=rfq_input(outsider_company, product))
        request(client, "POST", outstanding, buyer, status=403)
        request(client, "POST", f"/orders/{personal_order['id']}/reorder", buyer, status=403,
                json={"organization_id": buyer_subject})
        request(client, "POST", "/suppliers", buyer, status=403,
                json={"organization_id": buyer_subject, "market": "COMPUTE", "name": "Affiliated QA applicant"})
        inaccessible(client, personal_rfq, personal_order, owner, buyer_subject)
        inaccessible(client, personal_rfq, personal_order, member, buyer_subject)
        continue_existing_order(client, operator, personal_order, buyer, seller, buyer_subject, seller_subject)
        print("PASS affiliation blocks new personal RFQs/reorders/quote acceptance and leaves existing orders actionable")

        select_workspace(client, buyer, company_id, "buyer")
        business_rfq, business_quote = quote(client, product, buyer, company_id, seller, seller_subject)
        business_order = accepted(client, business_quote, buyer, company_id, company["name"], "COMPANY")
        company_scope = {"organization_id": company_id}
        visible = request(client, "GET", "/orders", owner, params=company_scope).json()
        assert [item["id"] for item in visible] == [business_order["id"]]
        assert request(client, "GET", f"/orders/{business_order['id']}", owner,
                       params=company_scope).json()["statement"]["buyer_title"] == company["name"]
        request(client, "GET", "/orders", buyer, params={"organization_id": buyer_subject}, status=404)
        select_workspace(client, buyer, buyer_subject, "buyer")
        scoped_personal = request(client, "GET", "/orders", buyer, params={"organization_id": buyer_subject}).json()
        assert [item["id"] for item in scoped_personal] == [personal_order["id"]]
        inaccessible(client, business_rfq, business_order, outsider, company_id)
        inaccessible(client, personal_rfq, personal_order, outsider, buyer_subject)
        print("PASS buyer snapshots and billing titles preserve personal/company attribution; unrelated tenants isolated")

        if fixture is not None:
            with fixture.open("x", encoding="utf-8") as stream:
                json.dump({"buyer": independent_account, "company_buyer": buyer_account, "seller": seller_account,
                           "finance": member_account, "company_owner": owner_account,
                           "product_id": product, "product_name": sku["name"], "company_id": company_id,
                           "company_name": company["name"], "personal_order_id": personal_order["id"],
                           "company_order_id": business_order["id"]}, stream)


if __name__ == "__main__":
    arguments = ArgumentParser(description=__doc__)
    arguments.add_argument("--legacy-fixture", type=Path, required=True, help="Private registered credentials from revision 0014")
    arguments.add_argument("--browser-fixture", type=Path, help="New private path for optional synthetic browser credentials")
    options = arguments.parse_args()
    run(json.loads(options.legacy_fixture.read_text(encoding="utf-8-sig")), options.browser_fixture)
