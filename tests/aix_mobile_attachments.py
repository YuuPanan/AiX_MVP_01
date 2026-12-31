"""Verify mobile order attachments in desktop Chrome on isolated PostgreSQL and ClamAV."""

from argparse import ArgumentParser
from base64 import b64decode
from hashlib import sha256
import json
import os
from pathlib import Path
from socket import socket
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body, upload
from tests.aix03_trade import product
from tests.aix07_recovery import PROFILE, ROOT, clean_env
from tests.aix08_browser import browser_login, button, fill, submit, view
from tests.aix10_stream import local_web
from tests.scratch import scratch_url, verify_scratch


LIMIT = 5 * 1024 * 1024
FILENAME = "付款回单 午后.pdf"
VIEWPORT = {"width": 390, "height": 844}
SCANNER_FIXTURE = b"AIX-ISOLATION-SCANNER-TEST-DO-NOT-ACCEPT"


def exact_pdf():
    body = b"%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate((b"<</Type/Catalog/Pages 2 0 R>>",
                                  b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
                                  b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 1 1]>>"), 1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = b"xref\n0 4\n0000000000 65535 f \n" + b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    trailer = b"trailer\n<</Size 4/Root 1 0 R>>\nstartxref\n"
    xref_offset = LIMIT - len(xref) - len(trailer) - len(b"0000000\n%%EOF\n")
    return body.ljust(xref_offset, b"\n") + xref + trailer + f"{xref_offset:07d}\n%%EOF\n".encode()


def seed(client):
    from aix.db import engine
    from aix.identity import create_operator

    op_account, browser_account = credentials(), credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **op_account)
    operator = login(client, op_account)
    request(client, "POST", "/auth/register", status=201, json=browser_account)
    buyer = login(client, browser_account)
    buyer_id = request(client, "POST", "/organizations", operator, status=201, json={
        "name": "Mobile Attachment QA Buyer", "registration_country": "CN", "owner_email": browser_account["email"],
    }).json()["id"]
    seller_id, seller = create_company(client, operator, "Mobile Attachment QA Supplier")
    _, outsider = create_company(client, operator, "Mobile Attachment QA Other Company")
    sku = product(client, seller_id, seller, operator, "TOKEN_API")
    offer = issue_quote(client, rfq_body(buyer_id, sku["id"]), buyer, seller)
    order = request(client, "POST", f"/quotes/{offer['id']}/accept", buyer).json()
    path = f"/orders/{order['id']}"
    contract = upload(client, path, "CONTRACT", operator)
    request(client, "POST", f"{path}/contract", operator, json={
        "version": "mobile-attachment-qa-v1", "payment_instructions": "Synthetic attachment fixture only",
        "evidence_ref": contract["reference"], "sha256": contract["sha256"],
    })
    for company, actor in ((buyer_id, buyer), (seller_id, seller)):
        request(client, "POST", f"{path}/contract/confirm", actor, json={"organization_id": company})
    return path, browser_account, buyer, seller, outsider


def payment_upload(client, path, actor, name, mime, content, status):
    return request(client, "POST", f"{path}/attachments", {
        **actor, "Content-Type": mime, "X-Filename": quote(name),
    }, params={"kind": "PAYMENT"}, content=content, status=status)


def check_attachments(client, browser_path, output):
    path, buyer_account, buyer, seller, outsider = seed(client)
    upload_path = f"{path}/attachments"
    base = str(client.base_url).rstrip("/")
    pdf = exact_pdf()
    assert len(pdf) == LIMIT
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(browser_path), headless=True,
                                            args=["--disable-background-networking", "--no-proxy-server"])
        page = browser.new_page(viewport=VIEWPORT, is_mobile=True, has_touch=True,
                                accept_downloads=True, timezone_id="Asia/Shanghai")
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(f"{base}/") else route.abort())
        page.set_default_timeout(12000)
        errors = []
        attempted_uploads = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: attempted_uploads.append(req.url)
                if req.method == "POST" and f"{upload_path}?" in req.url else None)
        try:
            browser_login(page, base, buyer_account, "market", mobile=True)
            view(page, path.lstrip("/"))
            # The submit label changes while the upload is in flight.
            payment = page.locator("[data-focused-order] form:has([data-drop-receipt])")
            expect(payment.get_by_role("button", name="提交付款凭证")).to_be_visible()
            fill(payment, channel="custom", channel_name="local-bank-qa", external_reference=f"qa-mobile-{uuid4()}")
            file_input = payment.locator('input[type="file"]')
            clear = payment.locator("[data-clear-attachment]")
            expect(file_input).to_have_attribute("accept", ".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg")
            expect(clear).to_be_hidden()
            file_input.set_input_files({"name": "准备取消.pdf", "mimeType": "application/pdf", "buffer": pdf})
            expect(clear).to_be_visible()
            clear.click()
            assert file_input.evaluate("file => file.files.length") == 0 and attempted_uploads == []
            expect(clear).to_be_hidden()
            expect(file_input).to_be_focused()
            print("PASS mobile file selection can be cleared before submission and focus returns to the picker")

            file_input.set_input_files({"name": "超限附件.pdf", "mimeType": "application/pdf", "buffer": pdf + b"\n"})
            button(payment, "提交付款凭证").click()
            expect(payment.get_by_role("alert")).to_have_text("附件超过 5 MiB，请选择较小的文件。")
            assert attempted_uploads == []
            assert payment_upload(client, path, buyer, "超限附件.pdf", "application/pdf", pdf + b"\n", 413).json() == {
                "detail": "Attachment exceeds 5 MiB",
            }
            page.screenshot(path=output / "attachment-too-large.png")
            print("PASS mobile oversize message prevents upload and direct upload returns 413 for 5 MiB + 1 byte")

            for name, mime, data, status, message in (
                ("不支持.txt", "text/plain", b"test", 415, "请选择 PDF、PNG 或 JPEG 文件。"),
                ("扩展名错误.png", "application/pdf", b"%PDF-1.4\n", 415, "文件扩展名与附件格式不一致，请重新选择。"),
                ("签名错误.pdf", "application/pdf", b"not a PDF", 415, "文件内容与附件格式不一致，请重新选择。"),
                ("扫描失败.pdf", "application/pdf", b"%PDF-1.4\n" + SCANNER_FIXTURE + b"\n%%EOF\n", 422,
                 "附件未通过安全扫描。"),
            ):
                file_input.set_input_files({"name": name, "mimeType": mime, "buffer": data})
                submit(page, "提交付款凭证", upload_path, status)
                expect(payment.get_by_role("alert")).to_have_text(message)
            assert [item["kind"] for item in request(client, "GET", upload_path, buyer).json()] == ["CONTRACT"]
            print("PASS mobile rejected unsupported MIME, mismatched extension/signature and synthetic ClamAV signature")

            file_input.set_input_files({"name": FILENAME, "mimeType": "application/pdf", "buffer": pdf})
            # Bind without listening, so this test cannot reach another scanner or stop the shared service.
            with socket() as unavailable:
                unavailable.bind(("127.0.0.1", 0))
                with patch.dict(os.environ, AIX_CLAMD_PORT=str(unavailable.getsockname()[1])):
                    failed = submit(page, "提交付款凭证", upload_path, 503)
            request_id = failed.header_value("X-Request-ID")
            assert request_id
            expect(payment.get_by_role("alert")).to_have_text(f"安全扫描暂不可用，附件未归档。 请求编号 {request_id}")
            expect(file_input).to_be_enabled()
            assert [item["kind"] for item in request(client, "GET", upload_path, buyer).json()] == ["CONTRACT"]
            print("PASS mobile scanner unavailable: 503, no new attachment, same selection ready for retry")

            busy_controls = []

            def check_in_flight(route):
                busy_controls.append((file_input.is_disabled(), clear.is_disabled()))
                route.continue_()

            page.route(lambda url: url == f"{base}/api/v1{upload_path}?kind=PAYMENT", check_in_flight, times=1)
            with page.expect_response(lambda res: res.request.method == "POST" and f"{upload_path}?" in res.url) as uploaded:
                receipt = submit(page, "提交付款凭证", f"{path}/payment-receipts", 201).json()
            assert busy_controls == [(True, True)], busy_controls
            assert uploaded.value.status == 201
            attachment = uploaded.value.json()
            digest = sha256(pdf).hexdigest()
            assert (attachment["filename"], attachment["size"], attachment["sha256"]) == (FILENAME, LIMIT, digest)
            assert receipt["attachment_id"] == attachment["id"]
            files = page.locator('[data-focused-order] [data-section="files"]')
            files.locator("summary").click()
            expect(files).to_contain_text(FILENAME)
            with page.expect_download() as download:
                button(page, "下载付款回单").click()
            assert download.value.suggested_filename == FILENAME
            download.value.save_as(output / FILENAME)
            assert (output / FILENAME).read_bytes() == pdf
            page.screenshot(path=output / "attachment-selected-and-stored.png")
            print(f"PASS mobile picker and clear are disabled in-flight; exact 5 MiB PDF and Chinese filename "
                  f"match stored metadata and downloaded bytes, SHA-256 {digest}")

            for extension, mime in (("png", "image/png"), ("jpg", "image/jpeg")):
                picture = b64decode(page.evaluate("mime => document.createElement('canvas').toDataURL(mime).split(',')[1]", mime))
                image = payment_upload(client, path, buyer, f"附件.{extension}", mime, picture, 201).json()
                assert (image["content_type"], image["sha256"]) == (mime, sha256(picture).hexdigest())
                assert request(client, "GET", f"{upload_path}/{image['id']}", buyer).content == picture
            download_path = f"{upload_path}/{attachment['id']}"
            request(client, "GET", download_path, seller, status=404)
            request(client, "GET", download_path, outsider, status=404)
            payment_upload(client, path, seller, FILENAME, "application/pdf", b"%PDF-1.4", 403)
            payment_upload(client, path, outsider, FILENAME, "application/pdf", b"%PDF-1.4", 404)
            assert not errors, errors
            print("PASS PNG/JPEG scan and byte round-trip; supplier and other company cannot access or upload buyer evidence")
            return {"browser": browser.version, "viewport": VIEWPORT, "order_id": receipt["order_id"],
                    "file": FILENAME, "bytes": LIMIT, "sha256": digest,
                    "passed": 6, "failed": 0, "skipped": 0, "phone_device": "not tested"}
        except Exception:
            page.screenshot(path=output / "failure-attachments.png")
            raise
        finally:
            browser.close()


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{name}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Place attachment artifacts outside the candidate tree on the project drive")
    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    env = {**clean_env(), **PROFILE, "DATABASE_URL": settings["pilot"], "AIX_CLAMD_PORT": str(settings["scanner"])}
    blocked = AssertionError("Model upstream traffic is prohibited in attachment QA")
    with patch.dict(os.environ, env, clear=True):
        if scratch_url("DATABASE_URL", "aix", "aix_regression").port != 56141 or int(settings["scanner"]) != 13340:
            parser.error("Select the dedicated mobile P0 PostgreSQL and test scanner")
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        args.output_dir.mkdir()
        with (patch("httpx.stream", side_effect=blocked),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=blocked),
              local_web() as client):
            result = check_attachments(client, args.browser, args.output_dir)
        (args.output_dir / "evidence.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Mobile attachments desktop Chrome {result['browser']}: 6 passed, 0 failed, 0 skipped. Phone device not tested.")


if __name__ == "__main__":
    main()
