"""Race independent Compute renewal quotes for one GPU and one time window."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from time import perf_counter
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.fulfillment import Reservation, Resource
from aix.identity import create_operator
from aix.procurement import Order, Quote, RFQ
from tests.aix02_authorization import create_company, credentials, login, request
from tests.aix03_trade import product, verify_statement
from tests.aix05_compute import reservation
from tests.aix06_after_sales import delivery, open_gpu, paid_compute
from tests.aix09_reorder import finish_order, quote_renewal, submit_renewal
from tests.scratch import verify_scratch


def accept_competing_quotes(client, buyer, offers):
    released = 0.0

    def release_clock():
        nonlocal released
        released = perf_counter()

    gate = Barrier(len(offers), action=release_clock, timeout=10)

    def send(offer):
        gate.wait()
        started = perf_counter()
        response = client.post(f"/api/v1/quotes/{offer['id']}/accept", headers=buyer, timeout=20)
        ended = perf_counter()
        return response, ended, {
            "quote_id": offer["id"], "rfq_id": offer["rfq_id"], "request_id": response.headers["x-request-id"],
            "status": response.status_code, "latency_ms": round((ended - started) * 1000, 3),
            "start_offset_ms": round((started - released) * 1000, 3),
        }

    with ThreadPoolExecutor(max_workers=len(offers)) as threads:
        results = list(threads.map(send, offers))
    burst = {"name": "compute_renewal_quote_accept", "elapsed_s": round(max(row[1] for row in results) - released, 6),
             "requests": [row[2] for row in results]}
    return [row[0] for row in results], burst


def gpu_race(client, workers: int) -> dict:
    if not 2 <= workers <= 16:
        raise ValueError("Use between 2 and 16 workers for the same-window regression")
    if client.base_url.scheme != "http" or client.base_url.host != "127.0.0.1":
        raise ValueError("Use the real loopback HTTP service for the GPU race")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")

    run = uuid4().hex[:8]
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    operator = login(client, account)
    company, buyer = create_company(client, operator, f"AIX GPU concurrency buyer {run}")
    supplier, seller = create_company(client, operator, f"AIX GPU concurrency supplier {run}")
    sku = product(client, supplier, seller, operator, "COMPUTE")

    original_start = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    original = paid_compute(client, sku["id"], company, buyer, seller, operator, original_start)
    original_path = f"/orders/{original['id']}"
    _, handover = open_gpu(client, original, buyer, seller, operator)
    delivery(client, original_path, seller, handover)
    original = finish_order(client, original_path, buyer, operator)
    original_detail = verify_statement(client, original, buyer, "COMPLETED", original["amount"])
    original_hold = reservation(client, original, buyer)
    starts = datetime.fromisoformat(original_hold["ends_at"]) + timedelta(hours=1)
    ends = starts + timedelta(hours=original["snapshot"]["compute_schedule"]["duration_hours"])
    resource_id = original_hold["resource_id"]

    offers = []
    for _ in range(workers):
        inquiry = submit_renewal(client, original, company, buyer, starts=starts).json()
        offers.append(quote_renewal(client, inquiry, seller))
    rfq_ids = [offer["rfq_id"] for offer in offers]
    assert len(set(rfq_ids)) == workers and len({offer["id"] for offer in offers}) == workers
    with Session(engine()) as db:
        resources = db.scalars(select(Resource).where(Resource.product_id == sku["id"])).all()
        resource, = resources
        assert (resource.id, resource.gpu_count) == (resource_id, 1) and resource.verified_at is not None
        assert db.scalars(select(Reservation.order_id).where(Reservation.resource_id == resource_id)).all() == [original["id"]]
        assert not db.scalars(select(Order.id).where(Order.rfq_id.in_(rfq_ids))).all()

    responses, burst = accept_competing_quotes(client, buyer, offers)
    statuses = [response.status_code for response in responses]
    assert sorted(statuses) == [200] + [409] * (workers - 1), [(row.status_code, row.text) for row in responses]
    winner_index = statuses.index(200)
    winner = responses[winner_index].json()
    winner_id = winner["id"]
    winner_request = burst["requests"][winner_index]["request_id"]
    expected_audit = {
        ("rfq", winner["rfq_id"], "quote.accepted"),
        ("order", winner_id, "order.created"),
        ("order", winner_id, "COMPUTE_RESERVATION_HELD"),
    }
    with Session(engine()) as db:
        orders = db.scalars(select(Order).where(Order.rfq_id.in_(rfq_ids))).all()
        committed, = orders
        assert (committed.id, committed.state, committed.currency) == (winner_id, "CONTRACT_PENDING", "CNY")
        assert committed.quote_id == offers[winner_index]["id"] and Decimal(committed.snapshot["quantity"]) == 2
        assert committed.amount == Decimal(offers[winner_index]["amount"])
        holds = {row.order_id: row for row in db.scalars(select(Reservation).where(Reservation.resource_id == resource_id))}
        assert set(holds) == {original["id"], winner_id}
        assert (holds[original["id"]].status, holds[original["id"]].gpu_count) == ("PROVISIONED", 1)
        held = holds[winner_id]
        assert (held.status, held.gpu_count, held.starts_at, held.ends_at) == ("HELD", 1, starts, ends)
        request_ids = {row["request_id"] for row in burst["requests"]}
        assert len(request_ids) == workers
        events = db.scalars(select(AuditLog).where(AuditLog.request_id.in_(request_ids))).all()
        assert len(events) == 3 and {event.request_id for event in events} == {winner_request}
        assert {(event.entity_type, event.entity_id, event.action) for event in events} == expected_audit
        for response, offer, attempt in zip(responses, offers, burst["requests"], strict=True):
            won = response.status_code == 200
            rfq_state = db.get(RFQ, offer["rfq_id"]).state
            quote_state = db.get(Quote, offer["id"]).state
            assert (rfq_state, quote_state) == (("ACCEPTED", "ACCEPTED") if won else ("QUOTED", "SENT"))
            if not won:
                assert response.json()["detail"] == "No verified capacity for the scheduled window"
            attempt.update(rfq_state=rfq_state, quote_state=quote_state, order_id=winner_id if won else None,
                           audit_count=3 if won else 0)

    detail = verify_statement(client, winner, buyer, "CONTRACT_PENDING", "0")
    assert detail["contract"] is None and detail["payment"] is None
    observed_hold = reservation(client, winner, buyer)
    assert observed_hold["status"] == "HELD" and observed_hold["resource_id"] == resource_id and observed_hold["gpu_count"] == 1
    assert datetime.fromisoformat(observed_hold["starts_at"]) == starts and datetime.fromisoformat(observed_hold["ends_at"]) == ends
    order_list = request(client, "GET", "/orders", buyer, params={"organization_id": company}).json()
    assert {row["id"] for row in order_list} == {original["id"], winner_id}
    assert request(client, "GET", original_path, buyer).json() == original_detail
    assert reservation(client, original, buyer) == original_hold

    return {"workers": workers, "resource_id": resource_id, "original_order_id": original["id"], "winner_order_id": winner_id,
            "window_start_utc": starts.isoformat(), "window_end_utc": ends.isoformat(), "new_order_count": 1,
            "new_reservation_count": 1, "reservation_status": "HELD", "reserved_gpus": 1,
            "winner_audit_count": 3, "loser_audit_count": 0, "statement": detail["statement"], "bursts": [burst]}
