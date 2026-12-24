"""Identify a verified server bundle. An ordinary source checkout has no release label."""

from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re

from alembic.config import Config
from alembic.script import ScriptDirectory


ROOT = Path(__file__).resolve().parents[1]


def schema_head() -> str:
    heads = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_heads()
    if len(heads) != 1:
        raise RuntimeError("Pilot requires a single release Alembic revision")
    return heads[0]


def release_identity(schema: str, root: Path = ROOT) -> dict:
    metadata = root / "CANDIDATE.json"
    manifest = root / "SHA256SUMS.txt"
    if not metadata.exists() and not manifest.exists():
        return {"release": "workspace", "runtime_sha256": None}
    try:
        hashes = {}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            expected, name = line.split("  ", 1)
            relative = PurePosixPath(name)
            path = root / relative
            if (relative.is_absolute() or ".." in relative.parts or str(relative) != name
                    or any(c in name for c in "\\:\t") or name in hashes or path.resolve() != path
                    or sha256(path.read_bytes()).hexdigest() != expected):
                raise ValueError
            hashes[name] = expected
        for folder in ("aix", "migrations", "AIX-UI-SVG-Sources"):
            for path in (root / folder).rglob("*"):
                if path.is_file() and path.suffix != ".pyc" and path.relative_to(root).as_posix() not in hashes:
                    raise ValueError
        info = json.loads(metadata.read_bytes())
        del hashes[metadata.name]
        runtime = {k: v for k, v in hashes.items() if k not in ("README.md", "SERVER-STAGING.md", ".gitignore")
                   and not k.startswith(("docs/", "tests/"))}
        digest = sha256("".join(f"{k}\t{v}\n" for k, v in sorted(runtime.items())).encode()).hexdigest()
        if (not re.fullmatch(r"candidate-[0-9]+", info["candidate"]) or info["alembic_head"] != schema
                or info["runtime_files"] != len(runtime) or info["runtime_sha256"] != digest
                or info["dependency_lock_sha256"] != hashes["uv.lock"]):
            raise ValueError
        return {"release": info["candidate"], "runtime_sha256": digest}
    except (KeyError, TypeError, ValueError, OSError):
        raise RuntimeError("Server bundle verification failed") from None
