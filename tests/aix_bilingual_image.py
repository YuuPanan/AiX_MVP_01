"""Exercise the existing image model order in both languages, using only the test transport."""

from base64 import b64decode
import os
from unittest.mock import patch

import httpx
from playwright.sync_api import expect
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from tests import aix10_image_model as image
from tests.aix02_authorization import credentials, login, request
from tests.aix_i18n import catalog, check_labels
from tests.aix_workspace_browser import main


def run(client, browser, output):
    base = str(client.base_url).rstrip("/")
    admin, account = credentials(), credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **admin)
    operator = login(client, admin)
    request(client, "POST", "/auth/register", status=201, json=account)
    buyer = login(client, account)
    company = request(client, "POST", "/organizations", operator, status=201,
                      json={"name": "Studio QA", "registration_country": "US", "owner_email": account["email"]}).json()
    seller = image.supplier(client, operator, "image")
    draft = request(client, "POST", "/products", seller[1], status=201,
                    json=image.product_data(seller[2], "IMAGE", "IMAGE")).json()
    sku = image.publish(client, operator, draft["id"], seller[3])
    os.environ.update(AIX_TOKEN_IMAGE_PRODUCT_ID=sku["id"], AIX_TOKEN_IMAGE_PROVIDER_URL=image.IMAGE_ENDPOINT,
                      AIX_TOKEN_IMAGE_PROVIDER_KEY=image.IMAGE_KEY, AIX_TOKEN_IMAGE_PROVIDER_MODEL=image.IMAGE_MODEL,
                      AIX_TOKEN_IMAGE_PROVIDER_ID="synthetic-image-upstream", AIX_TOKEN_IMAGE_PROVIDER_MODEL_VERSION=image.IMAGE_VERSION,
                      AIX_TOKEN_IMAGE_PROVIDER_REGION="Synthetic Local", AIX_TOKEN_IMAGE_PROVIDER_RATE_VERSION="qa-image-rate",
                      AIX_TOKEN_IMAGE_PROVIDER_CURRENCY="USD", AIX_TOKEN_IMAGE_RATE_PER_IMAGE=str(image.RATE))
    original = httpx.HTTPTransport.handle_request
    for lang in ("en", "zh-CN"):
        labels = catalog(lang)
        order = image.buy(client, operator, (company["id"], buyer), seller, sku)
        upstream = image.SyntheticUpstream()
        upstream.release.set()

        def send(transport, req):
            if req.url.host == "127.0.0.1":
                return original(transport, req)
            return mock.handle_request(req)

        with httpx.MockTransport(upstream.send) as mock, patch.object(httpx.HTTPTransport, "handle_request", send):
            for mobile in (False, True):
                label = "mobile" if mobile else "desktop"
                entry = base + ("/mobile/" if mobile else "/")
                page = browser.new_page(viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 960},
                                        locale="en-US", is_mobile=mobile, has_touch=mobile)
                page.set_default_timeout(8000)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
                page.goto(entry + "#login")
                if lang == "en":
                    page.locator("button[data-language]").click()
                form = page.locator("[data-auth=login]")
                for key, value in account.items():
                    form.locator(f"input[name={key}]").fill(value)
                form.locator("button[type=submit]").click()
                expect(page.locator("[data-search]")).to_be_visible()
                page.goto(entry + "#orders/" + order["id"])
                expect(page.locator(".order-summary")).to_be_visible()
                if mobile:
                    expect(page.get_by_text(labels["delivery.desktop_image"], exact=True)).to_be_visible()
                    expect(page.locator("[data-image-preview]")).to_have_count(0)
                else:
                    page.get_by_label(labels["image.prompt"]).fill("synthetic-success")
                    page.get_by_role("button", name=labels["image.generate"], exact=True).click()
                    expect(page.locator("[data-image-status]")).to_contain_text(labels["image.done"])
                    expect(page.locator("[data-image-preview] canvas")).to_be_visible()
                    with page.expect_download() as downloaded:
                        page.locator("[data-image-download]").click()
                    assert downloaded.value.path().read_bytes() == b64decode(image.IMAGE_BASE64)
                if lang == "en":
                    check_labels(page)
                page.screenshot(path=output / f"{label}-image-{lang}.png")
                if mobile:
                    session = page.evaluate("sessionStorage.getItem('aix.token')")
                    writes = []
                    page.on("request", lambda r: writes.append(r.method) if r.method not in ("GET", "HEAD") else None)
                    page.get_by_role("link", name=labels["delivery.desktop_link"], exact=True).click()
                    page.wait_for_url(base + "/#orders/" + order["id"], timeout=4500)
                    expect(page.get_by_label(labels["image.prompt"])).to_be_visible()
                    assert page.evaluate("sessionStorage.getItem('aix.token')") == session and not writes
                    assert len(page.context.pages) == 1
                    page.screenshot(path=output / f"main-order-{lang}.png")
                    page.go_back()
                    expect(page.get_by_text(labels["delivery.desktop_image"], exact=True)).to_be_visible()
                    assert page.url == entry + "#orders/" + order["id"] and not writes
                    print("PASS mobile opens the same desktop order, returns without a write", lang)
                page.context.close()
                print("PASS", label, lang, "image model", flush=True)
        assert upstream.calls["synthetic-success"] == 1
        image.verify_image_statement(client, order, buyer, 1)


if __name__ == "__main__":
    main(run)
