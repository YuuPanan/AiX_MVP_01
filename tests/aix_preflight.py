"""An isolated release must report missing approvals and synthetic configuration honestly."""

import json
from os import environ
import subprocess
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout

from aix.errors import BusinessError
from aix.main import create_app
from tests.aix02_authorization import create_company, request
from tests.aix03_trade import product
from tests.aix_market_intake import set_market
from tests.aix_operations import staff
from tests.scratch import verify_scratch


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    endpoint = "/admin/system/checks"
    with patch.dict(environ, AIX_SCAN_MODE="fixture"), TestClient(create_app()) as client:
        _, ops = staff(client, "operations")
        _, finance = staff(client, "finance")
        org, seller = create_company(client, ops, "Readiness sample")
        request(client, "GET", endpoint, status=401)
        request(client, "GET", endpoint, seller, status=403)
        request(client, "GET", endpoint, finance, status=403)
        response = request(client, "GET", endpoint, ops)
        report = response.json()
        assert report["schema"] == "0022" and report["status"] == "blocked"
        assert {"fixture", "region_policy", "provider", "catalog"} <= set(report["blockers"]), report
        assert "staff" not in report["blockers"]
        assert response.headers["X-AIX-Release"] == client.get("/").headers["X-AIX-Release"] == report["release"]
        assert response.headers["Cache-Control"] == "no-store"
        assert not any(value in response.text for value in (
            environ["DATABASE_URL"], environ["AIX_TOKEN_PROVIDER_KEY"], environ["AIX_TOKEN_PROVIDER_URL"], "@example.com",
        ))
        cli = subprocess.run([sys.executable, "-B", "-m", "aix", "preflight"], capture_output=True, text=True)
        assert cli.returncode == 2 and json.loads(cli.stdout) == report, cli.stderr[-500:]
        with patch("aix.readiness.release_identity", side_effect=RuntimeError("bundle changed")):
            drift = request(client, "GET", endpoint, ops, status=503)
            assert drift.headers["X-AIX-Error-Code"] == "error.installation"
            assert "bundle changed" not in drift.text
        print("PASS read-only CLI and operator diagnostics agree, non-ops denied, changed files rejected, no private setup")
        failures = (PoolTimeout("test-pool-detail"), OperationalError("test-statement", {}, Exception("test-db-detail")))
        for failure in failures:
            for method, path, code in (("GET", "/users/me", "error.unavailable"),
                                       ("POST", "/auth/logout", "error.submission_unknown")):
                with patch("sqlalchemy.orm.Session.get", side_effect=failure) as read:
                    outage = request(client, method, path, ops, status=503)
                assert read.call_count == 1
                assert outage.headers["X-AIX-Error-Code"] == code and outage.headers["Cache-Control"] == "no-store"
                assert outage.headers["X-Request-ID"] and outage.headers["X-AIX-Release"] == report["release"]
                assert "test-" not in outage.text
            request(client, "GET", "/users/me", ops)
        print("PASS database interruption and pool timeout return tracked 503, no write replay or private detail, service recovers")
        gpu = product(client, org, seller, ops, "COMPUTE")
        request(client, "PUT", f"/admin/products/{gpu['id']}/region-scope", ops,
                json={"service_countries": ["JP"], "deployment_country": "SG"})
        set_market(client, ops, "TOKEN_API", True, None)
        single = request(client, "GET", endpoint, ops).json()
        assert single["markets"]["COMPUTE"]["matched"] == 1 and single["markets"]["TOKEN_API"]["paused"]
        assert "catalog" not in single["blockers"] and "provider" not in single["blockers"]
        assert single["markets"]["COMPUTE"]["verified_matches"] == 0 and single["provider"] is None
        with patch("aix.readiness.scan_file", side_effect=BusinessError(503, "Down")):
            assert "scanner" in request(client, "GET", endpoint, ops).json()["blockers"]
        with patch.dict(environ, AIX_REQUIRE_VERIFIED_REGIONS="1", AIX_SCAN_MODE="bundled"):
            # Legacy typed scope has no evidence reference. Require review before counting it.
            assert "catalog" in request(client, "GET", endpoint, ops).json()["blockers"]
            scope_path = f"/admin/products/{gpu['id']}/region-scope"
            review = request(client, "GET", scope_path, ops).json()
            assert review["stale"]
            request(client, "PUT", scope_path, ops, json={
                **review["scope"], "expected_revision": review["revision"], "verification_reference": "Capacity check QA",
            })
            # Only the server bundle can get past identity. Even then no check grants a trial or live launch.
            staged = request(client, "GET", endpoint, ops).json()
            assert staged["markets"]["COMPUTE"]["verified_matches"] == 1
            if staged["runtime_sha256"]:
                assert staged["status"] == "site_review_required" and staged["blockers"] == []
            else:
                assert staged["status"] == "blocked" and staged["blockers"] == ["release"]
        staff(client)
        assert "unrestricted_staff" in request(client, "GET", endpoint, ops).json()["blockers"]
        set_market(client, ops, "COMPUTE", True, None)
        assert "all_paused" in request(client, "GET", endpoint, ops).json()["blockers"]
        print("PASS single-market scope, no eligible market, scanner unavailable, never calls the upstream")


if __name__ == "__main__":
    main()
