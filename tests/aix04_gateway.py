"""Exercise the text gateway against isolated PostgreSQL and an in-process HTTP upstream."""

import json
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from os import environ
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.errors import BusinessError
from aix.identity import create_operator
from aix.services.usage import settle_provider_call
from aix.main import app
from tests.aix02_authorization import authorize, create_company, credentials, funded_order, issue_quote, login, request
from tests.aix03_trade import queue, verify_statement
from tests.scratch import verify_scratch


class MockUpstream:
    def __init__(self):
        self.calls = []
        self.responses = deque()
        self.entered = Event()
        self.release = Event()

    def reply(self, body):
        assert str(body.url) == environ["AIX_TOKEN_PROVIDER_URL"]
        assert body.method == "POST" and body.headers["Authorization"] == f"Bearer {environ['AIX_TOKEN_PROVIDER_KEY']}"
        payload = json.loads(body.content)
        assert payload["model"] == environ["AIX_TOKEN_PROVIDER_MODEL"] and payload["stream"] is False
        self.calls.append(payload)
        assert self.responses, "The gateway made an unexpected upstream request"
        mode, response_id = self.responses.popleft()
        if mode == "hold":
            self.entered.set()
            assert self.release.wait(timeout=15), "Overlapping requests did not finish while upstream was held"
        if mode == "timeout":
            raise httpx.ReadTimeout("Synthetic model timeout", request=body)
        output_tokens = 13 if mode == "over-output" else 5
        return httpx.Response(200, json={
            "id": response_id, "model": "another-model" if mode == "wrong-model" else payload["model"],
            "choices": [{"message": {"role": "assistant", "content": "Synthetic test response"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": output_tokens,
                      "total_tokens": 16 if mode == "invalid-usage" else 10 + output_tokens},
        })


def buy_model(client, operator):
    buyer_company, buyer = create_company(client, operator, "AIX-04 synthetic buyer")
    seller_company, seller = create_company(client, operator, "AIX-04 synthetic supplier")
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": seller_company, "name": "Synthetic model supplier", "market": "TOKEN_API",
    }).json()
    evidence_id = authorize(client, supplier["id"], seller, operator)
    product = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier["id"], "name": "AIX-04 local text SKU", "market": "TOKEN_API",
        "specification": {"model": "aix04-text", "model_version": environ["AIX_TOKEN_PROVIDER_MODEL_VERSION"],
                          "api_type": "TEXT"},
        "unit": "REQUEST", "currency": "USD", "unit_price": "5.00", "service_region": "Local QA",
    }).json()
    request(client, "POST", f"/products/{product['id']}/publish", operator, json={"evidence_id": evidence_id})
    environ["AIX_TOKEN_PRODUCT_ID"] = product["id"]
    quote = issue_quote(client, {"organization_id": buyer_company, "product_id": product["id"], "quantity": "6",
                                "requirements": "Six synthetic requests"}, buyer, seller)
    path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
    order = request(client, "GET", path, buyer).json()
    return order, buyer


def chat(client, order, buyer, key, *, status=200, **overrides):
    model = order["snapshot"]["specification"]["model"]
    return request(client, "POST", f"/model-gateway/{model}/chat/completions",
                   {**buyer, "Idempotency-Key": key}, status=status, json={
                       "order_id": order["id"], "messages": [{"role": "user", "content": "Synthetic request"}],
                       "max_output_tokens": 12, **overrides,
                   })


def usage(client, order, headers, *, operator=False):
    return request(client, "GET", "/admin/token/usage" if operator else "/usage/records", headers,
                   params={"order_id": order["id"]}).json()


def check_limits(client, order, buyer, upstream):
    user = {"role": "user", "content": "x"}
    for overrides in (
        {"messages": [{**user, "content": "x" * 8001}]},
        {"messages": [{**user, "content": "x" * 6000}] * 3},
        {"messages": [user] * 17},
        {"max_output_tokens": 2049},
        {"max_output_tokens": "12"},
        {"max_output_tokens": True},
    ):
        chat(client, order, buyer, str(uuid4()), status=422, **overrides)
    model = order["snapshot"]["specification"]["model"]
    request(client, "POST", f"/model-gateway/{model}/chat/completions", buyer, status=422,
            json={"order_id": order["id"], "messages": [user]})
    assert upstream.calls == [] and usage(client, order, buyer) == []
    print("PASS input caps: per-message chars, total chars, message count and output tokens reject before upstream/usage")


def check_overlap(client, order, buyer, upstream, other_order_id):
    key, response_id = str(uuid4()), f"mock-held-{uuid4()}"
    upstream.responses.append(("hold", response_id))
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(chat, client, order, buyer, key)
        try:
            assert upstream.entered.wait(timeout=12), "First request did not reach the mock upstream"
            repeated = chat(client, order, buyer, key, status=409)
            chat(client, order, buyer, str(uuid4()), status=409)
            rows = usage(client, order, buyer)
            assert len(rows) == 1 and rows[0]["status"] == "PENDING" and rows[0]["amount"] is None
            assert repeated.headers["X-AIX-Usage-ID"] == rows[0]["id"]
            assert len(upstream.calls) == 1
            with Session(engine()) as db:
                try:
                    settle_provider_call(db, None, other_order_id, rows[0]["id"], elapsed_ms=0, response_id=None)
                except BusinessError as error:
                    assert error.status_code == 404
                else:
                    raise AssertionError("The usage service accepted another order's pending call")
            assert usage(client, order, buyer) == rows
            print("PASS a mismatched internal settlement leaves pending usage and both orders intact")
        finally:
            upstream.release.set()
        accepted = future.result(timeout=12).json()
    assert accepted["output"]["content"] == "Synthetic test response"
    recorded = accepted["usage"]
    assert recorded["status"] == "RECORDED" and recorded["provider_request_id"] == response_id
    assert recorded["billable_units"] == 1 and Decimal(recorded["amount"]) == Decimal("5.00")
    assert upstream.calls[0]["max_tokens"] == 12
    repeated = chat(client, order, buyer, key, status=409)
    assert repeated.headers["X-AIX-Usage-ID"] == recorded["id"]
    assert len(upstream.calls) == 1 and usage(client, order, buyer) == [recorded]
    targeted = request(client, "GET", "/usage/records", buyer,
                       params={"order_id": order["id"], "usage_id": repeated.headers["X-AIX-Usage-ID"]}).json()
    assert targeted == [recorded]
    print(f"PASS same/different keys during in-flight call, settled replay and one charge; response {response_id}")
    return recorded


def check_profile(client, order, buyer, upstream, recorded):
    profile = recorded["gateway_profile"]
    expected = {
        "supplier_id": order["snapshot"]["supplier_id"], "provider_id": environ["AIX_TOKEN_PROVIDER_ID"],
        "upstream_model": environ["AIX_TOKEN_PROVIDER_MODEL"], "model_version": environ["AIX_TOKEN_PROVIDER_MODEL_VERSION"],
        "service_region": order["snapshot"]["service_region"], "processing_region": environ["AIX_TOKEN_PROVIDER_REGION"],
        "rate_version": environ["AIX_TOKEN_PROVIDER_RATE_VERSION"],
    }
    assert {key: profile[key] for key in expected} == expected
    assert Decimal(profile["unit_price"]) == Decimal(order["snapshot"]["unit_price"])
    assert set(profile) == set(expected) | {"unit_price"}
    for variable, different in (
        ("AIX_TOKEN_PROVIDER_ID", "qa-another-provider"),
        ("AIX_TOKEN_PROVIDER_URL", "https://qa-another-host.invalid/v1/chat/completions"),
        ("AIX_TOKEN_PROVIDER_MODEL", "qa-different-model"),
        ("AIX_TOKEN_PROVIDER_REGION", "qa-different-region"),
        ("AIX_TOKEN_PROVIDER_MODEL_VERSION", "qa-wrong-version"),
        ("AIX_TOKEN_PROVIDER_RATE_VERSION", "qa-next-rate"),
        ("AIX_TOKEN_INPUT_RATE_PER_MILLION", str(Decimal(environ["AIX_TOKEN_INPUT_RATE_PER_MILLION"]) + 1)),
    ):
        with patch.dict(environ, {variable: different}):
            chat(client, order, buyer, str(uuid4()), status=409)
    with patch.dict(environ, {"AIX_TOKEN_PRODUCT_ID": str(uuid4())}):
        chat(client, order, buyer, str(uuid4()), status=503)
    assert len(upstream.calls) == 1 and usage(client, order, buyer) == [recorded]
    print("PASS supplier, provider, model/version, service/processing region and pricing snapshot; profile drift blocks new traffic")


def check_timeout(client, order, buyer, operator, upstream):
    key = str(uuid4())
    upstream.responses.append(("timeout", None))
    result = chat(client, order, buyer, key, status=504)
    review, = [row for row in usage(client, order, buyer) if row["idempotency_key"] == key]
    assert review["status"] == "REVIEW_REQUIRED" and review["review_reason"] == "TIMEOUT" and review["amount"] is None
    assert result.headers["X-AIX-Usage-ID"] == review["id"]
    item = queue(client, operator, order, "TOKEN_REVIEW")
    assert item["record_id"] == review["id"]
    chat(client, order, buyer, key, status=409)
    chat(client, order, buyer, str(uuid4()), status=409)
    assert len(upstream.calls) == 2
    path = f"/admin/token/usage/{review['id']}/reconciliation"
    evidence = {"outcome": "NO_CHARGE", "evidence_ref": "Synthetic upstream no-charge statement"}
    closed = request(client, "POST", path, operator, json=evidence).json()
    assert closed["status"] == "NO_CHARGE" and closed["amount"] is None
    assert closed["reconciliation_reference"] == evidence["evidence_ref"]
    queue(client, operator, order, "TOKEN_REVIEW", present=False)
    chat(client, order, buyer, key, status=409)
    print(f"PASS timeout not charged or retried, queue references {review['id']}, NO_CHARGE clears queue")


def check_tracing(client, order, buyer, operator, upstream, recorded):
    response_id, key = f"mock-reconciled-{uuid4()}", str(uuid4())
    upstream.responses.append(("invalid-usage", response_id))
    result = chat(client, order, buyer, key, status=502)
    review, = [row for row in usage(client, order, buyer) if row["idempotency_key"] == key]
    assert review["status"] == "REVIEW_REQUIRED" and review["review_reason"] == "INVALID_RESPONSE" and review["amount"] is None
    assert result.headers["X-AIX-Usage-ID"] == review["id"]
    reconciliation = {
        "outcome": "RECORDED", "evidence_ref": "Synthetic provider usage statement",
        "provider_request_id": response_id, "provider_model": environ["AIX_TOKEN_PROVIDER_MODEL"],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    path = f"/admin/token/usage/{review['id']}/reconciliation"
    request(client, "POST", path, operator, status=422, json={**reconciliation, "provider_model": "another-model"})
    old_rate = Decimal(environ["AIX_TOKEN_INPUT_RATE_PER_MILLION"])
    with patch.dict(environ, {"AIX_TOKEN_INPUT_RATE_PER_MILLION": str(old_rate + 1)}):
        corrected = request(client, "POST", path, operator, json=reconciliation).json()
    assert corrected["status"] == "RECORDED" and corrected["provider_request_id"] == response_id
    assert corrected["gateway_profile"] == recorded["gateway_profile"] and Decimal(corrected["provider_input_rate"]) == old_rate
    request(client, "POST", path, operator, status=409, json=reconciliation)
    queue(client, operator, order, "TOKEN_REVIEW", present=False)
    for mode in ("wrong-model", "over-output"):
        upstream.responses.append((mode, f"mock-bad-{uuid4()}"))
        key = str(uuid4())
        result = chat(client, order, buyer, key, status=502)
        bad, = [row for row in usage(client, order, buyer) if row["idempotency_key"] == key]
        assert bad["status"] == "REVIEW_REQUIRED" and bad["review_reason"] == "INVALID_RESPONSE" and bad["amount"] is None
        assert result.headers["X-AIX-Usage-ID"] == bad["id"]
        request(client, "POST", f"/admin/token/usage/{bad['id']}/reconciliation", operator,
                json={"outcome": "NO_CHARGE", "evidence_ref": "Synthetic manual clearance"})
    repeated_provider_id = recorded["provider_request_id"]
    upstream.responses.append(("normal", repeated_provider_id))
    duplicate = chat(client, order, buyer, str(uuid4()), status=502)
    repeated_usage_id = duplicate.headers["X-AIX-Usage-ID"]
    repeated, = [row for row in usage(client, order, buyer) if row["id"] == repeated_usage_id]
    assert repeated["status"] == "REVIEW_REQUIRED" and repeated["amount"] is None
    assert repeated["provider_request_id"] == repeated_provider_id
    path = f"/admin/token/usage/{repeated_usage_id}/reconciliation"
    request(client, "POST", path, operator, status=409,
            json={**reconciliation, "provider_request_id": repeated_provider_id})
    request(client, "POST", path, operator,
            json={"outcome": "NO_CHARGE", "evidence_ref": "Synthetic duplicate upstream response"})
    queue(client, operator, order, "TOKEN_REVIEW", present=False)
    rows = usage(client, order, operator, operator=True)
    assert {row["provider_request_id"] for row in rows if row["status"] == "RECORDED"} == {
        recorded["provider_request_id"], response_id,
    }
    for row in rows:
        assert row["order_id"] == order["id"] and row["unit"] == order["snapshot"]["unit"]
        if row["status"] == "RECORDED":
            expected = (10 * Decimal(row["provider_input_rate"]) + 5 * Decimal(row["provider_output_rate"])) / 1_000_000
            assert Decimal(row["provider_cost"]) == expected and Decimal(row["amount"]) == Decimal("5.00")
    totals = request(client, "GET", "/usage/summary", buyer, params={"order_id": order["id"]}).json()
    assert totals["billable_units"] == 2 and Decimal(totals["usage_amount"]) == Decimal("10.00")
    assert totals["input_tokens"] == 20 and totals["output_tokens"] == 10
    timeline = request(client, "GET", f"/orders/{order['id']}/timeline", buyer).json()
    assert any(event["action"] == "TOKEN_USAGE_RECORDED" and event["details"]["usage_id"] == recorded["id"]
               for event in timeline)
    assert any(event["action"] == "TOKEN_CALL_RECONCILED" and event["details"]["usage_id"] == corrected["id"]
               for event in timeline)
    verify_statement(client, order, buyer, "FULFILLING", order["amount"])
    assert len(upstream.calls) == 6
    print(f"PASS wrong model/over-output/invalid totals and repeated upstream ID quarantined; reconciled {response_id}; "
          f"order {order['id']} tracks USD 10.00 usage / USD 30.00 prepaid ledger")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    assert httpx.URL(environ["AIX_TOKEN_PROVIDER_URL"]).host.endswith(".invalid")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    upstream = MockUpstream()
    transport = httpx.MockTransport(upstream.reply)
    with (patch.dict(environ), patch.object(httpx.HTTPTransport, "handle_request", autospec=True,
                                           side_effect=lambda _transport, req: transport.handle_request(req)),
          TestClient(app) as client):
        operator = login(client, account)
        order, buyer = buy_model(client, operator)
        check_limits(client, order, buyer, upstream)
        with patch.dict(environ):
            other, _ = buy_model(client, operator)
        assert order["id"] != other["id"]
        recorded = check_overlap(client, order, buyer, upstream, other["id"])
        check_profile(client, order, buyer, upstream, recorded)
        check_timeout(client, order, buyer, operator, upstream)
        check_tracing(client, order, buyer, operator, upstream, recorded)
    print("AIX-04 gateway regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
