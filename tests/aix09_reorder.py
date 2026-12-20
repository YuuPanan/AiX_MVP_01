"""Exercise renewal authorization, quotation and capacity on isolated PostgreSQL."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.catalog import Product
from aix.db import engine
from aix.fulfillment import Reservation
from aix.identity import create_operator
from aix.main import app
from aix.procurement import Order, RFQ
from tests.aix02_authorization import authorize, create_company, credentials, funded_order, issue_quote, login, request
from tests.aix03_trade import mock_provider, product, race, upload
from tests.aix04_gateway import chat
from tests.aix05_compute import contract_payload, reservation
from tests.aix06_after_sales import delivery, open_gpu, paid_compute
from tests.scratch import verify_scratch


def submit_renewal(client, order, organization, auth, *, starts=None, status=201, **fields):
    payload = {"organization_id": organization, **fields}
    if starts is not None:
        payload["starts_at"] = starts.isoformat()
    return request(client, "POST", f"/orders/{order['id']}/reorder", auth, status=status, json=payload)


def quote_renewal(client, rfq, seller, *, status=201):
    return request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=status, json={
        "unit_price": "12.50", "terms": "Fresh synthetic AIX-09 quote", "tax_and_fees": "1.00",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }).json()


def finish_order(client, path, buyer, operator):
    request(client, "POST", f"{path}/acceptance", buyer, json={})
    return request(client, "POST", f"{path}/complete", operator).json()


def seed_token(client, sku, buyer_company, seller_company, buyer, seller, operator):
    environ["AIX_TOKEN_PRODUCT_ID"] = sku["id"]
    quote = issue_quote(client, {
        "organization_id": buyer_company, "product_id": sku["id"], "quantity": "3",
        "requirements": "Historical synthetic Token requirements",
    }, buyer, seller)
    path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
    order = request(client, "GET", path, buyer).json()
    chat(client, order, buyer, str(uuid4()))
    delivery(client, path, seller, upload(client, path, "DELIVERY", seller))
    return finish_order(client, path, buyer, operator)


def check_token(client, source, sku, buyer_company, seller_company, buyer, seller, outsider, operator):
    path = f"/orders/{source['id']}"
    source_before = request(client, "GET", path, buyer).json()
    submit_renewal(client, source, buyer_company, outsider, status=404)
    submit_renewal(client, source, seller_company, seller, status=404)
    submit_renewal(client, source, buyer_company, buyer, status=422, unit_price="0.01")
    rfq = submit_renewal(client, source, buyer_company, buyer).json()
    assert rfq["state"] == "SUBMITTED" and rfq["id"] != source["rfq_id"]
    assert Decimal(rfq["quantity"]) == 3 and rfq["requirements"] == source["snapshot"]["requirements"]
    assert request(client, "GET", f"/rfqs/{rfq['id']}/quotes", buyer).json() == []
    with Session(engine()) as db:
        assert db.get(RFQ, rfq["id"]).reorder_of_order_id == source["id"]
        assert db.scalar(select(Order.id).where(Order.rfq_id == rfq["id"])) is None
        detail = db.scalar(select(AuditLog.details).where(
            AuditLog.entity_type == "rfq", AuditLog.entity_id == rfq["id"], AuditLog.action == "rfq.submitted",
        ))
        assert detail["reorder_of_order_id"] == source["id"]
    print(f"PASS Token renewal RFQ {rfq['id']}: prior specification and quantity, no order/quote copied, cross-enterprise 404")

    with Session(engine()) as db, db.begin():
        db.get(Product, sku["id"]).specification = {**sku["specification"], "model_version": "changed-test-spec"}
    mismatch = quote_renewal(client, rfq, seller, status=409)
    assert mismatch["detail"] == "Historical product specifications no longer match"
    with Session(engine()) as db, db.begin():
        db.get(Product, sku["id"]).specification = sku["specification"]
    stale = quote_renewal(client, rfq, seller)
    supplier_id = sku["supplier_id"]
    renewed_evidence = authorize(client, supplier_id, seller, operator)
    version = request(client, "POST", f"/products/{sku['id']}/publish", operator,
                      json={"evidence_id": renewed_evidence}).json()["version"]
    assert version == stale["snapshot"]["product_version"] + 1
    request(client, "POST", f"/quotes/{stale['id']}/accept", buyer, status=409)
    valid = quote_renewal(client, rfq, seller)
    target = request(client, "POST", f"/quotes/{valid['id']}/accept", buyer).json()
    assert target["id"] != source["id"] and target["state"] == "CONTRACT_PENDING"
    assert Decimal(target["amount"]) == Decimal("38.50") and target["snapshot"]["product_version"] == version
    assert target["snapshot"]["publication_evidence_id"] == renewed_evidence and target["currency"] == source["currency"]
    assert request(client, "POST", f"/quotes/{valid['id']}/accept", buyer).json()["id"] == target["id"]
    request(client, "POST", f"/admin/suppliers/{supplier_id}/evidences/{renewed_evidence}/revoke", operator,
            json={"reason": "Synthetic rights withdrawal"})
    submit_renewal(client, source, buyer_company, buyer, status=404)
    assert request(client, "GET", path, buyer).json() == source_before
    print(f"PASS Token {target['id']}: USD {source['amount']} → USD {target['amount']} following fresh quote; "
          "changed spec, stale quote and revoked rights rejected, old order unchanged")


def check_compute(client, source, buyer_company, buyer, seller, operator):
    old = source["snapshot"]["compute_schedule"]
    original_start = datetime.fromisoformat(old["starts_at"])
    original_end = datetime.fromisoformat(old["ends_at"])
    submit_renewal(client, source, buyer_company, buyer, status=422)
    occupied = submit_renewal(client, source, buyer_company, buyer, starts=original_start, status=409)
    assert occupied.json()["detail"] == "No verified capacity for the scheduled window"
    uncovered = submit_renewal(client, source, buyer_company, buyer, starts=original_start + timedelta(days=3), status=409)
    assert uncovered.json()["detail"] == "Supplier authorization must cover the entire scheduled window"
    start = original_end + timedelta(hours=1)
    inquiries = [submit_renewal(client, source, buyer_company, buyer, starts=start).json() for _ in range(2)]
    for inquiry in inquiries:
        schedule = inquiry["compute_schedule"]
        assert datetime.fromisoformat(schedule["starts_at"]) == start
        assert schedule["gpu_count"] == old["gpu_count"] and schedule["duration_hours"] == old["duration_hours"]
    offers = [quote_renewal(client, inquiry, seller) for inquiry in inquiries]
    with Session(engine()) as db:
        assert db.scalar(select(Reservation.order_id).where(Reservation.starts_at == start)) is None
    results = race(client, [(f"/quotes/{offer['id']}/accept", buyer, None) for offer in offers])
    statuses = [response.status_code for response in results]
    assert sorted(statuses) == [200, 409], [(response.status_code, response.text) for response in results]
    winner, loser = statuses.index(200), statuses.index(409)
    order = results[winner].json()
    assert results[loser].json()["detail"] == "No verified capacity for the scheduled window"
    held = reservation(client, order, buyer)
    assert held["status"] == "HELD" and held["gpu_count"] == old["gpu_count"]
    with Session(engine()) as db:
        assert db.get(RFQ, inquiries[loser]["id"]).state == "QUOTED"
        assert db.scalar(select(Order.id).where(Order.rfq_id == inquiries[loser]["id"])) is None
        assert db.scalars(select(Reservation.order_id).where(Reservation.starts_at == start)).all() == [order["id"]]
    request(client, "POST", f"/orders/{order['id']}/contract", operator, json=contract_payload(client, order, operator))
    assert reservation(client, order, buyer) == held
    adjacent = submit_renewal(client, source, buyer_company, buyer,
                              starts=start + timedelta(hours=old["duration_hours"])).json()
    assert adjacent["state"] == "SUBMITTED"
    assert request(client, "GET", f"/orders/{source['id']}", buyer).json()["state"] == "COMPLETED"
    print(f"PASS Compute {order['id']}: competing quotes HTTP {statuses}, single hold and no losing order; "
          "overlap/expired rights rejected and adjacent window can be quoted")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("Live upstream blocked")),
          patch("aix.token.call_provider", side_effect=mock_provider), TestClient(app) as client):
        operator = login(client, account)
        buyer_company, buyer = create_company(client, operator, "AIX-09 synthetic buyer")
        seller_company, seller = create_company(client, operator, "AIX-09 synthetic supplier")
        _, outsider = create_company(client, operator, "AIX-09 separate buyer")
        token = product(client, seller_company, seller, operator, "TOKEN_API")
        compute = product(client, seller_company, seller, operator, "COMPUTE")
        prior = seed_token(client, token, buyer_company, seller_company, buyer, seller, operator)
        check_token(client, prior, token, buyer_company, seller_company, buyer, seller, outsider, operator)
        gpu_order = paid_compute(client, compute["id"], buyer_company, buyer, seller, operator,
                                 datetime.now(UTC) + timedelta(hours=1))
        path = f"/orders/{gpu_order['id']}"
        _, handover = open_gpu(client, gpu_order, buyer, seller, operator)
        delivery(client, path, seller, handover)
        gpu_prior = finish_order(client, path, buyer, operator)
        check_compute(client, gpu_prior, buyer_company, buyer, seller, operator)
    print("AIX-09 renewal regression: 3 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
