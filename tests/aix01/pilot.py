"""AIX formal pilot isolation verification against a new local PostgreSQL database."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import subprocess
import sys
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from aix.attachments import Attachment
from aix.catalog import Product, Supplier, SupplierEvidence
from aix.db import engine
from aix.fulfillment import Provision, Resource
from aix.identity import Membership, Organization, create_operator
from aix.procurement import Dispute, Order, Payment, PaymentReceipt, Quote, RFQ
from scratch import scratch_url, verify_scratch


def unique_id():
    return str(uuid4())


def insert(db, model, **fields):
    db.execute(model.__table__.insert().values(**fields))


def read_fingerprint(db):
    excluded = {
        "compute_provisions": " - 'opened_at' - 'opening_attachment_id' - 'delivery_owner'",
        "order_payments": " - 'bank_credited_at' - 'compute_capacity_review'",
        "products": " - 'paused_at'",
    }
    result = {}
    for name in ("orders", "order_payments", "compute_provisions", "order_payment_receipts",
                 "products", "compute_resources", "attachments", "organizations", "order_disputes"):
        # New nullable columns are excluded to compare all existing fields across the upgrade.
        queried = db.scalars(text(f"SELECT (to_jsonb(t){excluded.get(name, '')})::text FROM {name} t ORDER BY 1")).all()
        result[name] = tuple(queried)
    return result


def save_pdf(db, *, order_id, kind, label, actor):
    identifier = unique_id()
    payload = f"%PDF-1.4\nSynthetic isolation regression PDF: {label}\n%%EOF\n".encode("ascii")
    insert(db, Attachment, id=identifier, order_id=order_id, kind=kind,
           filename=f"{label}.pdf", content_type="application/pdf", size=len(payload),
           sha256=sha256(payload).hexdigest(), uploaded_by=actor, data=payload)
    return identifier


def fixtures_at_0005(credentials):
    orders = {}
    now = datetime.now(UTC)
    starts = now + timedelta(days=1)
    ends = starts + timedelta(hours=2)
    spec = dict(gpu_model="Local test A100", gpu_count=2, vram_gb=80, physical_region="Lab")
    buyer, seller, supplier, product, resource, rights = [unique_id() for _ in range(6)]
    with Session(engine()) as db:
        operator = create_operator(db, **credentials)
        db.flush()
        for identifier, name in ((buyer, "Local Test Buyer"), (seller, "Local Test Seller")):
            insert(db, Organization, id=identifier, name=name, registration_country="CN")
        insert(db, Membership, organization_id=buyer, user_id=operator.id, role="OWNER")
        insert(db, Supplier, id=supplier, organization_id=seller, name="Local Test Seller",
               market="COMPUTE", status="APPROVED")
        insert(db, SupplierEvidence, id=rights, supplier_id=supplier, kind="COMPUTE_RIGHTS",
               reference="archive/synthetic-rights", valid_until=ends + timedelta(days=1), reviewed_at=now)
        insert(db, Product, id=product, supplier_id=supplier, name="Local Test A100",
               market="COMPUTE", specification=spec, unit="GPU_HOUR", currency="CNY",
               unit_price="2.50", service_region="Lab", status="PUBLISHED", version=1,
               publication_evidence_id=rights)
        insert(db, Resource, id=resource, product_id=product, product_version=1, physical_region="Lab",
               gpu_model=spec["gpu_model"], gpu_count=10, vram_gb=80, ownership_reference="archive/test-ownership",
               rights_valid_until=ends + timedelta(days=1), benchmark_reference="archive/test-benchmark",
               verified_at=now, verified_by=operator.id)
        for label, state in (("bank", "PAYMENT_PENDING"), ("current_gpu", "FULFILLING"),
                             ("old_paid", "PAID"), ("old_provision", "FULFILLING"), ("disputed", "DISPUTED"),
                             ("closed", "COMPLETED")):
            rfq, quote, order = [unique_id() for _ in range(3)]
            snapshot = {
                "product_id": product, "market": "COMPUTE", "currency": "CNY", "unit": "GPU_HOUR",
                "specification": spec, "quantity": "4", "unit_price": "2.50",
            }
            insert(db, RFQ, id=rfq, buyer_organization_id=buyer, supplier_organization_id=seller,
                   product_id=product, quantity="4", requirements=f"Synthetic fixture {label}", state="ACCEPTED")
            insert(db, Quote, id=quote, rfq_id=rfq, amount="10.00", snapshot=snapshot,
                   state="ACCEPTED", expires_at=starts)
            insert(db, Order, id=order, buyer_organization_id=buyer, supplier_organization_id=seller,
                   supplier_id=supplier, rfq_id=rfq, quote_id=quote, market="COMPUTE", state=state,
                   snapshot=snapshot, currency="CNY", amount="10.00")
            orders[label] = order
            if label in {"old_paid", "old_provision", "current_gpu", "disputed", "closed"}:
                insert(db, Payment, order_id=order, channel="local-test-bank",
                       external_reference=f"paid-fixture-{label}", amount="10.00", currency="CNY",
                       evidence_ref="archive/old-receipt.pdf", verified_by=operator.id)
            if label in {"old_provision", "closed"}:
                insert(db, Provision, order_id=order, resource_id=resource, gpu_count=2, starts_at=starts,
                       ends_at=ends, instance_reference=f"legacy-fixture-{label}")
        dispute_id = unique_id()
        insert(db, Dispute, id=dispute_id, order_id=orders["disputed"], previous_order_state="DELIVERED",
               reason="old record with no bank proof")
        orders["dispute_id"] = dispute_id
        buyer_file = save_pdf(db, order_id=orders["bank"], kind="PAYMENT", label="buyer-receipt", actor=operator.id)
        delivery_file = save_pdf(db, order_id=orders["old_provision"], kind="DELIVERY", label="delivery", actor=operator.id)
        receipt = unique_id()
        insert(db, PaymentReceipt, id=receipt, order_id=orders["bank"], attachment_id=buyer_file,
               channel="local-test-bank", external_reference="pending-fixture-bank", currency="CNY",
               amount="10.00", submitted_by=operator.id)
        operator_id = operator.id
        db.commit()
    return orders, operator_id, buyer_file, delivery_file, receipt, resource, starts, ends


def startup_check(title, changes, expected_error=None):
    env = os.environ.copy()
    for key, value in changes.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    command_line = [sys.executable, "-B", "-c", "from aix.main import app; from fastapi.testclient import TestClient; "
                    "c=TestClient(app); c.__enter__(); c.__exit__(None,None,None)"]
    process = subprocess.run(command_line, env=env, capture_output=True, text=True, encoding="utf-8", timeout=25)
    if expected_error is not None:
        assert process.returncode != 0, f"{title}: app accepted rejected startup"
        last_lines = "\n".join(process.stderr.splitlines()[-5:])
        assert expected_error.lower() in last_lines.lower(), (title, last_lines)
        print(f"Formal startup rejected: {title}")
    else:
        assert process.returncode == 0, (title, process.stderr)
        print(f"Formal startup accepted: {title}")


def api(client, method, path, headers=None, *, expected=200, match=None, **kwargs):
    response = client.request(method, f"/api/v1{path}", headers=headers, **kwargs)
    assert response.status_code == expected, (method, path, response.status_code, response.text[:350])
    if match:
        assert match.lower() in response.text.lower(), (method, path, response.text[:350])
    return response.json() if response.content else None


def prepare(fixtures_path):
    if fixtures_path.exists():
        raise SystemExit("Use a new output directory for the pilot fixture")
    credentials = {"email": "pilot-fixture@example.com", "password": token_urlsafe(18)}
    config = Config(str(Path("alembic.ini").resolve()))
    command.upgrade(config, "0005")
    orders, actor, buyer_file, delivery, receipt, resource, starts, ends = fixtures_at_0005(credentials)
    with engine().connect() as db:
        before_migration = read_fingerprint(db)
    command.upgrade(config, "head")
    head = ScriptDirectory.from_config(config).get_current_head()
    with engine().connect() as db:
        assert before_migration == read_fingerprint(db)
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == head
        assert db.scalar(text("SELECT paused FROM pilot_intake WHERE id = 1")) is False
        assert not db.scalar(text("SELECT EXISTS(SELECT FROM products WHERE paused_at IS NOT NULL)"))
    print(f"Legacy schema 0005→{head}: nine business-table fingerprints preserve every original field")

    with engine().begin() as db:
        bank_file_same_bytes = save_pdf(
            db, order_id=orders["bank"], kind="BANK_CREDIT", label="buyer-receipt", actor=actor,
        )
        bank_file_distinct = save_pdf(
            db, order_id=orders["bank"], kind="BANK_CREDIT", label="bank-statement", actor=actor,
        )

        # These fixtures model sufficient bank proof independently of the missing opening evidence.
        for label in ("current_gpu", "old_provision"):
            bank_file = save_pdf(db, order_id=orders[label], kind="BANK_CREDIT", label=f"bank-{label}", actor=actor)
            buyer_payment_file = save_pdf(db, order_id=orders[label], kind="PAYMENT", label=f"receipt-{label}", actor=actor)
            insert(db, PaymentReceipt, id=unique_id(), order_id=orders[label], attachment_id=buyer_payment_file,
                   channel="local-test-bank", external_reference=f"paid-fixture-{label}", currency="CNY",
                   amount="10.00", submitted_by=actor, state="APPROVED", reviewed_by=actor,
                   reviewed_at=datetime.now(UTC), review_note="Synthetic bank proof fixture")
            db.execute(Payment.__table__.update().where(Payment.order_id == orders[label]).values(
                evidence_ref=f"attachment:{bank_file}", bank_credited_at=datetime.now(UTC),
            ))
    fixtures = {
        "orders": orders, "buyer_file": buyer_file, "delivery": delivery, "receipt": receipt,
        "resource": resource, "starts": starts.isoformat(), "ends": ends.isoformat(),
        "bank_file_same_bytes": bank_file_same_bytes, "bank_file_distinct": bank_file_distinct,
        "credentials": credentials,
    }
    fixtures_path.parent.mkdir(parents=True, exist_ok=True)
    with fixtures_path.open("x", encoding="utf-8") as output:
        json.dump(fixtures, output)


def verify(fixtures_path):
    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    orders = fixtures["orders"]
    credentials = fixtures["credentials"]
    with Session(engine()) as db:
        receipt_row = db.get(PaymentReceipt, fixtures["receipt"])
        if receipt_row is None or receipt_row.order_id != orders["bank"] or receipt_row.state != "PENDING":
            raise SystemExit("Verification requires the prepared fixture with its bank receipt still pending")
    startup_check("configured pilot", {})
    startup_check("AIX_ENV missing", {"AIX_ENV": None}, "AIX_ENV")
    startup_check("sandbox mode", {"AIX_ENV": "sandbox"}, "AIX_ENV")
    startup_check("sandbox-specific variable", {"AIX_SANDBOX_DATABASE_URL": "sandbox-value"}, "sandbox")
    scratch_url("AIX_REGRESSION_SANDBOX_URL", "aix_mvp_sandbox", "aix_mvp_sandbox")
    startup_check("sandbox database", {"DATABASE_URL": os.environ["AIX_REGRESSION_SANDBOX_URL"]}, "pilot role")
    startup_check("no database", {"DATABASE_URL": None}, "DATABASE_URL")
    startup_check("no scanner", {"AIX_CLAMD_PORT": None, "AIX_CLAMSCAN": None}, "scanner")
    startup_check("no model provider key", {"AIX_TOKEN_PROVIDER_KEY": None}, "provider")
    startup_check("sample model provider", {"AIX_TOKEN_PROVIDER_URL": "https://sandbox.invalid"}, "provider")

    # Read the normal application only after the scratch database schema and fixtures are prepared.
    from aix.main import app

    buyer_file, delivery, receipt, resource, starts, ends, bank_file_same_bytes, bank_file_distinct = (
        fixtures[key] for key in ("buyer_file", "delivery", "receipt", "resource", "starts", "ends",
                                  "bank_file_same_bytes", "bank_file_distinct")
    )
    with engine().connect() as db:
        before_blocks = read_fingerprint(db)
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/sandbox/evidence.zip").status_code == 404
        assert "sandbox" not in client.get("/").text.lower()
        headers = {"Authorization": "Bearer " + api(client, "POST", "/auth/login", json=credentials)["access_token"]}
        for role in ("operator", "buyer", "supplier"):
            demo = {"email": f"{role}@aix-sandbox.example.com", "password": credentials["password"]}
            api(client, "POST", "/auth/login", expected=422, match="sandbox accounts", json=demo)
            api(client, "POST", "/auth/register", expected=422, match="sandbox accounts", json=demo)
        closed = api(client, "GET", f"/orders/{orders['closed']}", headers)
        assert closed["state"] == "COMPLETED" and closed["payment"]["bank_credited_at"] is None
        assert closed["statement"]["verified_paid"] == "10.00"
        old_provision = api(client, "GET", f"/compute/orders/{orders['closed']}/provisioning", headers)
        assert old_provision["opened_at"] is None and old_provision["opening_attachment_id"] is None
        review = f"/orders/{orders['bank']}/payment-receipts/{receipt}/review"
        approval = {"decision": "APPROVE", "note": "Synthetic isolated regression"}
        api(client, "POST", review, headers, expected=422, match="credit", json=approval)
        bank = {"channel": "local-test-bank", "external_reference": "pending-fixture-bank",
                "amount": "10.00", "currency": "CNY", "credited_at": datetime.now(UTC).isoformat()}
        for identifier in (buyer_file, bank_file_same_bytes):
            api(client, "POST", review, headers, expected=422,
                json={**approval, "bank_credit": {**bank, "evidence_ref": f"attachment:{identifier}"}})
        api(client, "POST", review, headers, expected=422, match="match",
            json={**approval, "bank_credit": {**bank, "amount": "9.99", "evidence_ref": f"attachment:{bank_file_distinct}"}})
        pending, = api(client, "GET", f"/orders/{orders['bank']}/payment-receipts", headers)
        assert pending["state"] == "PENDING"
        assert api(client, "GET", f"/orders/{orders['bank']}", headers)["payment"] is None
        api(client, "POST", f"/compute/orders/{orders['current_gpu']}/provisioning", headers,
            expected=422, match="opening", json={"resource_id": resource, "instance_reference": "new-synthetic",
                                                 "starts_at": starts, "ends_at": ends})
        api(client, "GET", f"/compute/orders/{orders['current_gpu']}/provisioning", headers, expected=404)
        api(client, "POST", f"/orders/{orders['old_provision']}/delivery-evidences", headers, expected=409, match="opening proof",
            json={"evidence_ref": f"attachment:{delivery}", "summary": "old proof fixture must not advance"})
        api(client, "POST", f"/orders/{orders['old_paid']}/start-fulfillment", headers, expected=409, match="receiving account credit")
        api(client, "POST", f"/orders/{orders['disputed']}/disputes/{orders['dispute_id']}/resolve", headers,
            expected=409, match="receiving account credit", json={"decision": "synthetic re-delivery", "redeliver": True})
        api(client, "POST", f"/orders/{orders['bank']}/payment-receipts", headers, expected=422,
            json={**bank, "channel": "AIX-SANDBOX", "external_reference": "AIX-SANDBOX-TEST",
                  "evidence_ref": f"attachment:{buyer_file}"})
    with engine().connect() as db:
        assert before_blocks == read_fingerprint(db)
    print("Formal evidence: missing/duplicated/mismatched bank evidence, missing GPU opening info, sandbox transaction, and proofless legacy transition blocked")
    print("Historical GET preserved COMPLETED/order payment/provision; all nine business-table fingerprints unchanged after blocked actions")

    # A known good synthetic credit proves the formal API allows an independently evidenced approval.
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + api(client, "POST", "/auth/login", json=credentials)["access_token"]}
        approval["bank_credit"] = {**bank, "evidence_ref": f"attachment:{bank_file_distinct}"}
        approved = api(client, "POST", review, headers, json=approval)
        assert approved["state"] == "APPROVED", approved
        advanced = api(client, "POST", f"/orders/{orders['bank']}/start-fulfillment", headers)
        assert advanced["state"] == "FULFILLING", advanced
        paid = api(client, "GET", f"/orders/{orders['bank']}", headers)
        assert paid["payment"]["evidence_ref"] == approval["bank_credit"]["evidence_ref"] and paid["payment"]["bank_credited_at"]
        assert paid["statement"]["verified_paid"] == "10.00" and paid["statement"]["verified_refunded"] == "0.00"
    print("Formal synthetic positive control: independent bank attachment approved, CNY 10.00 booked in scratch business record, fulfillment enabled")


if __name__ == "__main__":
    stage = os.environ["AIX_REGRESSION_STAGE"]
    if stage not in {"prepare", "verify"}:
        raise SystemExit("Select pilot-prepare or pilot-verify")
    role = "aix_regression_owner" if stage == "prepare" else "aix_regression"
    verify_scratch("DATABASE_URL", "aix", role, empty=(stage == "prepare"))
    fixtures_path = Path(os.environ["AIX_REGRESSION_OUTPUT"]) / "pilot-fixtures.json"
    if stage == "prepare":
        prepare(fixtures_path)
    else:
        verify(fixtures_path)
