"""Exercise 0021 -> 0022 on three empty, marked Windows PostgreSQL regression clusters."""

import argparse
from copy import deepcopy
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import aix
from tests.aix07_recovery import (
    PROFILE, PYTHON, ROLE, ROOT, api_snapshot, check_tables, clean_env, fingerprints, native, read_target,
    reject_revision, seed,
)
from tests.scratch import verify_scratch


def environment(root, database, scanner):
    return {**clean_env(), **PROFILE, "AIX_CLAMD_PORT": str(scanner),
            "PYTHONPATH": os.pathsep.join((str(root), str(ROOT))),
            "DATABASE_URL": database.render_as_string(hide_password=False)}


def phase(root, target, action, payload=None):
    _, runtime, scanner = target
    result = subprocess.run([*PYTHON, str(Path(__file__).resolve()), action], cwd=root, check=True,
                            env=environment(root, runtime, scanner), text=True, encoding="utf-8",
                            input=json.dumps(payload), stdout=subprocess.PIPE)
    # The local operator-duty CLI writes progress to the inherited descriptor.
    return json.loads(result.stdout.splitlines()[-1])


def migrate(pg_bin, root, target, revision, *, direction="upgrade", refuse=False, grants=None):
    owner, _, scanner = target
    result = subprocess.run([*PYTHON, "-m", "alembic", direction, revision], cwd=root, capture_output=True,
                            env=environment(root, owner, scanner))
    if refuse:
        assert result.returncode and b"Downgrade would discard" in result.stderr
        return
    assert not result.returncode, result.stderr[-260:]
    native(pg_bin, owner, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-v", f"app_role={ROLE}",
           "-f", str((grants or root) / "ops" / "grant-runtime.sql"))


def backup(pg_bin, root, directory, source, target):
    before, checkpoint = fingerprints(source[0])
    dump = directory / f"synthetic-{checkpoint[0]}.dump"
    assert not dump.exists()
    native(pg_bin, source[0], "pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file", str(dump))
    native(pg_bin, target[0], "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", str(dump))
    native(pg_bin, target[0], "psql", "-X", "-v", "ON_ERROR_STOP=1", "-v", f"app_role={ROLE}",
           "-f", str(root / "ops" / "grant-runtime.sql"))
    restored, restore_head = fingerprints(target[0])
    check_tables(before, restored)
    assert restore_head == checkpoint
    evidence = {"schema": checkpoint[0], "audit_max": checkpoint[1], "sha256": sha256(dump.read_bytes()).hexdigest(),
                "before": before, "restored": restored}
    dump.with_suffix(".json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(f"PASS {checkpoint[0]} backup and fresh restore match all {len(before)} tables, "
          f"{before['orders']['rows']} orders, {before['attachments']['rows']} files, {before['audit_logs']['rows']} audit events")
    return before


def new_records(_):
    from fastapi.testclient import TestClient
    from tests.aix_market_intake import set_market
    from tests.aix_operations import main, staff
    from aix.main import create_app

    main()
    with TestClient(create_app()) as client:
        _, ops = staff(client, "operations")
        set_market(client, ops, "TOKEN_API", True, None)
    return True


def resume(account):
    from fastapi.testclient import TestClient
    from tests.aix_market_intake import markets, set_market
    from tests.aix03_trade import login
    from aix.main import create_app

    with TestClient(create_app()) as client:
        ops = login(client, account)
        setting = markets(client, ops)["TOKEN_API"]
        assert setting["paused"]
        set_market(client, ops, "TOKEN_API", False, setting["updated_at"])
    return True


def paused_snapshot(original):
    result = deepcopy(original)
    for item in result.values():
        if item["detail"]["market"] == "TOKEN_API":
            assert item["detail"]["contract"]["payment_instructions"]
            item["detail"]["contract"]["payment_instructions"] = None
    return result


def example():
    return {"email": f"qa-{uuid4().hex}@example.com", "password": uuid4().hex}


def rehearse(old, pg_bin, directory):
    root = Path(aix.__file__).resolve().parents[1]
    assert root == Path.cwd() != old
    assert json.loads((old / "CANDIDATE.json").read_bytes())["alembic_head"] == "0021"
    targets = [read_target(directory / key / "settings-browser.json", empty=True)
               for key in ("initial", "upgrade", "restored")]
    assert len({owner.port for owner, _, _ in targets}) == 3
    assert all(49152 <= scanner <= 65535 for _, _, scanner in targets)
    source, upgrade, restored = targets
    migrate(pg_bin, old, source, "0021")
    account = example()
    prior = [account, phase(old, source, "seed", account)]
    expected = phase(old, source, "observe", prior)
    before = backup(pg_bin, old, directory, source, upgrade)
    assert "rejected at startup" in phase(root, upgrade, "reject")
    migrate(pg_bin, root, upgrade, "head")
    legacy = set(before) - {"alembic_version"}
    records, head = fingerprints(upgrade[0], tables=legacy, legacy_users=True)
    assert head[0] == "0022"
    check_tables({k: before[k] for k in legacy}, records)
    assert "rejected at startup" in phase(old, upgrade, "reject")
    print(f"PASS 0021 to 0022 preserves all original columns and rows in {len(legacy)} business tables, mismatched apps refuse startup")
    migrate(pg_bin, root, upgrade, "0021", direction="downgrade", grants=old)
    check_tables(before, fingerprints(upgrade[0])[0])
    assert phase(old, upgrade, "observe", prior) == expected
    migrate(pg_bin, root, upgrade, "head")
    assert phase(root, upgrade, "observe", prior) == expected
    print("PASS 0022 -> 0021 -> 0022 before new writes, both order details, timelines, bills, CSV and attachments identical")
    account = example()
    current = [account, phase(root, upgrade, "seed", account)]
    candidate = phase(root, upgrade, "observe", current)
    assert phase(root, upgrade, "new")
    assert phase(root, upgrade, "observe", prior) == paused_snapshot(expected)
    assert phase(root, upgrade, "observe", current) == paused_snapshot(candidate)
    written = fingerprints(upgrade[0])
    assert written[0]["exception_followups"]["rows"] and written[0]["market_intake"]["rows"] == 2
    migrate(pg_bin, root, upgrade, "0021", direction="downgrade", refuse=True)
    assert written == fingerprints(upgrade[0])
    print("PASS downgrade refuses to discard duties, market changes or case history and leaves all data intact")
    backup(pg_bin, root, directory, upgrade, restored)
    assert phase(root, restored, "observe", prior) == paused_snapshot(expected)
    assert phase(root, restored, "observe", current) == paused_snapshot(candidate)
    assert phase(root, restored, "resume", account)
    print("PASS API intake pause hides only payment instructions, survives restore and resumes with review")
    assert phase(root, restored, "observe", prior) == expected
    assert phase(root, restored, "observe", current) == candidate
    check_tables(before, fingerprints(source[0])[0])
    print("PASS restored old and new API trade and compute orders, verified partial refunds and files, untouched source")


def main():
    if not __debug__:
        raise SystemExit("Recovery requires assertions")
    phases = {"seed": seed, "observe": api_snapshot, "reject": lambda _: reject_revision(), "new": new_records, "resume": resume}
    if len(sys.argv) == 2 and sys.argv[1] in phases:
        verify_scratch("DATABASE_URL", "aix", ROLE)
        assert 49152 <= int(os.environ["AIX_CLAMD_PORT"]) <= 65535
        assert all(os.environ[k] == v for k, v in PROFILE.items())
        assert Path(aix.__file__).resolve().parents[1] == Path.cwd()
        with redirect_stdout(StringIO()):
            result = phases[sys.argv[1]](json.load(sys.stdin))
        print(json.dumps(result))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--pg-bin", required=True, type=Path)
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    rehearse(args.baseline.resolve(), args.pg_bin.resolve(), args.directory.resolve())


if __name__ == "__main__":
    main()
