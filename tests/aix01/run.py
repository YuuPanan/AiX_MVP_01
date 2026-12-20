"""Launch the AIX-01 regression in an isolated child process."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
PILOT_ROOT = HERE.parents[1]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("pilot-prepare", "pilot-verify", "sandbox"))
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--sandbox-root", type=Path)
    args = parser.parse_args()
    sandbox = args.stage == "sandbox"
    if sandbox and args.sandbox_root is None:
        parser.error("--sandbox-root is required for the sandbox stage")
    root = args.sandbox_root.resolve() if sandbox else PILOT_ROOT
    if sandbox and (root == PILOT_ROOT or not (root / "scripts" / "mvp_sandbox.py").is_file()):
        parser.error("--sandbox-root must point to the independent sandbox workspace")

    output = args.output_dir.resolve()
    if output.drive.casefold() != PILOT_ROOT.drive.casefold() or any(
        output.is_relative_to(tree) for tree in (root, PILOT_ROOT)
    ):
        parser.error("Keep test output outside the worktrees on the project drive")

    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    if not 1024 <= int(settings["scanner"]) <= 65535 or int(settings["scanner"]) in {13310, 13311}:
        parser.error("Select a dedicated loopback test scanner port")
    env = {
        key: value for key, value in os.environ.items()
        if key not in {"DATABASE_URL", "DATABASE_URL_FILE", "PYTHONPATH", "PYTHONOPTIMIZE"}
        and not key.startswith(("AIX_", "PG"))
    }
    env.update(
        PYTHONPATH=os.pathsep.join((str(root), str(HERE.parent))),
        AIX_CLAMD_PORT=str(settings["scanner"]),
        AIX_REGRESSION_OUTPUT=str(output),
    )
    if sandbox:
        env.update(AIX_ENV="sandbox", AIX_SANDBOX_DATABASE_URL=settings["sandbox"])
    else:
        prepare = args.stage == "pilot-prepare"
        env.update(
            AIX_ENV="pilot",
            DATABASE_URL=settings["migration"] if prepare else settings["pilot"],
            AIX_REGRESSION_SANDBOX_URL=settings["sandbox"],
            AIX_REGRESSION_STAGE=args.stage.removeprefix("pilot-"),
            AIX_TOKEN_PRODUCT_ID="0da9d214-887e-42ed-abe7-9a25589eff00",
            AIX_TOKEN_PROVIDER_URL="https://pilot-regression.invalid/v1/chat/completions",
            AIX_TOKEN_PROVIDER_KEY="regression-fixture-unused",
            AIX_TOKEN_PROVIDER_MODEL="regression-fixture-text",
            AIX_TOKEN_PROVIDER_ID="regression-provider",
            AIX_TOKEN_PROVIDER_MODEL_VERSION="local-v1",
            AIX_TOKEN_PROVIDER_REGION="regression-processing-region",
            AIX_TOKEN_PROVIDER_RATE_VERSION="regression-rates-v1",
            AIX_TOKEN_PROVIDER_CURRENCY="CNY",
            AIX_TOKEN_INPUT_RATE_PER_MILLION="1.2",
            AIX_TOKEN_OUTPUT_RATE_PER_MILLION="2.4",
        )
    script = HERE / ("sandbox.py" if sandbox else "pilot.py")
    return subprocess.run([sys.executable, "-B", "-u", "-X", "utf8", str(script)], cwd=root, env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
