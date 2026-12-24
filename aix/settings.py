from os import environ
from pathlib import Path
import sys


# On Windows a client reset can interrupt Proactor socket cleanup and stall server shutdown.
WEB_LOOP = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"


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


def enabled_markets() -> tuple[str, ...]:
    modes = {"both": ("TOKEN_API", "COMPUTE"), "token_api": ("TOKEN_API",), "compute": ("COMPUTE",)}
    mode = environ.get("AIX_MARKET_MODE", "both")
    if mode not in modes:
        raise RuntimeError("AIX_MARKET_MODE must be both, token_api or compute")
    return modes[mode]


def verified_regions_required() -> bool:
    value = environ.get("AIX_REQUIRE_VERIFIED_REGIONS", "0")
    if value not in ("0", "1"):
        raise RuntimeError("AIX_REQUIRE_VERIFIED_REGIONS must be 0 or 1")
    return value == "1"


PRIMARY_PROVIDER_PREFIX = "AIX_TOKEN_"
SECOND_PROVIDER_PREFIX = "AIX_TOKEN_SECOND_"
IMAGE_PROVIDER_PREFIX = "AIX_TOKEN_IMAGE_"


def processing_route(product_id: str) -> tuple[str | None, str, str] | None:
    for prefix in (PRIMARY_PROVIDER_PREFIX, SECOND_PROVIDER_PREFIX, IMAGE_PROVIDER_PREFIX):
        if environ.get(f"{prefix}PRODUCT_ID") == product_id:
            modality = "IMAGE" if prefix == IMAGE_PROVIDER_PREFIX else "TEXT"
            return environ.get(f"{prefix}PROVIDER_COUNTRY"), environ.get(f"{prefix}PROVIDER_MODEL_VERSION", "").strip(), modality
    return None


def processing_country(product_id: str) -> str | None:
    route = processing_route(product_id)
    return route[0] if route else None
