"""Validate the supported Web entry and its restricted DB credentials on scratch PostgreSQL."""

from argparse import ArgumentParser
import json
from pathlib import Path
from socket import socket
import subprocess
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import httpx
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from tests.aix07_recovery import PROFILE, PYTHON, ROOT, clean_env, read_target
from tests.scratch import LOCAL_WEB_LIMITS


def forbidden_writes(runtime):
    engine = create_engine(runtime, hide_parameters=True)
    try:
        for statement in (
            "CREATE TABLE public.aix07_unexpected (id int)",
            "CREATE TEMP TABLE aix07_unexpected (id int)",
            "UPDATE public.audit_logs SET action = 'unexpected' WHERE false",
            "DELETE FROM public.audit_logs WHERE false",
            "TRUNCATE public.audit_logs",
            "UPDATE public.attachments SET filename = 'unexpected' WHERE false",
            "UPDATE public.alembic_version SET version_num = 'unexpected' WHERE false",
            "DELETE FROM public.pilot_intake WHERE false",
        ):
            with engine.connect() as connection:
                try:
                    connection.exec_driver_sql(statement)
                except ProgrammingError as error:
                    assert error.orig.sqlstate == "42501", statement
                else:
                    raise AssertionError(f"Runtime role can execute {statement}")
    finally:
        engine.dispose()
    print("PASS runtime role rejected 8 DDL and protected-table operations (42501)")


def start_checks(env, owner, db_secret):
    for override, message in (
        ({"DATABASE_URL_FILE": None, "DATABASE_URL": owner.render_as_string(hide_password=False)}, "restricted database runtime role"),
        ({"DATABASE_URL": "do-not-leak-dual-dsn"}, "Set DATABASE_URL"),
        ({"AIX_TOKEN_PROVIDER_KEY": "do-not-leak-dual-key"}, "valid model provider configuration"),
        ({"DATABASE_URL_FILE": str(db_secret.with_name("missing.secret"))}, "Set DATABASE_URL"),
    ):
        settings = {**env, **override}
        result = subprocess.run(
            [*PYTHON, "-m", "aix", "serve"], cwd=ROOT,
            env={name: value for name, value in settings.items() if value is not None},
            capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        logs = result.stdout + result.stderr
        assert result.returncode != 0 and message in logs, logs
        assert not any(secret in logs for secret in (
            owner.password, env["AIX_TOKEN_PROVIDER_KEY_FILE"], "do-not-leak-dual-dsn", "do-not-leak-dual-key",
        )), "Secret material was exposed in startup output"
    print("PASS owner login, ambiguous secret sources and missing credential file fail startup without exposing secrets")


def exercise_web(env, runtime, fixtures, output, provider_key):
    with socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    log_path = output / "web.log"
    with log_path.open("wb") as log, httpx.Client(
        base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5, limits=httpx.Limits(**LOCAL_WEB_LIMITS)
    ) as client:
        server = subprocess.Popen([*PYTHON, "-m", "aix", "serve", "--port", str(port)], cwd=ROOT,
                                  env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = monotonic() + 15
            while server.poll() is None and monotonic() < deadline:
                try:
                    if client.get("/healthz").json() == {"status": "ok"}:
                        break
                except httpx.TransportError:
                    sleep(0.1)
            else:
                raise AssertionError(f"Pilot Web startup failed. Inspect {log_path}")
            ready = client.get("/readyz")
            assert ready.status_code == 200 and ready.json() == {
                "status": "ok", "checks": {"database": "ok", "scanner": "ok"},
            }, ready.text
            index = client.get("/")
            assert index.status_code == 200 and "AIX" in index.text and "Content-Security-Policy" in index.headers
            favicon = "/source/design/aix_favicon.svg"
            for page in (index, client.get("/source/"), client.get("/mobile/")):
                assert page.status_code == 200 and f'rel="icon" type="image/svg+xml" href="{favicon}"' in page.text
            assert client.head(favicon).status_code == 200
            for script in (ROOT / "AIX-UI-SVG-Sources/app").glob("*.js"):
                served = client.get(f"/source/app/{script.name}")
                assert served.status_code == 200 and served.content == script.read_bytes(), script.name
                assert "javascript" in served.headers["content-type"]
            # Design boards contain simulated phone controls. Only individual icons belong on the site.
            design = ROOT / "AIX-UI-SVG-Sources"
            icons = {"aix_favicon.svg", "aix_supplier_icons.svg", "aix_monitor_icon.svg", "aix_monitor_icon_active.svg",
                     "aix_notifications_icon.svg", "aix_notifications_icon_active.svg"}
            for path in design.rglob("*.svg"):
                relative = path.relative_to(design).as_posix()
                if relative.startswith("app/mobile-assets/"):
                    url = "/mobile/assets/" + path.name
                else:
                    url = "/source/design/" + relative
                    if relative not in icons:
                        assert client.get(url).status_code == client.head(url).status_code == 404, relative
                        continue
                icon = client.get(url)
                assert icon.status_code == 200 and icon.headers["content-type"] == "image/svg+xml", relative
                assert icon.content == path.read_bytes() and b"9:41" not in icon.content, relative
            print(f"PASS python -m aix serve --port {port}: workbench, icons, isolated design boards and readiness")

            status_path = "/api/v1/admin/system/status"
            assert client.get(status_path).status_code == 401
            regular = {"email": f"aix07-{uuid4().hex}@example.com", "password": "synthetic-aix07-password"}
            assert client.post("/api/v1/auth/register", json=regular).status_code == 201
            response = client.post("/api/v1/auth/login", json=regular)
            assert response.status_code == 200
            assert client.get(status_path, headers={"Authorization": f"Bearer {response.json()['access_token']}"}).status_code == 403
            path_probe = "qa-download-reference-must-not-log"
            response = client.post("/api/v1/auth/login?probe=qa-query-must-not-log", json=fixtures["credentials"])
            assert response.status_code == 200
            request_id = response.headers["X-Request-ID"]
            token = response.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            status = client.get(status_path, headers=headers)
            assert status.status_code == 200 and status.headers["Cache-Control"] == "no-store"
            queue = client.get("/api/v1/admin/orders/exception-list", headers=headers).json()
            revision = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
            assert status.json() == {"schema_revision": revision, "exception_counts": {
                kind: count for kind, count in queue["counts"].items() if count
            }}
            assert client.get(f"/source/design/{path_probe}").status_code == 404
            print("PASS monitoring API: anonymous 401, ordinary member 403, operator 200 and counts match workbench")
        finally:
            server.terminate()
            server.wait(timeout=10)

    engine = create_engine(runtime, hide_parameters=True)
    try:
        with engine.connect() as connection:
            event = connection.execute(text(
                "SELECT actor_id, action FROM public.audit_logs WHERE request_id = :request_id"
            ), {"request_id": request_id}).one()
            assert event.actor_id and event.action == "auth.login"
    finally:
        engine.dispose()
    logs = log_path.read_text(encoding="utf-8")
    assert f"request_id={request_id}" in logs and "route=/api/v1/auth/login status=200" in logs, logs
    assert "route=/source/design/{name:path} status=404" in logs, logs
    assert not any(value in logs for value in (
        path_probe, token, provider_key, runtime.password, "qa-query-must-not-log",
        regular["email"], regular["password"], fixtures["credentials"]["password"],
    )), "A request secret or raw path was exposed in Web output"
    print(f"PASS login request {request_id} correlates with audit; query, path parameters and secrets absent from log")


def scanner_unavailable(env):
    with patch.dict("os.environ", env, clear=True):
        from aix.main import create_app

        with TestClient(create_app()) as client, socket() as inactive:
            inactive.bind(("127.0.0.1", 0))
            with patch.dict("os.environ", {"AIX_CLAMD_PORT": str(inactive.getsockname()[1])}):
                assert client.get("/healthz").status_code == 200
                response = client.get("/readyz")
                assert response.status_code == 503 and response.json() == {
                    "status": "unavailable", "checks": {"database": "ok", "scanner": "unavailable"},
                }
    print("PASS after startup: scanner failure returns readiness 503 while liveness stays 200")


def multiple_revisions(env, owner):
    """An extra version row must never pass readiness. The synthetic change stays uncommitted."""
    with patch.dict("os.environ", env, clear=True):
        from aix.db import database
        from aix.main import create_app

        app = create_app()
        engine = create_engine(owner, hide_parameters=True)
        try:
            with TestClient(app, raise_server_exceptions=False) as client, engine.connect() as connection, Session(connection) as session:
                assert connection.scalar(text("SHOW cluster_name")) == "aix_local_regression"
                assert client.get("/readyz").status_code == 200
                app.dependency_overrides[database] = lambda: session
                session.execute(text("INSERT INTO public.alembic_version (version_num) VALUES ('qa_second_head')"))
                assert session.scalar(text("SELECT count(*) FROM public.alembic_version")) == 2
                response = client.get("/readyz")
                assert response.status_code == 503 and response.json()["checks"]["database"] == "unavailable", response.text
                session.rollback()
                assert connection.scalar(text("SELECT count(*) FROM public.alembic_version")) == 1
                with patch.object(session, "execute", side_effect=PoolTimeout("synthetic-pool-timeout")):
                    for path in ("/readyz", "/healthz"):
                        result = client.get(path)
                        assert result.status_code == 503, (path, result.status_code)
                        assert "synthetic-pool-timeout" not in result.text
                app.dependency_overrides.clear()
                assert client.get("/healthz").status_code == 200
                assert client.get("/readyz").status_code == 200
        finally:
            engine.dispose()
    print("PASS revision and pool failures report 503 without exposing parameters, recovery restores readiness")


def main():
    parser = ArgumentParser(description=__doc__)
    for flag in ("settings", "fixture", "output-dir"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if output.drive.casefold() != ROOT.drive.casefold() or output.is_relative_to(ROOT):
        parser.error("Put output outside the release tree on the project drive")
    with patch.dict("os.environ", clean_env(), clear=True):
        owner, runtime, scanner = read_target(args.settings)
    fixtures = json.loads(args.fixture.read_text(encoding="utf-8"))
    output.mkdir()
    db_secret = output / "database.secret"
    provider_secret = output / "provider.secret"
    provider_key = uuid4().hex
    db_secret.write_text(runtime.render_as_string(hide_password=False) + "\n", encoding="utf-8")
    provider_secret.write_text(provider_key + "\n", encoding="utf-8")
    env = {**clean_env(), **PROFILE, "DATABASE_URL_FILE": str(db_secret), "AIX_CLAMD_PORT": str(scanner),
           "AIX_TOKEN_PROVIDER_KEY_FILE": str(provider_secret)}
    env.pop("AIX_TOKEN_PROVIDER_KEY")
    try:
        forbidden_writes(runtime)
        start_checks(env, owner, db_secret)
        exercise_web(env, runtime, fixtures, output, provider_key)
        scanner_unavailable(env)
        multiple_revisions(env, owner)
    finally:
        db_secret.unlink()
        provider_secret.unlink()
    print("AIX-07 Web and runtime regression: 6 passed, 0 failed, 0 skipped")


if __name__ == "__main__":
    main()
