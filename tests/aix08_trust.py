"""Check public Trust and supplier event traces in isolated PostgreSQL."""

from datetime import UTC, datetime, timedelta
from os import environ
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import authorize, create_company, credentials, funded_order, issue_quote, login, request
from tests.aix03_trade import product
from tests.aix04_gateway import MockUpstream, chat
from tests.aix05_compute import reservation, verify_post_credit_capacity_loss
from tests.aix06_after_sales import delivery, open_gpu, paid_compute
from tests.scratch import verify_scratch


def read_trust(client, sku):
    result = request(client, "GET", f"/products/{sku['id']}/trust").json()
    frame = result["window"]
    assert frame["days"] == 30 and (
        datetime.fromisoformat(frame["end"]) - datetime.fromisoformat(frame["start"])
    ) == timedelta(days=30)
    assert all(set(row) == {"kind", "status", "reviewed_at", "valid_until"} for row in result["evidence"])
    assert all(metric["definition"] for metric in result["metrics"])
    return result, {metric["key"]: metric for metric in result["metrics"]}


def empty_trust(client, sku, kind):
    result, metrics = read_trust(client, sku)
    assert result["status"] == "Insufficient Data" and result["sample_count"] == 0 and result["updated_at"] is None
    assert all(row["value"] is None and row["sample_count"] == 0 for row in metrics.values())
    assert any(row["kind"] == kind and row["status"] == "ACTIVE" for row in result["evidence"])


def check_calls(client, sku, buyer_company, buyer, seller_company, seller, operator, upstream):
    order_quote = issue_quote(client, {
        "organization_id": buyer_company, "product_id": sku["id"], "quantity": "6",
        "requirements": "Synthetic trust observations",
    }, buyer, seller)
    path, _, _ = funded_order(client, order_quote, buyer_company, seller_company, buyer, seller, operator)
    order = request(client, "GET", path, buyer).json()
    key = str(uuid4())
    upstream.responses.append(("ok", f"synthetic-trust-{uuid4()}"))
    chat(client, order, buyer, key)
    chat(client, order, buyer, key, status=409)
    timeout_request = None
    for mode in ("timeout", "wrong-model", "wrong-model"):
        key = str(uuid4())
        upstream.responses.append((mode, f"synthetic-trust-{uuid4()}"))
        failed = chat(client, order, buyer, key, status=504 if mode == "timeout" else 502)
        usage_id = failed.headers["X-AIX-Usage-ID"]
        payload = {"outcome": "NO_CHARGE", "evidence_ref": "Synthetic provider statement"}
        if mode == "timeout":
            timeout_request = failed.headers["X-Request-ID"]
        else:
            payload.update(outcome="RECORDED", provider_request_id=f"synthetic-settled-{uuid4()}",
                           provider_model=environ["AIX_TOKEN_PROVIDER_MODEL"],
                           usage={"prompt_tokens": 1, "completion_tokens": 1})
        request(client, "POST", f"/admin/token/usage/{usage_id}/reconciliation", operator, json=payload)
        chat(client, order, buyer, key, status=409)
    report, metrics = read_trust(client, sku)
    assert report["status"] == "Observed" and report["sample_count"] == 4 and report["updated_at"]
    assert len(upstream.calls) == 4 and report["sample_unit"] == "gateway_attempt"
    assert [metrics[f"token_{key}"]["value"] for key in ("attempts", "successes", "errors", "timeouts", "unknown")] == [
        4, 1, 2, 1, 0,
    ]
    assert metrics["token_success_rate"]["value"] == 25.0 and metrics["token_success_rate"]["sample_count"] == 4
    p95 = metrics["token_success_p95_ms"]
    assert p95["sample_count"] == 1 and p95["value"] >= 0
    print(f"PASS Token {order['id']}: 4 unique attempts, 1 success, 2 errors, 1 timeout after reconciliation; p95 n=1")
    return timeout_request


def check_event_trace(client, timeout_request, supplier_org, seller, buyer_org, buyer):
    feed = f"/organizations/{supplier_org}/supplier-notifications"
    items = request(client, "GET", feed, seller, params={"category": "SYSTEM"}).json()["items"]
    event, = [item for item in items if item["request_id"] == timeout_request]
    assert event["action"] == "TOKEN_CALL_REVIEW_REQUIRED" and event["event_kind"] == "TIMEOUT"
    assert request(client, "GET", f"{feed}/{event['id']}", seller).json() == event
    foreign = request(client, "GET", f"{feed}/{event['id']}", buyer, status=404)
    assert foreign.headers["X-AIX-Error-Code"] == "error.organization_access"
    denied = request(client, "GET", f"/organizations/{buyer_org}/supplier-notifications/{event['id']}", buyer, status=403)
    assert denied.headers["X-AIX-Error-Code"] == "error.forbidden_role"
    first = request(client, "GET", feed, seller, params={"category": "SYSTEM", "limit": 1}).json()
    second = request(client, "GET", feed, seller, params={
        "category": "SYSTEM", "limit": 1, "before_id": first["next_before_id"],
    }).json()
    assert first["items"][0]["id"] > second["items"][0]["id"]
    print(f"PASS trace {event['id']}: matches request {timeout_request}, organization and role denials, stable pagination")


def check_compute(client, sku, buyer_company, buyer, seller, operator):
    starts = datetime.now(UTC) + timedelta(hours=1)
    order = paid_compute(client, sku["id"], buyer_company, buyer, seller, operator, starts)
    verify_post_credit_capacity_loss(client, order, buyer, operator, reservation(client, order, buyer))
    provision, handover = open_gpu(client, order, buyer, seller, operator)
    path = f"/orders/{order['id']}"
    delivery(client, path, seller, handover)
    request(client, "POST", f"{path}/acceptance", buyer, json={"note": "Synthetic GPU acceptance"})
    request(client, "POST", f"{path}/complete", operator)
    observed_at = datetime.fromisoformat(provision["starts_at"]) + timedelta(minutes=5)
    with patch("aix.fulfillment.utcnow", return_value=observed_at + timedelta(minutes=1)):
        for kind in ("OUTAGE", "OUTAGE", "SLA_BREACH", "RECOVERY"):
            request(client, "POST", f"/compute{path}/sla-events", seller, status=201, json={
                "kind": kind, "occurred_at": observed_at.isoformat(), "evidence_ref": handover["reference"],
                "notes": "Synthetic maintenance observation",
            })
    with patch("aix.trust.utcnow", return_value=observed_at + timedelta(minutes=2)):
        report, metrics = read_trust(client, sku)
    assert report["status"] == "Observed" and report["sample_count"] == 6 and report["updated_at"]
    assert {row["kind"] for row in report["evidence"]} >= {"GPU_POOL_OWNERSHIP", "GPU_POOL_BENCHMARK"}
    assert [metrics[f"compute_{key}"]["value"] for key in (
        "opening_orders", "opened_orders", "accepted_orders", "outages", "sla_breaches", "recoveries",
    )] == [1, 1, 1, 2, 1, 1]
    assert metrics["compute_opening_rate"]["value"] == 100.0 and metrics["compute_opening_rate"]["sample_count"] == 1
    assert metrics["compute_outages"]["sample_count"] == 4 and metrics["compute_capacity_reviews"]["value"] == 1
    print(f"PASS Compute {order['id']}: opening and acceptance, 1 capacity review, 2 outages, 1 breach and 1 recovery")


def check_window_and_version(client, sku, seller, operator):
    with patch("aix.trust.utcnow", return_value=datetime.now(UTC) + timedelta(days=31)):
        report, _ = read_trust(client, sku)
    assert report["status"] == "Insufficient Data" and report["sample_count"] == 0
    supplier_id = sku["supplier_id"]
    path = f"/suppliers/{supplier_id}/evidences"
    original, = request(client, "GET", path, seller).json()
    replacement = authorize(client, supplier_id, seller, operator)
    revised = request(client, "POST", f"/products/{sku['id']}/publish", operator,
                      json={"evidence_id": replacement}).json()
    assert revised["version"] == 2
    revoke = f"/admin{path}"
    request(client, "POST", f"{revoke}/{original['id']}/revoke", operator, json={"reason": "Synthetic retirement"})
    empty_trust(client, revised, "TOKEN_AUTHORIZATION")
    report, _ = read_trust(client, sku)
    assert {row["status"] for row in report["evidence"]} == {"ACTIVE", "REVOKED"}
    request(client, "POST", f"{revoke}/{replacement}/revoke", operator, json={"reason": "Synthetic withdrawal"})
    request(client, "GET", f"/products/{sku['id']}/trust", status=404)
    print("PASS older samples age out and stay with the original version; revoked evidence is redacted, unavailable product returns 404")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    assert httpx.URL(environ["AIX_TOKEN_PROVIDER_URL"]).host.endswith(".invalid")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    upstream = MockUpstream()
    transport = httpx.MockTransport(upstream.reply)
    with (patch.dict(environ),
          patch.object(httpx.HTTPTransport, "handle_request", autospec=True,
                       side_effect=lambda _transport, req: transport.handle_request(req)),
          TestClient(app) as client):
        operator = login(client, account)
        buyer_org, buyer = create_company(client, operator, "AIX-08 synthetic trust buyer")
        supplier_org, seller = create_company(client, operator, "AIX-08 synthetic trust supplier")
        token = product(client, supplier_org, seller, operator, "TOKEN_API")
        compute = product(client, supplier_org, seller, operator, "COMPUTE")
        empty_trust(client, token, "TOKEN_AUTHORIZATION")
        empty_trust(client, compute, "COMPUTE_RIGHTS")
        print("PASS both markets show Insufficient Data and omit private evidence fields before observations")
        environ["AIX_TOKEN_PRODUCT_ID"] = token["id"]
        timeout_request = check_calls(client, token, buyer_org, buyer, supplier_org, seller, operator, upstream)
        check_event_trace(client, timeout_request, supplier_org, seller, buyer_org, buyer)
        check_compute(client, compute, buyer_org, buyer, seller, operator)
        check_window_and_version(client, token, seller, operator)
    print("AIX-08 Trust and event trace regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
