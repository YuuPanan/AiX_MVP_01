"""Exercise two order-bound text models through live Uvicorn and isolated PostgreSQL."""

from collections import Counter
from csv import DictReader
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.token import USAGE_ID_HEADER, Usage
from tests.aix02_authorization import authorize, create_company, credentials, funded_order, login, request
from tests.aix03_trade import verify_statement
from tests.aix10_stream import events, expect_repeat, expect_usage_event, ledger, local_web, parameters, usage_row
from tests.scratch import verify_scratch


PUBLIC_ALIAS = "qa-shared-text"


@dataclass(frozen=True)
class ModelFixture:
    name: str
    prefix: str
    unit: str
    price: str
    quantity: str
    order_currency: str
    provider_currency: str
    input_rate: str
    output_rate: str
    prompt_tokens: int
    completion_tokens: int

    def settings(self, product_id):
        return {f"{self.prefix}{suffix}": value for suffix, value in {
            "PRODUCT_ID": product_id,
            "PROVIDER_URL": f"https://aix-second-{self.name}.invalid/v1/chat/completions",
            "PROVIDER_KEY": f"synthetic-aix-second-key-{self.name}",
            "PROVIDER_MODEL": f"qa-{self.name}-native-text",
            "PROVIDER_MODEL_VERSION": f"qa-{self.name}-model-v1",
            "PROVIDER_ID": f"qa-{self.name}-vendor",
            "PROVIDER_REGION": f"qa-{self.name}-processing",
            "PROVIDER_RATE_VERSION": f"qa-{self.name}-rates-v1",
            "PROVIDER_CURRENCY": self.provider_currency,
            "INPUT_RATE_PER_MILLION": self.input_rate,
            "OUTPUT_RATE_PER_MILLION": self.output_rate,
        }.items()}


ALPHA = ModelFixture("alpha", "AIX_TOKEN_", "REQUEST", "5.00", "6", "USD", "CNY", "1.2", "2.4", 120, 3)
BETA = ModelFixture("beta", "AIX_TOKEN_SECOND_", "OUTPUT_TOKEN", "2.50", "20", "CNY", "USD", "26", "41", 20, 6)


class SyntheticResponse(httpx.AsyncByteStream):
    def __init__(self, model, upstream_model, response_id):
        self.model = model
        self.upstream_model = upstream_model
        self.response_id = response_id

    async def __aiter__(self):
        frames = [
            {"choices": [{"index": 0, "delta": {"content": f"合成响应 {self.model.name}"}, "finish_reason": None}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": self.model.prompt_tokens,
                                      "completion_tokens": self.model.completion_tokens,
                                      "total_tokens": self.model.prompt_tokens + self.model.completion_tokens}},
        ]
        for frame in frames:
            body = {"id": self.response_id, "model": self.upstream_model, "object": "chat.completion.chunk", **frame}
            yield ("data: " + json.dumps(body, ensure_ascii=False) + "\r\n\r\n").encode("utf-8")
        yield b"data: [DONE]\r\n\r\n"


def supplier(client, operator, name):
    organization, auth = create_company(client, operator, f"Synthetic AIX-10 {name} supplier")
    registered = request(client, "POST", "/suppliers", auth, status=201, json={
        "organization_id": organization, "name": f"Synthetic AIX-10 {name}", "market": "TOKEN_API",
    }).json()
    return organization, auth, registered["id"], authorize(client, registered["id"], auth, operator)


def product_for(client, operator, model, supplier_record, *, wrong_evidence=None):
    _, auth, supplier_id, evidence_id = supplier_record
    row = request(client, "POST", "/products", auth, status=201, json={
        "supplier_id": supplier_id, "name": f"Synthetic {model.name} SKU {uuid4()}", "market": "TOKEN_API",
        "specification": {"model": PUBLIC_ALIAS, "model_version": f"qa-{model.name}-model-v1", "api_type": "TEXT"},
        "unit": model.unit, "currency": model.order_currency, "unit_price": model.price,
        "service_region": f"qa-{model.name}-service",
    }).json()
    if wrong_evidence is not None:
        request(client, "POST", f"/products/{row['id']}/publish", operator, status=409,
                json={"evidence_id": wrong_evidence})
    return request(client, "POST", f"/products/{row['id']}/publish", operator,
                   json={"evidence_id": evidence_id}).json()


def buy(client, operator, model, product, purchaser, supplier_record):
    buyer_company, buyer = purchaser
    seller_company, seller, _, _ = supplier_record
    inquiry = request(client, "POST", "/rfqs", buyer, status=201, json={
        "organization_id": buyer_company, "product_id": product["id"], "quantity": model.quantity,
        "requirements": "Synthetic dual-route streaming order",
    }).json()
    quote = request(client, "POST", f"/rfqs/{inquiry['id']}/quotes", seller, status=201, json={
        "unit_price": model.price, "terms": "Synthetic streaming QA",
        "expires_at": (datetime.now(UTC) + timedelta(hours=12)).isoformat(),
    }).json()
    path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
    return request(client, "GET", path, buyer).json()


def first_test_orders(client, account):
    operator = login(client, account)
    purchaser = create_company(client, operator, "Synthetic AIX-10 dual-route buyer")
    outsider = create_company(client, operator, "Synthetic AIX-10 other buyer")
    first_seller = supplier(client, operator, ALPHA.name)
    second_seller = supplier(client, operator, BETA.name)
    first_sku = product_for(client, operator, ALPHA, first_seller)
    second_sku = product_for(client, operator, BETA, second_seller, wrong_evidence=first_seller[3])
    unconfigured_sku = product_for(client, operator, BETA, second_seller)
    first = buy(client, operator, ALPHA, first_sku, purchaser, first_seller)
    second = buy(client, operator, BETA, second_sku, purchaser, second_seller)
    unconfigured = buy(client, operator, BETA, unconfigured_sku, outsider, second_seller)
    assert first["snapshot"]["product_id"] == first_sku["id"]
    assert second["snapshot"]["product_id"] == second_sku["id"]
    return operator, purchaser, outsider, first_seller, second_seller, first_sku, second_sku, first, second, unconfigured


def reject(client, order, buyer, model, status, *, alias=None, reason=None):
    route, arguments = parameters(order, buyer, model.name, str(uuid4()))
    if alias:
        route = f"/api/v1/model-gateway/{alias}/chat/completions"
    response = client.post(route, **arguments)
    assert response.status_code == status, response.text
    if reason:
        assert reason in response.json()["detail"].lower(), response.text
    assert USAGE_ID_HEADER not in response.headers


def stream_once(client, order, buyer, model, key):
    path, arguments = parameters(order, buyer, model.name, key)
    with client.stream("POST", path, **arguments) as result:
        assert result.status_code == 200
        assert result.headers["content-type"].startswith("text/event-stream")
        usage_id = result.headers[USAGE_ID_HEADER]
        payload = list(events(result))
    assert len(payload) == 2 and payload[0] == ("delta", {"content": f"合成响应 {model.name}"})
    assert payload[1][0] == "done" and payload[1][1]["finish_reason"] == "stop", payload
    row = usage_row(client, order, buyer, usage_id)
    expect_usage_event(payload[1][1]["usage"], row)
    profile = row["gateway_profile"]
    assert row["status"] == "RECORDED" and row["streamed"]
    assert row["requested_model"] == PUBLIC_ALIAS and row["provider_model"] == f"qa-{model.name}-native-text"
    assert row["currency"] == model.order_currency and row["unit"] == model.unit
    assert (row["input_tokens"], row["output_tokens"]) == (model.prompt_tokens, model.completion_tokens)
    assert Decimal(row["amount"]) == Decimal(model.price) * (1 if model.unit == "REQUEST" else model.completion_tokens)
    assert profile["supplier_id"] == order["supplier_id"] and profile["provider_id"] == f"qa-{model.name}-vendor"
    assert profile["model_version"] == order["snapshot"]["specification"]["model_version"]
    assert profile["processing_region"] == f"qa-{model.name}-processing"
    assert profile["rate_version"] == f"qa-{model.name}-rates-v1"
    assert "endpoint_digest" not in profile and "provider_cost" not in row
    return row


def assert_billing(client, operator, purchaser, pairs):
    company, buyer = purchaser
    report = request(client, "GET", f"/organizations/{company}/procurement", buyer).json()
    full_csv = request(client, "GET", f"/organizations/{company}/procurement.csv", buyer).text
    export = {row["order_id"]: row for row in DictReader(StringIO(full_csv))}
    assert set(export) == {order["id"] for order, _, _ in pairs}
    totals = {item["currency"]: Decimal(item["verified_paid"]) for item in report["currencies"]}
    assert totals == {"USD": Decimal("30.00"), "CNY": Decimal("50.00")}
    for order, model, count in pairs:
        amount = Decimal(model.quantity) * Decimal(model.price)
        detail = verify_statement(client, order, buyer, "FULFILLING", str(amount))
        assert detail["currency"] == model.order_currency
        bought = next(item for item in report["history"] if item["order_id"] == order["id"])
        for entry in (bought, export[order["id"]]):
            assert entry["currency"] == model.order_currency and Decimal(entry["verified_paid"]) == amount
            assert Decimal(entry["unit_price"]) == Decimal(model.price)
        usage = ledger(client, order, buyer)
        billable = count * (1 if model.unit == "REQUEST" else model.completion_tokens)
        assert usage["currency"] == model.order_currency and usage["billable_units"] == billable
        assert Decimal(usage["usage_amount"]) == Decimal(model.price) * billable
        rows = request(client, "GET", "/admin/token/usage", operator, params={"order_id": order["id"]}).json()
        cost = (model.prompt_tokens * Decimal(model.input_rate)
                + model.completion_tokens * Decimal(model.output_rate)) / 1_000_000
        assert len(rows) == count
        for row in rows:
            assert (row["provider_currency"], Decimal(row["provider_cost"])) == (model.provider_currency, cost)
            assert (Decimal(row["provider_input_rate"]), Decimal(row["provider_output_rate"])) == (
                Decimal(model.input_rate), Decimal(model.output_rate),
            )
        print(f"PASS {model.name} order {order['id']}: "
              f"{model.order_currency} {usage['usage_amount']} usage / {amount} prepaid, "
              f"{model.provider_currency} {cost} provider cost per stream, detail/list/CSV/procurement agree")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)

    calls = Counter()
    expected_headers = {model.name: model.settings("") for model in (ALPHA, BETA)}
    response_id = f"qa-shared-upstream-response-{uuid4()}"

    async def send(req):
        assert req.method == "POST"
        payload = json.loads(req.content)
        model = {"alpha": ALPHA, "beta": BETA}[payload["messages"][-1]["content"]]
        settings = expected_headers[model.name]
        assert str(req.url) == settings[f"{model.prefix}PROVIDER_URL"]
        assert req.headers["Authorization"] == f"Bearer {settings[f'{model.prefix}PROVIDER_KEY']}"
        assert payload["model"] == settings[f"{model.prefix}PROVIDER_MODEL"]
        assert payload["stream"] is True and payload["stream_options"] == {"include_usage": True}
        expected_limit = 32 if model.unit == "REQUEST" else (20 if calls[model.name] == 0 else 14)
        assert payload["max_tokens"] == expected_limit
        calls[model.name] += 1
        upstream_id = response_id if calls[model.name] == 1 else f"{response_id}-{model.name}-{calls[model.name]}"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              stream=SyntheticResponse(model, payload["model"], upstream_id))

    transport = httpx.MockTransport(send)

    async def simulate(_transport, req):
        return await transport.handle_async_request(req)

    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("Live upstream disabled")),
          patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=simulate)):
        for name in tuple(environ):
            if name.startswith("AIX_TOKEN_"):
                del environ[name]
        environ.update(ALPHA.settings(str(uuid4())))
        with TestClient(app) as client:
            seeded = first_test_orders(client, account)
        operator, purchaser, outsider, seller_a, seller_b, sku_a, sku_b, first, second, unconfigured = seeded
        environ.update(ALPHA.settings(sku_a["id"]))
        environ.update(BETA.settings(sku_b["id"]))
        with local_web() as client:
            _, buyer = purchaser
            _, other_buyer = outsider
            reject(client, first, other_buyer, ALPHA, 404)
            reject(client, second, seller_a[1], BETA, 404)
            reject(client, second, seller_b[1], BETA, 404)
            reject(client, second, buyer, BETA, 409, alias="qa-beta-native-text", reason="does not match")
            reject(client, unconfigured, other_buyer, BETA, 503, reason="provider")
            with patch.dict(environ, {"AIX_TOKEN_SECOND_PROVIDER_MODEL_VERSION": "unapproved-version"}):
                reject(client, second, buyer, BETA, 409, reason="model version")
            assert not calls
            for row, auth in ((first, buyer), (second, buyer), (unconfigured, other_buyer)):
                assert ledger(client, row, auth)["billable_units"] == 0
            print("PASS forged alias, cross-tenant and seller calls, other supplier evidence, "
                  "unconfigured SKU and mismatched model version denied before upstream")

            key = str(uuid4())
            alpha = stream_once(client, first, buyer, ALPHA, key)
            beta = stream_once(client, second, buyer, BETA, key)
            assert alpha["id"] != beta["id"]
            assert alpha["provider_request_id"] == beta["provider_request_id"] == response_id
            expect_repeat(client, first, buyer, ALPHA.name, key, alpha["id"], stream=False)
            expect_repeat(client, second, buyer, BETA.name, key, beta["id"])
            assert calls == {"alpha": 1, "beta": 1}
            print(f"PASS shared alias, idempotency key and upstream response ID: distinct routes, "
                  f"Bearer credentials, versions and usage IDs {alpha['id']} / {beta['id']}; retries blocked")

            with patch.dict(environ, {"AIX_TOKEN_SECOND_INPUT_RATE_PER_MILLION": "99"}):
                reject(client, second, buyer, BETA, 409, reason="rates")
                stream_once(client, first, buyer, ALPHA, str(uuid4()))
            assert calls == {"alpha": 2, "beta": 1}
            rotated = "synthetic-rotated-aix-second-key-beta"
            expected_headers["beta"]["AIX_TOKEN_SECOND_PROVIDER_KEY"] = rotated
            with patch.dict(environ, {"AIX_TOKEN_SECOND_PROVIDER_KEY": rotated}):
                stream_once(client, second, buyer, BETA, str(uuid4()))
            print("PASS secondary rate drift blocked only that order; primary continued, "
                  "secondary secret rotation kept frozen identity and rates")

            request(client, "POST", f"/admin/suppliers/{seller_b[2]}/evidences/{seller_b[3]}/revoke", operator,
                    json={"reason": "Synthetic secondary-model authorization revoked"})
            reject(client, second, buyer, BETA, 409, reason="authorization")
            request(client, "GET", f"/products/{sku_a['id']}", buyer)
            request(client, "GET", f"/products/{sku_b['id']}", buyer, status=404)
            stream_once(client, first, buyer, ALPHA, str(uuid4()))
            assert calls == {"alpha": 3, "beta": 2}
            assert_billing(client, operator, purchaser, ((first, ALPHA, 3), (second, BETA, 2)))
            with Session(engine()) as db:
                rows = db.scalars(select(Usage).where(Usage.order_id.in_(
                    [first["id"], second["id"], unconfigured["id"]],
                ))).all()
                assert Counter((row.order_id, row.status) for row in rows) == {
                    (first["id"], "RECORDED"): 3, (second["id"], "RECORDED"): 2,
                }
            print("PASS primary stream succeeded after secondary authorization revocation; "
                  "historical secondary billing remained intact")
    print("AIX-10 second text model regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
