"""Exercise live downstream HTTP and synthetic upstream SSE against isolated PostgreSQL."""

import asyncio
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import json
from os import environ
from socket import socket
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
import uvicorn

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.settings import WEB_LOOP
from aix.token import USAGE_ID_HEADER, Usage
from tests.aix02_authorization import create_company, credentials, funded_order, issue_quote, login, request
from tests.aix03_trade import mock_provider, product, verify_statement
from tests.scratch import LOCAL_WEB_LIMITS, verify_scratch


class SyntheticSSE(httpx.AsyncByteStream):
    def __init__(self, upstream, mode, response_id):
        self.upstream = upstream
        self.mode = mode
        self.response_id = response_id

    def frame(self, choices, usage=None):
        body = {"id": self.response_id, "model": environ["AIX_TOKEN_PROVIDER_MODEL"],
                "object": "chat.completion.chunk", "choices": choices, "usage": usage}
        return ("data: " + json.dumps(body, ensure_ascii=False) + "\r\n\r\n").encode("utf-8")

    async def __aiter__(self):
        yield self.frame([{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}])
        if self.mode == "success":
            await asyncio.sleep(0.10)
        first = self.frame([{"index": 0, "delta": {"content": "前段"}, "finish_reason": None}])
        split = first.index("前".encode("utf-8")) + 1
        yield first[:split]
        yield first[split:]
        if self.mode in {"success", "disconnect"}:
            while not self.upstream.release.is_set():
                await asyncio.sleep(0.02)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("Synthetic read timeout")
        if self.mode == "success":
            await asyncio.sleep(0.06)
        yield self.frame([{"index": 0, "delta": {"content": "后段"}, "finish_reason": None}])
        yield self.frame([{"index": 0, "delta": {}, "finish_reason": "stop"}])
        if self.mode != "no-usage":
            yield self.frame([], {"prompt_tokens": 10, "completion_tokens": 5,
                                  "total_tokens": 99 if self.mode == "invalid-usage" else 15})
        if self.mode != "no-done":
            yield b"data: [DONE]\r\n\r\n"

    async def aclose(self):
        if self.mode == "disconnect":
            self.upstream.disconnected.set()
        if self.mode == "terminal-close":
            self.upstream.terminal_closing.set()
            while not self.upstream.terminal_release.is_set():
                await asyncio.sleep(0.02)


class SyntheticUpstream:
    def __init__(self):
        self.calls = Counter()
        self.release = Event()
        self.disconnected = Event()
        self.terminal_closing = Event()
        self.terminal_release = Event()
        self.success_id = f"aix10-synthetic-{uuid4()}"

    async def send(self, req):
        assert str(req.url) == environ["AIX_TOKEN_PROVIDER_URL"]
        assert req.method == "POST" and req.headers["Authorization"] == f"Bearer {environ['AIX_TOKEN_PROVIDER_KEY']}"
        body = json.loads(req.content)
        assert body["model"] == environ["AIX_TOKEN_PROVIDER_MODEL"]
        assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
        mode = body["messages"][-1]["content"]
        assert mode in {"success", "disconnect", "timeout", "invalid-usage", "no-done", "no-usage", "duplicate",
                        "terminal-close"}
        self.calls[mode] += 1
        if mode == "success":
            await asyncio.sleep(0.06)
        response_id = self.success_id if mode in {"success", "duplicate"} else f"aix10-{mode}-{uuid4()}"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=SyntheticSSE(self, mode, response_id))


@contextmanager
def local_web():
    with socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on",
                                           access_log=False, proxy_headers=False, loop=WEB_LOOP))
    worker = Thread(target=server.run, daemon=True)
    worker.start()
    try:
        deadline = monotonic() + 15
        while worker.is_alive() and not server.started and monotonic() < deadline:
            sleep(0.05)
        assert server.started, "Isolated Web service did not start"
        with httpx.Client(base_url=base, trust_env=False, timeout=12, limits=httpx.Limits(**LOCAL_WEB_LIMITS)) as client:
            assert client.get("/readyz").status_code == 200
            yield client
    finally:
        server.should_exit = True
        worker.join(timeout=10)
        assert not worker.is_alive(), "Isolated Web service did not stop"


def parameters(order, buyer, mode, key, *, stream=True):
    route = f"/model-gateway/{order['snapshot']['specification']['model']}/chat/completions"
    headers = {**buyer, "Idempotency-Key": key}
    body = {"order_id": order["id"], "stream": stream, "max_output_tokens": 32,
            "messages": [{"role": "user", "content": mode}]}
    return f"/api/v1{route}", {"headers": headers, "json": body}


def events(response):
    kind, data = None, []
    for line in response.iter_lines():
        if not line:
            if kind and data:
                yield kind, json.loads("\n".join(data))
            kind, data = None, []
        elif line.startswith("event:"):
            kind = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))


def usage_row(client, order, buyer, usage_id):
    rows = request(client, "GET", "/usage/records", buyer,
                   params={"order_id": order["id"], "usage_id": usage_id}).json()
    row, = rows
    return row


def expect_usage_event(actual, stored):
    for field, value in stored.items():
        if field in {"created_at", "settled_at"} and value is not None:
            assert datetime.fromisoformat(actual[field]) == datetime.fromisoformat(value)
        elif field == "amount" and value is not None:
            assert Decimal(actual[field]) == Decimal(value)
        else:
            assert actual[field] == value, field


def ledger(client, order, buyer):
    return request(client, "GET", "/usage/summary", buyer, params={"order_id": order["id"]}).json()


def expect_repeat(client, order, buyer, mode, key, usage_id, *, stream=True):
    route, arguments = parameters(order, buyer, mode, key, stream=stream)
    response = client.post(route, **arguments)
    assert response.status_code == 409 and response.headers[USAGE_ID_HEADER] == usage_id, response.text


def check_success(client, order, buyer, upstream):
    key = str(uuid4())
    route, arguments = parameters(order, buyer, "success", key)
    with client.stream("POST", route, **arguments) as response:
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        usage_id = response.headers[USAGE_ID_HEADER]
        stream = events(response)
        assert next(stream) == ("delta", {"content": "前段"})
        try:
            row = usage_row(client, order, buyer, usage_id)
            assert row["status"] == "PENDING" and row["amount"] is None
            assert ledger(client, order, buyer)["billable_units"] == 0
            expect_repeat(client, order, buyer, "success", key, usage_id)
            _, other = parameters(order, buyer, "success", str(uuid4()))
            pending = client.post(route, **other)
            assert pending.status_code == 409 and "pending" in pending.json()["detail"]
        finally:
            upstream.release.set()
        assert next(stream) == ("delta", {"content": "后段"})
        kind, terminal = next(stream)
        assert kind == "done" and terminal["finish_reason"] == "stop"
        assert list(stream) == []

    row = usage_row(client, order, buyer, usage_id)
    expect_usage_event(terminal["usage"], row)
    assert row["streamed"] and row["status"] == "RECORDED"
    assert row["provider_request_id"] == upstream.success_id
    assert (row["input_tokens"], row["output_tokens"], row["billable_units"], Decimal(row["amount"])) == (10, 5, 1, 5)
    headers, content, total = (row["upstream_headers_ms"], row["first_content_ms"], row["elapsed_ms"])
    assert headers >= 40 and content - headers >= 70 and total - content >= 40, row
    expect_repeat(client, order, buyer, "success", key, usage_id, stream=False)
    assert upstream.calls["success"] == 1
    print(f"PASS live SSE {usage_id}: incremental UTF-8 and early PENDING, one accepted call, "
          f"headers {headers}ms / first text {content}ms / terminal {total}ms, USD {row['amount']} recorded once")
    return row


def reconcile(client, operator, usage_id, *, status=200, **body):
    return request(client, "POST", f"/admin/token/usage/{usage_id}/reconciliation", operator, status=status,
                   json={"evidence_ref": "synthetic-aix10-independent-upstream-statement", **body}).json()


def check_disconnect(client, order, buyer, operator, upstream):
    upstream.release.clear()
    key = str(uuid4())
    route, arguments = parameters(order, buyer, "disconnect", key)
    with client.stream("POST", route, **arguments) as response:
        assert response.status_code == 200
        usage_id = response.headers[USAGE_ID_HEADER]
        assert next(events(response)) == ("delta", {"content": "前段"})
    assert upstream.disconnected.wait(5), "The synthetic upstream stream stayed open after browser disconnect"
    deadline = monotonic() + 5
    row = usage_row(client, order, buyer, usage_id)
    while row["status"] == "PENDING" and monotonic() < deadline:
        sleep(0.04)
        row = usage_row(client, order, buyer, usage_id)
    assert row["status"] == "REVIEW_REQUIRED" and row["review_reason"] == "CLIENT_DISCONNECT", row
    assert row["amount"] is None and row["billable_units"] is None and ledger(client, order, buyer)["billable_units"] == 1
    expect_repeat(client, order, buyer, "disconnect", key, usage_id)
    assert upstream.calls["disconnect"] == 1
    proof = {"outcome": "RECORDED", "provider_request_id": row["provider_request_id"],
             "provider_model": environ["AIX_TOKEN_PROVIDER_MODEL"], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    settled = reconcile(client, operator, usage_id, **proof)
    assert settled["status"] == "RECORDED" and settled["review_reason"] == "CLIENT_DISCONNECT"
    reconcile(client, operator, usage_id, status=409, **proof)
    expect_repeat(client, order, buyer, "disconnect", key, usage_id)
    assert ledger(client, order, buyer)["billable_units"] == 2 and upstream.calls["disconnect"] == 1
    print(f"PASS transport disconnect {usage_id}: upstream closed, no automatic charge, "
          "only explicit reconciliation recorded one charge; same key and repeated reconciliation 409")


def check_review_modes(client, order, buyer, operator, upstream):
    for mode, reason in (("no-done", "INTERRUPTED"), ("no-usage", "INVALID_RESPONSE"),
                         ("invalid-usage", "INVALID_RESPONSE"), ("timeout", "TIMEOUT"), ("duplicate", "INVALID_RESPONSE")):
        key = str(uuid4())
        route, arguments = parameters(order, buyer, mode, key)
        with client.stream("POST", route, **arguments) as response:
            assert response.status_code == 200
            observed = list(events(response))
            usage_id = response.headers[USAGE_ID_HEADER]
        assert observed[0][0] == "delta" and observed[-1][0] == "review" and ("done" not in [item[0] for item in observed])
        row = usage_row(client, order, buyer, usage_id)
        assert observed[-1][1]["reason"] == reason
        expect_usage_event(observed[-1][1]["usage"], row)
        assert row["status"] == "REVIEW_REQUIRED" and row["review_reason"] == reason and row["amount"] is None
        expect_repeat(client, order, buyer, mode, key, usage_id)
        assert upstream.calls[mode] == 1
        if mode == "duplicate":
            reconcile(client, operator, usage_id, status=409, outcome="RECORDED",
                      provider_request_id=upstream.success_id, provider_model=environ["AIX_TOKEN_PROVIDER_MODEL"],
                      usage={"prompt_tokens": 10, "completion_tokens": 5})
        assert reconcile(client, operator, usage_id, outcome="NO_CHARGE")["status"] == "NO_CHARGE"
    print("PASS missing DONE, missing or invalid usage, upstream timeout and duplicate response: each stayed "
          "uncharged and traceable even after reconciliation")


def check_accounting(client, order, buyer, operator, sku, first_usage):
    order_id = order["id"]
    summary = ledger(client, order, buyer)
    assert summary["billable_units"] == 2 and Decimal(summary["usage_amount"]) == 10
    verify_statement(client, order, buyer, "FULFILLING", "30.00")
    report = request(client, "GET", f"/organizations/{order['buyer_organization_id']}/procurement", buyer).json()
    purchase = next(item for item in report["history"] if item["order_id"] == order_id)
    assert Decimal(purchase["verified_paid"]) == 30 and Decimal(purchase["verified_refunded"]) == 0
    measured = request(client, "GET", f"/products/{sku['id']}/trust").json()
    values = {row["key"]: row for row in measured["metrics"]}
    assert measured["sample_count"] == 7
    assert [values[f"token_{key}"]["value"] for key in ("successes", "interruptions", "errors", "timeouts")] == [1, 2, 3, 1]
    for suffix, field in (("headers", "upstream_headers_ms"), ("first_content", "first_content_ms")):
        point = values[f"token_stream_{suffix}_p95_ms"]
        assert point["sample_count"] == 1 and point["value"] == first_usage[field]
    operator_rows = request(client, "GET", "/admin/token/usage", operator, params={"order_id": order_id}).json()
    operator_amounts = {row["id"]: row["provider_cost"] for row in operator_rows if row["status"] == "RECORDED"}
    assert len(operator_amounts) == 2 and all(Decimal(value) == Decimal("0.00002") for value in operator_amounts.values())
    with Session(engine()) as db:
        rows = db.scalars(select(Usage).where(Usage.order_id == order_id)).all()
        assert len(rows) == 7 and sum(row.status == "RECORDED" for row in rows) == 2
        relevant = db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "order", AuditLog.entity_id == order_id,
            AuditLog.action.in_(("TOKEN_CALL_RESERVED", "TOKEN_USAGE_RECORDED", "TOKEN_CALL_REVIEW_REQUIRED",
                                 "TOKEN_CALL_RECONCILED")),
        )).all()
        assert Counter(event.action for event in relevant) == {
            "TOKEN_CALL_RESERVED": 7, "TOKEN_USAGE_RECORDED": 1, "TOKEN_CALL_REVIEW_REQUIRED": 6,
            "TOKEN_CALL_RECONCILED": 6,
        }
        assert all(event.request_id and str(event.details.get("usage_id")) in {row.id for row in rows}
                   for event in relevant)
    print(f"PASS ledger {order_id}: 7 attempts / 2 billable requests / USD 10 usage, "
          "USD 30 prepaid consistent in order detail, list, CSV and purchasing report; p95 and audit agree")


def check_close_after_terminal(client, order, buyer, upstream):
    key = str(uuid4())
    route, arguments = parameters(order, buyer, "terminal-close", key)
    try:
        with client.stream("POST", route, **arguments) as response:
            assert response.status_code == 200
            usage_id = response.headers[USAGE_ID_HEADER]
            chunks = events(response)
            assert next(chunks) == ("delta", {"content": "前段"})
            assert next(chunks) == ("delta", {"content": "后段"})
            assert upstream.terminal_closing.wait(3), "Verified terminal did not reach upstream close"
            assert usage_row(client, order, buyer, usage_id)["status"] == "PENDING"
    finally:
        upstream.terminal_release.set()
    deadline = monotonic() + 5
    row = usage_row(client, order, buyer, usage_id)
    while row["status"] == "PENDING" and monotonic() < deadline:
        sleep(0.04)
        row = usage_row(client, order, buyer, usage_id)
    assert row["status"] == "RECORDED" and row["review_reason"] is None and Decimal(row["amount"]) == 5
    expect_repeat(client, order, buyer, "terminal-close", key, usage_id)
    assert ledger(client, order, buyer)["billable_units"] == 1 and upstream.calls["terminal-close"] == 1
    verify_statement(client, order, buyer, "FULFILLING", "5.00")
    print(f"PASS disconnect after verified [DONE] {usage_id}: no downstream terminal consumed, "
          "evidenced usage settled only once, USD 5 usage matches USD 5 prepaid")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    assert httpx.URL(environ["AIX_TOKEN_PROVIDER_URL"]).host.endswith(".invalid")
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    upstream = SyntheticUpstream()
    transport = httpx.MockTransport(upstream.send)

    async def send(_transport, req):
        return await transport.handle_async_request(req)

    with (patch.dict(environ), patch("httpx.stream", side_effect=AssertionError("Live upstream blocked")),
          patch("aix.token.call_provider", side_effect=mock_provider),
          patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=send),
          local_web() as client):
        operator = login(client, account)
        buyer_company, buyer = create_company(client, operator, "AIX-10 synthetic stream buyer")
        seller_company, seller = create_company(client, operator, "AIX-10 synthetic stream supplier")
        _, outsider = create_company(client, operator, "AIX-10 separate buyer")
        sku = product(client, seller_company, seller, operator, "TOKEN_API")
        environ["AIX_TOKEN_PRODUCT_ID"] = sku["id"]
        quote = issue_quote(client, {"organization_id": buyer_company, "product_id": sku["id"], "quantity": "6",
                                     "requirements": "Six synthetic streaming requests"}, buyer, seller)
        path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
        order = request(client, "GET", path, buyer).json()
        route, outside = parameters(order, outsider, "success", str(uuid4()))
        assert client.post(route, **outside).status_code == 404 and not upstream.calls
        first = check_success(client, order, buyer, upstream)
        check_disconnect(client, order, buyer, operator, upstream)
        check_review_modes(client, order, buyer, operator, upstream)
        check_accounting(client, order, buyer, operator, sku, first)
        quote = issue_quote(client, {"organization_id": buyer_company, "product_id": sku["id"], "quantity": "1",
                                     "requirements": "One synthetic stream closed after terminal"}, buyer, seller)
        path, _, _ = funded_order(client, quote, buyer_company, seller_company, buyer, seller, operator)
        check_close_after_terminal(client, request(client, "GET", path, buyer).json(), buyer, upstream)
    print("AIX-10 stream regression: 5 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
