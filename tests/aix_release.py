"""Offline release identity, including partial updates and unlisted modules."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from aix.release import release_identity


def main():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        assert release_identity("0022", root) == {"release": "workspace", "runtime_sha256": None}
        manifest = root / "SHA256SUMS.txt"
        meta = root / "CANDIDATE.json"
        (root / "aix").mkdir()
        source = root / "aix/main.py"
        source.write_bytes(b"pass\n")
        (root / "uv.lock").write_bytes(b"offline")
        records = {key: sha256((root / key).read_bytes()).hexdigest() for key in ["aix/main.py", "uv.lock"]}
        digest = sha256("".join(f"{k}\t{v}\n" for k, v in records.items()).encode()).hexdigest()
        meta.write_text(json.dumps({"candidate": "candidate-28", "runtime_sha256": digest, "runtime_files": 2,
                                    "dependency_lock_sha256": records["uv.lock"], "alembic_head": "0022"}))

        def rejected(schema="0022"):
            try:
                release_identity(schema, root)
            except RuntimeError:
                return
            raise AssertionError("Accepted invalid package")

        rejected()
        records[meta.name] = sha256(meta.read_bytes()).hexdigest()
        sums = "".join(f"{v}  {k}\n" for k, v in records.items())
        manifest.write_text(sums)
        assert release_identity("0022", root) == {"release": "candidate-28", "runtime_sha256": digest}
        rejected("0021")
        manifest.write_text(sums + sums)
        rejected()
        manifest.write_text(sums + f"{records['uv.lock']}  aix/../uv.lock\n")
        rejected()
        manifest.write_text(sums)
        source.write_bytes(b"changed")
        rejected()
        source.write_bytes(b"pass\n")
        (root / "aix/obsolete.py").write_bytes(b"pass")
        rejected()
        print("PASS release header identity, missing manifest, schema, duplicate, path, partial and leftover file checks")


if __name__ == "__main__":
    main()
