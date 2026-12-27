from ipaddress import ip_address
from os import environ
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit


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


def placeholder_destination(url: str) -> bool:
    """Reject local and documentation destinations without resolving or contacting a host."""
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").removesuffix(".").encode("idna").decode().lower()
        if (not host or parsed.scheme != "https" or parsed.username is not None or parsed.port == 0
                or parsed.netloc.endswith(":") or re.search(r"[\s\\?#]", url)):
            return True
    except ValueError:
        return True
    reserved = ("localhost", "invalid", "test", "example", "example.com", "example.org", "example.net")
    if any(host == name or host.endswith("." + name) for name in reserved):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        # Reject malformed DNS labels and numerical shorthands that some resolvers map to local addresses.
        labels = host.split(".")
        return len(host) > 253 or labels[-1].isdigit() or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) for label in labels
        )
    return address.is_loopback or address.is_unspecified or address.is_link_local


def processing_route(product_id: str) -> tuple[str | None, str, str] | None:
    for prefix in (PRIMARY_PROVIDER_PREFIX, SECOND_PROVIDER_PREFIX, IMAGE_PROVIDER_PREFIX):
        if environ.get(f"{prefix}PRODUCT_ID") == product_id:
            if verified_regions_required() and placeholder_destination(environ.get(f"{prefix}PROVIDER_URL", "")):
                return None
            modality = "IMAGE" if prefix == IMAGE_PROVIDER_PREFIX else "TEXT"
            return environ.get(f"{prefix}PROVIDER_COUNTRY"), environ.get(f"{prefix}PROVIDER_MODEL_VERSION", "").strip(), modality
    return None


def processing_country(product_id: str) -> str | None:
    route = processing_route(product_id)
    return route[0] if route else None
