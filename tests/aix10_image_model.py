"""Exercise the order-bound image model through live Uvicorn on isolated PostgreSQL."""

from base64 import b64encode
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
from os import environ
from struct import pack
from threading import Event
from unittest.mock import patch
from uuid import uuid4
from zlib import compress, crc32

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.token import USAGE_ID_HEADER, Usage
from tests.aix02_authorization import authorize, create_company, credentials, funded_order, login, request
from tests.aix03_trade import MONEY_FIELDS, verify_statement
from tests.aix10_stream import expect_usage_event, ledger, local_web, usage_row
from tests.scratch import verify_scratch


ALIAS = "qa-image-order-alias"
IMAGE_MODEL = "qa-synthetic-native-image"
IMAGE_VERSION = "qa-image-v1"
PRICE = Decimal("4.20")
RATE = Decimal("0.18")
IMAGE_ENDPOINT = "https://aix-image-regression.invalid/v1/images/generations"
IMAGE_KEY = "synthetic-image-credential"


def synthetic_png(filter_byte=0):
    def chunk(kind, payload):
        return pack(">I", len(payload)) + kind + payload + pack(">I", crc32(kind + payload))

    header = pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raster = bytes((filter_byte, 0, 128, 255))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compress(raster)) + chunk(b"IEND", b"")


IMAGE_BASE64 = b64encode(synthetic_png()).decode("ascii")
INVALID_FILTER_BASE64 = b64encode(synthetic_png(filter_byte=5)).decode("ascii")


def upstream_json(payload):
    return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode("utf-8")),
                          headers={"Content-Type": "application/json"})


def supplier(client, operator, label):
    company, seller = create_company(client, operator, f"Synthetic AIX-10 {label} supplier")
    item = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": company, "name": f"Synthetic {label} supplier", "market": "TOKEN_API",
    }).json()
    evidence_id = authorize(client, item["id"], seller, operator)
    return company, seller, item["id"], evidence_id


def product_data(supplier_id, modality, unit):
    return {
        "supplier_id": supplier_id, "name": f"Synthetic AIX-10 {modality} {uuid4()}", "market": "TOKEN_API",
        "specification": {"model": ALIAS, "model_version": IMAGE_VERSION if modality == "IMAGE" else "local-v1",
                          "api_type": modality},
        "unit": unit, "currency": "CNY", "unit_price": str(PRICE), "service_region": "Synthetic Local",
    }


def publish(client, operator, product_id, evidence_id, *, status=200):
    return request(client, "POST", f"/products/{product_id}/publish", operator, status=status,
                   json={"evidence_id": evidence_id}).json()


def buy(client, operator, purchaser, supplier_record, sku, *, funded=True):
    buyer_company, buyer = purchaser
    seller_company, seller, _, _ = supplier_record
    inquiry = request(client, "POST", "/rfqs", buyer, status=201, json={
        "organization_id": buyer_company, "product_id": sku["id"], "quantity": "2",
        "requirements": "Two synthetic image or text units for local allowance verification",
    }).json()
    quote = request(client, "POST", f"/rfqs/{inquiry['id']}/quotes", seller, status=201, json={
        "unit_price": str(PRICE), "terms": "Synthetic image QA",
        "expires_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    }).json()
    if not funded:
        return request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
    path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
    return request(client, "GET", path, buyer).json()


def run_image(client, order, buyer, prompt, key=None, *, alias=ALIAS, status=200, **body):
    return request(client, "POST", f"/model-gateway/{alias}/images/generations",
                   {**buyer, "Idempotency-Key": key or str(uuid4())}, status=status,
                   json={"order_id": order["id"], "prompt": prompt, **body})


def reconcile(client, operator, usage_id, *, status=200, **body):
    return request(client, "POST", f"/admin/token/usage/{usage_id}/reconciliation", operator, status=status,
                   json={"evidence_ref": "synthetic-image-provider-statement", **body}).json()


class SyntheticUpstream:
    def __init__(self):
        self.calls = Counter()
        self.entered = Event()
        self.release = Event()
        self.response_id = f"qa-image-verified-{uuid4()}"
        self.timeout_id = f"qa-image-timeout-reconciled-{uuid4()}"

    def send(self, req):
        assert req.method == "POST" and str(req.url) == IMAGE_ENDPOINT, "Unapproved upstream destination"
        assert req.headers["Authorization"] == f"Bearer {IMAGE_KEY}"
        body = json.loads(req.content)
        prompt = body["prompt"]
        assert body == {"model": IMAGE_MODEL, "prompt": prompt, "n": 1, "response_format": "b64_json"}
        self.calls[prompt] += 1
        if prompt == "synthetic-success":
            self.entered.set()
            assert self.release.wait(8), "Synthetic concurrency check did not release the upstream"
            return upstream_json({"id": self.response_id, "model": IMAGE_MODEL, "data": [{"b64_json": IMAGE_BASE64}]})
        if prompt == "synthetic-http-failure":
            return httpx.Response(503, headers={"X-Request-ID": "qa-provider-http-failure"})
        if prompt == "synthetic-timeout":
            raise httpx.ReadTimeout("Synthetic image upstream timeout", request=req)
        if prompt == "synthetic-external-result":
            return upstream_json({"id": "qa-image-rejected-url", "data": [
                {"url": "https://qa-forbidden-download.invalid/result.png"},
            ]})
        if prompt == "synthetic-bad-image":
            return upstream_json({"id": "qa-image-rejected-payload", "data": [{"b64_json": "e30="}]})
        if prompt == "synthetic-invalid-filter":
            return upstream_json({"id": "qa-image-invalid-filter", "data": [{"b64_json": INVALID_FILTER_BASE64}]})
        if prompt == "synthetic-wrong-provider-model":
            return upstream_json({"id": "qa-image-wrong-provider-model", "model": ALIAS,
                                  "data": [{"b64_json": IMAGE_BASE64}]})
        if prompt == "synthetic-repeated-response":
            return upstream_json({"id": self.response_id, "data": [{"b64_json": IMAGE_BASE64}]})
        raise AssertionError("Unexpected synthetic image request")


def assert_route_guards(client, order, text_order, other_order, unpaid, buyer, outsider, seller, upstream):
    run_image(client, order, outsider, "synthetic-cross-tenant", status=404)
    run_image(client, order, seller, "synthetic-seller-intrusion", status=404)
    run_image(client, order, buyer, "synthetic-wrong-model", alias=IMAGE_MODEL, status=409)
    run_image(client, text_order, buyer, "synthetic-text-through-image", status=409)
    run_image(client, other_order, buyer, "synthetic-unconfigured-image", status=503)
    run_image(client, unpaid, buyer, "synthetic-unpaid-image", status=409)
    rejected = request(client, "POST", f"/model-gateway/{ALIAS}/chat/completions",
                       {**buyer, "Idempotency-Key": str(uuid4())}, status=409, json={
                           "order_id": order["id"], "messages": [{"role": "user", "content": "Synthetic text probe"}],
                       })
    assert USAGE_ID_HEADER not in rejected.headers
    run_image(client, order, buyer, "synthetic-count-injection", status=422, n=2)
    assert not upstream.calls
    for row in (order, text_order, other_order, unpaid):
        assert ledger(client, row, buyer)["billable_units"] == 0
    text_statement = verify_statement(client, text_order, buyer, "FULFILLING", str(PRICE * 2))["statement"]
    assert "billed_images" not in text_statement and "image_usage_amount" not in text_statement
    print("PASS order-bound image route: cross-tenant, seller, native alias, text-vs-image, "
          "unconfigured SKU, unpaid order and injected count rejected without upstream calls; text statement shape preserved")


def assert_one_image(client, order, buyer, upstream):
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(run_image, client, order, buyer, "synthetic-success", key)
        try:
            assert upstream.entered.wait(5), "Synthetic image request did not reach the fixed image endpoint"
            duplicate = run_image(client, order, buyer, "synthetic-success", key, status=409)
            usage_id = duplicate.headers[USAGE_ID_HEADER]
            row = usage_row(client, order, buyer, usage_id)
            assert row["status"] == "PENDING" and row["amount"] is None and row["unit"] == "IMAGE"
            verify_image_statement(client, order, buyer, 0)
            blocked = run_image(client, order, buyer, "synthetic-pending-new-key", status=409)
            assert "pending" in blocked.json()["detail"].lower()
        finally:
            upstream.release.set()
        response = pending.result(timeout=5)
    payload = response.json()
    assert response.headers[USAGE_ID_HEADER] == usage_id
    assert payload["image"] == {"content_type": "image/png", "b64_json": IMAGE_BASE64}
    row = usage_row(client, order, buyer, usage_id)
    expect_usage_event(payload["usage"], row)
    assert row["status"] == "RECORDED" and row["provider_model"] == IMAGE_MODEL and row["provider_request_id"] == upstream.response_id
    assert row["billable_units"] == row["units"] == 1 and row["upstream_usage"] == {"images": 1}
    assert row["input_tokens"] is None and row["output_tokens"] is None and not row["streamed"]
    assert row["currency"] == "CNY" and Decimal(row["amount"]) == PRICE
    assert row["gateway_profile"]["model_version"] == IMAGE_VERSION and row["gateway_profile"]["upstream_model"] == IMAGE_MODEL
    assert "provider_cost" not in row and "endpoint_digest" not in row["gateway_profile"]
    duplicate = run_image(client, order, buyer, "synthetic-success", key, status=409)
    assert duplicate.headers[USAGE_ID_HEADER] == usage_id and upstream.calls == {"synthetic-success": 1}
    print(f"PASS image usage {usage_id}: PNG delivered, pending blocks duplicate and fresh keys, "
          f"one image recorded as CNY {PRICE} and same-key retry preserves usage ID")
    return usage_id


def verify_image_statement(client, order, buyer, count):
    amount = PRICE * count
    summary = ledger(client, order, buyer)
    assert (summary["billable_units"], summary["currency"], Decimal(summary["usage_amount"])) == (count, "CNY", amount)
    params = {"organization_id": order["buyer_organization_id"]}
    path = f"/orders/{order['id']}"
    detail = request(client, "GET", path, buyer, params=params).json()
    records = request(client, "GET", "/billing/statements", buyer, params=params).json()
    statement, = [record for record in records if record["order_id"] == order["id"]]
    reader = DictReader(StringIO(request(client, "GET", f"{path}/statement.csv", buyer, params=params).text))
    csv_row, = reader
    assert reader.fieldnames[-2:] == ["billed_images", "image_usage_amount"]
    csv_row["billed_images"] = int(csv_row["billed_images"])
    csv_row["image_usage_amount"] = Decimal(csv_row["image_usage_amount"])
    image_amount = Decimal(statement["image_usage_amount"])
    assert detail["statement"] == statement
    assert {**statement, "image_usage_amount": image_amount} == csv_row
    assert statement["order_state"] == detail["state"] == "FULFILLING"
    assert statement["currency"] == "CNY" and statement["payment_status"] == "PAID"
    assert tuple(Decimal(statement[field]) for field in MONEY_FIELDS) == (PRICE * 2, 0, PRICE * 2, 0)
    assert type(statement["billed_images"]) is int and statement["billed_images"] == count
    assert image_amount == amount
    return statement


def assert_uncertain_results(client, order, buyer, operator):
    failures = (
        ("synthetic-http-failure", 502, "UPSTREAM_ERROR"),
        ("synthetic-external-result", 502, "INVALID_RESPONSE"),
        ("synthetic-bad-image", 502, "INVALID_RESPONSE"),
        ("synthetic-invalid-filter", 502, "INVALID_RESPONSE"),
        ("synthetic-wrong-provider-model", 502, "INVALID_RESPONSE"),
        ("synthetic-repeated-response", 502, "INVALID_RESPONSE"),
        ("synthetic-timeout", 504, "TIMEOUT"),
    )
    for prompt, status, reason in failures:
        key = str(uuid4())
        response = run_image(client, order, buyer, prompt, key, status=status)
        usage_id = response.headers[USAGE_ID_HEADER]
        row = usage_row(client, order, buyer, usage_id)
        assert row["status"] == "REVIEW_REQUIRED" and row["review_reason"] == reason
        assert row["units"] is None and row["amount"] is None
        duplicate = run_image(client, order, buyer, prompt, key, status=409)
        assert duplicate.headers[USAGE_ID_HEADER] == usage_id
        blocked = run_image(client, order, buyer, "synthetic-unresolved-new-key", status=409)
        assert "reconciliation" in blocked.json()["detail"].lower()
        verify_image_statement(client, order, buyer, 1)
        if reason != "TIMEOUT":
            no_charge = reconcile(client, operator, usage_id, outcome="NO_CHARGE")
            assert no_charge["status"] == "NO_CHARGE" and no_charge["amount"] is None
    print(f"PASS HTTP failure, external URL, malformed PNG, invalid PNG filter, wrong model and repeated response "
          f"returned 502; timeout {usage_id} returned 504. "
          "While unresolved, statements showed 1 image/CNY 4.20 usage with CNY 8.40 prepaid. "
          "Repeat keys reused usage references and unresolved calls blocked new keys")
    return usage_id


def assert_billing(client, order, buyer, operator, image_seller, sku, upstream, success_id, timeout_id):
    settlement = {
        "outcome": "RECORDED", "usage": {"images": 1}, "provider_model": IMAGE_MODEL,
        "provider_request_id": upstream.timeout_id,
    }
    reconcile(client, operator, timeout_id, status=422, **{**settlement, "usage": {"prompt_tokens": 10, "completion_tokens": 1}})
    reconcile(client, operator, timeout_id, status=422, **{**settlement, "usage": {"images": 2}})
    reconcile(client, operator, timeout_id, status=409, **{**settlement, "provider_request_id": upstream.response_id})
    settled = reconcile(client, operator, timeout_id, **settlement)
    assert settled["status"] == "RECORDED" and settled["units"] == settled["billable_units"] == 1
    assert Decimal(settled["amount"]) == PRICE and settled["review_reason"] == "TIMEOUT"
    reconcile(client, operator, timeout_id, status=409, **settlement)
    limited = run_image(client, order, buyer, "synthetic-over-quota", status=409)
    assert "limit" in limited.json()["detail"].lower()

    supplier_id, evidence = image_seller[2:]
    request(client, "POST", f"/admin/suppliers/{supplier_id}/evidences/{evidence}/revoke", operator,
            json={"reason": "Synthetic product authorization withdrawn"})
    request(client, "GET", f"/products/{sku['id']}", buyer, status=404)
    denied = run_image(client, order, buyer, "synthetic-revoked-authorization", status=409)
    assert "authorization" in denied.json()["detail"].lower()

    bill = verify_image_statement(client, order, buyer, 2)
    org = order["buyer_organization_id"]
    procurement = request(client, "GET", f"/organizations/{org}/procurement", buyer).json()
    bought = next(row for row in procurement["history"] if row["order_id"] == order["id"])
    report = request(client, "GET", f"/organizations/{org}/procurement.csv", buyer).text
    exported = next(row for row in DictReader(StringIO(report)) if row["order_id"] == order["id"])
    for entry in (bought, exported):
        assert entry["currency"] == bill["currency"] and Decimal(entry["verified_paid"]) == Decimal(bill["verified_paid"])
    records = request(client, "GET", "/admin/token/usage", operator, params={"order_id": order["id"]}).json()
    paid = [row for row in records if row["status"] == "RECORDED"]
    assert {row["id"] for row in paid} == {success_id, timeout_id}
    assert all((row["provider_currency"], Decimal(row["provider_rate_per_image"]), Decimal(row["provider_cost"]))
               == ("USD", RATE, RATE) for row in paid)
    with Session(engine()) as db:
        stored = db.scalars(select(Usage).where(Usage.order_id == order["id"])).all()
        assert Counter(row.status for row in stored) == {"RECORDED": 2, "NO_CHARGE": 6}
        details = db.scalars(select(AuditLog.details).where(
            AuditLog.entity_type == "order", AuditLog.entity_id == order["id"],
            AuditLog.action.in_(("TOKEN_CALL_RESERVED", "TOKEN_USAGE_RECORDED", "TOKEN_CALL_REVIEW_REQUIRED",
                                 "TOKEN_CALL_RECONCILED")),
        )).all()
        assert all("prompt" not in info and "image" not in info for info in details)
        assert not any(prompt in json.dumps(details) for prompt in upstream.calls)
        assert IMAGE_BASE64 not in json.dumps(details)
        assert all(row.upstream_usage in (None, {"images": 1}) for row in stored)
    assert upstream.calls == Counter({
        "synthetic-success": 1, "synthetic-http-failure": 1, "synthetic-external-result": 1,
        "synthetic-bad-image": 1, "synthetic-invalid-filter": 1,
        "synthetic-wrong-provider-model": 1, "synthetic-repeated-response": 1,
        "synthetic-timeout": 1,
    })
    print(f"PASS image order {order['id']}: timeout reconciled once by image, "
          "quota/revocation kept upstream unchanged, 2 images/CNY 8.40 usage in detail/list/CSV, "
          "CNY 8.40 prepaid also matches procurement; "
          f"USD {RATE} per image upstream, no prompt or image bytes recorded")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    operator_account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **operator_account)
    upstream = SyntheticUpstream()
    original_handle = httpx.HTTPTransport.handle_request
    with httpx.MockTransport(upstream.send) as mock:
        def route_http(transport, req):
            if req.url.host == "127.0.0.1":
                return original_handle(transport, req)
            return mock.handle_request(req)

        with (patch.dict(environ), patch.object(httpx.HTTPTransport, "handle_request", autospec=True, side_effect=route_http),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request",
                           side_effect=AssertionError("Unexpected asynchronous outbound request in image test"))):
            for name in tuple(environ):
                if name.startswith(("AIX_TOKEN_SECOND_", "AIX_TOKEN_IMAGE_")):
                    del environ[name]
            environ.update(AIX_TOKEN_PRODUCT_ID=str(uuid4()), AIX_TOKEN_PROVIDER_URL="https://aix-text-regression.invalid/v1/chat/completions")
            with local_web() as client:
                operator = login(client, operator_account)
                purchaser = create_company(client, operator, "Synthetic AIX-10 image buyer")
                _, outsider = create_company(client, operator, "Synthetic AIX-10 outsider")
                image_seller = supplier(client, operator, "image")
                text_seller = supplier(client, operator, "text")

                image_draft = request(client, "POST", "/products", image_seller[1], status=201,
                                      json=product_data(image_seller[2], "IMAGE", "IMAGE")).json()
                request(client, "GET", f"/products/{image_draft['id']}", purchaser[1], status=404)
                publish(client, operator, image_draft["id"], text_seller[3], status=409)
                image_sku = publish(client, operator, image_draft["id"], image_seller[3])
                assert image_sku["unit"] == "IMAGE" and image_sku["specification"]["api_type"] == "IMAGE"
                wrong = client.post("/api/v1/products", headers=image_seller[1],
                                    json=product_data(image_seller[2], "IMAGE", "REQUEST"))
                assert wrong.status_code in (201, 422), wrong.text
                if wrong.status_code == 201:
                    publish(client, operator, wrong.json()["id"], image_seller[3], status=409)
                other_draft = request(client, "POST", "/products", image_seller[1], status=201,
                                      json=product_data(image_seller[2], "IMAGE", "IMAGE")).json()
                other_sku = publish(client, operator, other_draft["id"], image_seller[3])
                text_draft = request(client, "POST", "/products", text_seller[1], status=201,
                                     json=product_data(text_seller[2], "TEXT", "REQUEST")).json()
                text_sku = publish(client, operator, text_draft["id"], text_seller[3])
                print("PASS draft hidden, other supplier evidence and non-IMAGE billing rejected, reviewed IMAGE/IMAGE published")

                environ.update(
                    AIX_TOKEN_PRODUCT_ID=text_sku["id"], AIX_TOKEN_IMAGE_PRODUCT_ID=image_sku["id"],
                    AIX_TOKEN_IMAGE_PROVIDER_URL=IMAGE_ENDPOINT, AIX_TOKEN_IMAGE_PROVIDER_KEY=IMAGE_KEY,
                    AIX_TOKEN_IMAGE_PROVIDER_MODEL=IMAGE_MODEL, AIX_TOKEN_IMAGE_PROVIDER_ID="synthetic-image-upstream",
                    AIX_TOKEN_IMAGE_PROVIDER_MODEL_VERSION=IMAGE_VERSION, AIX_TOKEN_IMAGE_PROVIDER_REGION="Synthetic Local",
                    AIX_TOKEN_IMAGE_PROVIDER_RATE_VERSION="synthetic-image-rate-v1", AIX_TOKEN_IMAGE_PROVIDER_CURRENCY="USD",
                    AIX_TOKEN_IMAGE_RATE_PER_IMAGE=str(RATE),
                )
                order = buy(client, operator, purchaser, image_seller, image_sku)
                other = buy(client, operator, purchaser, image_seller, other_sku)
                text = buy(client, operator, purchaser, text_seller, text_sku)
                unpaid = buy(client, operator, purchaser, image_seller, image_sku, funded=False)
                buyer = purchaser[1]
                assert_route_guards(client, order, text, other, unpaid, buyer, outsider, image_seller[1], upstream)
                success_id = assert_one_image(client, order, buyer, upstream)
                timeout_id = assert_uncertain_results(client, order, buyer, operator)
                assert_billing(client, order, buyer, operator, image_seller, image_sku, upstream, success_id, timeout_id)
    print("AIX-10 image model regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
