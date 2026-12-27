"""Verified regional intake and two concurrent operator workstations, synthetic loopback data only."""

from datetime import UTC, datetime, timedelta
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.main import create_app
from tests.aix02_authorization import create_company, issue_quote, request, rfq_body
from tests.aix03_trade import mock_provider, product
from tests.aix04_gateway import chat, usage
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit
from tests.aix_operations import staff
from tests.scratch import verify_scratch


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with (patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="1"), TestClient(create_app()) as client,
          patch.object(httpx.HTTPTransport, "handle_request", side_effect=AssertionError("Unexpected network"))):
        actor_id, ops = staff(client, "operations")
        _, finance = staff(client, "finance")
        company, buyer = create_company(client, ops, "QA geography buyer")
        provider, seller = create_company(client, ops, "QA geography seller")
        api = product(client, provider, seller, ops, "TOKEN_API")
        policy = f"/admin/organizations/{company}/procurement-regions"
        registration = f"/admin/organizations/{provider}/procurement-regions"
        scope = f"/admin/products/{api['id']}/region-scope"
        directory = "/admin/organizations/region-directory"
        prefs = "/users/me/supplier-regions"
        for role in (finance, buyer, seller):
            for route in (directory, policy, scope):
                request(client, "GET", route, role, status=403)
        assert request(client, "GET", directory, ops, params={"q": company}).json()[0]["id"] == company
        assert request(client, "GET", directory, ops, params={"q": "%"}).json() == []
        assert any(row["id"] == provider for row in request(client, "GET", directory, ops,
                                                           params={"q": "geography seller"}).json())

        def get(path):
            return request(client, "GET", path, ops).json()

        def save(path, revision, status=200, **policy):
            return request(client, "PUT", path, ops, status=status, json={
                **policy, "expected_revision": revision, "verification_reference": "Synthetic review record",
            })

        def eligible(code):
            detail = request(client, "GET", f"/products/{api['id']}", buyer).json()
            offers = request(client, "GET", "/market/offers", buyer,
                             params={"market": "TOKEN_API", "ids": api["id"]}).json()["items"]
            assert detail["eligibility"] == offers[0]["eligibility"]
            assert detail["eligibility"]["code"] == code, detail["eligibility"]
            assert detail["eligibility"]["can_inquire"] == (code == "eligible")
            return request(client, "POST", "/rfqs", buyer, status=201 if code == "eligible" else 409,
                           json=rfq_body(company, api["id"])).json()

        eligible("unknown")
        current = get(policy)
        assert not current["policy"] and "US" in current["choices"]
        request(client, "PUT", policy, ops, status=422, json={"buyer_country": "CN"})
        save(policy, current["revision"], 422, buyer_country="ZZ")
        environ["AIX_TOKEN_PRODUCT_ID"] = api["id"]
        with patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="0", AIX_TOKEN_PROVIDER_COUNTRY="SG"):
            request(client, "PUT", policy, ops, json={"buyer_country": "CN"})
            request(client, "PUT", scope, ops, json={"service_countries": ["CN"], "deployment_country": "SG"})
            eligible("eligible")
        with patch.dict(environ, AIX_TOKEN_PROVIDER_COUNTRY="SG"):
            eligible("unknown")
            save(scope, get(scope)["revision"], service_countries=["CN"], deployment_country="SG")
            eligible("unknown")
        current = get(policy)
        assert current["stale"]
        save(policy, current["revision"], buyer_country="CN", supplier_countries=[], deployment_countries=["SG"])
        save(policy, current["revision"], 409, buyer_country="CN")
        assert get(policy)["policy"]["supplier_countries"] == []
        snapshot = request(client, "GET", prefs, buyer).json()
        assert snapshot["subject_id"] == company and snapshot["policy"] == get(policy)["policy"]
        assert "verification_reference" not in snapshot and "Synthetic review record" not in str(snapshot)
        request(client, "PUT", prefs, buyer, status=422, json={"countries": None, "policy": {}})
        request(client, "GET", prefs, buyer, status=404, params={"organization_id": provider})
        before = get(scope)
        assert before["registration_country"] == "CN" and before["product_id"] == api["id"]
        save(scope, before["revision"], service_countries=["CN"], deployment_country="SG")
        save(scope, before["revision"], 409, service_countries=["CN"], deployment_country="JP")
        eligible("supplier")
        change = save(policy, get(policy)["revision"], buyer_country="CN", supplier_countries=None, deployment_countries=["SG"])
        assert get(policy)["policy"].get("supplier_countries") is None
        assert request(client, "GET", prefs, buyer).json()["countries"] is None
        environ["AIX_TOKEN_PRODUCT_ID"] = api["id"]
        eligible("processing")
        with patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="0"):
            # A legacy site still has to honor a company's explicit inference location.
            eligible("processing")
            with patch.dict(environ, AIX_TOKEN_PRODUCT_ID=str(uuid4())):
                separate = issue_quote(client, rfq_body(company, api["id"]), buyer, seller)
                offline = request(client, "POST", f"/quotes/{separate['id']}/accept", buyer).json()
                assert offline["snapshot"]["required_deployment_country"] == "SG"
                assert "processing_country" not in offline["snapshot"]
                manual = issue_quote(client, rfq_body(company, api["id"]), buyer, seller)
            request(client, "POST", f"/quotes/{manual['id']}/accept", buyer, status=409)
        environ["AIX_TOKEN_PROVIDER_COUNTRY"] = "JP"
        eligible("processing")
        environ["AIX_TOKEN_PROVIDER_COUNTRY"] = "SG"
        preview = "/admin/system/catalog-checks"

        def issues():
            page = request(client, "GET", preview, ops, params={
                "market": "TOKEN_API", "buyer_id": company, "q": api["id"],
            }).json()
            return page["items"][0]["issues"]

        with patch.dict(environ, AIX_TOKEN_PROVIDER_URL="https://placeholder.invalid/v1/chat/completions"):
            eligible("processing")
            assert issues() == ["route_missing"]
        environ["AIX_TOKEN_PROVIDER_URL"] = "https://synthetic-gateway.internal/v1/chat/completions"
        with patch.dict(environ, AIX_TOKEN_PROVIDER_COUNTRY="JP"):
            assert issues() == ["route_country"]
        assert not issues()
        with patch.dict(environ, AIX_TOKEN_PROVIDER_MODEL_VERSION="wrong-version"):
            assert issues() == ["route_model"]
            eligible("processing")
        rfq = eligible("eligible")
        quote = request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
            "unit_price": "1", "terms": "Local region review", "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        }).json()
        with patch.dict(environ, AIX_TOKEN_PROVIDER_MODEL_VERSION="wrong-version"):
            request(client, "POST", f"/quotes/{quote['id']}/accept", buyer, status=409)
        order = request(client, "POST", f"/quotes/{manual['id']}/accept", buyer).json()
        assert order["snapshot"]["processing_country"] == "SG"
        print("PASS legacy regional limits, newly mapped model and current route frozen on acceptance")
        path = f"/orders/{order['id']}"
        request(client, "POST", path + "/contract", ops, json=contract_payload(client, order, ops))
        confirm_contract(client, order, buyer, seller)
        receipt, credit = independent_credit(client, order, buyer, finance)
        request(client, "POST", receipt, finance, json=credit)
        request(client, "POST", path + "/start-fulfillment", ops)
        order = request(client, "GET", path, buyer).json()
        with patch("aix.token.call_provider", side_effect=mock_provider) as send:
            for code in ("JP", None):
                if code:
                    environ["AIX_TOKEN_PROVIDER_COUNTRY"] = code
                else:
                    del environ["AIX_TOKEN_PROVIDER_COUNTRY"]
                chat(client, order, buyer, str(uuid4()), status=409)
            assert not send.called and not usage(client, order, buyer)
            environ["AIX_TOKEN_PROVIDER_COUNTRY"] = "SG"
            chat(client, order, buyer, str(uuid4()))
            assert send.call_count == 1 and len(usage(client, order, buyer)) == 1
        print("PASS typed inference location on listing, RFQ and gateway, drift blocked before any usage or provider I/O")
        old = get(scope)
        save(registration, get(registration)["revision"], registration_country="JP")
        assert get(scope)["stale"]
        save(scope, old["revision"], 409, deployment_country="SG", service_countries=["CN"])
        eligible("unknown")
        request(client, "POST", f"/quotes/{quote['id']}/accept", buyer, status=409)
        save(scope, get(scope)["revision"], deployment_country="SG", service_countries=["CN"])
        eligible("eligible")
        request(client, "POST", f"/quotes/{quote['id']}/accept", buyer, status=409)
        with Session(engine()) as db:
            event = db.scalar(select(AuditLog).where(AuditLog.request_id == change.headers["X-Request-ID"]))
            assert event.actor_id == actor_id and event.details["verification_reference"] == "Synthetic review record"
        print("PASS region directory, duty boundaries, strict unknown, policy null versus empty, stale operator review and quote, audit")


if __name__ == "__main__":
    main()
