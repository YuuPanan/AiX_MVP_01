"""Exercise single product covers with restricted PostgreSQL and a local test clamd."""

from io import BytesIO
from os import environ
from socket import socket
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from sqlalchemy import select
from sqlalchemy.orm import Session

from aix.attachments import MAX_BYTES, scan_file
from aix.audit import AuditLog
from aix.db import engine
from aix.identity import create_operator
from aix.main import app
from tests.aix02_authorization import authorize, create_company, credentials, login, request
from tests.aix_personal_procurement import join, register
from tests.scratch import verify_scratch


def picture(fmt="PNG", size=(1600, 800), note="private metadata"):
    out = BytesIO()
    tags = PngImagePlugin.PngInfo()
    tags.add_text("Comment", note)
    exif = Image.Exif()
    exif[270] = note
    exif[274] = 6 if fmt == "JPEG" else 1
    Image.new("RGB", size, "teal").save(out, fmt, pnginfo=tags, exif=exif)
    return out.getvalue()


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    assert __debug__ and environ["AIX_CLAMD_PORT"]
    account = credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **account)
    with TestClient(app) as client:
        operator = login(client, account)
        company, owner = create_company(client, operator, "Cover QA " + uuid4().hex)
        other, outsider = create_company(client, operator, "Other " + uuid4().hex)
        for role in ("BUYER", "SUPPLIER"):
            user, auth, _ = register(client)
            join(client, company, owner, user, auth, role)
            if role == "BUYER":
                buyer = auth
            else:
                seller = auth
        supplier, foreign = [request(client, "POST", "/suppliers", actor, status=201, json={
            "organization_id": org, "market": "TOKEN_API", "name": "Local " + uuid4().hex,
        }).json()["id"] for org, actor in ((company, owner), (other, outsider))]
        rights = authorize(client, supplier, seller, operator)
        sku = request(client, "POST", "/products", seller, status=201, json={
            "supplier_id": supplier, "name": "Synthetic " + uuid4().hex, "market": "TOKEN_API",
            "specification": {"model": "Text", "model_version": "1"},
            "unit": "REQUEST", "currency": "CNY", "unit_price": "0.01", "service_region": "CN",
        }).json()
        product = "/products/" + sku["id"]
        public = product + "/cover"
        private = "/suppliers/" + supplier + public
        png = picture()
        jpg = picture("JPEG")

        def upload(data, status, actor=seller, kind="png", path=private):
            request(client, "POST", path, {**actor, "Content-Type": "image/" + kind,
                    "X-Filename": "cover." + kind}, status=status, content=data)

        def read(path=private, actor=owner):
            response = request(client, "GET", path, actor)
            assert response.headers["content-type"] == "image/jpeg" and "no-store" in response.headers["cache-control"]
            assert response.headers["x-content-type-options"] == "nosniff"
            return response.content

        assert not sku["has_cover"]
        request(client, "GET", private, owner, status=404)
        upload(png, 401, {})
        upload(png, 403, buyer)
        upload(png, 404, outsider)
        upload(png, 404, outsider, path=private.replace(supplier, foreign))
        upload(png, 404, operator)
        upload(png, 204)
        first = read()
        assert first != png and first == read(actor=seller)
        assert Image.open(BytesIO(first)).size == (1280, 640)
        assert not Image.open(BytesIO(first)).getexif() and b"private metadata" not in first
        request(client, "GET", public, status=404)
        request(client, "GET", private, status=401)
        request(client, "GET", private, outsider, status=404)
        request(client, "GET", private, buyer, status=403)
        assert request(client, "GET", f"/suppliers/{supplier}/attachments", seller).json() == []
        assert request(client, "GET", f"/suppliers/{supplier}/products", seller).json() == [{**sku, "has_cover": True}]
        print("PASS supplier membership, ownership, draft protection, no evidence attachment, PNG resize and metadata")

        request(client, "POST", product + "/publish", operator, json={"evidence_id": rights})
        published = request(client, "GET", product).json()
        assert published["has_cover"] and read(public, None) == first
        # Fill valid JPEG comment segments up to the exact transport limit.
        remaining = MAX_BYTES - len(jpg)
        count = (remaining + 59999) // 60000
        comments = bytearray()
        for i in range(count):
            length = remaining // count + (i < remaining % count) - 2
            comments.extend(b"\xff\xfe" + length.to_bytes(2, "big") + b"x" * (length - 2))
        full = jpg[:2] + comments + jpg[2:]
        assert len(full) == MAX_BYTES
        upload(full, 204, owner, "jpeg")
        old = read()
        assert old != first and read(public, buyer) == old and not Image.open(BytesIO(old)).getexif()
        assert Image.open(BytesIO(old)).size == (640, 1280)
        assert request(client, "GET", product).json() == published
        print("PASS publication, exact 5 MiB JPEG replacement and orientation, unchanged product version")

        for data, kind, code in [
            (b"<svg/>", "svg+xml", 415), (b"<svg/>", "png", 415), (b"not a picture", "jpeg", 415),
            (jpg, "png", 415), (png[:40], "png", 422), (jpg[:-20], "jpeg", 422),
            (picture(size=(8193, 1)), "png", 422), (picture(size=(4096, 4096)), "png", 422),
            (png.ljust(MAX_BYTES + 1, b"0"), "png", 413),
            (picture(note="AIX-ISOLATION-SCANNER-TEST-DO-NOT-ACCEPT"), "png", 422),
        ]:
            upload(data, code, kind=kind)
            assert read() == old
        with socket() as offline:
            offline.bind(("127.0.0.1", 0))
            with patch.dict(environ, AIX_CLAMD_PORT=str(offline.getsockname()[1])):
                upload(png, 503)
        assert read() == old
        print("PASS invalid formats, damaged files, pixel/byte limits, scanner refusal and outage keep old bytes")

        def revoke_during_scan(data):
            scan_file(data)
            uid = request(client, "GET", "/users/me", seller).json()["id"]
            request(client, "DELETE", f"/organizations/{company}/members/{uid}", owner, status=204)

        with patch("aix.attachments.scan_file", revoke_during_scan):
            upload(png, 404)
        assert read() == old
        pause = "/admin" + product + "/pause"
        for paused in (True, False):
            request(client, "PATCH", pause, operator, json={"paused": paused, "reason": "QA"})
            request(client, "GET", public, status=404 if paused else 200)
        request(client, "POST", f"/admin/suppliers/{supplier}/evidences/{rights}/revoke", operator, json={"reason": "QA"})
        request(client, "GET", public, status=404)
        assert read() == old
        with Session(engine()) as db:
            events = db.scalars(select(AuditLog).where(AuditLog.entity_id == sku["id"],
                                                       AuditLog.action == "product.cover_uploaded")).all()
            assert len(events) == 2 and all(event.request_id for event in events)
        print("PASS in-flight revocation, pause, resume, rights revocation and two committed audit events")


if __name__ == "__main__":
    main()
