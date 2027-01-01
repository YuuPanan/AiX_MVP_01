"""Prove per-market pauses, global precedence and single-market startup on isolated PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from os import environ
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import create_app
from tests.aix02_authorization import create_company, credentials, funded_order, issue_quote, login, request, rfq_body
from tests.aix03_trade import product
from tests.aix04_gateway import chat
from tests.aix05_compute import assert_shortage, create_order, scheduled_quote
from tests.aix07_pause import change_pause
from tests.scratch import verify_scratch


PATH = "/admin/intake/markets"


def set_market(client, auth, market, paused, at, *, status=200):
    return request(client, "PATCH", f"{PATH}/{market}", auth, status=status, json={
        "paused": paused, "reason": "Local drill", "expected_updated_at": at,
    })


def markets(client, auth):
    return {item["market"]: item for item in request(client, "GET", PATH, auth).json()}


def single_market(auth, buyer, seller, company, gpu, token):
    with patch.dict(environ, AIX_MARKET_MODE="compute"):
        for name in tuple(environ):
            if name.startswith("AIX_TOKEN_"):
                del environ[name]
        with TestClient(create_app()) as client:
            rows = markets(client, auth)
            assert not rows["TOKEN_API"]["enabled"] and rows["TOKEN_API"]["effective_paused"]
            assert rows["COMPUTE"]["enabled"] and not rows["COMPUTE"]["effective_paused"]
            request(client, "POST", "/rfqs", buyer, status=409, json=token)
            assert create_order(client, gpu, company, buyer, seller, datetime.now(UTC) + timedelta(hours=8))
            set_market(client, auth, "TOKEN_API", False, rows["TOKEN_API"]["updated_at"], status=409)
    with patch.dict(environ, AIX_MARKET_MODE="token_api"), TestClient(create_app()) as client:
        assert markets(client, auth)["COMPUTE"]["effective_paused"]
        request(client, "POST", "/rfqs", buyer, status=201, json=token)
        request(client, "POST", "/rfqs", buyer, status=409, json=rfq_body(company, gpu))
    with patch.dict(environ, AIX_MARKET_MODE="typo"):
        try:
            with TestClient(create_app()):
                raise AssertionError("Unknown deployment mode was accepted")
        except RuntimeError as exc:
            assert "AIX_MARKET_MODE" in str(exc)
    print("PASS Compute alone needs no token secret, API alone excludes Compute, unknown modes stop startup")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    account = credentials()
    with Session(engine()) as db:
        operator_id = create_operator(db, **account).id
        db.commit()
    with patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("External upstream forbidden")), \
            TestClient(create_app()) as client:
        ops = login(client, account)
        rows = markets(client, ops)
        assert set(rows) == {"TOKEN_API", "COMPUTE"} and all(not x["effective_paused"] for x in rows.values())
        company, buyer = create_company(client, ops, "Local intake buyer")
        provider, seller = create_company(client, ops, "Local intake supplier")
        api, gpu = [product(client, provider, seller, ops, market)["id"] for market in ("TOKEN_API", "COMPUTE")]
        environ["AIX_TOKEN_PRODUCT_ID"] = api
        token = rfq_body(company, api)
        api_quote = issue_quote(client, token, buyer, seller)
        path, _, _ = funded_order(client, api_quote, company, provider, buyer, seller, ops)
        active = request(client, "GET", path, buyer).json()
        quote = issue_quote(client, token, buyer, seller)
        request(client, "GET", PATH, buyer, status=403)
        set_market(client, seller, "TOKEN_API", True, None, status=403)
        set_market(client, ops, "OTHER", True, None, status=422)
        request(client, "PATCH", f"{PATH}/TOKEN_API", ops, status=422, json={"paused": True, "reason": " "})
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: client.patch(f"/api/v1{PATH}/TOKEN_API", headers=ops, json={
                "paused": True, "reason": "Local drill", "expected_updated_at": None,
            }), range(2)))
        assert sorted(r.status_code for r in replies) == [200, 409]
        change = next(r for r in replies if r.status_code == 200)
        setting = change.json()
        assert setting["effective_paused"] and setting["reason"] == "Local drill"
        with TestClient(create_app()) as restarted:
            stored = markets(restarted, ops)["TOKEN_API"]
            assert stored == setting, (stored, setting)
        blocked = request(client, "GET", f"/products/{api}", buyer)
        assert blocked.json()["eligibility"]["code"] == "market_paused" and "Local drill" not in blocked.text
        assert not blocked.json()["eligibility"]["can_inquire"]
        assert request(client, "GET", path, buyer).json()["contract"]["payment_instructions"] is None
        assert request(client, "POST", "/rfqs", buyer, status=409, json=token).headers["X-AIX-Error-Code"] == "error.market_paused"
        request(client, "POST", f"/rfqs/{quote['rfq_id']}/quotes", seller, status=409, json={
            "unit_price": "5.00", "terms": "Local drill", "expires_at": quote["expires_at"],
        })
        request(client, "POST", f"/quotes/{quote['id']}/accept", buyer, status=409)
        assert request(client, "POST", f"/quotes/{api_quote['id']}/accept", buyer).json()["id"] == active["id"]
        chat(client, active, buyer, str(uuid4()), status=409)
        # The fixture's resource rights expire in 24 hours. Only the covered window can trade.
        outside = scheduled_quote(client, gpu, company, buyer, seller, datetime.now(UTC) + timedelta(days=1))
        assert_shortage(client, outside, buyer, seller, 0)
        assert create_order(client, gpu, company, buyer, seller, datetime.now(UTC) + timedelta(hours=8))
        print("PASS parallel toggle has one winner, persisted block on API only, retries and GPU acceptance preserved")
        change_pause(client, "/admin/intake", ops, True)
        assert all(x["effective_paused"] for x in markets(client, ops).values())
        gpu_hold = set_market(client, ops, "COMPUTE", True, None).json()
        assert set_market(client, ops, "TOKEN_API", False, setting["updated_at"]).json()["effective_paused"]
        change_pause(client, "/admin/intake", ops, False)
        request(client, "POST", f"/quotes/{quote['id']}/accept", buyer)
        request(client, "POST", "/rfqs", buyer, status=409, json=rfq_body(company, gpu))
        set_market(client, ops, "COMPUTE", False, None, status=409)
        set_market(client, ops, "COMPUTE", False, gpu_hold["updated_at"])
        with Session(engine()) as db:
            event = db.scalar(select(AuditLog).where(AuditLog.request_id == change.headers["X-Request-ID"]))
            assert event.actor_id == operator_id and event.entity_id == "TOKEN_API" and event.details["reason"] == "Local drill"
        print("PASS nested pauses survive global resume, audit ties market and reason to actor and request")
        single_market(ops, buyer, seller, company, gpu, token)


if __name__ == "__main__":
    main()
