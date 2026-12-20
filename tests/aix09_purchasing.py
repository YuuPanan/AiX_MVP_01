"""Check original-currency purchasing reports against an isolated PostgreSQL cluster."""

from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.procurement import Order
from tests.aix02_authorization import (
    create_company, credentials, funded_order, issue_quote, login, request, rfq_body,
)
from tests.aix02_permissions import invite, register, select_workspace
from tests.aix03_trade import product, upload
from tests.aix06_after_sales import confirmation, paid_compute, refund_confirmation, refund_request, review
from tests.scratch import verify_scratch


def report_path(organization):
    return f"/organizations/{organization}/procurement"


def currency_rows(report):
    return {row["currency"]: row for row in report["currencies"]}


def check_access(client, company, buyer, other_company, outsider, seller_company, seller, month):
    path = report_path(company)
    for org, token in ((company, outsider), (other_company, buyer)):
        outside = report_path(org)
        request(client, "GET", outside, token, status=404)
        request(client, "GET", outside + ".csv", token, status=404)
        request(client, "PATCH", outside + "/budgets", token, status=404,
                json={"month": month, "currency": "USD", "amount": "9"})
    request(client, "GET", report_path(seller_company), seller, status=403)
    select_workspace(client, seller, seller_company, "buyer")
    assert request(client, "GET", report_path(seller_company), seller).json()["history"] == []
    select_workspace(client, seller, seller_company, "supplier")
    unique = uuid4().hex
    finance_user, finance = register(client, "finance-aix09", unique)
    purchaser, read_only = register(client, "buyer-aix09", unique)
    invite(client, buyer, company, finance_user, finance, "FINANCE")
    invite(client, buyer, company, purchaser, read_only, "BUYER")
    request(client, "GET", path, read_only)
    request(client, "GET", path + ".csv", read_only)
    request(client, "PATCH", path + "/budgets", read_only, status=403,
            json={"month": month, "currency": "USD", "amount": "9"})
    request(client, "PATCH", path + "/budgets", finance,
            json={"month": month, "currency": "USD", "amount": "15"})
    assert currency_rows(request(client, "GET", path, finance).json())["USD"]["budget"] == "15.00"
    request(client, "DELETE", f"/organizations/{company}/members/{finance_user['id']}", buyer, status=204)
    request(client, "GET", path, finance, status=404)
    request(client, "GET", path + ".csv", finance, status=404)
    request(client, "PATCH", path + "/budgets", finance, status=404,
            json={"month": month, "currency": "USD", "amount": "99"})
    print("PASS tenant and role isolation: cross-org report/export/write 404; supplier sales excluded; "
          "BUYER write 403; revoked FINANCE session denied")


def check_reporting(client, company, buyer, token_order, compute, older, month, last_month, operator):
    path = report_path(company)
    budget = {"month": month, "currency": "CNY", "amount": "20.00"}
    request(client, "PATCH", path + "/budgets", buyer, json={**budget, "amount": "18.00"})
    request(client, "PATCH", path + "/budgets", buyer, json=budget)
    for overrides in ({"amount": "-1"}, {"amount": "1.001"}, {"currency": "EUR"}, {"month": "0000-12"},
                      {"month": "2026-13"}):
        request(client, "PATCH", path + "/budgets", buyer, status=422, json={**budget, **overrides})
    approved = refund_request(client, compute, buyer, "3.25")
    assert review(client, approved, operator)["state"] == "APPROVED"
    report = request(client, "GET", path, buyer).json()
    assert currency_rows(report)["CNY"]["verified_refunded"] == "0.00"
    evidence = upload(client, f"/orders/{compute['id']}", "REFUND", operator)
    payment = confirmation(str(uuid4()), evidence, "3.25", "CNY")
    assert refund_confirmation(client, approved, operator, payment)["state"] == "PROCESSED"
    report = request(client, "GET", path, buyer, params={"month": month}).json()
    rows = currency_rows(report)
    assert set(rows) == {"USD", "CNY"}
    assert [(rows[code]["order_count"], rows[code]["ordered_amount"], rows[code]["net_spent"],
             rows[code]["remaining_budget"]) for code in ("USD", "CNY")] == [
        (1, "10.00", "10.00", "5.00"), (1, "10.00", "6.75", "13.25"),
    ]
    assert {(row["supplier_id"], row["currency"], row["net_spent"]) for row in report["suppliers"]} == {
        (token_order["supplier_id"], "USD", "10.00"), (compute["supplier_id"], "CNY", "6.75"),
    }
    print(f"PASS original-currency budget and supplier buckets: USD 15.00−10.00→5.00; "
          f"CNY 20.00−(10.00−3.25)→13.25; verified refund order {compute['id']}")

    assert {row["order_id"] for row in report["history"]} == {token_order["id"], compute["id"]}
    first = request(client, "GET", path, buyer, params={"month": month, "limit": 1}).json()
    second = request(client, "GET", path, buyer, params={"month": month, "limit": 1, "offset": 1}).json()
    assert first["history"] + second["history"] == report["history"]
    assert first["next_offset"] == 1 and second["next_offset"] is None
    assert first["currencies"] == second["currencies"] == report["currencies"]
    earlier = request(client, "GET", path, buyer, params={"month": last_month}).json()
    assert [row["order_id"] for row in earlier["history"]] == [older["id"]]
    assert earlier["currencies"][0]["budget"] is None
    observed = {row["order_id"]: row for row in report["history"]}
    assert observed[compute["id"]]["unit"] == "GPU_HOUR"
    assert Decimal(observed[compute["id"]]["unit_price"]) == Decimal("5.00")
    assert Decimal(observed[token_order["id"]]["quantity"]) == Decimal("2")
    assert observed[compute["id"]]["supplier_name"] == "=1+1"
    print(f"PASS historic booked unit price CNY 5.00/GPU_HOUR (catalog CNY 7.25), "
          f"snapshot name retained after rename, deterministic pages and UTC month boundary {last_month}→{month}")

    response = request(client, "GET", path + ".csv", buyer, params={"month": month})
    assert response.headers["content-disposition"] == f'attachment; filename="aix-procurement-{month}.csv"'
    csv_rows = list(DictReader(StringIO(response.text)))
    assert [row["order_id"] for row in csv_rows] == [row["order_id"] for row in report["history"]]
    assert len(csv_rows) == 2 and {row["currency"] for row in csv_rows} == {"USD", "CNY"}
    for exported in csv_rows:
        row = observed[exported["order_id"]]
        assert all(exported[field] == row[field] for field in (
            "currency", "order_state", "unit_price", "amount", "verified_paid", "verified_refunded", "pending_verification",
        ))
        assert exported["supplier_name"] == "'=1+1"
        bill = request(client, "GET", f"/orders/{row['order_id']}", buyer).json()["statement"]
        assert set(bill) <= set(exported) and all(exported[key] == value for key, value in bill.items())
    print("PASS unified CSV includes both paginated currencies, matches detail and report, neutralizes formula text")

    unused_month = "2035-01" if month != "2035-01" else "2036-01"
    request(client, "PATCH", path + "/budgets", buyer,
            json={"month": unused_month, "currency": "CNY", "amount": "0.00"})
    empty = request(client, "GET", path, buyer, params={"month": unused_month}).json()
    assert empty["currencies"][0]["remaining_budget"] == "0.00"
    assert empty["currencies"][0]["order_count"] == 0 and not empty["history"] and not empty["suppliers"]
    print("PASS zero budget visible in empty month and validation rejects negative, overprecision, invalid month and currency")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    with patch.object(httpx.HTTPTransport, "handle_request", side_effect=AssertionError("External traffic is disabled")):
        with TestClient(app) as client:
            operator = login(client, account)
            company, buyer = create_company(client, operator, "AIX-09 procurement owner")
            other_company, outsider = create_company(client, operator, "AIX-09 other buyer")
            seller_company, seller = create_company(client, operator, "=1+1")
            token = product(client, seller_company, seller, operator, "TOKEN_API")
            sku = product(client, seller_company, seller, operator, "COMPUTE")
            offer = issue_quote(client, rfq_body(company, token["id"]), buyer, seller)
            path, _, _ = funded_order(client, offer, company, seller_company, buyer, seller, operator)
            token_order = request(client, "GET", path, buyer).json()
            compute = paid_compute(client, sku["id"], company, buyer, seller, operator,
                                   datetime.now(UTC) + timedelta(hours=2))
            for organization, actor in ((other_company, outsider), (company, buyer)):
                quote = issue_quote(client, rfq_body(organization, token["id"]), actor, seller)
                older = request(client, "POST", f"/quotes/{quote['id']}/accept", actor).json()
            start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            previous = start - timedelta(seconds=1)
            with Session(engine()) as db, db.begin():
                db.get(Order, older["id"]).created_at = previous
            request(client, "PATCH", f"/organizations/{seller_company}", seller, json={"name": "Renamed live seller"})
            month = start.strftime("%Y-%m")
            check_access(client, company, buyer, other_company, outsider, seller_company, seller, month)
            check_reporting(client, company, buyer, token_order, compute, older, month, previous.strftime("%Y-%m"), operator)
    print("AIX-09 purchasing regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
