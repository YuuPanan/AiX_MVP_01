"""Exercise server-bound workspaces against a marked, loopback-only regression database."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from aix.messages import RFQMessage
from tests.aix02_permissions import credentials, invite, login, order, product, register, request, rfq_payload, select_workspace, upload
from tests.scratch import verify_scratch


def company(client, operator, label, run):
    account = credentials(label, run)
    request(client, "POST", "/auth/register", status=201, json=account)
    org = request(client, "POST", "/organizations", operator, status=201,
                  json={"name": label + run, "owner_email": account["email"]})
    return org["id"], login(client, account)


def choices(client, auth):
    state = request(client, "GET", "/auth/workspaces", auth)
    return [(row["organization_id"], row["mode"]) for row in state["options"]]


def check_registration(client, run, org, owner, sku):
    account = credentials("personal-supplier", run)
    request(client, "POST", "/auth/register", status=201, json={**account, "intent": "supplier"})
    auth = login(client, account)
    (subject, mode), = choices(client, auth)
    assert mode == "supplier", "New supplier must not inherit personal purchasing"
    assert request(client, "GET", f"/suppliers?organization_id={subject}", auth) == []
    select_workspace(client, auth, subject, "buyer", 403)
    request(client, "POST", "/rfqs", auth, status=403, json=rfq_payload(subject, sku))
    draft = request(client, "POST", "/suppliers", auth, status=201,
                    json={"organization_id": subject, "name": "GPU " + run, "market": "COMPUTE"})
    assert draft["status"] == "DRAFT"
    assert choices(client, login(client, account)) == [(subject, "supplier")]
    enable = "/auth/personal/purchasing"
    request(client, "POST", enable + "?organization_id=" + org, auth, status=404)
    request(client, "POST", enable, {**auth, "X-AIX-Workspace": subject + ":buyer"}, status=403)
    request(client, "POST", enable, auth, status=204)
    assert request(client, "GET", "/auth/workspaces", auth)["current"]["mode"] == "buyer"
    assert choices(client, login(client, account)) == [(subject, "buyer"), (subject, "supplier")]
    request(client, "POST", "/rfqs", auth, status=201, json=rfq_payload(subject, sku))
    print("PASS supplier signup, draft and re-login stay supply-only until explicit purchasing activation")

    early = credentials("supplier-before-profile", run)
    request(client, "POST", "/auth/register", status=201, json={**early, "intent": "supplier"})
    auth = login(client, early)
    (subject, _), = choices(client, auth)
    request(client, "POST", enable, auth, status=204)
    first = {"organization_id": subject, "name": "Pre-profile " + run, "market": "COMPUTE"}
    request(client, "POST", "/suppliers", auth, status=403, json=first)
    select_workspace(client, auth, subject, "supplier")
    request(client, "POST", "/suppliers", auth, status=201, json=first)
    print("PASS purchasing before first profile keeps supplier registration in its own workspace")

    buyer = credentials("personal-buyer", run)
    request(client, "POST", "/auth/register", status=201, json={**buyer, "intent": "buyer"})
    auth = login(client, buyer)
    (subject, mode), = choices(client, auth)
    assert mode == "buyer"
    select_workspace(client, auth, subject, "supplier", 403)
    request(client, "POST", "/suppliers", auth, status=201,
            json={"organization_id": subject, "name": "API " + run, "market": "TOKEN_API"})
    assert choices(client, login(client, buyer)) == [(subject, "buyer"), (subject, "supplier")]
    print("PASS buyer signup, explicit supplier application grants second workspace")

    member = credentials("invite-only", run)
    code = request(client, "POST", f"/organizations/{org}/invitations", owner, status=201,
                   json={"email": member["email"], "role": "SUPPLIER"})["invitation_code"]
    for extra in ({"intent": "operator"}, {"intent": "both"}, {"intent": "join"},
                  {"intent": "supplier", "invitation_code": code}, {"role": "OWNER", "organization_id": org}):
        request(client, "POST", "/auth/register", status=422, json={**member, **extra})
    join = {**member, "intent": "join", "invitation_code": code}
    request(client, "POST", "/auth/register", status=404, json={**join, "invitation_code": "0" * 43})
    request(client, "POST", "/auth/login", status=401, json=member)
    user = request(client, "POST", "/auth/register", status=201, json=join)
    auth = login(client, member)
    assert choices(client, auth) == [(org, "supplier")]
    request(client, "POST", enable, auth, status=403)
    request(client, "DELETE", f"/organizations/{org}/members/{user['id']}", owner, status=204)
    assert choices(client, auth) == []
    request(client, "GET", "/orders", auth, status=404)
    print("PASS atomic invitation registration, no forged identity, personal fallback or company self-upgrade")


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    run = uuid4().hex[:10]
    with TestClient(app) as client:
        admin = credentials("ops", run)
        with Session(engine()) as db, db.begin():
            create_operator(db, **admin)
        op = login(client, admin)
        request(client, "POST", "/organizations", op, status=404,
                json={"name": "No operator ownership", "owner_email": admin["email"]})
        a, owner = company(client, op, "A", run)
        b, vendor = company(client, op, "B", run)
        c, outsider = company(client, op, "C", run)
        buyer_user, buyer = register(client, "procurement", run)
        seller_user, seller = register(client, "supply", run)
        dual_user, dual = register(client, "dual", run)
        invite(client, owner, a, buyer_user, buyer, "BUYER")
        invite(client, vendor, b, seller_user, seller, "SUPPLIER")
        invite(client, owner, a, dual_user, dual, "BUYER")
        invite(client, vendor, b, dual_user, dual, "SUPPLIER")
        sku = product(client, seller, b, op, run)
        check_registration(client, run, b, vendor, sku)
        shared = order(client, buyer, a, seller, sku)
        other = order(client, outsider, c, seller, sku)
        path = "/orders/" + shared["id"]
        thread = "/rfqs/" + shared["rfq_id"] + "/messages"
        proof = upload(client, path, buyer, "PAYMENT")
        private = path + "/attachments/" + proof["id"]
        leaked = request(client, "GET", path + "/attachments", dual)
        assert not any(item["id"] == proof["id"] for item in leaked), "Active supplier inherited buyer-only proof"
        assert choices(client, buyer) == [(a, "buyer")]
        assert choices(client, seller) == [(b, "supplier")]
        assert choices(client, owner) == [(a, "buyer")]
        assert choices(client, vendor) == [(b, "buyer"), (b, "supplier")]
        assert choices(client, dual) == [(a, "buyer"), (b, "supplier")]
        assert choices(client, op) == [(None, "operator")]
        print("PASS exclusive, dual, owner, supplier registration and independent operator scopes")

        select_workspace(client, buyer, b, "supplier", 403)
        select_workspace(client, seller, b, "buyer", 403)
        select_workspace(client, owner, a, "supplier", 403)
        select_workspace(client, dual, c, "buyer", 403)
        request(client, "POST", "/auth/workspace", dual, status=422,
                json={"organization_id": b, "mode": "supplier", "role": "OWNER"})
        request(client, "GET", path, dual)
        request(client, "GET", private, dual, status=404)
        request(client, "GET", path + "/payment-receipts", dual, status=404)
        request(client, "GET", private + "?organization_id=" + a, dual, status=404)
        request(client, "POST", path + "/contract/confirm", dual, status=404, json={"organization_id": a})
        request(client, "POST", "/rfqs", dual, status=404, json=rfq_payload(a, sku))
        request(client, "POST", "/rfqs", seller, status=403, json=rfq_payload(b, sku))
        request(client, "POST", f"/rfqs/{shared['rfq_id']}/quotes", buyer, status=404, json={
            "unit_price": "1", "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "terms": "Unauthorized buyer quote",
        })
        request(client, "POST", f"/quotes/{shared['quote_id']}/accept", seller, status=404)
        request(client, "POST", path + "/delivery-evidences", buyer, status=404,
                json={"evidence_ref": proof["reference"], "summary": "Unauthorized delivery"})
        request(client, "POST", path + "/acceptance", seller, status=404, json={})
        assert request(client, "GET", path, seller)["state"] == "CONTRACT_PENDING"
        request(client, "GET", "/admin/suppliers", buyer, status=403)
        request(client, "GET", "/suppliers?organization_id=" + a, buyer, status=403)
        request(client, "GET", "/organizations/" + a + "/supplier-notifications", buyer, status=403)
        request(client, "GET", "/organizations/" + b + "/supplier-notifications", dual)
        request(client, "GET", "/orders/" + other["id"], buyer, status=404)
        request(client, "GET", "/orders?organization_id=" + b, buyer, status=404)
        request(client, "GET", "/billing/statements?organization_id=" + c, dual, status=404)
        assert {x["id"] for x in request(client, "GET", "/orders", dual)} == {shared["id"], other["id"]}
        print("PASS wrong organization, role, side, operator, unscoped proof and forged id denied")

        assert request(client, "POST", thread, dual, status=201, json={"body": "supplier reply"})["sender_side"] == "SUPPLIER"
        select_workspace(client, dual, a, "buyer")
        request(client, "GET", private, dual)
        request(client, "GET", "/orders/" + other["id"], dual, status=404)
        request(client, "GET", "/organizations/" + b + "/supplier-notifications", dual, status=404)
        assert [x["id"] for x in request(client, "GET", "/rfqs", dual)] == [shared["rfq_id"]]
        assert [x["order_id"] for x in request(client, "GET", "/billing/statements", dual)] == [shared["id"]]
        assert request(client, "POST", thread, dual, status=201, json={"body": "buyer reply"})["sender_side"] == "BUYER"
        request(client, "POST", thread + "?organization_id=" + b, dual, status=404, json={"body": "invalid"})
        stale = {**dual, "X-AIX-Workspace": f"{b}:supplier"}
        request(client, "POST", thread, stale, status=403, json={"body": "delayed"})
        with Session(engine()) as db:
            assert db.scalar(select(func.count()).select_from(RFQMessage).where(RFQMessage.rfq_id == shared["rfq_id"])) == 2
        print("PASS explicit switch, scoped lists, server-determined sender and delayed requests")

        member_path = "/organizations/" + a + "/members/" + dual_user["id"]
        request(client, "PATCH", member_path, owner, json={"role": "FINANCE"})
        request(client, "GET", path, dual, status=404)
        assert request(client, "GET", "/auth/workspaces", dual)["current"] is None
        select_workspace(client, dual, a, "finance")
        request(client, "GET", private, dual)
        request(client, "POST", "/rfqs", dual, status=403, json=rfq_payload(a, sku))
        request(client, "DELETE", member_path, owner, status=204)
        for url in (path, thread, private, "/orders", "/billing/statements", path + "/statement.csv"):
            request(client, "GET", url, dual, status=404)
        request(client, "POST", thread, dual, status=404, json={"body": "revoked"})
        select_workspace(client, dual, a, "finance", 403)
        select_workspace(client, dual, b, "supplier")
        request(client, "GET", path + "/statement.csv", dual)
        request(client, "GET", private, dual, status=404)
        with Session(engine()) as db:
            assert not db.scalar(select(AuditLog.id).where(AuditLog.actor_id == dual_user["id"],
                                                           AuditLog.action == "rfq.submitted"))
        print("PASS changed/revoked membership fails closed, valid remaining workspace restored explicitly")

        # A now also sells to C. Both sides have the same OWNER and organization ID.
        listing = product(client, owner, a, op, run + "-owner")
        sale = order(client, outsider, c, owner, listing)
        sale_path = "/orders/" + sale["id"]
        sale_proof = upload(client, sale_path, outsider, "PAYMENT")
        assert choices(client, owner) == [(a, "buyer"), (a, "supplier")]
        for mode, visible, hidden in (("buyer", shared, sale), ("supplier", sale, shared)):
            select_workspace(client, owner, a, mode)
            active = {**owner, "X-AIX-Workspace": f"{a}:{mode}"}
            previous = "supplier" if mode == "buyer" else "buyer"
            stale = {**owner, "X-AIX-Workspace": f"{a}:{previous}"}
            assert [row["id"] for row in request(client, "GET", "/orders", owner)] == [visible["id"]]
            assert [row["id"] for row in request(client, "GET", "/rfqs", active)] == [visible["rfq_id"]]
            bills = request(client, "GET", "/billing/statements?organization_id=" + a, active)
            assert [bill["order_id"] for bill in bills] == [visible["id"]]
            assert request(client, "GET", "/orders/" + visible["id"], active)["statement"] == bills[0]
            request(client, "GET", "/orders/" + hidden["id"], owner, status=404)
            request(client, "GET", f"/orders?organization_id={b}&organization_id={a}", owner, status=404)
            request(client, "GET", private, owner, status=200 if mode == "buyer" else 404)
            request(client, "GET", sale_path + "/attachments/" + sale_proof["id"], owner, status=404)
            messages = "/rfqs/" + visible["rfq_id"] + "/messages"
            hidden_messages = "/rfqs/" + hidden["rfq_id"] + "/messages"
            request(client, "POST", hidden_messages, active, status=404, json={"body": "wrong side"})
            request(client, "POST", messages, stale, status=403, json={"body": "stale owner"})
            sent = request(client, "POST", messages, active, status=201, json={"body": mode})
            assert sent["sender_side"] == mode.upper()
            if mode == "buyer":
                request(client, "GET", "/suppliers?organization_id=" + a, owner, status=403)
            else:
                request(client, "POST", "/rfqs", owner, status=403, json=rfq_payload(a, sku))
        with Session(engine()) as db:
            assert not db.scalar(select(RFQMessage.id).where(
                RFQMessage.rfq_id.in_((sale["rfq_id"], shared["rfq_id"])),
                RFQMessage.body.in_(("wrong side", "stale owner")),
            ))
        print("PASS same-organization OWNER switch isolates purchases, sales, messages, proofs and billing")

        personal_user, personal = register(client, "independent", run)
        (subject, mode), = choices(client, personal)
        assert mode == "buyer"
        original = order(client, personal, subject, seller, sku)
        enterprise = request(client, "POST", "/organizations", op, status=201, json={
            "name": "Enterprise " + run, "owner_email": personal_user["email"],
        })["id"]
        assert choices(client, personal) == [(enterprise, "buyer"), (subject, "buyer")]
        assert [row["id"] for row in request(client, "GET", "/orders", personal)] == [original["id"]]
        request(client, "POST", "/rfqs", personal, status=403, json=rfq_payload(subject, sku))
        select_workspace(client, personal, enterprise, "buyer")
        assert request(client, "GET", "/orders", personal) == []
        request(client, "GET", "/orders/" + original["id"], personal, status=404)
        print("PASS existing personal history retained, no silent enterprise switch or new personal RFQ")

        second_login = login(client, admin)
        request(client, "POST", "/auth/password/change", op, status=204,
                json={"current_password": admin["password"], "new_password": uuid4().hex})
        for expired in (op, second_login):
            request(client, "GET", "/auth/workspaces", expired, status=401)
            request(client, "GET", "/orders", expired, status=401)
        print("PASS password change invalidates both authenticated sessions")


if __name__ == "__main__":
    main()
