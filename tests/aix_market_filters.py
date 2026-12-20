"""Market search over both real entry pages, with a fully intercepted product API."""
import os
import runpy
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

if os.environ.get("AIX_QA_BROWSER_DEPS"):
    sys.path.insert(0, os.environ["AIX_QA_BROWSER_DEPS"])
from playwright.sync_api import expect, sync_playwright


app = FastAPI()
runpy.run_path(str(Path(__file__).resolve().parents[1] / "aix" / "portal.py"))["install_portal"](app)
gpu = dict(id="gpu", market="COMPUTE", supplier_id="vendor", supplier_name="QA Compute",
           name="H100", currency="USD", unit="GPU_HOUR", unit_price="2.10", service_region="US",
           specification=dict(gpu_model="H100", gpu_count=8, vram_gb=80, physical_region="us-east-1"))
model = dict(gpu, id="api", market="TOKEN_API", name="QA Model", unit="IMAGE",
             specification=dict(model="qa-image", model_version="v1", api_type="IMAGE"))
fixtures = {
    "auth/login": {"access_token": "fixture"},
    "users/me": {"email": "buyer@example.test", "personal_organization_id": "buyer"},
    "organizations": [],
    "products/gpu": gpu,
    "suppliers/vendor/public-profile": {"name": gpu["supplier_name"], "verified": True},
}


def check(page, entry, client):
    queries, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname != "127.0.0.1":
            return route.abort()
        if not url.path.startswith("/api/v1/"):
            response = client.get(url.path)
            return route.fulfill(body=response.content, headers=dict(response.headers), status=response.status_code)
        path = url.path.removeprefix("/api/v1/")
        if path != "products":
            return route.fulfill(json=fixtures.get(path, {}), status=200 if path in fixtures else 404)
        query = dict(parse_qsl(url.query))
        queries.append(query)
        if query.get("q") == "retry" and queries[-2].get("q") != "retry":
            return route.fulfill(status=503, json={"detail": "QA temporarily unavailable"})
        rows = [gpu] if query["market"] == "COMPUTE" else [model]
        if query.get("q") == "none":
            rows = []
        if query.get("market") == "COMPUTE" and query.get("sort") and query["offset"] == "0":
            rows += [dict(gpu, id=f"gpu-{i}", name=f"H100 {i}") for i in range(25)]
        route.fulfill(json=rows)

    page.route("**/*", respond)
    page.goto("http://127.0.0.1" + entry)
    page.locator("[name=email]").fill("buyer@example.test")
    page.locator("[name=password]").fill("fixture-password")
    page.locator(".auth-reveal").click()
    expect(page.locator("[name=password]")).to_have_attribute("type", "text")
    page.locator(".auth-reveal").click()
    expect(page.locator("[name=password]")).to_have_attribute("type", "password")
    page.locator("[data-auth=login] button[type=submit]").click()
    form = page.locator("[data-search]")
    results = page.locator("[data-products]")
    field = lambda name: form.locator(f"[name={name}]")
    submit = form.get_by_role("button", name="应用筛选")
    expect(results.locator('a[href="#product/gpu"]')).to_be_visible()
    form.locator("summary").click()
    expect(field("sort")).to_be_disabled()
    field("currency").select_option("USD")
    expect(field("sort")).to_be_disabled()
    field("unit").select_option("GPU_HOUR")
    field("sort").select_option("price_desc")
    field("min_price").fill("0.000000001")
    submit.click()
    expect(form.get_by_role("alert")).to_contain_text("小数最多 8 位")
    # Adjacent decimals that compare equal as JavaScript Number values.
    field("min_price").fill("999999999999.00000001")
    field("max_price").fill("999999999999")
    submit.click()
    expect(form.get_by_role("alert")).to_contain_text("最低单价")
    assert len(queries) == 1
    field("min_price").fill("0.00000001")
    field("max_price").fill("2.1")
    field("gpu_model").fill(" H100 ")
    assert form.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    submit.click()
    expect(form.locator(".market-filter-summary")).to_contain_text("单价降序")
    field("q").fill("not submitted")
    results.get_by_role("button", name="下一页").click()
    expect(results.get_by_role("button", name="上一页")).to_be_enabled()
    applied = dict(market="COMPUTE", currency="USD", unit="GPU_HOUR", min_price="0.00000001",
                   max_price="2.1", sort="price_desc", gpu_model="H100", offset="25", limit="26")
    assert queries[-1] == applied, queries
    results.locator("[data-compare-id=gpu]").click()
    results.locator('a[href="#product/gpu"]').click()
    page.get_by_text("发起询价", exact=True).click()
    page.locator("[name=gpu_count]").fill("2")
    expect(page.locator("[data-quote-estimate]")).to_have_text("100.8 USD")
    page.locator("[name=duration_hours]").fill("0")
    expect(page.locator("[data-quote-estimate]")).to_have_text("待填写")
    if entry == "/mobile/":
        page.locator(".figma-icon-link").click()
        expect(page.locator("[data-trust]")).to_be_visible()
    page.locator(".board-back,.figma-icon-link").click()
    expect(page.locator("[data-compare]")).to_be_visible()
    expect(results.locator("[data-compare-id=gpu]")).to_have_attribute("aria-pressed", "true")
    expect(results.get_by_role("button", name="上一页")).to_be_enabled()
    assert queries[-1] == applied
    expect(field("q")).to_have_value("")
    expect(field("sort")).to_have_value("price_desc")
    if entry == "/mobile/":
        form.locator('[data-market="TOKEN_API"]').click()
    else:
        field("market").select_option("TOKEN_API")
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", currency="USD", offset="0", limit="26")
    expect(page.locator("[data-compare]")).to_be_hidden()
    expect(field("sort")).to_be_disabled()
    expect(field("unit").locator('[value="GPU_HOUR"]')).to_have_count(0)
    expect(field("unit").locator('[value="IMAGE"]')).to_have_count(1)
    form.locator("summary").click()
    field("unit").select_option("IMAGE")
    expect(field("min_price")).to_have_value("")
    expect(field("max_price")).to_have_value("")
    field("sort").select_option("price_asc")
    submit.click()
    expect(form.locator(".market-filter-summary")).to_contain_text("单价升序")
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", currency="USD", unit="IMAGE",
                               sort="price_asc", offset="0", limit="26")
    field("q").fill("none")
    field("q").press("Enter")
    expect(results).to_contain_text("暂无")
    page.get_by_role("button", name="清空筛选").click()
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", offset="0", limit="26")
    field("q").fill("retry")
    field("q").press("Enter")
    results.get_by_role("button", name="重试").click()
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == queries[-2] and queries[-1]["q"] == "retry"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    print(entry, "passed", len(queries), "catalog requests")


if __name__ == "__main__":
    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.webkit.launch() if os.environ.get("AIX_QA_WEBKIT") else pw.chromium.launch(
            executable_path=os.environ.get("AIX_QA_CHROME"), args=["--disable-background-networking"])
        for entry in ("/", "/mobile/"):
            page = browser.new_page(viewport={"width": 320, "height": 568}, is_mobile=True, has_touch=True)
            check(page, entry, client)
            page.close()
        browser.close()
