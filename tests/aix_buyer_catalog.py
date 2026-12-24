"""Stage two supplier discovery and price boundaries on an isolated synthetic catalog."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import create_company, credentials, login, request
from tests.aix_market import listings
from tests.scratch import verify_scratch


def check_catalog(client, op, buyer, seller, sku):
    sid = sku["supplier_id"]
    path = "/market/suppliers"
    request(client, "GET", path, seller, status=403)
    (card,) = request(client, "GET", path, buyer, params={"supplier_id": sid}).json()["items"]
    assert card["registration_country"] == "CN" and card["service_regions"] == ["SG"]
    assert card["product_count"] == 7 and card["cover_id"] is None
    assert card["evidence"] == "TOKEN_AUTHORIZATION" and not any(card["metrics"].values())
    assert "reference" not in card and "organization_id" not in card
    print("PASS public card uses active rights, actual regions and an empty cover / metrics")
    intro = f"/suppliers/{sid}/introduction"
    assert not card.get("introduction")
    body = {"introduction": "QA public profile <example>"}
    request(client, "PUT", intro, buyer, json=body, status=404)
    request(client, "PUT", intro, seller, json={"introduction": "a" * 501}, status=422)
    request(client, "PUT", intro, seller, json={**body, "status": "APPROVED"}, status=422)
    request(client, "PUT", intro, seller, json=body)
    (detail,) = request(client, "GET", path, buyer, params={"supplier_id": sid}).json()["items"]
    assert detail["introduction"] == body["introduction"]
    assert not request(client, "PUT", intro, seller, json={"introduction": " "}).json().get("introduction")
    print("PASS supplier-only published introduction, validation and removal")

    evidence = request(client, "GET", f"/suppliers/{sid}/evidences", seller).json()[0]["id"]
    # Lower prices in other versions and context sizes never lead their own incompatible group.
    tag = uuid4().hex[:8]
    for version, context, price in [("v2", 8192, 1), ("v1", 4096, 50), ("v1", 4096, 30), ("v1", 8192, 2)]:
        data = {
            "supplier_id": sid,
            "name": f"{tag} {price}",
            "market": "TOKEN_API",
            "specification": {"model": "A", "model_version": version, "api_type": "TEXT"},
            "unit": "TOKEN",
            "currency": "USD",
            "unit_price": str(price),
            "service_region": "SG",
            "market_info": {
                "context_window": context,
                "rate_unit": "MILLION_TOKEN",
                "input_price": str(price),
                "output_price": "0",
            },
        }
        item = request(client, "POST", "/products", seller, status=201, json=data).json()
        request(client, "POST", f"/products/{item['id']}/publish", op, json={"evidence_id": evidence})
    for sort in ["price_asc", "estimate_asc", "estimate_desc"]:
        params = {
            "market": "TOKEN_API",
            "q": tag,
            "currency": "USD",
            "unit": "TOKEN",
            "monthly_input": 1000000,
            "monthly_output": 0,
            "sort": sort,
            "rate_unit": "MILLION_TOKEN",
        }
        picks = request(client, "GET", "/market/offers", buyer, params=params).json()["items"]
        assert [p["monthly_estimate"] for p in picks] == (
            ["50.00", "30.00", "2.00", "1.00"] if sort.endswith("desc") else ["30.00", "50.00", "2.00", "1.00"]
        )
    print("PASS ordering stays inside version, context, unit and currency groups")


def check_regions(client, op, buyer, seller, customer, org, sku):
    prefs = "/users/me/supplier-regions"
    scope = f"/admin/products/{sku['id']}/region-scope"
    policy = f"/admin/organizations/{customer}/procurement-regions"
    params = {"market": sku["market"], "ids": sku["id"]}
    payload = {"product_id": sku["id"], "organization_id": customer, "quantity": "1", "requirements": "Local QA"}

    def put(path, body, who=op, status=200):
        return request(client, "PUT", path, who, status=status, json=body)

    def offers(**values):
        return request(client, "GET", "/market/offers", buyer, params={**params, **values}).json()["items"]

    def inquiry(status, **values):
        return request(client, "POST", "/rfqs", buyer, status=status, json={**payload, **values})

    def quote(rfq, status):
        return request(
            client,
            "POST",
            f"/rfqs/{rfq}/quotes",
            seller,
            status=status,
            json={
                "unit_price": "1.00",
                "terms": "Synthetic regional test",
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            },
        )

    original = request(client, "GET", prefs, buyer).json()
    assert original["countries"] is None and len(original["choices"]) == 249
    request(client, "GET", prefs, seller, status=403)
    for path in [scope, policy]:
        put(path, {}, buyer, 403)
    for invalid in (["XX"], ["CN", "CN"], ["us"], ["CN", 42]):
        put(prefs, {"countries": invalid}, buyer, 422)
    for chosen in ([], ["HK", "SG"]):
        put(prefs, {"countries": chosen}, buyer)
        assert request(client, "GET", prefs, buyer).json()["countries"] == chosen
        assert not offers()
        assert not request(client, "GET", "/market/directory", buyer).json()["suppliers"]
        assert not request(client, "GET", "/market/suppliers", buyer).json()["items"]
        assert not request(client, "GET", "/market/featured?tab=latest", buyer).json()
        assert not request(client, "GET", "/products", buyer).json()
        request(client, "GET", f"/products/{sku['id']}", buyer, status=404)
        request(client, "GET", f"/suppliers/{sku['supplier_id']}/public-profile", buyer, status=404)
        inquiry(409)
    # The catalog stays public. The authenticated purchase cannot use a public read as eligibility.
    request(client, "GET", f"/products/{sku['id']}")
    put(prefs, {"countries": ["CN"]}, buyer)
    (row,) = offers()
    assert row["eligibility"]["code"] == "pending" and row["eligibility"]["can_inquire"]
    assert not offers(required_deployment_country="SG")[0]["eligibility"]["can_inquire"]
    inquiry(409, required_deployment_country="SG")
    put(policy, {"buyer_country": "CN", "deployment_countries": ["SG"]})
    inquiry(409)
    put(scope, {"service_countries": ["JP"], "deployment_country": "SG"})
    assert offers()[0]["eligibility"]["code"] == "service"
    inquiry(409)
    put(scope, {"service_countries": ["CN"], "deployment_country": "US"})
    assert offers()[0]["eligibility"]["code"] == "deployment"
    inquiry(409)
    put(policy, {"buyer_country": "CN", "deployment_countries": ["US"]})
    assert offers()[0]["eligibility"]["code"] == "eligible"
    rfq = inquiry(201, required_deployment_country="US").json()["id"]
    assert request(client, "GET", f"/rfqs/{rfq}", seller).json()["required_deployment_country"] == "US"
    # Display-only market metadata cannot change the verified execution region.
    path = f"/suppliers/{sku['supplier_id']}/products/{sku['id']}/market-info"
    request(client, "PATCH", path, seller, json={"deployment_region": "New public location QA"})
    assert offers()[0]["eligibility"]["code"] == "unknown"
    inquiry(409)
    quote(rfq, 409)
    put(scope, {"service_countries": ["CN"], "deployment_country": "SG"})
    quote(rfq, 409)
    put(scope, {"service_countries": ["CN"], "deployment_country": "US"})
    offered = quote(rfq, 201).json()
    accept = f"/quotes/{offered['id']}/accept"
    put(policy, {"buyer_country": "CN", "supplier_countries": ["CA"]})
    request(client, "POST", accept, buyer, status=409)
    put(policy, {"buyer_country": "CN"})
    put(prefs, {"countries": ["US"]}, buyer)
    request(client, "POST", accept, buyer, status=409)
    put(prefs, {"countries": None}, buyer)
    order = request(client, "POST", accept, buyer).json()
    assert order["snapshot"]["deployment_country"] == "US"
    put(policy, {"deployment_countries": []})
    assert request(client, "POST", accept, buyer).json() == order
    assert request(client, "GET", f"/orders/{order['id']}", buyer).json()["snapshot"] == order["snapshot"]
    put(policy, {"buyer_country": "CN"})
    sid = sku["supplier_id"]
    path = f"/suppliers/{sid}"
    replacement = request(
        client,
        "POST",
        path + "/evidences",
        seller,
        status=201,
        json={
            "kind": "TOKEN_AUTHORIZATION",
            "reference": f"test-fixture:{uuid4()}",
            "valid_until": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
    ).json()
    for decision in ("SUSPENDED", "APPROVED"):
        request(client, "POST", f"/admin{path}/review", op, json={"decision": decision, "reason": "QA update"})
    request(client, "POST", f"/products/{sku['id']}/publish", op, json={"evidence_id": replacement["id"]})
    assert offers()[0]["eligibility"]["code"] == "unknown"
    inquiry(409)
    put(scope, {"service_countries": ["CN"], "deployment_country": "SG"})
    assert offers()[0]["eligibility"]["code"] == "eligible"
    assert request(client, "GET", f"/orders/{order['id']}", buyer).json()["snapshot"] == order["snapshot"]
    request(client, "PATCH", f"/organizations/{org}", seller, json={"registration_country": "ZZ"})
    assert offers()[0]["eligibility"]["code"] == "unknown"
    put(scope, {"service_countries": ["CN"], "deployment_country": "SG"})
    decision = offers()[0]["eligibility"]
    assert decision["code"] == "pending" and decision["supplier_country"] is None
    put(policy, {"buyer_country": "CN", "supplier_countries": ["CN"]})
    inquiry(409)
    print("PASS null/empty, service, registration, deployment, rechecks, new rights, changed supplier text and history")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(app) as client:
        account = credentials()
        with Session(engine()) as db, db.begin():
            create_operator(db, **account)
        op = login(client, account)
        customer, buyer = create_company(client, op, "Buyer QA")
        org, seller = create_company(client, op, "Supplier QA")
        models = listings(client, org, seller, op, uuid4().hex[:8])
        check_catalog(client, op, buyer, seller, models[0])
        check_regions(client, op, buyer, seller, customer, org, models[0])


if __name__ == "__main__":
    main()
