"""Directory estimates, capacity and listing isolation on the marked local database only."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import authorize, credentials, login, request
from tests.aix_supplier_dashboard import seed
from tests.scratch import verify_scratch


def listings(client, org, seller, operator, tag):
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": org, "name": "Atlas · Lab " + tag, "market": "TOKEN_API",
    }).json()["id"]
    evidence = authorize(client, supplier, seller, operator)
    products = []
    for index, (incoming, outgoing, rate, currency) in enumerate((
        ("0.30", "1.20", "MILLION_TOKEN", "USD"), ("0.25", "1.60", "MILLION_TOKEN", "USD"),
        ("0.40", "1.00", "MILLION_TOKEN", "USD"), ("0.4", None, "MILLION_TOKEN", "USD"),
        ("0.30", "1.20", "MILLION_TOKEN", "CNY"), ("0.0003", "0.0012", "THOUSAND_TOKEN", "USD"),
        ("0.0000003", "0.0000012", "SINGLE_TOKEN", "USD"),
    )):
        info = {"deployment_region": "ap-southeast-1", "context_window": 32768, "industry": "ai",
                "rate_unit": rate, "input_price": incoming, "output_price": outgoing}
        sku = request(client, "POST", "/products", seller, status=201, json={
            "supplier_id": supplier, "name": f"Atlas {tag} · {index+1}", "market": "TOKEN_API",
            "specification": {"model": "Atlas-32B", "model_version": "v1", "api_type": "TEXT"},
            "unit": "TOKEN", "currency": currency, "unit_price": "0.00000078", "service_region": "SG",
            "market_info": info,
        }).json()
        path = f"/products/{sku['id']}"
        assert sku["market_info"]["context_window"] == 32768
        request(client, "POST", path + "/publish", operator, json={"evidence_id": evidence})
        products.append(sku)
    return products


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(app) as client:
        tag = uuid4().hex[:8]
        org, seller, buyer, _, customer, start = seed(client, credentials())
        admin = credentials()
        with Session(engine()) as db, db.begin():
            create_operator(db, **admin)
        operator = login(client, admin)

        def search(status=200, **params):
            return request(client, "GET", "/market/offers", buyer, status=status, params=params).json()

        assert search(market="TOKEN_API", q=tag)["total"] == 0
        items = listings(client, org, seller, operator, tag)
        ids = [p["id"] for p in items]
        for route in ("/market/directory", "/market/featured?tab=popular", "/market/offers?market=COMPUTE"):
            request(client, "GET", route, seller, status=403)
        directory = request(client, "GET", "/market/directory?market=TOKEN_API", buyer).json()
        assert any(v["id"] == items[0]["supplier_id"] for v in directory["suppliers"])
        assert "SG" in directory["service_regions"] and "ap-southeast-1" in directory["physical_regions"]
        assert Decimal(directory["prices"]["USD/TOKEN"][0]) <= Decimal("0.00000078")
        for tab in ("low", "latest", "performance", "popular"):
            rows = request(client, "GET", "/market/featured", buyer, params={"tab": tab}).json()
            assert 0 < len(rows) <= 4 and all(p["status"] == "PUBLISHED" for p in rows)
        print("PASS visible suppliers, deployment regions, market price bounds, four ranking tabs and workspace checks")
        args = dict(market="TOKEN_API", q=tag, currency="USD", rate_unit="MILLION_TOKEN",
                    monthly_input=10000000, monthly_output=2000000, sort="estimate_asc",
                    service_region="SG", physical_region="AP-SOUTHEAST-1", api_type="TEXT")
        found = search(**args)
        assert found["total"] == 4 and [p["id"] for p in found["items"]] == ids[:4]
        assert [p["monthly_estimate"] for p in found["items"]] == ["5.40", "5.70", "6.00", None]
        assert search(**dict(args, monthly_input=0, limit=1))["items"][0]["id"] == ids[2]
        assert search(**dict(args, monthly_output=0, limit=1))["items"][0]["id"] == ids[1]
        assert search(**dict(args, sort="estimate_desc", offset=3))["items"][0]["monthly_estimate"] is None
        for rate in ("THOUSAND_TOKEN", "SINGLE_TOKEN"):
            assert search(**dict(args, rate_unit=rate))["items"][0]["monthly_estimate"] == "5.40"
        for bad in ({"monthly_input": -1}, {"monthly_output": "0.5"}, {"monthly_input": "1e34"}):
            search(422, **dict(args, **bad))
        for key in ("currency", "monthly_input", "monthly_output"):
            search(422, **{k: v for k, v in args.items() if k != key})
        assert search(market="TOKEN_API", q=tag, api_type="IMAGE")["total"] == 0
        assert search(**dict(args, monthly_input=0, monthly_output=0))["items"][0]["monthly_estimate"] == "0.00"
        for multiplier, expected in ((1, "0.0027"), (2, "0.0054"), (1000, "2.70")):
            result = search(**dict(args, ids=ids[0], monthly_input=1000 * multiplier, monthly_output=2000 * multiplier))
            assert result["items"][0]["monthly_estimate"] == expected
        assert search(**dict(args, offset=8)) == {"total": 4, "items": [], "unmapped": 0}
        search(422, **dict(args, monthly_input=10**15))
        path = f"/suppliers/{items[0]['supplier_id']}/products/{ids[0]}/market-info"
        # This product estimates 5.40 for 10M in / 2M out, but the actual quote bills one native quantity.
        rfq = request(client, "POST", "/rfqs", buyer, status=201, json={
            "organization_id": customer, "product_id": ids[0], "quantity": "12000000",
            "requirements": "Synthetic single-unit purchase",
        }).json()
        quote = request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
            "unit_price": items[0]["unit_price"], "terms": "Native token price",
            "expires_at": (datetime.now(UTC) + timedelta(hours=6)).isoformat(),
            "fee_items": [{"name": "Setup", "purpose": "Configure workspace", "amount": "0.01"}],
        }).json()
        assert Decimal(quote["amount"]) == Decimal("9.37") and "market_info" not in quote["snapshot"]
        request(client, "PATCH", path, seller, json={"output_price": "2.20"})
        assert search(**dict(args, ids=ids[0]))["items"][0]["monthly_estimate"] == "7.40"
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        assert order["currency"] == "USD" and Decimal(order["amount"]) == Decimal("9.37")
        assert order["snapshot"]["quote_id"] == quote["id"] and order["snapshot"]["buyer_accepted_by"]
        assert Decimal(order["snapshot"]["amount"]) == Decimal(quote["amount"])
        assert all(order["snapshot"][k] == v for k, v in quote["snapshot"].items())

        for unit, incoming, outgoing, count, total in (
            ("MILLION_TOKEN", "0.0025", "0.0025", 10**6, "0.005"),
            ("MILLION_TOKEN", "0.0025", "0.0225", 10**6, "0.03"),
            ("MILLION_TOKEN", "0.000000000001", "0", 1, "0.000000000000000001"),
            ("MILLION_TOKEN", "0", "0", 10**6, "0.00"),
            ("MILLION_TOKEN", None, "0", 10**6, None),
            ("SINGLE_TOKEN", "0.000000000001", "0.000000000009", 10**15 - 1, "10000.00"),
        ):
            request(client, "PATCH", path, seller, json={
                "rate_unit": unit, "input_price": incoming, "output_price": outgoing,
                "deployment_region": "ap-southeast-1",
            })
            offer, = search(**dict(args, ids=ids[0], monthly_input=count, monthly_output=count, rate_unit=unit))["items"]
            assert offer["monthly_estimate"] == total
        print("PASS aggregate before rounding, explicit zeros, missing input, 15-digit volume and 12-place rates")
        print("PASS model pricing 5.40, 5.70, 6.00, missing rate, volume reordering, currency and exact units")


        request(client, "PATCH", path, buyer, status=404, json={})
        for bad in ({"input_price": "0.4", "rate_unit": None}, {"map_latitude": 25, "map_longitude": 110},
                    {"unknown": True}, {"context_window": -1}, {"rate_unit": "MILLION_TOKEN", "input_price": "-1"}):
            request(client, "PATCH", path, seller, status=422, json=bad)
        prior = request(client, "GET", "/products/" + ids[0], buyer).json()
        edited = request(client, "PATCH", path, seller, json={"context_window": 65536}).json()
        assert edited["market_info"]["context_window"] == 65536
        assert all(edited[k] == prior[k] for k in ("specification", "unit_price", "version", "currency"))
        assert edited["market_info"]["output_price"] == "0.000000000009"
        assert edited["market_info"]["deployment_region"] == "ap-southeast-1"
        assert edited["market_info"]["industry"] == "ai"
        cleared = request(client, "PATCH", path, seller, json={
            "input_price": None, "output_price": None, "rate_unit": None,
        }).json()["market_info"]
        assert cleared["context_window"] == 65536 and cleared["rate_unit"] is None
        request(client, "PATCH", path, seller, status=422, json={"input_price": "0.4"})
        assert search(**dict(args, ids=ids[0]))["total"] == 0
        print("PASS supplier edits keep unspecified fields, explicit clear, blocked writes, unchanged native price/version")
        saved = request(client, "GET", f"/orders/{order['id']}", buyer).json()
        assert saved["snapshot"] == order["snapshot"] and Decimal(saved["amount"]) == Decimal("9.37")
        assert request(client, "GET", f"/quotes/{quote['id']}", seller).json()["snapshot"] == quote["snapshot"]
        print("PASS estimates 5.40 -> 7.40 -> cleared, accepted native 12M x 0.00000078 + 0.01 = 9.37 USD unchanged")

        owned = request(client, "GET", "/suppliers", seller, params={"organization_id": org}).json()
        gpu = next(p for p in owned if p["market"] == "COMPUTE")

        def cards(hours, duration=1):
            params = dict(market="COMPUTE", supplier_id=gpu["id"], currency="CNY", unit="GPU_HOUR")
            if hours is not None:
                params.update(starts_at=(start + timedelta(hours=hours)).isoformat(), duration_hours=duration)
            return {p["specification"]["gpu_model"]: p for p in search(**params)["items"]}

        plain = cards(None)["H100"]
        assert plain["registered_gpus"] == 32 and plain["available_gpus"] is None
        params = dict(market="COMPUTE", supplier_id=gpu["id"], mapped_only=True)
        assert search(**params)["unmapped"] == 4 and not search(**params)["items"]
        path = f"/suppliers/{gpu['id']}/products/{plain['id']}/market-info"
        for bad in ({"map_longitude": 25}, {"map_latitude": 90, "map_longitude": -181}, {"context_window": 1}):
            request(client, "PATCH", path, seller, status=422, json=bad)
        request(client, "PATCH", path, seller, json={"map_latitude": 0, "map_longitude": 0, "industry": "games"})
        mapped = search(**params, limit=1)
        assert mapped["total"] == 1 and mapped["unmapped"] == 3 and mapped["items"][0]["id"] == plain["id"]
        assert search(**params, industry="ai")["total"] == 0
        assert search(**params, industry="games")["total"] == 1
        search(422, market="TOKEN_API", mapped_only=True)
        print("PASS opt-in map location, (0,0), invalid and unmapped positions, industry filter")
        assert cards(1)["H100"]["available_gpus"] == 0
        assert cards(24)["H100"]["available_gpus"] == 8
        assert cards(23, 2)["H100"]["available_gpus"] == 0
        assert cards(101)["H100"]["available_gpus"] == 32
        assert cards(121)["H100"]["available_gpus"] == 20
        assert cards(800)["H100"]["available_gpus"] == 0
        assert cards(1)["H800"]["available_gpus"] == 0
        search(422, market="COMPUTE", sort="price_asc", currency="CNY")
        search(422, market="COMPUTE", min_price="1", unit="GPU_HOUR")
        search(422, market="COMPUTE", duration_hours=4)
        search(422, market="COMPUTE", starts_at="9999-12-31T18:00Z", duration_hours=12)
        search(422, market="COMPUTE", duration_hours=2161, starts_at=start.isoformat())
        search(422, market="COMPUTE", sort="estimate_desc", currency="CNY", unit="GPU_HOUR")
        search(422, market="COMPUTE", starts_at="2020-01-01T00:00:00Z", duration_hours=4)
        assert search(market="COMPUTE", currency="CNY", unit="GPU_HOUR", min_price="5.00000001",
                      supplier_id=gpu["id"])["total"] == 0
        print("PASS registered vs timed stock, overlaps, adjacent rentals, held capacity, unverified and expired rights")


if __name__ == "__main__":
    main()
