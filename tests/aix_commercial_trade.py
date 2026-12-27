"""Strict, two-duty transaction rehearsal. Only isolated accounts and a synthetic HTTP transport."""

from datetime import UTC, datetime
from decimal import Decimal
import json
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx

from aix.main import create_app
from tests.aix02_authorization import create_company, request
from tests.aix03_trade import accept_concurrently, complete_trade, product, upload
from tests.aix04_gateway import usage
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit
from tests.aix06_after_sales import confirmation, refund_confirmation, refund_request, review, verify_ledger
from tests.aix_commercial_catalog import PATH, review as review_region
from tests.aix_operations import staff
from tests.scratch import verify_scratch


ENDPOINT = "https://synthetic-gateway.internal/v1/chat/completions"


def provider(req):
    assert req.method == "POST" and str(req.url) == ENDPOINT
    body = json.loads(req.content)
    assert body["model"] == environ["AIX_TOKEN_PROVIDER_MODEL"] and body["stream"] is False
    assert req.headers["Authorization"] == "Bearer " + environ["AIX_TOKEN_PROVIDER_KEY"]
    return httpx.Response(200, json={
        "id": "synthetic-" + str(uuid4()), "model": body["model"],
        "choices": [{"message": {"role": "assistant", "content": "Synthetic response"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with (patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="1", AIX_TOKEN_PROVIDER_COUNTRY="SG",
                     AIX_TOKEN_PROVIDER_URL=ENDPOINT, AIX_SCAN_MODE="fixture"),
          patch.object(httpx.HTTPTransport, "handle_request", side_effect=provider) as send,
          patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=AssertionError("No upstream")),
          TestClient(create_app()) as client):
        _, ops = staff(client, "operations")
        _, finance = staff(client, "finance")
        company, buyer = create_company(client, ops, "QA buyer")
        vendor, seller = create_company(client, ops, "QA seller")
        review_region(client, ops, f"/admin/organizations/{company}/procurement-regions",
                      buyer_country="CN", supplier_countries=["CN"], deployment_countries=["SG"])
        request(client, "PUT", "/users/me/supplier-regions", buyer, json={"countries": ["CN"]})
        for market, refund_amount in [("TOKEN_API", "1.25"), ("COMPUTE", "3.25")]:
            sku = product(client, vendor, seller, ops, market)
            if market == "TOKEN_API":
                environ["AIX_TOKEN_PRODUCT_ID"] = sku["id"]
            detail = "/products/" + sku["id"]
            assert not request(client, "GET", detail, buyer).json()["eligibility"]["can_inquire"]
            review_region(client, ops, f"/admin/products/{sku['id']}/region-scope",
                          service_countries=["CN"], deployment_country="SG")
            query = {"market": market, "q": sku["id"], "buyer_id": company, "required_deployment_country": "SG"}
            assert request(client, "GET", PATH, ops, params=query).json()["items"][0]["issues"] == []
            assert request(client, "GET", detail, buyer).json()["eligibility"]["code"] == "eligible"
            order = accept_concurrently(client, sku, company, buyer, seller)
            path = f"/orders/{order['id']}"
            assert order["snapshot"]["deployment_country"] == "SG"
            request(client, "POST", path + "/contract", ops, json=contract_payload(client, order, ops))
            confirm_contract(client, order, buyer, seller)
            receipt, credit = independent_credit(client, order, buyer, finance)
            request(client, "POST", receipt, ops, status=403, json=credit)
            request(client, "POST", receipt, finance, json=credit)
            complete_trade(client, order, sku, buyer, seller, ops)
            if market == "TOKEN_API":
                record, = usage(client, order, buyer)
                assert record["status"] == "RECORDED" and send.call_count == 1
            refund = refund_request(client, order, buyer, refund_amount)
            review(client, refund, finance, status=403)
            review(client, refund, ops)
            proof = upload(client, path, "REFUND", finance)
            signed = confirmation(str(uuid4()), proof, refund_amount, order["currency"])
            refund_confirmation(client, refund, ops, signed, status=403)
            processed = refund_confirmation(client, refund, finance, signed)
            assert processed == refund_confirmation(client, refund, finance, signed)
            verify_ledger(client, order, buyer, "COMPLETED", order["amount"], refund_amount, "PARTIALLY_REFUNDED")
            request(client, "GET", path + "/attachments/" + proof["id"], buyer)
            params = {"month": datetime.now(UTC).strftime("%Y-%m"), "currency": order["currency"]}
            wallet = request(client, "GET", f"/organizations/{company}/wallet", buyer, params=params).json()
            paid, returned = Decimal(order["amount"]), Decimal(refund_amount)
            assert [Decimal(wallet[k]) for k in ("paid", "refunded", "net", "pending")] == [
                paid, returned, paid - returned, 0,
            ]
            print("PASS", market, "verified regions, quote, contract, credit, delivery, acceptance, refund, CSV, wallet",
                  order["currency"], paid, returned, paid - returned)
        gates = request(client, "GET", "/admin/system/checks", ops).json()
        assert not {"staff", "provider", "region_policy", "catalog"} & set(gates["blockers"]), gates
        assert "fixture" in gates["blockers"] and gates["status"] == "blocked"
        assert send.call_count == 1
        print("PASS one mock model request, duplicate charges excluded, synthetic scanner still blocks launch")


if __name__ == "__main__":
    main()
