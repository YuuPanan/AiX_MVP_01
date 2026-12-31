"""Run the supplier v0.2 contract on the marked local PostgreSQL/ClamAV fixture only."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from fastapi.testclient import TestClient

from aix.main import app
from tests.aix02_authorization import credentials, login, request
from tests.aix_supplier_dashboard import seed
from tests.scratch import verify_scratch


def quote_contract(client, org, seller, buyer):
    rfq, = request(client, "GET", "/rfqs", seller, params={
        "organization_id": org, "state": "SUBMITTED",
    }).json()
    assert Decimal(rfq["quantity"]) == 48
    path = f"/rfqs/{rfq['id']}/quotes"
    base = {"unit_price": "5", "terms": "Synthetic only",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}

    def offer(status=201, **body):
        return request(client, "POST", path, seller, status=status, json={**base, **body}).json()

    legacy = offer(tax_and_fees="1.23")
    assert legacy["amount"] == "241.23" and "fee_items" not in legacy["snapshot"]
    fee = {"name": "交付核对", "purpose": "复核验收材料", "amount": "0.01"}
    for bad in ({"name": "   "}, {"purpose": ""}, {"amount": "-0.01"}, {"amount": "0.001"},
                {"amount": "1000000000000000000000"}, {"currency": "USD"}):
        offer(422, fee_items=[{**fee, **bad}])
    offer(422, fee_items=[fee], tax_and_fees="0.02")
    offer(422, fee_items=[{**fee, "amount": "999999999999999999999.99"}])
    free = offer(fee_items=[])
    assert free["amount"] == "240.00" and free["snapshot"]["fee_items"] == []
    multiple = offer(unit_price="1.00011", fee_items=[fee, {**fee, "amount": "0.02"}])
    assert multiple["amount"] == "48.04" and multiple["snapshot"]["tax_and_fees"] == "0.03"
    quote = offer(fee_items=[fee])
    snap = quote["snapshot"]
    assert quote["amount"] == "240.01" and snap["subtotal"] == "240.00"
    assert snap["tax_and_fees"] == "0.01" and snap["fee_items"] == [fee]
    assert snap["buyer_registration_country"] == snap["supplier_registration_country"] == "CN"
    assert request(client, "GET", path, buyer).json()[0]["snapshot"] == snap
    order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
    assert order["amount"] == "240.01" and order["quote_id"] == quote["id"]
    for headers in (buyer, seller):
        detail = request(client, "GET", f"/orders/{order['id']}", headers).json()
        assert detail["snapshot"]["quote_id"] == quote["id"]
        assert all(detail["snapshot"][key] == value for key, value in snap.items())
        assert detail["statement"]["amount"] == "240.01"
    old = request(client, "GET", f"/quotes/{legacy['id']}", buyer).json()
    assert old["snapshot"] == legacy["snapshot"] and old["amount"] == "241.23"
    offer(409, fee_items=[])
    print("PASS AC-03 5 x 48 + 0.01 = 240.01 CNY, rounding, invalid lines, legacy and order snapshots")
    return order


def monitor_contract(client, org, seller, buyer, customer, order):
    path = f"/organizations/{org}/supplier-orders"
    orders = request(client, "GET", path, seller).json()
    assert len(orders) == 7 and len({row["id"] for row in orders}) == 7
    for row in orders:
        item = request(client, "GET", path + "/" + row["id"], seller).json()
        assert item["id"] == row["id"] and item["rfq_id"] == row["rfq_id"]
        assert item["usage"] == row["usage"] is None
        window = row["service_window"]
        assert bool(window) == bool(item["provisioning"])
        if window:
            assert set(window) == {"gpu_count", "starts_at", "ends_at", "opened_at"}
            assert all(item["provisioning"][key] == value for key, value in window.items())
        assert item["state"] == row["state"]
        assert item["statement"]["amount"] == row["amount"]
    target = path + "/" + order["id"]
    request(client, "GET", target, buyer, status=404)
    request(client, "GET", target.replace(org, customer), seller, status=404)
    assert request(client, "GET", target, seller).json()["state"] == "CONTRACT_PENDING"
    print("PASS AC-06/07 seven scoped cards, real schedule is not measured usage, read-only monitor")


def analysis_contract(client, org, seller, buyer):
    path = f"/organizations/{org}/supplier-analytics"
    request(client, "GET", path, buyer, status=404)
    request(client, "GET", path, seller, params={"metric": "unknown"}, status=422)
    request(client, "GET", path, seller, params={"period": "3D"}, status=422)
    for period, days in (("7D", 7), ("30D", 30), ("90D", 90), ("1Y", 365)):
        result = request(client, "GET", path, seller, params={"period": period, "metric": "orders"}).json()
        orders, = result["series"]
        assert (datetime.fromisoformat(result["as_of"]).date() -
                datetime.fromisoformat(result["start"]).date()).days == days - 1
        assert orders["kind"] == "orders" and int(orders["total"]) == 7
        assert sum(int(row["value"]) for row in orders["products"]) == 7
        assert sum(int(row["value"]) for row in orders["days"]) == 7
    with patch("aix.supplier_analytics.utcnow", return_value=datetime.now(UTC) + timedelta(days=8)):
        assert request(client, "GET", path, seller, params={"period": "7D"}).json()["series"] == []
        assert request(client, "GET", path, seller, params={"period": "30D"}).json()["series"][0]["total"] == "7"
    bill = request(client, "GET", "/billing/statements", seller, params={"organization_id": org}).json()
    cash, = request(client, "GET", path, seller, params={"metric": "revenue"}).json()["series"]
    assert cash["kind"] == "verified_paid" and cash["unit"] == "CNY"
    assert Decimal(cash["total"]) == sum(Decimal(row["verified_paid"]) for row in bill)
    assert request(client, "GET", path, seller, params={"metric": "usage"}).json()["series"] == []
    amount, = request(client, "GET", path, seller, params={"metric": "order_amount"}).json()["series"]
    assert amount["unit"] == "CNY" and Decimal(amount["total"]) == sum(Decimal(row["amount"]) for row in bill)
    reserved, = request(client, "GET", path, seller, params={"metric": "reserved_hours"}).json()["series"]
    assert reserved["unit"] == "GPU_HOUR"
    assert Decimal(reserved["total"]) == 24 * 96 + 16 * 52 + 8 * 24 + 6 * 80 + 8 * 60
    assert sum(Decimal(p["value"]) for p in reserved["products"]) == Decimal(reserved["total"])
    print("PASS gross order value, verified receipts, confirmed / provisioned reservations (4288 GPU-hours), no holds")
    print("PASS AC-01/02 UTC ranges, all orders counted once, statement totals and no inferred GPU usage")


def inbox_contract(client, org, seller, buyer, owner):
    account = credentials()
    invite = request(client, "POST", f"/organizations/{org}/invitations", owner, status=201,
                     json={"email": account["email"], "role": "SUPPLIER"}).json()
    request(client, "POST", "/auth/register", status=201,
            json={**account, "intent": "join", "invitation_code": invite["invitation_code"]})
    colleague = login(client, account)
    path = f"/organizations/{org}/supplier-inbox"
    request(client, "GET", path, buyer, status=404)
    request(client, "GET", path, seller, params={"category": "UNKNOWN"}, status=422)
    rfqs = request(client, "GET", "/rfqs", seller).json()
    for i, rfq in enumerate(rfqs[:2]):
        for message in ("Earlier", f"QA thread {i}"):
            request(client, "POST", f"/rfqs/{rfq['id']}/messages", buyer, status=201, json={"body": message})

    def read(**params):
        return request(client, "GET", path, seller, params=params).json()

    all_rows = read(limit=100)["items"]
    buyers = read(category="BUYERS")["items"]
    assert len(buyers) == 1 and buyers[0]["body"] == "QA thread 1"
    assert buyers[0]["rfq_id"] == rfqs[1]["id"] and buyers[0]["unread_count"] == 4
    assert read(category="ORDERS")["items"] == buyers
    system, = read(category="SYSTEM")["items"]
    assert system["rfq_id"] is None and system["unread_count"] > 1
    assert len({row["key"] for row in all_rows}) == len(all_rows) == 2
    first = read(limit=1)
    thread = f"/rfqs/{rfqs[0]['id']}/messages"
    original = request(client, "GET", thread, seller).json()
    assert [m["body"] for m in original["messages"]] == ["Earlier", "QA thread 0"]

    def combined(**params):
        return request(client, "GET", thread, seller, params={"combined": True, **params}).json()

    page = combined(limit=2)
    assert {c["rfq_id"] for c in page["contexts"]} == {r["id"] for r in rfqs}
    assert [m["rfq_id"] for m in page["messages"]] == [rfqs[1]["id"]] * 2
    older = combined(before_id=page["next_before_id"])
    assert [m["rfq_id"] for m in older["messages"]] == [rfqs[0]["id"]] * 2
    assert all(m["unread"] for m in older["messages"] + page["messages"])
    request(client, "POST", thread, buyer, status=201, json={"body": "New activity"})
    assert first["items"] + read(limit=1, **first["next"])["items"] == all_rows

    def mark(auth, items, expected=204, kind="message"):
        request(client, "POST", f"/organizations/{org}/inbox/read", auth, status=expected,
                json={"kind": kind, "ids": [m["id"] for m in items]})

    mark(buyer, page["messages"], 404)
    mark(seller, page["messages"])
    mark(seller, page["messages"])
    assert read()["items"][0]["unread_count"] == 3
    mark(seller, older["messages"])
    assert read()["items"][0]["unread_count"] == 1
    mark(seller, combined()["messages"][-1:])
    assert read()["items"][0]["unread_count"] == 0
    mine = request(client, "POST", thread, seller, status=201, json={"body": "Reply on 0"}).json()
    assert read()["items"][0]["unread_count"] == 0
    mark(seller, [mine], 404)
    mark(colleague, [mine, page["messages"][0]], 404)
    for invalid in ([], [0], [True], ["1"], [1] * 101):
        request(client, "POST", f"/organizations/{org}/inbox/read", seller, status=422,
                json={"kind": "message", "ids": invalid})
    colleague_row, = request(client, "GET", path, colleague, params={"category": "BUYERS"}).json()["items"]
    assert colleague_row["unread_count"] == 5
    mark(colleague, page["messages"])
    colleague_row, = request(client, "GET", path, colleague, params={"category": "BUYERS"}).json()["items"]
    assert colleague_row["unread_count"] == 3
    customer = rfqs[0]["buyer_organization_id"]
    purchase = f"/organizations/{customer}/buyer-inbox"
    row, = request(client, "GET", purchase, buyer, params={"category": "SUPPLIERS"}).json()["items"]
    assert row["body"] == mine["body"] and row["unread_count"] == 1
    request(client, "GET", purchase, seller, status=404)
    notice_path = f"/organizations/{org}/inbox/system"
    events = request(client, "GET", notice_path, seller).json()["items"]
    assert events[0]["id"] == system["event_id"]
    mark(seller, events[:1], kind="system")
    assert read(category="SYSTEM")["items"][0]["unread_count"] == system["unread_count"] - 1
    unseen, = request(client, "GET", path, colleague, params={"category": "SYSTEM"}).json()["items"]
    assert unseen["unread_count"] == system["unread_count"]
    assert read(category="BUYERS")["items"][0]["unread_count"] == 0
    print("PASS AC-05 merged peer timeline, per-account badges, delayed and repeated reads, isolated history and system events")


def workspace_contract(client, org, owner, seller, buyer):
    for endpoint in ("supplier-analytics", "supplier-inbox", "supplier-orders"):
        request(client, "GET", f"/organizations/{org}/{endpoint}", owner, status=403)
    account = credentials()
    request(client, "POST", "/auth/register", status=201, json={**account, "intent": "supplier"})
    other = login(client, account)
    another = request(client, "GET", "/auth/workspaces", other).json()["current"]["organization_id"]
    for endpoint in ("supplier-analytics", "supplier-inbox", "supplier-orders"):
        request(client, "GET", f"/organizations/{org}/{endpoint}", other, status=404)
        request(client, "GET", f"/organizations/{another}/{endpoint}", seller, status=404)
    assert request(client, "GET", f"/organizations/{another}/supplier-inbox", other).json()["items"] == []
    assert request(client, "GET", f"/organizations/{another}/supplier-analytics", other).json()["series"] == []
    params = {"market": "COMPUTE", "gpu_model": "H100", "service_region": "华东 · 上海",
              "physical_region": "华东 · 上海"}
    rows = request(client, "GET", "/products", buyer, params=params).json()
    assert rows and all(row["service_region"] == row["specification"]["physical_region"] == "华东 · 上海"
                        for row in rows)
    for key in ("service_region", "physical_region"):
        assert request(client, "GET", "/products", buyer, params={**params, key: "QA-nonmatching"}).json() == []
    print("PASS AC-04/05 owner in buyer workspace blocked, foreign supplier isolated, region filters preserved")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(app) as client:
        org, seller, buyer, owner, customer, _ = seed(client, credentials())
        order = quote_contract(client, org, seller, buyer)
        monitor_contract(client, org, seller, buyer, customer, order)
        analysis_contract(client, org, seller, buyer)
        inbox_contract(client, org, seller, buyer, owner)
        workspace_contract(client, org, owner, seller, buyer)


if __name__ == "__main__":
    main()
