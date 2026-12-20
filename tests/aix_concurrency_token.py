"""Time same-key Token retries while a synthetic request is pending and after timeout."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from os import environ
from threading import Barrier, Event, Lock
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.procurement import Payment
from aix.token import USAGE_ID_HEADER, Usage
from tests.aix02_authorization import create_company, credentials, login, request
from tests.aix03_trade import verify_statement
from tests.aix10_second_model import ALPHA, buy, product_for, supplier
from tests.aix10_stream import ledger, parameters, usage_row
from tests.scratch import verify_scratch


def _burst(name, workers, send):
    started = 0.0

    def mark_release():
        nonlocal started
        started = perf_counter()

    ready = Barrier(workers + 1, action=mark_release, timeout=10)

    def hit():
        ready.wait(10)
        return send()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(hit) for _ in range(workers)]
        ready.wait(10)
        results = [future.result(timeout=22) for future in futures]
        elapsed = perf_counter() - started
    return {"name": name, "elapsed_s": elapsed, "requests": results}


def _retry_checks(burst, usage_id):
    for result in burst["requests"]:
        assert (result["status"], result["usage_id"]) == (409, usage_id), result
        assert result["detail_only"] and result["already_recorded"], result


def token_race(client, workers: int) -> dict:
    """Run one fresh, paid synthetic order against an in-process loopback server."""
    if client.base_url.scheme != "http" or client.base_url.host != "127.0.0.1" or not 2 <= workers <= 16:
        raise ValueError("Use loopback HTTP and between two and sixteen retry workers")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")

    operator_account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **operator_account)
    operator = login(client, operator_account)
    purchaser = create_company(client, operator, "Concurrent Token synthetic buyer")
    seller = supplier(client, operator, "concurrent Token")
    sku = product_for(client, operator, ALPHA, seller)
    order = buy(client, operator, ALPHA, sku, purchaser, seller)
    _, buyer = purchaser
    amount = order["amount"]
    billing_before = verify_statement(client, order, buyer, "FULFILLING", amount)["statement"]
    usage_before = ledger(client, order, buyer)
    assert usage_before["billable_units"] == 0 and Decimal(usage_before["usage_amount"]) == 0

    key = str(uuid4())
    prompt = "synthetic-concurrent-timeout"
    path, arguments = parameters(order, buyer, prompt, key, stream=False)
    profile = ALPHA.settings(sku["id"])
    entered, release, provider_lock = Event(), Event(), Lock()
    calls, held_ms = 0, None
    watchdog_seconds = 35

    def timeout_provider(config, messages, max_tokens):
        nonlocal calls, held_ms
        with provider_lock:
            calls += 1
            assert calls == 1, "Same-key retry reached the synthetic provider"
        assert str(config.endpoint) == profile["AIX_TOKEN_PROVIDER_URL"]
        assert config.model == profile["AIX_TOKEN_PROVIDER_MODEL"]
        assert messages[-1].content == prompt and max_tokens == 32
        held_from = perf_counter()
        entered.set()
        assert release.wait(watchdog_seconds), "Synthetic provider gate watchdog expired"
        held_ms = (perf_counter() - held_from) * 1000
        raise httpx.ReadTimeout("Deliberate timeout after the pending retry burst")

    def send(*, timeout=20):
        started = perf_counter()
        response = client.post(path, **arguments, timeout=timeout)
        latency = (perf_counter() - started) * 1000
        body = response.json() if response.headers.get("Content-Type", "").startswith("application/json") else None
        detail = body.get("detail") if isinstance(body, dict) else None
        return {"status": response.status_code, "latency_ms": latency, "request_id": response.headers.get("X-Request-ID"),
                "usage_id": response.headers.get(USAGE_ID_HEADER), "response_bytes": len(response.content),
                "detail_only": isinstance(body, dict) and set(body) == {"detail"},
                "already_recorded": isinstance(detail, str) and detail.startswith("Request already recorded")}

    with (patch.dict(environ, profile),
          patch("aix.token.call_provider", autospec=True, side_effect=timeout_provider),
          patch("httpx.stream", side_effect=AssertionError("Real synchronous upstream forbidden")),
          patch.object(httpx.AsyncClient, "stream", side_effect=AssertionError("Real streaming upstream forbidden")),
          ThreadPoolExecutor(max_workers=1) as leader):
        first = leader.submit(send, timeout=watchdog_seconds + 5)
        try:
            assert entered.wait(10), "The original request never reached the synthetic provider"
            with Session(engine()) as db:
                row = db.execute(select(Usage).where(Usage.order_id == order["id"])).scalar_one()
                assert row.status == "PENDING" and row.amount is None and row.idempotency_key == key
                usage_id = row.id
            pending = _burst("same_key_while_pending", workers, send)
            _retry_checks(pending, usage_id)
            assert not first.done(), "The original call finished before the retry burst completed"
        finally:
            release.set()
        original = first.result(timeout=10)
        assert (original["status"], original["usage_id"]) == (504, usage_id) and original["detail_only"], original
        assert held_ms is not None
        review = _burst("same_key_after_timeout", workers, send)
        _retry_checks(review, usage_id)
        different_path, different_key = parameters(order, buyer, prompt, str(uuid4()), stream=False)
        rejected = client.post(different_path, **different_key, timeout=20)
        assert rejected.status_code == 409 and USAGE_ID_HEADER not in rejected.headers, rejected.text
        assert calls == 1

    evidence = usage_row(client, order, buyer, usage_id)
    assert evidence["status"] == "REVIEW_REQUIRED" and evidence["review_reason"] == "TIMEOUT", evidence
    assert all(evidence[field] is None for field in ("amount", "billable_units", "upstream_usage", "provider_request_id")), evidence
    assert ledger(client, order, buyer) == usage_before
    billing_after = verify_statement(client, order, buyer, "FULFILLING", amount)["statement"]
    assert billing_after == billing_before

    with Session(engine()) as db:
        stored = db.execute(select(Usage).where(Usage.order_id == order["id"])).scalar_one()
        assert (stored.id, stored.idempotency_key, stored.status, stored.review_reason) == (usage_id, key, "REVIEW_REQUIRED", "TIMEOUT")
        assert stored.amount is None and stored.provider_cost is None and stored.billable_units is None
        payment = db.get(Payment, order["id"])
        assert payment is not None and payment.bank_credited_at is not None
        assert (payment.currency, payment.amount) == (billing_after["currency"], Decimal(billing_after["verified_paid"]))
        audits = db.scalars(select(AuditLog).where(
            AuditLog.entity_type == "order", AuditLog.entity_id == order["id"], AuditLog.action.like("TOKEN_%"),
        ).order_by(AuditLog.id)).all()
        assert [entry.action for entry in audits] == ["TOKEN_CALL_RESERVED", "TOKEN_CALL_REVIEW_REQUIRED"]
        assert original["request_id"] and all(entry.request_id == original["request_id"] and entry.details["usage_id"] == usage_id
                                              for entry in audits)
        assert audits[-1].details["reason"] == "TIMEOUT"
        audit_evidence = [{"id": entry.id, "action": entry.action, "request_id": entry.request_id} for entry in audits]

    bursts = [pending, review]
    request_ids = {result["request_id"] for burst in bursts for result in burst["requests"]}
    assert None not in request_ids and len(request_ids) == 2 * workers and original["request_id"] not in request_ids
    return {"workers": workers, "bursts": bursts, "order_id": order["id"], "usage_id": usage_id,
            "usage_rows": 1, "usage_status": evidence["status"], "review_reason": evidence["review_reason"],
            "idempotency_key": key, "provider_calls": calls, "different_key_status": rejected.status_code,
            "timeout_fixture": {**original, "provider_hold_ms": held_ms, "gate_watchdog_s": watchdog_seconds},
            "audit": audit_evidence, "usage_summary": usage_before, "billing": billing_after,
            "billing_detail_list_csv_match": True}
