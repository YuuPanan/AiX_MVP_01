"""Verify a frozen pilot candidate with fresh and restored scratch databases."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.aix07_recovery import (
    PROFILE, ROOT, api_snapshot, check_tables, clean_env, fingerprints, grant_runtime,
    migrate, native, read_target, report_api, seed,
)


def use_runtime(database, scanner, operation, argument):
    env = {**clean_env(), **PROFILE, "DATABASE_URL": database.render_as_string(hide_password=False),
           "AIX_CLAMD_PORT": str(scanner)}
    with patch.dict(os.environ, env, clear=True):
        from aix.db import engine

        try:
            return operation(argument)
        finally:
            if engine.cache_info().currsize:
                engine().dispose()
                engine.cache_clear()


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("source-settings", "empty-settings", "restore-settings", "pg-bin", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    output = args.output_dir
    if not __debug__ or output.drive.casefold() != ROOT.drive.casefold() or output.is_relative_to(ROOT):
        parser.error("Enable assertions and write artifacts outside the source tree on the project drive")

    with patch.dict(os.environ, clean_env(), clear=True):
        source, source_web, scanner = read_target(args.source_settings)
        fresh, _, fresh_scanner = read_target(args.empty_settings, empty=True)
        target, target_web, target_scanner = read_target(args.restore_settings, empty=True)
    if len({source.port, fresh.port, target.port}) != 3 or scanner != fresh_scanner or scanner != target_scanner:
        parser.error("Provide three dedicated local clusters and the same QA scanner")
    output.mkdir()
    revision = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
    migrate(fresh, scanner, "head")
    grant_runtime(args.pg_bin, fresh)
    _, fresh_checkpoint = fingerprints(fresh)
    assert fresh_checkpoint == (revision, 0)
    print(f"PASS fresh PostgreSQL migrated to {revision} and runtime grants applied")

    account = {"email": f"candidate-{uuid4().hex}@example.com", "password": uuid4().hex}
    orders = use_runtime(source_web, scanner, seed, account)
    observed = use_runtime(source_web, scanner, api_snapshot, [account, orders])
    before, checkpoint = fingerprints(source)
    assert checkpoint[0] == revision
    dump = output / "candidate.synthetic.dump"
    native(args.pg_bin, source, "pg_dump", "--format=custom", "--no-owner", "--no-acl", "--file", str(dump))
    native(args.pg_bin, target, "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", str(dump))
    grant_runtime(args.pg_bin, target)
    after, restored_checkpoint = fingerprints(target)
    check_tables(before, after)
    assert restored_checkpoint == checkpoint
    print(f"PASS restored {len(after)} tables, including {after['attachments']['rows']} attachment rows and historical orders")

    assert use_runtime(target_web, scanner, api_snapshot, [account, orders]) == observed
    print("PASS restore preserved Token/Compute orders, contract, paid/refunded amounts, CSV and downloaded SHA-256")
    replay_account = {"email": f"candidate-replay-{uuid4().hex}@example.com", "password": uuid4().hex}
    replay = use_runtime(target_web, scanner, seed, replay_account)
    assert len(set(orders + replay)) == 4
    check_tables(before, fingerprints(source)[0])
    print("PASS Token and Compute completed again on the restored candidate; source fingerprints stayed identical")

    evidence = {"revision": revision, "archive_sha256": sha256(dump.read_bytes()).hexdigest(),
                "tables": before, "orders": [], "replay_order_ids": replay}
    report_api(evidence["orders"], observed)
    (output / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print("AIX candidate migration and recovery: 4 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
