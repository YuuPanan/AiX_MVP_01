import re
from collections.abc import Callable
from typing import Annotated
from unicodedata import category
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request

from .adapters.scanner import scan_file
from .models import MAX_BYTES


FILE_TYPES = {
    "application/pdf": (("pdf",), b"%PDF-"),
    "image/png": (("png",), b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": (("jpg", "jpeg"), b"\xff\xd8\xff"),
}


def scan_adapter() -> Callable[[bytes], None]:
    return scan_file


Scanner = Annotated[Callable[[bytes], None], Depends(scan_adapter)]


def file_name(encoded: str | None) -> str:
    if not encoded or len(encoded) > 1440 or not encoded.isascii() or re.search(r"%(?![0-9a-fA-F]{2})", encoded):
        raise HTTPException(422, "X-Filename must be a UTF-8 percent-encoded filename")
    try:
        filename = unquote(encoded, encoding="utf-8", errors="strict")
    except UnicodeError:
        raise HTTPException(422, "X-Filename must be valid UTF-8") from None
    if (
        not filename or len(filename) > 120 or filename != filename.strip() or filename.startswith(".")
        or any(char in '/\\:*?"<>|' or category(char) in ("Cc", "Cf", "Cs") for char in filename)
    ):
        raise HTTPException(422, "Unsafe attachment filename")
    return filename


async def read_file(request: Request) -> tuple[str, str, bytes]:
    content_type = request.headers.get("content-type", "").strip().lower()
    if content_type not in FILE_TYPES:
        raise HTTPException(415, "Only PDF, PNG and JPEG attachments are supported")
    filename = file_name(request.headers.get("x-filename"))
    extensions, magic = FILE_TYPES[content_type]
    stem, _, suffix = filename.rpartition(".")
    if not stem or suffix.lower() not in extensions:
        raise HTTPException(415, "Filename extension does not match the attachment type")
    length = request.headers.get("content-length")
    if length is not None:
        try:
            if not length.isascii() or not length.isdigit():
                raise ValueError
            expected_size = int(length)
        except ValueError:
            raise HTTPException(422, "Invalid Content-Length") from None
        if expected_size > MAX_BYTES:
            raise HTTPException(413, "Attachment exceeds 5 MiB")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Attachment exceeds 5 MiB")
        content.extend(chunk)
    if not content:
        raise HTTPException(422, "Attachment cannot be empty")
    if not content.startswith(magic):
        raise HTTPException(415, "File signature does not match the attachment type")
    return filename, content_type, bytes(content)
