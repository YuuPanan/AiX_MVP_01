"""Offline duty rehearsal, staff privacy, stale changes, and unresolved handovers."""

from datetime import UTC, datetime, timedelta
import json
import subprocess
import sys

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aix.db import engine
from aix.main import create_app
from aix.models import AuditLog, LoginSession, User
from aix.services.accounts import create_operator
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix03_trade import product, queue
from tests.aix_operations import staff
from tests.scratch import verify_scratch


def counts():
    with Session(engine()) as db:
        return [db.scalar(select(func.count()).select_from(t)) for t in (User, LoginSession, AuditLog)]


def command(action, email, *options, status=0):
    result = subprocess.run([sys.executable, "-B", "-m", "aix", action, email, *options],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == status and email.lower() not in (result.stdout + result.stderr).lower()
    assert "Traceback" not in result.stderr
    return result.stdout


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    with TestClient(create_app()) as client:
        op = credentials()
        before = counts()
        plan = json.loads(command("operator-plan", op["email"].upper(), "--duty", "operations"))
        assert plan["action"] == "create" and plan["after"]["operations"] == plan["before"]["operations"] + 1
        assert counts() == before
        command("operator-plan", "invalid", "--duty", "operations", status=2)
        command("operator-plan", "unused@aix-sandbox.example.com", "--duty", "finance", status=2)
        command("operator-plan", op["email"], "--duty", "disabled", status=2)
        with Session(engine()) as db:
            create_operator(db, **op, duty="operations")
            db.commit()
        ops = login(client, op)
        _, successor = staff(client, "operations")
        _, finance = staff(client, "finance")
        report = request(client, "GET", "/admin/system/checks", ops).json()
        assert report["staff"]["operations"] >= 2 and report["staff"]["finance"] >= 1
        assert "@example.com" not in str(report)
        company, buyer = create_company(client, ops, "QA buyer")
        buyer_email = request(client, "GET", "/users/me", buyer).json()["email"]
        command("operator-plan", buyer_email, "--duty", "finance", status=2)
        provider, seller = create_company(client, ops, "QA seller")
        sku = product(client, provider, seller, ops, "TOKEN_API")
        quote = issue_quote(client, rfq_body(company, sku["id"]), buyer, seller)
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        item = queue(client, ops, order, "PENDING_CONTRACT")
        claim = f"/admin/orders/{order['id']}/follow-up"
        body = {key: item[key] for key in ("opened_at", "kind", "record_id")}
        body.update(expected_version=0, due_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    next_step="Check the signed copy")
        request(client, "PUT", claim, ops, json=body)
        before = counts()
        plan = json.loads(command("operator-plan", op["email"], "--duty", "finance"))
        assert plan["action"] == "change" and plan["current"] == "operations" and plan["sessions"] == 1
        assert plan["open_cases"] == plan["handover"] == 1 and plan["after"]["operations"] >= 1
        assert counts() == before
        same = json.loads(command("operator-plan", op["email"], "--duty", "operations"))
        assert same["action"] == "unchanged" and same["handover"] == same["sessions"] == 0
        args = ("--duty", "finance", "--reason", "Synthetic ticket", "--expected-duty")
        command("operator-duty", op["email"], *args, "admin", status=2)
        request(client, "GET", "/users/me", ops)
        assert counts() == before
        command("operator-duty", op["email"], *args, "operations")
        request(client, "GET", "/users/me", ops, status=401)
        print("PASS staff counts, dry run without writes or private data, no customer promotion, stale change and revocation")

        def handovers(user):
            result = request(client, "GET", "/admin/orders/exception-list", user, params={"assignment": "handover"}).json()
            assert result["total"] == result["assignments"]["handover"]
            return [row for row in result["items"] if row["order_id"] == order["id"]]

        assert handovers(successor) and not handovers(finance)
        body.update(expected_version=1)
        request(client, "PUT", claim, successor, status=409, json=body)
        request(client, "PUT", claim, successor, json={**body, "take_over": True})
        assert not handovers(successor)
        print("PASS role-incompatible pending work remains visible to the appropriate duty until explicit transfer")


if __name__ == "__main__":
    main()
