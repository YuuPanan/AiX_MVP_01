"""Run business invariant races against a frozen source tree and disposable PostgreSQL."""

import argparse
from collections import Counter
from datetime import UTC, datetime
from importlib import import_module, metadata
import json
from math import ceil
import os
from pathlib import Path
import platform
from statistics import median
from time import monotonic
import traceback
from unittest.mock import patch

import httpx
from sqlalchemy import text

from tests.aix07_recovery import PROFILE, clean_env
from tests.scratch import verify_scratch


SUITES = {
    "gpu": ("aix_concurrency_gpu", "gpu_race"),
    "token": ("aix_concurrency_token", "token_race"),
    "money": ("aix_concurrency_money", "money_race"),
    "membership": ("aix_concurrency_membership", "membership_race"),
    "membership_midflight": ("aix_concurrency_membership", "membership_midflight_observation"),
    "supplier_revocation": ("aix_concurrency_quotes", "supplier_revocation_race"),
    "quote": ("aix_concurrency_quotes", "quote_race"),
}


def measure(results):
    stats = []
    for workers in dict.fromkeys(case["workers"] for case in results):
        grouped = {}
        for case in results:
            if case["workers"] != workers or case["status"] != "passed":
                continue
            for burst in case["evidence"]["bursts"]:
                if burst.get("timing_includes_controlled_gate"):
                    continue
                grouped.setdefault((case["suite"], burst["name"]), []).append(burst)
        for (suite, name), bursts in grouped.items():
            requests = [request for burst in bursts for request in burst["requests"]]
            latencies = sorted(request["latency_ms"] for request in requests)
            times = [burst["elapsed_s"] for burst in bursts]
            # Below timer resolution we still report every request, but cannot infer throughput.
            rate = round(len(requests) / sum(times), 2) if min(times) > 0 else None
            stats.append({"workers": workers, "suite": suite, "burst": name, "repetitions": len(bursts),
                          "requests": len(requests), "http_status": dict(Counter(str(row["status"]) for row in requests)),
                          "requests_per_second": rate, "p50_ms": round(median(latencies), 3),
                          "p95_ms": latencies[ceil(len(latencies) * 0.95) - 1],
                          "p99_ms": latencies[ceil(len(latencies) * 0.99) - 1], "max_ms": latencies[-1]})
    return stats


def execute(args, output):
    import aix
    from aix.db import engine
    from tests.aix10_stream import local_web

    source = Path(aix.__file__).resolve().parents[1]
    if source != args.source_root.resolve():
        raise SystemExit(f"Loaded unexpected source root: {source}")
    verify_scratch("DATABASE_URL", "aix", "aix_regression")

    with engine().connect() as db:
        revision = db.scalar(text("SELECT version_num FROM alembic_version"))
        if revision != "0022":
            raise SystemExit(f"Expected isolated schema 0022, got {revision}")
        env = dict(db.execute(text("SELECT name, setting FROM pg_settings WHERE name IN "
                                  "('server_version', 'max_connections', 'shared_buffers')")).all())
    output["environment"] = {"source": str(source), "schema": revision, "os": platform.platform(),
                             "python": platform.python_version(), "logical_cpus": os.cpu_count(), "postgres": env,
                             "dependencies": {name: metadata.version(name) for name in
                                              ("fastapi", "uvicorn", "httpx", "sqlalchemy", "psycopg", "alembic")}}
    transport = httpx.HTTPTransport.handle_request

    def loopback_only(self, request):
        if request.url.host != "127.0.0.1" or request.url.scheme != "http":
            raise AssertionError("Concurrent QA Web calls must remain on loopback")
        return transport(self, request)

    with patch.object(httpx.HTTPTransport, "handle_request", loopback_only), local_web() as client:
        for workers in args.levels:
            for suite in args.suites:
                module, function = SUITES[suite]
                for round_number in range(1, args.rounds + 1):
                    case = {"suite": suite, "round": round_number, "workers": workers}
                    started = monotonic()
                    try:
                        case["evidence"] = getattr(import_module(f"tests.{module}"), function)(client, workers)
                        violations = case["evidence"].get("violations", [])
                        case["status"] = "failed" if violations else "passed"
                        for violation in violations:
                            print(violation, flush=True)
                    except Exception:
                        case.update(status="failed", error=traceback.format_exc())
                        print(case["error"], end="", flush=True)
                    case["wall_seconds"] = round(monotonic() - started, 3)
                    output["cases"].append(case)
                    print(f"{case['status']} {suite} workers={workers} round={round_number} ({case['wall_seconds']}s)", flush=True)
                    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    if case["status"] == "failed" and not args.continue_on_failure:
                        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--levels", type=int, nargs="+", default=[2])
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--suites", choices=SUITES, nargs="+", default=list(SUITES))
    parser.add_argument("--continue-on-failure", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with Python assertions enabled")
    if not 1 <= args.rounds <= 10 or any(not 2 <= level <= 16 for level in args.levels):
        parser.error("Use 1–10 rounds with 2–16 workers")
    config = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    if not 1024 <= int(config["scanner"]) <= 65535:
        parser.error("Expected the dedicated loopback scanner port")
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("Use a new evidence file in an existing output directory")
    env = {**clean_env(), **PROFILE, "DATABASE_URL": config["pilot"], "AIX_CLAMD_PORT": str(config["scanner"])}
    result = {"started_at": datetime.now(UTC).isoformat(), "cases": []}
    with patch.dict(os.environ, env, clear=True):
        execute(args, result)
    result["finished_at"] = datetime.now(UTC).isoformat()
    result["totals"] = dict(Counter(case["status"] for case in result["cases"]))
    result["planned"] = len(args.levels) * len(args.suites) * args.rounds
    result["metrics"] = measure(result["cases"])
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{result['totals']} of {result['planned']} planned groups", flush=True)
    return int(result["totals"].get("passed", 0) != result["planned"])


if __name__ == "__main__":
    raise SystemExit(main())
