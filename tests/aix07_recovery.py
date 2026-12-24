"""Rehearse AIX-07 recovery using two marked, disposable PostgreSQL clusters."""

import argparse
from contextlib import redirect_stdout
from csv import DictReader
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, text

from tests.scratch import scratch_url, verify_scratch


ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "0011"
ROLE = "aix_regression"
OWNER = "aix_regression_owner"
PROFILE = {
    "AIX_ENV": "pilot",
    "AIX_TOKEN_PRODUCT_ID": "dcf803d1-faf7-4d73-a2ce-c0f03d60381e",
    "AIX_TOKEN_PROVIDER_URL": "https://aix-regression.invalid/v1/chat/completions",
    "AIX_TOKEN_PROVIDER_KEY": "qa-unused-key",
    "AIX_TOKEN_PROVIDER_MODEL": "qa-text",
    "AIX_TOKEN_PROVIDER_ID": "qa-provider",
    "AIX_TOKEN_PROVIDER_MODEL_VERSION": "local-v1",
    "AIX_TOKEN_PROVIDER_REGION": "qa-data-region",
    "AIX_TOKEN_PROVIDER_RATE_VERSION": "qa-rates-v1",
    "AIX_TOKEN_PROVIDER_CURRENCY": "USD",
    "AIX_TOKEN_INPUT_RATE_PER_MILLION": "1",
    "AIX_TOKEN_OUTPUT_RATE_PER_MILLION": "2",
}
PYTHON = [sys.executable, "-B", "-u", "-X", "utf8"]
REQUIRED_TABLES = {
    "orders", "order_contracts", "order_payments", "order_payment_receipts", "order_refunds",
    "attachments", "audit_logs", "token_usage", "compute_provisions", "compute_reservations",
}


def read_target(path, port=None, *, empty=False):
    settings = json.loads(path.read_text(encoding="utf-8-sig"))
    scanner = int(settings["scanner"])
    if not 1024 <= scanner <= 65535 or scanner in {13310, 13311}:
        raise SystemExit("Use a dedicated loopback regression scanner")
    with patch.dict(os.environ, {
        "AIX07_OWNER_URL": settings["migration"], "AIX07_RUNTIME_URL": settings["pilot"],
    }):
        owner_port = scratch_url("AIX07_OWNER_URL", "aix", OWNER).port
        runtime_port = scratch_url("AIX07_RUNTIME_URL", "aix", ROLE).port
        if owner_port != runtime_port or (port is not None and (owner_port != port or scanner != 13327)):
            raise SystemExit("Use both roles for the same isolated database and its QA scanner")
        owner = verify_scratch("AIX07_OWNER_URL", "aix", OWNER, empty=empty)
        runtime = verify_scratch("AIX07_RUNTIME_URL", "aix", ROLE, empty=empty)
    return owner, runtime, scanner


def clean_env():
    return {key: value for key, value in os.environ.items()
            if not key.upper().startswith(("AIX_", "PG", "PYTHON"))
            and key.upper() not in {"DATABASE_URL", "DATABASE_URL_FILE"}}


def run_phase(database, scanner, phase, payload=None, *, root=ROOT):
    env = {**clean_env(), **PROFILE, "DATABASE_URL": database.render_as_string(hide_password=False),
           "AIX_CLAMD_PORT": str(scanner), "AIX07_EXPECTED_ROOT": str(root),
           "PYTHONPATH": os.pathsep.join((str(root), str(ROOT)))}
    # Explicitly resolve only the app from the chosen source directory. The saved baseline has no AIX-07 test.
    result = subprocess.run([*PYTHON, str(Path(__file__).resolve()), phase], cwd=root, env=env, check=True,
                            text=True, encoding="utf-8", input=json.dumps(payload), stdout=subprocess.PIPE)
    return json.loads(result.stdout)


def native(pg_bin, database, command, *args):
    env = {**clean_env(), "PGPASSWORD": database.password}
    subprocess.run([str(pg_bin / f"{command}.exe"), "--host", database.host, "--port", str(database.port),
                    "--username", database.username, "--dbname", database.database, "--no-password", *args],
                   check=True, env=env)


def migrate(database, scanner, target, *, direction="upgrade"):
    env = {**clean_env(), **PROFILE, "DATABASE_URL": database.render_as_string(hide_password=False),
           "AIX_CLAMD_PORT": str(scanner)}
    subprocess.run([*PYTHON, "-m", "alembic", direction, target], check=True, cwd=ROOT, env=env)


def grant_runtime(pg_bin, database):
    native(pg_bin, database, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-v", f"app_role={ROLE}",
           "-f", str(ROOT / "ops" / "grant-runtime.sql"))


def fingerprints(database, *, tables=None, audit_max=None, legacy_products=False, legacy_users=False):
    engine = create_engine(database, hide_parameters=True)
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
            if tables is None:
                tables = connection.scalars(text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
                )).all()
            records = {}
            for table in tables:
                name = connection.dialect.identifier_preparer.quote_identifier(table)
                where = "WHERE v.id <= :audit_max" if table == "audit_logs" and audit_max is not None else ""
                record = "to_jsonb(v) - 'paused_at'" if legacy_products and table == "products" else "to_jsonb(v)"
                if legacy_users and table == "users":
                    record = "to_jsonb(v) - 'operator_duty'"
                digest, count = sha256(), 0
                for row in connection.scalars(text(
                    f'SELECT ({record})::text FROM public.{name} AS v {where} ORDER BY ({record})::text COLLATE "C"'
                ), {"audit_max": audit_max}):
                    digest.update(row.encode("utf-8") + b"\n")
                    count += 1
                records[table] = {"rows": count, "sha256": digest.hexdigest()}
            checkpoint = connection.execute(text(
                "SELECT (SELECT version_num FROM public.alembic_version),"
                " (SELECT coalesce(max(id),0) FROM public.audit_logs)"
            )).one()
            return records, tuple(checkpoint)
    finally:
        engine.dispose()


def check_tables(expected, observed):
    mismatch = sorted(name for name in expected.keys() | observed.keys() if expected.get(name) != observed.get(name))
    assert not mismatch, f"Restored record fingerprints differ for {mismatch}"


def seed(account):
    from sqlalchemy.orm import Session

    from aix.db import engine
    from aix.identity import create_operator
    from tests import aix03_trade as trade
    from tests import aix06_after_sales as after_sales

    with patch("httpx.stream", side_effect=AssertionError("Upstream network disabled")), patch(
        "aix.token.call_provider", side_effect=trade.mock_provider
    ), trade.TestClient(trade.app) as client:
        with Session(engine()) as db:
            create_operator(db, **account)
            db.commit()
        operator = trade.login(client, account)
        company, buyer = trade.create_company(client, operator, "AIX-07 synthetic recovery buyer")
        supplier_company, seller = trade.create_company(client, operator, "AIX-07 synthetic recovery supplier")
        finance_account = trade.credentials()
        trade.request(client, "POST", "/auth/register", status=201, json=finance_account)
        finance = trade.login(client, finance_account)
        invitation = trade.request(client, "POST", f"/organizations/{company}/invitations", buyer, status=201,
                                   json={"email": finance_account["email"], "role": "FINANCE"}).json()
        trade.request(client, "POST", "/organization-invitations/accept", finance, status=201,
                      json={"invitation_code": invitation["invitation_code"]})
        products = [trade.product(client, supplier_company, seller, operator, market)
                    for market in ("TOKEN_API", "COMPUTE")]
        os.environ["AIX_TOKEN_PRODUCT_ID"] = products[0]["id"]
        orders = [trade.contract(client, trade.accept_concurrently(client, sku, company, buyer, seller),
                                 buyer, finance, seller, operator) for sku in products]
        reference = str(uuid4())
        pending = [trade.receipt(client, order, buyer, operator, reference) for order in orders]
        for index, order in enumerate(orders):
            trade.check_bad_bank_proof(client, order, buyer, operator, pending[index],
                                      pending[1 - index][1]["bank_credit"]["evidence_ref"])
        trade.approve_competing_receipts(client, orders, pending, buyer, operator)
        for order, sku in zip(orders, products, strict=True):
            trade.complete_trade(client, order, sku, buyer, seller, operator)
        compute = orders[1]
        refund = after_sales.refund_request(client, compute, buyer, "3.25")
        assert after_sales.review(client, refund, operator)["state"] == "APPROVED"
        proof = trade.upload(client, f"/orders/{compute['id']}", "REFUND", operator)
        confirmed = after_sales.refund_confirmation(client, refund, operator, after_sales.confirmation(
            str(uuid4()), proof, "3.25", compute["currency"],
        ))
        assert confirmed["state"] == "PROCESSED"
        after_sales.verify_ledger(client, compute, buyer, "COMPLETED", compute["amount"], "3.25", "PARTIALLY_REFUNDED")
    return [order["id"] for order in orders]


def api_snapshot(payload):
    from tests.aix03_trade import TestClient, app, login, request

    account, order_ids = payload
    result = {}
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        operator = login(client, account)
        for order_id in order_ids:
            path = f"/orders/{order_id}"
            detail = request(client, "GET", path, operator).json()
            params = {"organization_id": detail["buyer_organization_id"]}
            billed, = (row for row in request(client, "GET", "/billing/statements", operator, params=params).json()
                       if row["order_id"] == order_id)
            csv = request(client, "GET", f"{path}/statement.csv", operator, params=params)
            row, = DictReader(StringIO(csv.text))
            assert detail["statement"] == billed == row
            assert detail["state"] == "COMPLETED" and detail["contract"] and detail["payment"]
            assert billed["verified_refunded"] == ("3.25" if detail["market"] == "COMPUTE" else "0.00")
            timeline = request(client, "GET", f"{path}/timeline", operator, params={"limit": 100, **params}).json()
            files = request(client, "GET", f"{path}/attachments", operator, params=params).json()
            assert {"CONTRACT", "PAYMENT", "BANK_CREDIT", "DELIVERY"} <= {file["kind"] for file in files}
            for file in files:
                body = request(client, "GET", f"{path}/attachments/{file['id']}", operator, params=params).content
                assert len(body) == file["size"] and sha256(body).hexdigest() == file["sha256"], file["id"]
            result[order_id] = {"detail": detail, "csv_sha256": sha256(csv.content).hexdigest(), "timeline": timeline,
                                "attachments": files}
    return result


def reject_revision():
    from fastapi.testclient import TestClient
    from aix.main import app

    try:
        with TestClient(app):
            raise AssertionError("An incompatible release started")
    except RuntimeError as error:
        assert "release Alembic revision" in str(error), str(error)
    return "release Alembic revision rejected at startup"


def report_api(evidence, snapshot):
    for order_id, proof in snapshot.items():
        detail = proof["detail"]
        evidence.append({"order_id": order_id, "market": detail["market"], **detail["statement"],
                         "csv_sha256": proof["csv_sha256"], "timeline_rows": len(proof["timeline"]),
                         "attachment_hashes": {item["id"]: item["sha256"] for item in proof["attachments"]}})


def rehearse(args):
    if not __debug__:
        raise SystemExit("Run recovery without Python optimization")
    source, source_web, scanner = read_target(args.source_settings, 55508)
    target, target_web, _ = read_target(args.restore_settings, 55509, empty=True)
    if (args.baseline_root.resolve() == ROOT or not (args.baseline_root / "alembic.ini").is_file()
        or not (args.baseline_root / "aix" / "main.py").is_file()):
        raise SystemExit("An independent copy of the pre-AIX07 source is required for rollback")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    dump = args.output_dir / "aix07.synthetic.dump"
    account = {"email": f"aix07-{uuid4().hex}@example.com", "password": uuid4().hex}
    print("Seeding source with two completed synthetic trades and a verified partial refund")
    orders = run_phase(source_web, scanner, "seed", account)
    print("PASS seed: Token and Compute completed; approved and independently verified partial refund")
    payload = [account, orders]
    before_api = run_phase(source_web, scanner, "observe", payload)
    before, source_checkpoint = fingerprints(source)
    assert REQUIRED_TABLES <= before.keys() and all(before[table]["rows"] for table in REQUIRED_TABLES)

    native(args.pg_bin, source, "pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file", str(dump))
    native(args.pg_bin, target, "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", str(dump))
    grant_runtime(args.pg_bin, target)
    restored, target_checkpoint = fingerprints(target)
    check_tables(before, restored)
    assert target_checkpoint == source_checkpoint
    print(f"PASS restore identical: {len(before)} tables, {before['audit_logs']['rows']} audit events, "
          f"{before['attachments']['rows']} PostgreSQL attachment rows")
    assert run_phase(target_web, scanner, "observe", payload) == before_api
    print("PASS restored API detail, bill listing and CSV, timeline, and downloaded bytes match")

    print("Rerunning Token and Compute on the restored release")
    replay = run_phase(target_web, scanner, "seed", {"email": f"aix07-replay-{uuid4().hex}@example.com",
                                                    "password": uuid4().hex})
    assert len(set(orders + replay)) == 4
    print("PASS Token and Compute completed on the restored release")
    assert "rejected at startup" in run_phase(target_web, scanner, "reject", root=args.baseline_root)
    print("PASS previous application rejects the current schema")
    prior, rollback_checkpoint = fingerprints(target, legacy_products=True)
    migrate(target, scanner, PREVIOUS_REVISION, direction="downgrade")
    downgraded, old_checkpoint = fingerprints(target)
    assert old_checkpoint == (PREVIOUS_REVISION, rollback_checkpoint[1])
    assert set(downgraded) == set(prior) - {"pilot_intake"}
    preserved = set(downgraded) - {"alembic_version"}
    check_tables({table: prior[table] for table in preserved}, {table: downgraded[table] for table in preserved})
    assert "rejected at startup" in run_phase(target_web, scanner, "reject")
    assert run_phase(target_web, scanner, "observe", payload, root=args.baseline_root) == before_api
    print("PASS rollback: AIX-07 app refuses 0011 and AIX-06 app reads identical order, CSV, attachment and audit evidence")

    migrate(target, scanner, "head")
    grant_runtime(args.pg_bin, target)
    upgraded, final_checkpoint = fingerprints(target, tables=preserved - {"auth_sessions"},
                                              audit_max=rollback_checkpoint[1], legacy_products=True)
    check_tables({table: prior[table] for table in upgraded}, upgraded)
    assert final_checkpoint[0] == source_checkpoint[0] and final_checkpoint[1] > rollback_checkpoint[1]
    assert run_phase(target_web, scanner, "observe", payload) == before_api
    print("PASS re-upgrade: business rows and existing audit preserved; order, bill and attachments readable")
    final_replay = run_phase(target_web, scanner, "seed", {"email": f"aix07-final-{uuid4().hex}@example.com",
                                                          "password": uuid4().hex})
    assert len(set(orders + replay + final_replay)) == 6
    check_tables(before, fingerprints(source)[0])
    evidence = {"source_port": source.port, "restore_port": target.port, "source_revision": source_checkpoint[0],
                "rollback_revision": PREVIOUS_REVISION, "archive_sha256": sha256(dump.read_bytes()).hexdigest(),
                "source_tables": before, "restored_tables": restored, "orders": [],
                "restored_replay_order_ids": replay, "post_rollback_replay_order_ids": final_replay}
    report_api(evidence["orders"], before_api)
    (args.output_dir / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    for row in evidence["orders"]:
        print(f"{row['market']} {row['order_id']}: {row['order_state']}, "
              f"{row['currency']} {row['verified_paid']} verified paid, {row['verified_refunded']} verified refunded, "
              f"{len(row['attachment_hashes'])} verified file hashes")
    print("PASS Token and Compute completed after rollback and re-upgrade; source unchanged during rehearsal")
    print("AIX-07 backup, restore and rollback: 8 passed, 0 failed, 0 skipped")


def main():
    phases = {"seed": seed, "observe": api_snapshot, "reject": lambda _: reject_revision()}
    if len(sys.argv) == 2 and sys.argv[1] in phases:
        if (not __debug__ or os.environ.get("AIX_CLAMD_PORT") != "13327"
            or os.environ.get("AIX_TOKEN_PROVIDER_URL") != PROFILE["AIX_TOKEN_PROVIDER_URL"]
            or scratch_url("DATABASE_URL", "aix", ROLE).port not in {55508, 55509}):
            raise SystemExit("Recovery subprocess requires the isolated PostgreSQL and synthetic provider/scanner")
        import aix

        assert Path(aix.__file__).resolve().parents[1] == Path(os.environ["AIX07_EXPECTED_ROOT"])
        verify_scratch("DATABASE_URL", "aix", ROLE)
        with redirect_stdout(sys.stderr):
            result = phases[sys.argv[1]](json.load(sys.stdin))
        print(json.dumps(result))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source-settings", "restore-settings", "baseline-root", "pg-bin", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    rehearse(parser.parse_args())


if __name__ == "__main__":
    main()
