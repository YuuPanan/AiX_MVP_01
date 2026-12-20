"""Check multi-company invitation acceptance against the local regression cluster."""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_permissions import credentials, login, register, request
from tests.scratch import verify_scratch


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    run_id = uuid4().hex[:10]
    with TestClient(app) as client:
        account = credentials("operator", run_id)
        with Session(engine()) as db, db.begin():
            create_operator(db, **account)
        operator = login(client, account)
        owner_user, owner = register(client, "owner", run_id)
        member_user, member = register(client, "member", run_id)
        original, target = [
            request(client, "POST", "/organizations", operator, status=201,
                    json={"name": name + run_id, "owner_email": user["email"]})
            for name, user in (("A Existing ", member_user), ("Z Invited ", owner_user))
        ]
        path = f"/organizations/{target['id']}"
        invite = request(client, "POST", path + "/invitations", owner, status=201,
                         json={"email": member_user["email"], "role": "BUYER"})
        code = {"invitation_code": invite["invitation_code"]}
        accept = "/organization-invitations/accept"
        request(client, "POST", accept, owner, status=404, json=code)
        request(client, "GET", path, member, status=404)
        joined = request(client, "POST", accept, member, status=201, json=code)
        assert joined == {"user_id": member_user["id"], "email": member_user["email"],
                          "role": "BUYER", "organization_id": target["id"]}
        assert request(client, "GET", "/organizations", member) == [original, {**target, "role": "BUYER"}]
        request(client, "POST", accept, member, status=404, json=code)
        request(client, "GET", path + "/members", member, status=403)
        roster = request(client, "GET", path + "/members", owner)
        assert all(set(row) == {"user_id", "email", "role"} for row in roster)
        request(client, "DELETE", path + "/members/" + member_user["id"], owner, status=204)
        request(client, "GET", path, member, status=404)
        assert request(client, "GET", "/organizations", member) == [original]
    print("PASS invited company selected explicitly, one-use invitation, roster scope and revocation")


if __name__ == "__main__":
    main()
