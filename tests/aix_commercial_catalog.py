"""Read-only operator previews use the same strict geography and inventory as purchasing."""

from datetime import UTC, datetime, timedelta
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.main import create_app
from aix.models import AuditLog, Order, Reservation, RFQ, Usage
from tests.aix02_authorization import authorize, create_company, request, rfq_body
from tests.aix03_trade import product
from tests.aix05_compute import contract_payload, create_order
from tests.aix_market_intake import set_market
from tests.aix_operations import staff
from tests.scratch import verify_scratch


PATH = "/admin/system/catalog-checks"


def review(client, ops, path, **values):
    state = request(client, "GET", path, ops).json()
    request(client, "PUT", path, ops, json={
        **values, "expected_revision": state["revision"], "verification_reference": "Synthetic private evidence",
    })


def snapshot():
    with Session(engine()) as db:
        return [db.scalar(select(func.count()).select_from(model)) for model in (AuditLog, RFQ, Order, Reservation, Usage)]


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="0"), TestClient(create_app()) as client:
        _, ops = staff(client, "operations")
        _, finance = staff(client, "finance")
        company, buyer = create_company(client, ops, "QA purchase")
        provider, seller = create_company(client, ops, "QA resources")
        gpu = product(client, provider, seller, ops, "COMPUTE")
        key = gpu["id"]
        scope = f"/admin/products/{key}/region-scope"
        policy = f"/admin/organizations/{company}/procurement-regions"
        params = {"market": "COMPUTE", "buyer_id": company, "q": key}

        def check(**query):
            response = request(client, "GET", PATH, ops, params={**params, **query})
            assert response.headers["Cache-Control"] == "no-store"
            assert all(value not in response.text for value in (
                "@example.com", "Synthetic private evidence", "attachment:", environ["AIX_TOKEN_PROVIDER_URL"],
                environ["AIX_TOKEN_PROVIDER_KEY"], "auth_sessions", "verification_reference",
            ))
            data = response.json()
            item, = data["items"]
            assert data["total"] == 1 and item["product_id"] == query.get("q", key)
            return item

        request(client, "GET", PATH, params=params, status=401)
        for role in (buyer, seller, finance):
            request(client, "GET", PATH, role, params=params, status=403)
        request(client, "GET", PATH, ops, params={**params, "buyer_id": str(uuid4())}, status=404)
        request(client, "GET", PATH, ops, params={**params, "duration_hours": 1}, status=422)
        assert request(client, "GET", PATH, ops, params={**params, "q": "%"}).json()["total"] == 0
        assert request(client, "GET", PATH, ops, params={**params, "offset": 4}).json()["total"] == 1
        before = snapshot()
        assert {"scope", "buyer_policy"} <= set(check()["issues"])
        assert "same_party" in check(buyer_id=provider)["issues"]
        assert before == snapshot()
        request(client, "PUT", policy, ops, json={"buyer_country": "CN"})
        request(client, "PUT", scope, ops, json={"service_countries": ["CN"], "deployment_country": "SG"})
        assert {"scope", "buyer_policy"} <= set(check()["issues"]), "Unreviewed legacy values cannot pass"
        review(client, ops, policy, buyer_country="CN", supplier_countries=[], deployment_countries=["SG"])
        review(client, ops, scope, service_countries=["CN"], deployment_country="SG")
        assert check()["issues"] == ["supplier"]
        environ["AIX_REQUIRE_VERIFIED_REGIONS"] = "1"
        request(client, "POST", "/rfqs", buyer, status=409, json=rfq_body(company, key))
        review(client, ops, policy, buyer_country="JP")
        assert check()["issues"] == ["service"]
        review(client, ops, policy, buyer_country="CN", deployment_countries=["SG"])
        assert check(required_deployment_country="JP")["issues"] == ["deployment"]
        assert check()["issues"] == []
        print("PASS ops-only strict preview before market activation, no side effects, organization and country exclusions")

        start = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2)
        slot = {"starts_at": start.isoformat(), "duration_hours": 2, "gpu_count": 1}
        for invalid in ({"market": "TOKEN_API"}, {"starts_at": "2020-01-01T00:00:00Z"},
                        {"starts_at": "9999-12-31T23:00:00Z"}, {"duration_hours": 2161}, {"gpu_count": 0}):
            request(client, "GET", PATH, ops, status=422, params={**params, **slot, **invalid})
        before = snapshot()
        assert check(**slot)["available_gpus"] == 1
        assert check(**{**slot, "gpu_count": 2})["issues"] == ["capacity"]
        assert "pool_window" in check(**{**slot, "duration_hours": 28})["issues"]
        assert "rights_window" in check(**{**slot, "duration_hours": 72})["issues"]
        assert before == snapshot()
        held = create_order(client, key, company, buyer, seller, start)
        request(client, "POST", f"/orders/{held['id']}/contract", ops, json=contract_payload(client, held, ops))
        before = snapshot()
        full = check(**slot)
        offer, = request(client, "GET", "/market/offers", buyer, params={
            "market": "COMPUTE", "ids": key, "starts_at": slot["starts_at"], "duration_hours": 2,
        }).json()["items"]
        assert full["available_gpus"] == offer["available_gpus"] == 0 and full["issues"] == ["capacity"]
        assert not check(**{**slot, "starts_at": (start + timedelta(hours=3)).isoformat()})["issues"]
        assert before == snapshot()
        renewed = authorize(client, gpu["supplier_id"], seller, ops, kind="COMPUTE_RIGHTS")
        request(client, "POST", f"/products/{key}/publish", ops, json={"evidence_id": renewed})
        assert {"scope", "pool_version"} <= set(check(**slot)["issues"])
        set_market(client, ops, "COMPUTE", True, None)
        paused = request(client, "GET", PATH, ops, params=params).json()
        assert paused["paused"] and "pool_version" in paused["items"][0]["issues"]
        print("PASS whole-window supplier and pool rights, booking conflicts, cross-version review and paused inventory")


if __name__ == "__main__":
    main()
