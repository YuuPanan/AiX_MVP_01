"""Check quote and supplier-authorization races through the local Web entry point."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.services import catalog
from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.procurement import Order, Payment, PaymentReceipt, Quote, Refund, RFQ
from aix.token import Usage
from tests.aix02_authorization import create_company, credentials, login, request, rfq_body
from tests.aix03_trade import product, verify_statement


def fixture(client):
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    ops = login(client, account)
    company, buyer = create_company(client, ops, "Synthetic quote buyer")
    vendor, seller = create_company(client, ops, "Synthetic quote supplier")
    sku = product(client, vendor, seller, ops, "TOKEN_API")
    return company, buyer, seller, ops, sku


def offers(client, company, sku, buyer, seller, count):
    rfq = request(client, "POST", "/rfqs", buyer, status=201, json=rfq_body(company, sku["id"])).json()
    quotes = [request(client, "POST", f"/rfqs/{rfq['id']}/quotes", seller, status=201, json={
        "unit_price": str(5 + index), "terms": "Synthetic quote competition",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=20)).isoformat(),
    }).json() for index in range(count)]
    return rfq["id"], quotes


def report_burst(name, released, responses):
    return {"name": name, "elapsed_s": round(max(end for _, _, end in responses) - released, 6),
            "requests": [{"request_id": response.headers["x-request-id"], "status": response.status_code,
                          "latency_ms": round((end - start) * 1000, 3)} for response, start, end in responses]}


def timed_post(client, call):
    path, headers, body = call
    start = perf_counter()
    response = client.post(f"/api/v1{path}", headers=headers, json=body, timeout=24)
    return response, start, perf_counter()


def assert_trade(client, company, buyer, rfq_id, quotes, accepted, attempts):
    successes = [response.json() for response, _, _ in attempts if response.is_success]
    if accepted:
        assert successes and {row["id"] for row in successes} == {accepted["id"]}
        accepted_requests = {response.headers["x-request-id"] for response, _, _ in attempts if response.is_success}
    else:
        assert successes == []
        accepted_requests = set()

    with Session(engine()) as db:
        orders = db.scalars(select(Order).where(Order.rfq_id == rfq_id)).all()
        assert [order.id for order in orders] == ([accepted["id"]] if accepted else [])
        assert db.get(RFQ, rfq_id).state == ("ACCEPTED" if accepted else "QUOTED")
        scoped_audit = list(db.scalars(select(AuditLog).where(
            AuditLog.request_id.in_([response.headers["x-request-id"] for response, _, _ in attempts]),
        ).order_by(AuditLog.id)))
        if accepted:
            order, = orders
            assert order.state == "CONTRACT_PENDING" and order.quote_id == accepted["quote_id"]
            assert order.snapshot["quote_id"] == order.quote_id and order.amount == db.get(Quote, order.quote_id).amount
            for model in (Payment, PaymentReceipt, Refund, Usage):
                assert db.scalar(select(model.order_id).where(model.order_id == order.id).limit(1)) is None
            accept_event, create_event = scoped_audit
            assert (accept_event.action, accept_event.entity_id, accept_event.details["order_id"]) == (
                "quote.accepted", rfq_id, order.id,
            )
            assert (create_event.action, create_event.entity_id, create_event.details["quote_id"]) == (
                "order.created", order.id, order.quote_id,
            )
            assert accept_event.request_id == create_event.request_id and accept_event.request_id in accepted_requests
            expected_states = {quote["id"]: "ACCEPTED" if quote["id"] == order.quote_id else "DECLINED" for quote in quotes}
        else:
            assert scoped_audit == []
            expected_states = {quote["id"]: "SENT" for quote in quotes}
        assert {quote["id"]: db.get(Quote, quote["id"]).state for quote in quotes} == expected_states

    if accepted:
        bill = verify_statement(client, accepted, buyer, "CONTRACT_PENDING", "0")["statement"]
    else:
        assert request(client, "GET", "/billing/statements", buyer, params={"organization_id": company}).json() == []
        bill = None
    return {"rfq_id": rfq_id, "quote_states": expected_states, "order_id": accepted["id"] if accepted else None,
            "audit": [{"id": row.id, "action": row.action, "request_id": row.request_id} for row in scoped_audit],
            "statement": bill}


def quote_race(client, workers):
    company, buyer, seller, _, sku = fixture(client)
    evidence, bursts = [], []
    for count in (1, 2):
        rfq_id, quotes = offers(client, company, sku, buyer, seller, count)
        paths = [f"/quotes/{quotes[index % count]['id']}/accept" for index in range(workers)]
        released = 0.0

        def mark_release():
            nonlocal released
            released = perf_counter()

        ready = Barrier(workers, action=mark_release, timeout=10)

        def send(path):
            ready.wait()
            return timed_post(client, (path, buyer, None))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            attempts = list(pool.map(send, paths))
        winner = next(response.json() for response, _, _ in attempts if response.is_success)
        for path, (response, _, _) in zip(paths, attempts, strict=True):
            winner_path = f"/quotes/{winner['quote_id']}/accept"
            assert response.status_code == (200 if path == winner_path else 409), (response.status_code, response.text)
            if path != winner_path:
                assert response.json()["detail"] == "A different quote was accepted"
        evidence.append(assert_trade(client, company, buyer, rfq_id, quotes, winner, attempts))
        bursts.append(report_burst("same_quote" if count == 1 else "competing_quotes", released, attempts))
    return {"bursts": bursts, "cases": evidence}


def supplier_revocation_race(client, workers):
    evidence = []
    for revoke_first in (True, False):
        company, buyer, seller, ops, sku = fixture(client)
        rfq_id, quotes = offers(client, company, sku, buyer, seller, 1)
        quote, = quotes
        evidence_id = quote["snapshot"]["publication_evidence_id"]
        supplier_id = sku["supplier_id"]
        revoke = (f"/admin/suppliers/{supplier_id}/evidences/{evidence_id}/revoke", ops,
                  {"reason": "Synthetic revocation during quote acceptance"})
        accept = (f"/quotes/{quote['id']}/accept", buyer, None)
        held, contending, release = Event(), Event(), Event()
        get_supplier = catalog.get_supplier

        def observe_lock(db, identifier, *, lock=False):
            if identifier != supplier_id or not lock:
                return get_supplier(db, identifier, lock=lock)
            if held.is_set():
                contending.set()
                return get_supplier(db, identifier, lock=True)
            row = get_supplier(db, identifier, lock=True)
            held.set()
            assert release.wait(15), "Timed out releasing the supplier transaction"
            return row

        with patch.object(catalog, "get_supplier", side_effect=observe_lock), ThreadPoolExecutor(max_workers=workers) as pool:
            first = pool.submit(timed_post, client, revoke if revoke_first else accept)
            try:
                assert held.wait(12), "Initiating request did not acquire the supplier lock"
                remaining = [pool.submit(timed_post, client, accept if revoke_first or index else revoke)
                             for index in range(workers - 1)]
                assert contending.wait(12), "Competing request did not reach the supplier lock"
            finally:
                release.set()
            first_result = first.result()
            other_results = [future.result() for future in remaining]
        revoked = (first_result if revoke_first else other_results[0])[0]
        accept_results = other_results if revoke_first else [first_result, *other_results[1:]]
        assert revoked.status_code == 200 and revoked.json()["revoked_at"], revoked.text
        assert all(response.status_code == (409 if revoke_first else 200) for response, _, _ in accept_results), [
            (row[0].status_code, row[0].text) for row in accept_results
        ]
        if revoke_first:
            assert all("authorization is no longer valid" in row[0].json()["detail"] for row in accept_results)
        winner = None if revoke_first else first_result[0].json()
        row = assert_trade(client, company, buyer, rfq_id, quotes, winner, accept_results)
        with Session(engine()) as db:
            assert db.get(catalog.SupplierEvidence, evidence_id).revoked_at is not None
            event, = db.scalars(select(AuditLog).where(AuditLog.request_id == revoked.headers["x-request-id"]))
            assert (event.action, event.entity_id, event.details["evidence_id"]) == (
                "supplier.authorization_revoked", supplier_id, evidence_id,
            )
            if winner:
                assert row["audit"][-1]["id"] < event.id
            row.update(revocation_audit_id=event.id, revocation_request_id=event.request_id)
        request(client, "POST", "/rfqs", buyer, status=404, json=rfq_body(company, sku["id"]))
        # Scheduling gates exercise the transaction order. Their duration is not a load metric.
        evidence.append({"first": "revoke" if revoke_first else "accept", "accepted_responses": len(accept_results), **row})
    return {"bursts": [], "cases": evidence}
