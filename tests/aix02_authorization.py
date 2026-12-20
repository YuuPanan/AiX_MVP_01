"""AIX-02 authorization regression against the marked local pilot test database."""

from csv import DictReader
from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.catalog import SupplierEvidence
from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.scratch import verify_scratch


def request(client, method, path, headers=None, *, status=200, **kwargs):
    response = client.request(method, f"/api/v1{path}", headers=headers, **kwargs)
    assert response.status_code == status, (method, path, response.status_code, response.text)
    return response


def credentials():
    return {"email": f"aix02-{uuid4().hex}@example.com", "password": uuid4().hex}


def login(client, account):
    result = request(client, "POST", "/auth/login", json=account).json()
    return {"Authorization": f"Bearer {result['access_token']}"}


def create_company(client, operator, name):
    account = credentials()
    request(client, "POST", "/auth/register", status=201, json=account)
    headers = login(client, account)
    company = request(client, "POST", "/organizations", operator, status=201,
                      json={"name": name, "registration_country": "CN", "owner_email": account["email"]}).json()
    return company["id"], headers


def authorize(client, supplier_id, seller, operator, *, kind="TOKEN_AUTHORIZATION"):
    evidence = request(client, "POST", f"/suppliers/{supplier_id}/evidences", seller, status=201, json={
        "kind": kind, "reference": f"test-fixture:{uuid4()}",
        "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
    }).json()
    request(client, "POST", f"/suppliers/{supplier_id}/submit", seller)
    request(client, "POST", f"/admin/suppliers/{supplier_id}/review", operator,
            json={"decision": "APPROVED", "reason": "Local synthetic rights review"})
    return evidence["id"]


def rfq_body(company_id, product_id):
    return {"organization_id": company_id, "product_id": product_id, "quantity": "2",
            "requirements": "Two synthetic text requests for local QA"}


def issue_quote(client, body, buyer, seller):
    rfq = request(client, "POST", "/rfqs", buyer, status=201, json=body).json()
    return request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
        "unit_price": "5.00", "terms": "Synthetic authorization regression",
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }).json()


def upload(client, order_path, kind, headers):
    payload = f"%PDF-1.4\nSynthetic AIX-02 {kind} {uuid4()}\n%%EOF\n".encode("ascii")
    return request(client, "POST", f"{order_path}/attachments", {
        **headers, "X-Filename": f"local-{kind.lower()}.pdf", "Content-Type": "application/pdf",
    }, status=201, params={"kind": kind}, content=payload).json()


def upload_supplier_proof(client, supplier_id, seller, label):
    payload = f"%PDF-1.4\nSynthetic supplier {label} {uuid4()}\n%%EOF\n".encode("ascii")
    return request(client, "POST", f"/suppliers/{supplier_id}/attachments", {
        **seller, "X-Filename": f"local-{label}.pdf", "Content-Type": "application/pdf",
    }, status=201, content=payload).json()


def funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator):
    order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
    assert order["snapshot"]["publication_evidence_id"] == quote["snapshot"]["publication_evidence_id"]
    path = f"/orders/{order['id']}"
    contract = upload(client, path, "CONTRACT", operator)
    request(client, "POST", f"{path}/contract", operator, json={
        "version": "local-fixture-v1", "evidence_ref": contract["reference"], "sha256": contract["sha256"],
        "payment_instructions": "Synthetic test ledger only",
    })
    for company, headers in ((buyer_company, buyer), (seller_company, seller)):
        request(client, "POST", f"{path}/contract/confirm", headers, json={"organization_id": company})
    buyer_proof = upload(client, path, "PAYMENT", buyer)
    credit_proof = upload(client, path, "BANK_CREDIT", operator)
    payment = {
        "channel": "local-fixture-ledger", "external_reference": str(uuid4()),
        "amount": order["amount"], "currency": order["currency"],
    }
    receipt = request(client, "POST", f"{path}/payment-receipts", buyer, status=201,
                      json={**payment, "evidence_ref": buyer_proof["reference"]}).json()
    request(client, "POST", f"{path}/payment-receipts/{receipt['id']}/review", operator, json={
        "decision": "APPROVE", "note": "Synthetic independent proofs matched",
        "bank_credit": {**payment, "evidence_ref": credit_proof["reference"],
                        "credited_at": datetime.now(UTC).isoformat()},
    })
    started = request(client, "POST", f"{path}/start-fulfillment", operator).json()
    assert started["state"] == "FULFILLING"
    return path, contract, buyer_proof


def assert_order_readable(client, path, contract, buyer_proof, buyer):
    detail = request(client, "GET", path, buyer).json()
    assert detail["state"] == "FULFILLING" and detail["refunds"] == []
    assert detail["contract"]["evidence_ref"] == contract["reference"]
    assert detail["payment"]["bank_credited_at"] is not None
    for evidence in (contract, buyer_proof):
        response = request(client, "GET", f"{path}/attachments/{evidence['id']}", buyer)
        assert response.content.startswith(b"%PDF-")
    statement, = DictReader(StringIO(request(client, "GET", f"{path}/statement.csv", buyer).text))
    assert statement["order_id"] == detail["id"] and statement["verified_paid"] == "10.00"
    assert statement["verified_refunded"] == "0.00"
    return detail["id"]


def assert_blocked_fulfillment(client, path, order_id, product_detail, buyer, seller, operator):
    model = product_detail["specification"]["model"]
    response = request(client, "POST", f"/model-gateway/{model}/chat/completions", {
        **buyer, "Idempotency-Key": str(uuid4()),
    }, status=409, json={"order_id": order_id, "messages": [{"role": "user", "content": "Synthetic QA"}]})
    assert "authorization" in response.json()["detail"].lower()
    response = request(client, "POST", f"{path}/delivery-evidences", seller, status=409,
                       json={"evidence_ref": "fixture-delivery-reference", "summary": "Synthetic delivery"})
    assert "authorization" in response.json()["detail"].lower()
    queue = request(client, "GET", "/admin/orders/exception-list", operator,
                    params={"kind": "AUTHORIZATION_REVIEW"}).json()
    review, = [item for item in queue["items"] if item["order_id"] == order_id]
    assert review["reason"] and review["next_action"]


def verify_compute_hold(client, buyer_company, seller_company, buyer, seller, operator):
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": seller_company, "name": "Synthetic Compute Supplier", "market": "COMPUTE",
    }).json()
    supplier_id = supplier["id"]
    evidence_id = authorize(client, supplier_id, seller, operator, kind="COMPUTE_RIGHTS")
    specification = {"gpu_model": "Synthetic GPU", "gpu_count": 1, "vram_gb": 16, "physical_region": "Test lab"}
    sku = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier_id, "name": "Synthetic scheduled GPU", "market": "COMPUTE",
        "specification": specification, "unit": "GPU_HOUR", "currency": "CNY", "unit_price": "5.00",
        "service_region": "Synthetic local test",
    }).json()
    request(client, "POST", f"/products/{sku['id']}/publish", operator, json={"evidence_id": evidence_id})
    now = datetime.now(UTC)
    ownership = upload_supplier_proof(client, supplier_id, seller, "ownership")
    benchmark = upload_supplier_proof(client, supplier_id, seller, "benchmark")
    resource = request(client, "POST", "/compute/resources", seller, status=201, json={
        **specification, "product_id": sku["id"], "ownership_reference": ownership["reference"],
        "benchmark_reference": benchmark["reference"], "rights_valid_until": (now + timedelta(days=1)).isoformat(),
    }).json()
    request(client, "POST", f"/compute/resources/{resource['id']}/verification", operator,
            json={"note": "Verified synthetic inventory"})
    quote = issue_quote(client, {
        "organization_id": buyer_company, "product_id": sku["id"], "requirements": "Synthetic reservation",
        "compute_schedule": {"gpu_count": 1, "starts_at": (now + timedelta(hours=1)).isoformat(), "duration_hours": 2},
    }, buyer, seller)
    path, contract, buyer_proof = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
    reservation_path = f"/compute{path}/reservation"
    reservation = request(client, "GET", reservation_path, operator).json()
    assert reservation["status"] == "CONFIRMED"
    opening = upload(client, path, "DELIVERY", operator)
    request(client, "POST", f"/admin/suppliers/{supplier_id}/evidences/{evidence_id}/revoke", operator,
            json={"reason": "Synthetic Compute right revoked"})
    provisioning_path = f"/compute{path}/provisioning"
    blocked = request(client, "POST", provisioning_path, operator, status=409, json={
        "resource_id": resource["id"], "instance_reference": "qa-compute-not-opened",
        "starts_at": reservation["starts_at"], "ends_at": reservation["ends_at"],
        "opened_at": datetime.now(UTC).isoformat(), "delivery_owner": "Synthetic Test Operator",
        "opening_attachment_id": opening["id"],
    })
    assert "authorization" in blocked.json()["detail"].lower()
    request(client, "GET", provisioning_path, operator, status=404)
    assert request(client, "GET", reservation_path, operator).json() == reservation
    order_id = assert_order_readable(client, path, contract, buyer_proof, buyer)
    queue = request(client, "GET", "/admin/orders/exception-list", operator,
                    params={"kind": "AUTHORIZATION_REVIEW", "limit": 100}).json()
    assert order_id in {item["order_id"] for item in queue["items"]}
    print(f"PASS revoked Compute: provisioning 409, no provision written, confirmed reservation preserved ({order_id})")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    operator_account = credentials()
    with Session(engine()) as db:
        create_operator(db, **operator_account)
        db.commit()

    with patch("httpx.stream", side_effect=AssertionError("Live providers are disabled in the regression")), TestClient(app) as client:
        operator = login(client, operator_account)
        buyer_company, buyer = create_company(client, operator, "Authorization Regression Buyer")
        seller_company, seller = create_company(client, operator, "Authorization Regression Supplier")
        supplier = request(client, "POST", "/suppliers", seller, status=201, json={
            "organization_id": seller_company, "name": "Authorization Regression Supplier", "market": "TOKEN_API",
        }).json()
        supplier_id = supplier["id"]
        sku = {
            "supplier_id": supplier_id, "name": f"Synthetic Authorization {uuid4()}", "market": "TOKEN_API",
            "specification": {"model": "local-fixture-model", "model_version": "test-v1"},
            "unit": "REQUEST", "currency": "CNY", "unit_price": "5.00", "service_region": "Synthetic local test",
        }
        product = request(client, "POST", "/products", seller, status=201, json=sku).json()
        product_path = f"/products/{product['id']}"
        body = rfq_body(buyer_company, product["id"])
        draft = request(client, "POST", "/products", seller, status=201, json=sku).json()
        draft_path = f"/products/{draft['id']}"
        request(client, "POST", f"{product_path}/publish", operator, status=409)
        request(client, "GET", product_path, status=404)
        request(client, "POST", "/rfqs", buyer, status=404, json=body)
        print("PASS unreviewed supplier: publication 409, public detail and old RFQ link 404")

        first_rights = authorize(client, supplier_id, seller, operator)
        request(client, "POST", f"{product_path}/publish", operator, json={"evidence_id": first_rights})
        current_product = request(client, "GET", product_path).json()
        assert product["id"] in {item["id"] for item in request(client, "GET", "/products", params={"q": sku["name"]}).json()}
        history_quote = issue_quote(client, body, buyer, seller)
        stale_quote = issue_quote(client, body, buyer, seller)
        assert stale_quote["snapshot"]["publication_evidence_id"] == first_rights
        historical_path, contract, buyer_proof = funded_order(
            client, history_quote, buyer_company, seller_company, buyer, seller, operator,
        )

        # Simulate the expiry boundary by moving only this generated evidence's deadline into the past.
        with Session(engine()) as db:
            db.get(SupplierEvidence, first_rights).valid_until = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()
        request(client, "POST", f"{draft_path}/publish", operator, status=409, json={"evidence_id": first_rights})
        request(client, "GET", product_path, status=404)
        request(client, "GET", f"/suppliers/{supplier_id}/public-profile", status=404)
        assert request(client, "GET", "/products", params={"q": sku["name"]}).json() == []
        request(client, "POST", "/rfqs", buyer, status=404, json=body)
        request(client, "POST", f"/quotes/{stale_quote['id']}/accept", buyer, status=409)
        historical_id = assert_order_readable(client, historical_path, contract, buyer_proof, buyer)
        repeated = request(client, "POST", f"/quotes/{history_quote['id']}/accept", buyer).json()
        assert repeated["id"] == historical_id
        assert_blocked_fulfillment(client, historical_path, historical_id, current_product, buyer, seller, operator)
        print(f"PASS expired after catalog open and quote: RFQ 404, accept 409, history+attachments+CSV 200 ({historical_id})")

        second_rights = authorize(client, supplier_id, seller, operator)
        second_version = request(client, "POST", f"{product_path}/publish", operator,
                                 json={"evidence_id": second_rights}).json()
        assert second_version["version"] > current_product["version"]
        request(client, "POST", f"/quotes/{stale_quote['id']}/accept", buyer, status=409)
        revoked_quote = issue_quote(client, body, buyer, seller)
        pending_quote = issue_quote(client, body, buyer, seller)
        revoked_path, revoked_contract, revoked_proof = funded_order(
            client, revoked_quote, buyer_company, seller_company, buyer, seller, operator,
        )

        revoke_path = f"/admin/suppliers/{supplier_id}/evidences/{second_rights}/revoke"
        reason = {"reason": "Synthetic supplier license revocation"}
        request(client, "POST", revoke_path, seller, status=403, json=reason)
        revoked = request(client, "POST", revoke_path, operator, json=reason).json()
        assert revoked["revoked_at"] is not None
        request(client, "GET", product_path, status=404)
        request(client, "POST", "/rfqs", buyer, status=404, json=body)
        request(client, "POST", f"/quotes/{pending_quote['id']}/accept", buyer, status=409)
        revoked_id = assert_order_readable(client, revoked_path, revoked_contract, revoked_proof, buyer)
        assert_blocked_fulfillment(client, revoked_path, revoked_id, second_version, buyer, seller, operator)
        print(f"PASS revoked while fulfilling: catalog/RFQ 404, accept/model/delivery 409, operations review, no refund ({revoked_id})")

        third_rights = authorize(client, supplier_id, seller, operator)
        request(client, "POST", f"{product_path}/publish", operator, json={"evidence_id": third_rights})
        request(client, "GET", product_path)
        request(client, "POST", f"/quotes/{pending_quote['id']}/accept", buyer, status=409)
        assert_blocked_fulfillment(client, revoked_path, revoked_id, second_version, buyer, seller, operator)
        print("PASS replacement rights: new catalog version visible, old quote and delivery still blocked")
        verify_compute_hold(client, buyer_company, seller_company, buyer, seller, operator)

    print("AIX-02 authorization regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
