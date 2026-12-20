from os import environ
from pathlib import Path


def secret(name: str) -> str:
    value = environ.get(name)
    filename = environ.get(f"{name}_FILE")
    if filename is not None:
        if value is not None:
            raise ValueError(f"Set either {name} or {name}_FILE")
        try:
            value = Path(filename).read_text(encoding="utf-8").rstrip("\r\n")
        except (OSError, ValueError):
            raise ValueError(f"Cannot read {name}_FILE") from None
    if not value or not value.strip():
        raise ValueError(f"Set {name} or {name}_FILE")
    return value
