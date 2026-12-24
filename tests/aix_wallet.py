"""Exercise settlement dates, currency isolation and private documents in a loopback wallet."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.orm import Session

from aix.db import engine
from aix.procurement import Order, Payment, Refund
from tests.aix02_authorization import request, upload
from tests.aix05_compute import confirm_contract, contract_payload, independent_credit
from tests.aix06_after_sales import confirmation, refund_confirmation, refund_request, review


def wallet_fixture(client, data):
    now = datetime.now(UTC)
    month = now.strftime("%Y-%m")
    previous = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    operator, buyer = data.operator, data.buyer

    def sale(rate, hours=10, *, pay=True):
        body = {
            "organization_id": data.customer,
            "product_id": data.plans[0]["id"],
            "requirements": "Wallet QA",
            "compute_schedule": {
                "gpu_count": 1,
                "duration_hours": hours,
                "starts_at": (now + timedelta(days=2)).isoformat(),
            },
        }
        rfq = request(client, "POST", "/rfqs", buyer, status=201, json=body).json()
        quote = request(
            client,
            "POST",
            f"/rfqs/{rfq['id']}/quotes",
            data.seller,
            status=201,
            json={"unit_price": rate, "terms": "QA wallet sale", "expires_at": (now + timedelta(hours=2)).isoformat()},
        ).json()
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        path = f"/orders/{order['id']}"
        request(client, "POST", path + "/contract", operator, json=contract_payload(client, order, operator))
        confirm_contract(client, order, buyer, data.seller)
        if pay:
            endpoint, proof = independent_credit(client, order, buyer, operator)
            request(client, "POST", endpoint, operator, json=proof)
        return order

    first = sale("2.10", 720)
    paid = sale("3.562", 700)
    pending = sale("9.00", pay=False)
    older = sale("6.50")
    # Distribute the synthetic payment events over two periods, keeping their amounts unchanged.
    with Session(engine()) as db, db.begin():
        for record, day in (
            (first, now.replace(day=max(1, now.day // 3))),
            (paid, now.replace(day=max(1, 2 * now.day // 3))),
            (older, previous - timedelta(days=4)),
        ):
            db.get(Order, record["id"]).created_at = day - timedelta(minutes=30)
            payment = db.get(Payment, record["id"])
            payment.verified_at = payment.bank_credited_at = day

    endpoint = f"/organizations/{data.customer}/wallet"

    def report(period=month, currency="USD", **extra):
        return request(client, "GET", endpoint, buyer, params={"month": period, "currency": currency, **extra}).json()

    for order, value, received in ((paid, "96.00", datetime.now(UTC)), (older, "20.00", previous)):
        path = refund_request(client, order, buyer, value)
        review(client, path, operator)
        if order == paid:
            assert report()["refunded"] == "0.00"
        proof = upload(client, f"/orders/{order['id']}", "REFUND", operator)
        form = confirmation(str(uuid4()), proof, value, "USD")
        undated = {key: value for key, value in form.items() if key != "received_at"}
        refund_confirmation(client, path, operator, undated, status=422)
        for invalid in (now + timedelta(days=1), previous - timedelta(days=10)):
            refund_confirmation(client, path, operator, {**form, "received_at": invalid.isoformat()}, status=422)
        form["received_at"] = received.isoformat()
        done = refund_confirmation(client, path, operator, form)
        assert datetime.fromisoformat(done["received_at"]) == received
        assert refund_confirmation(client, path, operator, form) == done
        refund_confirmation(client, path, operator, {**form, "received_at": now.isoformat()}, status=409)

    result = report()
    assert [result[k] for k in ("paid", "refunded", "net", "pending")] == [
        "4130.40",
        "96.00",
        "4034.40",
        "90.00",
    ], result
    assert result["composition"] == {"COMPUTE": "3909.40", "TOKEN_API": "125.00"}
    assert result["trend"][-1]["net"] == result["net"]
    if now.day >= 3:
        assert [row["net"] for row in result["trend"]] == ["1512.00", "4005.40", "4034.40"]
    assert result["total"] == 5
    for i, item in enumerate(result["items"]):
        assert report(limit=1, offset=i)["items"] == [item]
        if item["order_id"] == pending["id"]:
            assert not item["document"] and item["kind"] == "PENDING"
        else:
            doc = item["document"]
            assert doc["kind"] == ("REFUND" if item["kind"] == "REFUNDED" else "PAYMENT")
            request(client, "GET", f"/orders/{item['order_id']}/attachments/{doc['id']}", buyer)
    original = request(client, "GET", "/billing/statements", buyer).json()
    cny = sum(Decimal(row["verified_paid"]) for row in original if row["currency"] == "CNY")
    assert cny == Decimal("21440.00") + Decimal("1680.00")
    assert Decimal(report(currency="CNY")["paid"]) == cny
    data.previous = previous.strftime("%Y-%m")
    assert report(data.previous)["net"] == "45.00"
    request(client, "GET", endpoint, data.seller, status=404)
    request(client, "GET", endpoint.replace(data.customer, data.org), buyer, status=404)
    request(client, "GET", endpoint, buyer, params={"currency": "EUR"}, status=422)
    request(client, "GET", endpoint, buyer, params={"month": "0000-01"}, status=422)
    data.pending, data.older = pending, older
    print("PASS Wallet 4130.40 - 96 = 4034.40 USD, excluded pending, CNY, previous-month refund, paging and documents")


def wallet_edges(client, data):
    # Check an unmatched buyer receipt, then a second refund against a prior-period payment.
    now = datetime.now(UTC)
    endpoint = f"/organizations/{data.customer}/wallet"

    def report(period):
        return request(client, "GET", endpoint, data.buyer, params={"month": period}).json()

    period = now.strftime("%Y-%m")
    independent_credit(client, data.pending, data.buyer, data.operator)
    summary = report(period)
    assert (summary["pending"], summary["verifying"], summary["net"]) == ("0.00", "90.00", "4034.40")
    (row,) = (item for item in summary["items"] if item["kind"] == "VERIFYING")
    assert row["document"]["kind"] == "PAYMENT"

    path = refund_request(client, data.older, data.buyer, "7.25")
    review(client, path, data.operator)
    order_id = data.older["id"]
    proof = upload(client, f"/orders/{order_id}", "REFUND", data.operator)
    form = confirmation(str(uuid4()), proof, "7.25", "USD")
    refund = refund_confirmation(client, path, data.operator, form)
    result = report(period)
    assert result["net"] == "4027.15" and result["paid"] == "4130.40" and result["refunded"] == "103.25"
    assert report(data.previous)["net"] == "45.00"

    # Only this synthetic order is backdated to exercise negative months and an old duplicate confirmation.
    previous = now.replace(day=1) - timedelta(days=1)
    earlier = previous.replace(day=1) - timedelta(days=1)
    with Session(engine()) as db, db.begin():
        db.get(Order, order_id).created_at = earlier - timedelta(days=2)
        payment = db.get(Payment, order_id)
        payment.bank_credited_at = payment.verified_at = earlier
        db.get(Refund, refund["id"]).received_at = None
    legacy = {key: value for key, value in form.items() if key != "received_at"}
    assert refund_confirmation(client, path, data.operator, legacy)["id"] == refund["id"]
    assert report(earlier.strftime("%Y-%m"))["net"] == "65.00"
    assert report(data.previous)["net"] == "-20.00"
    current = report(period)
    assert current["net"] == "4034.40" and current["refunded"] == "96.00"
    assert current["by_confirmation"] == "7.25" and current["trend"][-1]["net"] == current["net"]
    assert current["composition"] == {"COMPUTE": "3909.40", "TOKEN_API": "125.00"}
    (undated,) = (row for row in current["items"] if row["by_confirmation"])
    assert undated["document"]["kind"] == "REFUND" and undated["order_id"] == order_id
    print("PASS verification, cross-month and multiple refunds, negative period, undated refund separate and retry")
