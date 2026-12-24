"""Check revoked buyer sessions at the quote acceptance authorization boundary."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aix import identity
from aix.audit import AuditLog
from aix.db import engine
from aix.identity import Membership, create_operator
from aix.procurement import Order, Quote, RFQ
from aix.services import quotes as quote_service
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix02_permissions import invite, register
from tests.aix03_trade import product, upload, verify_statement
from tests.aix_concurrency_gpu import accept_competing_quotes
from tests.scratch import verify_scratch


def revoke_before_role_check(client, owner, org, member_id, member_headers, offers):
    # Two blocked HTTP handlers leave a connection for the owner's DELETE on the same service.
    at_role_check = Barrier(len(offers) + 1, timeout=10)
    allow_role_check = Event()
    original = quote_service.get_rfq
    rfq_ids = {offer["rfq_id"] for offer in offers}

    def gated_rfq(db, user, rfq_id, **options):
        rfq = original(db, user, rfq_id, **options)
        if user.id == member_id and rfq_id in rfq_ids and options.get("lock"):
            at_role_check.wait()
            assert allow_role_check.wait(timeout=12), "Membership deletion did not finish"
        return rfq

    def accept(offer):
        started = monotonic()
        response = client.post(f"/api/v1/quotes/{offer['id']}/accept", headers=member_headers, timeout=25)
        ended = monotonic()
        return response, ended, {
            "quote_id": offer["id"], "rfq_id": offer["rfq_id"], "request_id": response.headers["x-request-id"],
            "status": response.status_code, "latency_ms": round((ended - started) * 1000, 3),
        }

    with patch.object(quote_service, "get_rfq", gated_rfq), ThreadPoolExecutor(max_workers=len(offers)) as threads:
        started = monotonic()
        attempts = [threads.submit(accept, offer) for offer in offers]
        try:
            at_role_check.wait()
            revoked = request(client, "DELETE", f"/organizations/{org}/members/{member_id}", owner, status=204, timeout=8)
            committed = monotonic()
        finally:
            allow_role_check.set()
        outcomes = [attempt.result(timeout=25) for attempt in attempts]
    assert all(response.status_code == 404 and response.json()["detail"] == "Organization not found"
               for response, _, _ in outcomes), [(response.status_code, response.text) for response, _, _ in outcomes]
    return revoked.headers["x-request-id"], {
        "name": "quote_accept_role_read_after_membership_revoke", "elapsed_s": round(max(row[1] for row in outcomes) - started, 6),
        "requests": [row[2] for row in outcomes], "gated_before_role_read": len(outcomes),
        "timing_includes_controlled_gate": True, "revocation_observed_ms": round((committed - started) * 1000, 3),
    }


def membership_fixture(client):
    if client.base_url.scheme != "http" or client.base_url.host != "127.0.0.1":
        raise ValueError("Use the real loopback HTTP service for the membership race")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")

    run = uuid4().hex[:8]
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    operator = login(client, account)
    company, owner = create_company(client, operator, f"AIX membership race owner {run}")
    seller_company, seller = create_company(client, operator, f"AIX membership race seller {run}")
    member, prior_session = register(client, "membership-race", run)
    invite(client, owner, company, member, prior_session, "BUYER")
    sku = product(client, seller_company, seller, operator, "TOKEN_API")
    return company, owner, seller, operator, member["id"], prior_session, sku


def membership_race(client, workers: int) -> dict:
    if not 2 <= workers <= 16:
        raise ValueError("Use between 2 and 16 workers for the membership regression")
    company, owner, seller, operator, member_id, prior_session, sku = membership_fixture(client)
    owner_id = request(client, "GET", "/users/me", owner).json()["id"]
    body = rfq_body(company, sku["id"])

    quote = issue_quote(client, body, owner, seller)
    original = request(client, "POST", f"/quotes/{quote['id']}/accept", owner).json()
    original_path = f"/orders/{original['id']}"
    contract = upload(client, original_path, "CONTRACT", operator)
    request(client, "POST", original_path + "/contract", operator, json={
        "version": "membership-race-v1", "evidence_ref": contract["reference"], "sha256": contract["sha256"],
        "payment_instructions": "Synthetic local concurrency receipt",
    })
    old_links = [original_path, original_path + "/timeline", original_path + f"/attachments/{contract['id']}",
                 original_path + "/statement.csv"]
    old_detail = verify_statement(client, original, prior_session, "CONTRACT_PENDING", "0")
    for path in old_links[1:]:
        request(client, "GET", path, prior_session, params={"organization_id": company})

    offers = [issue_quote(client, body, owner, seller) for _ in range(workers)]
    rfq_ids = [offer["rfq_id"] for offer in offers]
    assert len(set(rfq_ids)) == workers
    revoke_id, overlap = revoke_before_role_check(client, owner, company, member_id, prior_session, offers[:2])
    retries, after = accept_competing_quotes(client, prior_session, offers)
    after["name"] = "quote_accept_old_session_after_membership_revoke"
    assert all(response.status_code == 404 and response.json()["detail"] == "Workspace no longer available" for response in retries), [
        (response.status_code, response.text) for response in retries
    ]

    # The old bearer still authenticates, while the company and its historical links stop being visible.
    assert request(client, "GET", "/users/me", prior_session).json()["id"] == member_id
    blocked_links = old_links + [f"/quotes/{offers[0]['id']}"]
    for path in blocked_links:
        request(client, "GET", path, prior_session, status=404, params={"organization_id": company})
    assert request(client, "GET", "/billing/statements", prior_session, status=404,
                   params={"organization_id": company}).status_code == 404
    assert verify_statement(client, original, owner, "CONTRACT_PENDING", "0") == old_detail

    bursts = [overlap, after]
    request_ids = {attempt["request_id"] for burst in bursts for attempt in burst["requests"]}
    assert len(request_ids) == workers + 2 and revoke_id not in request_ids
    with Session(engine()) as db:
        assert db.get(Membership, (company, member_id)) is None
        assert db.get(Membership, (company, owner_id)).role == "OWNER"
        assert not db.scalars(select(Order.id).where(Order.rfq_id.in_(rfq_ids))).all()
        assert not db.scalars(select(AuditLog.id).where(AuditLog.request_id.in_(request_ids))).all()
        event, = db.scalars(select(AuditLog).where(AuditLog.request_id == revoke_id)).all()
        assert (event.entity_type, event.entity_id, event.action, event.actor_id) == (
            "organization", company, "membership.removed", owner_id,
        )
        assert event.details == {"user_id": member_id, "role": "BUYER"}
        for offer in offers:
            assert db.get(RFQ, offer["rfq_id"]).state == "QUOTED" and db.get(Quote, offer["id"]).state == "SENT"
    for burst in bursts:
        for attempt in burst["requests"]:
            attempt.update(rfq_state="QUOTED", quote_state="SENT", order_id=None, audit_count=0)

    first = offers[0]
    accepted = request(client, "POST", f"/quotes/{first['id']}/accept", owner)
    owned = accepted.json()
    owned_statement = verify_statement(client, owned, owner, "CONTRACT_PENDING", "0")["statement"]
    request(client, "POST", original_path + "/contract/confirm", owner, json={"organization_id": company})
    order_list = request(client, "GET", "/orders", owner, params={"organization_id": company}).json()
    assert {order["id"] for order in order_list} == {original["id"], owned["id"]}
    request(client, "GET", f"/orders/{owned['id']}", prior_session, status=404, params={"organization_id": company})
    with Session(engine()) as db:
        assert db.scalars(select(Order.id).where(Order.rfq_id.in_(rfq_ids))).all() == [owned["id"]]
        assert db.get(RFQ, first["rfq_id"]).state == "ACCEPTED" and db.get(Quote, first["id"]).state == "ACCEPTED"
        accepted_events = db.scalars(select(AuditLog).where(AuditLog.request_id == accepted.headers["x-request-id"])).all()
        assert len(accepted_events) == 2 and all(event.actor_id == owner_id for event in accepted_events)
        assert {(event.entity_type, event.entity_id, event.action) for event in accepted_events} == {
            ("rfq", first["rfq_id"], "quote.accepted"), ("order", owned["id"], "order.created"),
        }
    return {"workers": workers, "organization_id": company, "revoked_member_id": member_id, "revocation_request_id": revoke_id,
            "revoked_bearer_still_authenticates": True, "old_link_statuses": [404] * len(blocked_links),
            "revoked_accept_order_count": 0, "revoked_accept_audit_count": 0, "owner_control_order_id": owned["id"],
            "owner_control_statement": owned_statement, "original_order_id": original["id"], "bursts": bursts}


def membership_midflight_observation(client, workers: int = 2) -> dict:
    """Verify and report ordering after the acceptance transaction reads the buyer role."""
    company, owner, seller, _, member_id, member, sku = membership_fixture(client)
    owner_id = request(client, "GET", "/users/me", owner).json()["id"]
    offer = issue_quote(client, rfq_body(company, sku["id"]), owner, seller)
    role_already_read = Event()
    resume_accept = Event()
    revoke_transaction_started = Event()
    pids = {}
    original = quote_service.get_published_product
    original_identity_role = identity.require_role

    def after_role_read(db, product_id, *, lock=False):
        if product_id == sku["id"]:
            pids["accept"] = db.scalar(select(func.pg_backend_pid()))
            role_already_read.set()
            assert resume_accept.wait(timeout=25), "Paused quote acceptance did not resume"
        return original(db, product_id, lock=lock)

    def before_revoke_lock(db, user, organization_id, *roles, **options):
        membership = original_identity_role(db, user, organization_id, *roles, **options)
        if user.id == owner_id and organization_id == company and roles == ("OWNER",):
            pids["revoke"] = db.scalar(select(func.pg_backend_pid()))
            revoke_transaction_started.set()
        return membership

    def revoke():
        return client.delete(f"/api/v1/organizations/{company}/members/{member_id}", headers=owner, timeout=30)

    with (patch.object(quote_service, "get_published_product", after_role_read),
          patch.object(identity, "require_role", before_revoke_lock), ThreadPoolExecutor(max_workers=2) as threads):
        pending_accept = threads.submit(client.post, f"/api/v1/quotes/{offer['id']}/accept", headers=member, timeout=30)
        blockers = []
        try:
            assert role_already_read.wait(timeout=8), "Quote acceptance did not reach the post-authorization checkpoint"
            pending_revoke = threads.submit(revoke)
            assert revoke_transaction_started.wait(timeout=8), "Member deletion did not reach its database transaction"
            assert pids["accept"] != pids["revoke"]
            deadline = monotonic() + 8
            with Session(engine()) as db:
                while not pending_revoke.done():
                    blockers = db.scalar(select(func.pg_blocking_pids(pids["revoke"])))
                    if pids["accept"] in blockers:
                        break
                    assert monotonic() < deadline, "Could not observe deletion or PostgreSQL lock ordering"
                    try:
                        pending_revoke.result(timeout=0.05)
                    except TimeoutError:
                        pass
                deleted_before_resume = pending_revoke.done()
                if deleted_before_resume:
                    assert pending_revoke.result().status_code == 204
                else:
                    assert pids["accept"] in blockers
                absent_before_resume = db.get(Membership, (company, member_id)) is None
                assert absent_before_resume == deleted_before_resume
                assert not db.scalars(select(Order.id).where(Order.rfq_id == offer["rfq_id"])).all()
        finally:
            resume_accept.set()
        accepted, revoked = pending_accept.result(timeout=30), pending_revoke.result(timeout=30)

    assert revoked.status_code == 204 and accepted.status_code in (200, 404), (revoked.text, accepted.text)
    accept_id, revoke_id = accepted.headers["x-request-id"], revoked.headers["x-request-id"]
    order_ids, statement = [], None
    if accepted.status_code == 200:
        order = accepted.json()
        order_ids = [order["id"]]
        statement = verify_statement(client, order, owner, "CONTRACT_PENDING", "0")["statement"]
    bill_list = request(client, "GET", "/billing/statements", owner, params={"organization_id": company}).json()
    assert bill_list == ([statement] if statement is not None else [])
    with Session(engine()) as db:
        assert db.get(Membership, (company, member_id)) is None and db.get(Membership, (company, owner_id)).role == "OWNER"
        rows = db.scalars(select(Order).where(Order.rfq_id == offer["rfq_id"])).all()
        assert [row.id for row in rows] == order_ids
        rfq_state, quote_state = db.get(RFQ, offer["rfq_id"]).state, db.get(Quote, offer["id"]).state
        removed, = db.scalars(select(AuditLog).where(AuditLog.request_id == revoke_id)).all()
        assert (removed.entity_type, removed.entity_id, removed.action, removed.actor_id) == (
            "organization", company, "membership.removed", owner_id,
        )
        assert removed.details == {"user_id": member_id, "role": "BUYER"}
        events = db.scalars(select(AuditLog).where(AuditLog.request_id == accept_id).order_by(AuditLog.id)).all()
        if order_ids:
            row, = rows
            assert (row.state, row.quote_id, row.snapshot["buyer_accepted_by"]) == ("CONTRACT_PENDING", offer["id"], member_id)
            assert rfq_state == quote_state == "ACCEPTED"
            assert len(events) == 2 and all(event.actor_id == member_id for event in events)
            assert {(event.entity_type, event.entity_id, event.action) for event in events} == {
                ("rfq", offer["rfq_id"], "quote.accepted"), ("order", row.id, "order.created"),
            }
            assert all((event.id > removed.id) == deleted_before_resume for event in events)
        else:
            assert not events and (rfq_state, quote_state) == ("QUOTED", "SENT")
        audit = [{"id": event.id, "action": event.action, "request_id": event.request_id} for event in [*events, removed]]
    return {"workers": workers, "actual_workers": 2, "quote_id": offer["id"], "rfq_id": offer["rfq_id"], "member_id": member_id,
            "revoke_status": revoked.status_code, "accept_status": accepted.status_code,
            "revoke_request_id": revoke_id, "accept_request_id": accept_id, "transaction_pids": pids, "revoke_blockers": blockers,
            "revocation_returned_204_before_accept_resumed": deleted_before_resume,
            "membership_absent_before_accept_resumed": absent_before_resume,
            "membership_absent_after_both": True, "committed_order_ids": order_ids, "statement": statement, "audit": audit,
            "violations": ["revoked_member_order_committed_after_revocation"] if deleted_before_resume and order_ids else [],
            "bursts": []}
