"""Market search over both real entry pages, with a fully intercepted product API."""
import os
import runpy
import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

if os.environ.get("AIX_QA_BROWSER_DEPS"):
    sys.path.insert(0, os.environ["AIX_QA_BROWSER_DEPS"])
from playwright.sync_api import expect, sync_playwright


app = FastAPI()
runpy.run_path(str(Path(__file__).resolve().parents[1] / "aix" / "portal.py"))["install_portal"](app)
gpu = dict(id="gpu", market="COMPUTE", supplier_id="vendor", supplier_name="QA Compute",
           registered_gpus=8, available_gpus=None, name="H100", currency="USD", unit="GPU_HOUR", unit_price="2.10", service_region="US",
           specification=dict(gpu_model="H100", gpu_count=8, vram_gb=80, physical_region="us-east-1"))
model = dict(gpu, id="api", market="TOKEN_API", name="QA Model", unit="IMAGE",
             specification=dict(model="qa-image", model_version="v1", api_type="IMAGE"))
fixtures = {
    "auth/login": {"access_token": "fixture"},
    "admin/orders/exception-list": {"items": [], "total": 0},
    "admin/intake": {"paused": False},
    "products/gpu": dict(gpu, has_cover=True),
    "suppliers/vendor/public-profile": {"name": gpu["supplier_name"], "verified": True},
    "suppliers/vendor": dict(id="vendor", name="QA Compute", market="COMPUTE", status="APPROVED"),
    "suppliers/vendor/evidences": [],
    "suppliers/vendor/attachments": [],
    "suppliers/vendor/products": [dict(gpu, id=f"sku-{i}", status="PUBLISHED") for i in range(5)],
    "compute/resources": [],
}


def check(page, entry, client, *, operator=False):
    queries, errors, submissions = [], [], []
    mode = "operator" if operator else "buyer"
    user = dict(id=mode, email=f"{mode}@example.test", is_operator=operator)
    identity = dict(mode=mode, organization_id=None if operator else "buyer", personal=not operator,
                    name="平台运营" if operator else "个人采购", role="OPERATOR" if operator else "OWNER",
                    registration_country=None)
    cover = BytesIO()
    Image.new("RGB", (120, 360), "teal").save(cover, "JPEG")
    page.on("pageerror", lambda error: errors.append(str(error)))

    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname != "127.0.0.1":
            return route.abort()
        if not url.path.startswith("/api/v1/"):
            response = client.get(url.path)
            return route.fulfill(body=response.content, headers=dict(response.headers), status=response.status_code)
        path = url.path.removeprefix("/api/v1/")
        if route.request.method == "POST":
            submissions.append(path)
        if path == "products/gpu/cover":
            return route.fulfill(body=cover.getvalue(), content_type="image/jpeg")
        if path == "auth/workspaces":
            return route.fulfill(json=dict(user=user, current=identity, options=[identity]))
        if path == "products/api":
            return route.fulfill(status=503, json={"detail": "QA temporarily unavailable"})
        if path == "market/directory":
            return route.fulfill(json=dict(suppliers=[], service_regions=["US"], physical_regions=["us-east-1"],
                                           gpu_models=["H100"], prices={"USD/GPU_HOUR": ["2.10", "2.10"]}))
        if path == "market/featured":
            return route.fulfill(json=[model])
        if path != "market/offers":
            return route.fulfill(json=fixtures.get(path, {}), status=200 if path in fixtures else 404)
        query = dict(parse_qsl(url.query))
        queries.append(query)
        if query.get("q") == "retry" and queries[-2].get("q") != "retry":
            return route.fulfill(status=503, json={"detail": "QA temporarily unavailable"})
        rows = [fixtures["products/gpu"]] if query["market"] == "COMPUTE" else [model]
        if query.get("q") == "none":
            rows = []
        if query.get("market") == "COMPUTE" and query.get("sort"):
            rows = [dict(gpu, id=f"gpu-{i}", name=f"H100 {i}") for i in range(25)] + rows
        offset = int(query.get("offset", 0))
        route.fulfill(json=dict(items=rows[offset:offset+int(query.get("limit", 25))], total=len(rows), unmapped=0))

    page.route("**/*", respond)
    if not operator:
        page.route("**/navigation.js", lambda route: route.abort(), times=1)
    page.goto("http://127.0.0.1" + entry)
    if not operator:
        login = page.locator("[data-auth=login]")
        expect(login).to_be_visible()
        login.locator("[name=email]").fill("buyer@example.test")
        login.locator("[name=password]").fill("fixture-password")
        login.locator("button").tap()
        expect(page.get_by_role("dialog")).to_contain_text("加载失败")
        assert not submissions
        with page.expect_navigation():
            page.get_by_role("button", name="刷新页面").tap()
        expect(login).to_be_visible()
        page.locator('a[href="#register"]').tap()
        invitation = page.locator('[data-auth="accept-invitation"]')
        toggle = page.locator(".auth-form summary")
        toggle.tap()
        invitation.locator("button").tap()
        expect(invitation.locator("[name=email]")).to_be_focused()
        toggle.evaluate("el => el.scrollIntoView({block: 'center'})")
        assert toggle.evaluate("""el => {
          const r = el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        }""")
        expect(invitation.get_by_role("alert")).to_contain_text("邮箱")
        toggle.tap()
        expect(invitation).to_be_hidden()
        page.locator('a[href="#login"]').tap()
        expect(page.locator("[data-auth=login]")).to_be_visible()
    page.locator("[name=email]").fill(user["email"])
    page.locator("[name=password]").fill("fixture-password")
    page.locator(".auth-reveal").click()
    expect(page.locator("[name=password]")).to_have_attribute("type", "text")
    page.locator(".auth-reveal").click()
    expect(page.locator("[name=password]")).to_have_attribute("type", "password")
    page.locator("[data-auth=login] button[type=submit]").click()
    nav = page.get_by_role("navigation", name="主导航")
    expect(nav).to_be_visible()
    assert submissions == ["auth/login"]
    if operator:
        expect(page).to_have_url("http://127.0.0.1" + entry + "#ops")
        expect(page.locator("[data-results]")).to_contain_text("当前没有待办")
        expect(nav.locator('a[href="#market"]')).to_have_count(0)
        assert not queries
        # Loading a previous card must not move the next button under the pointer.
        pending = []
        page.route("**/api/v1/compute/resources?*", lambda route: pending.append(route), times=1)
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("location.hash = '#supply/vendor'")
        cards = page.locator("[data-resources]")
        first, second = cards.nth(0), cards.nth(1)
        first.evaluate("el => el.scrollIntoView({block:'center'})")
        with page.expect_request("**/api/v1/compute/resources?*"):
            first.locator("summary").click()
        target = second.locator("summary")
        target.evaluate("el => el.scrollIntoView({block:'center'})")
        rect = target.bounding_box()
        pending.pop().fulfill(json=[dict(gpu_model="H100", gpu_count=8, physical_region="US",
                                         verified_at="2026-01-01", rights_valid_until="2028-01-01",
                                         ownership_reference="rights", benchmark_reference="report")])
        expect(first).to_contain_text("已核验")
        assert abs(rect["y"] - target.bounding_box()["y"]) <= 1
        page.mouse.click(rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
        expect(second).to_contain_text("暂无已登记")
        assert not errors, errors
        print(entry, "operator home and delayed resource expansion passed")
        return
    expect(page).to_have_url("http://127.0.0.1" + entry + "#market")
    assert nav.locator(":scope > a").evaluate_all("links => links.map(link => link.hash)") == [
        "#market", "#market/suppliers", "#market/solutions", "#rfqs", "#orders", "#wallet",
    ]
    page.locator("a[data-market=COMPUTE]").click()
    expect(page).to_have_url("http://127.0.0.1" + entry + "#market/gpu")
    form = page.locator("[data-search]")
    results = page.locator("[data-products]")
    field = lambda name: page.locator(f"[name={name}]")
    submit = form.get_by_role("button", name="应用筛选")
    expect(results.locator('a[href="#product/gpu"]')).to_be_visible()
    expect(results.locator(".cover-image")).to_have_css("object-fit", "contain")
    if entry == "/":
        original = page.viewport_size
        for width in (768, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            for name in ("currency", "unit", "service_region"):
                assert field(name).bounding_box()["width"] >= 130, (width, name)
        page.set_viewport_size(original)
        thumbnail = results.get_by_role("button", name="查看商品大图：H100")
        thumbnail.tap()
        page.get_by_role("dialog", name="商品大图").get_by_role("button", name="关闭").tap()
        expect(thumbnail).to_be_focused()
        expect(results.locator('[data-compare-id=gpu]')).not_to_be_checked()
    expect(field("sort")).to_be_disabled()
    field("currency").select_option("USD")
    expect(field("sort")).to_be_disabled()
    field("unit").select_option("GPU_HOUR")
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
    expect(field("sort")).to_have_value("price_asc")
    field("sort").select_option("price_desc")
    expect(results.locator("[data-compare-id=gpu-0]")).to_be_visible()
    field("q").fill("not submitted")
    results.get_by_role("button", name="下一页").click()
    expect(results.get_by_role("button", name="上一页")).to_be_enabled()
    applied = dict(market="COMPUTE", currency="USD", unit="GPU_HOUR", min_price="0.00000001",
                   max_price="2.1", sort="price_desc", gpu_model="H100", offset="25", limit="25")
    assert queries[-1] == applied, queries
    results.locator("[data-compare-id=gpu]").click()
    # A slow cover must not move the inquiry action out from under a finger.
    delayed = []
    page.route("**/products/gpu/cover?*", lambda route: delayed.append(route), times=1)
    with page.expect_request("**/products/gpu/cover?*"):
        results.locator('a[href="#product/gpu"]').click()
    inquiry = page.locator('.inquiry-details summary, a[href="#product/gpu/quote"]')
    inquiry.evaluate("el => el.scrollIntoView({block: 'center'})")
    top = inquiry.bounding_box()["y"]
    delayed[0].fulfill(body=cover.getvalue(), content_type="image/jpeg")
    preview = page.get_by_role("button", name="查看商品大图")
    expect(preview).to_be_visible()
    assert abs(inquiry.bounding_box()["y"] - top) <= 1
    if entry == "/":
        page.set_viewport_size({"width": 1440, "height": 900})
        expect(page.locator(".product-hero .cover-image")).to_be_visible()
        assert page.locator(".product-hero").bounding_box()["width"] >= 300
        page.set_viewport_size(original)
    dialog = page.get_by_role("dialog", name="商品大图")
    preview.tap()
    expect(dialog).to_be_visible()
    expect(dialog.locator("canvas")).to_have_css("object-fit", "contain")
    dialog.get_by_role("button", name="关闭").tap()
    expect(dialog).to_have_count(0)
    preview.click()
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(preview).to_be_focused()
    page.get_by_text("发起询价", exact=True).click()
    page.locator("[name=gpu_count]").fill("2")
    expect(page.locator("[data-quote-estimate]")).to_have_text("100.8 USD")
    page.locator("[name=duration_hours]").fill("0")
    expect(page.locator("[data-quote-estimate]")).to_have_text("待填写")
    if entry == "/mobile/":
        page.locator(".figma-icon-link").click()
        expect(page.locator("[data-trust]")).to_be_visible()
    page.locator(".board-back,.figma-icon-link").click()
    expect(page.locator(".selection-bar")).to_contain_text("已选 1 个报价")
    expect(results.locator("[data-compare-id=gpu]")).to_be_checked()
    expect(results.get_by_role("button", name="上一页")).to_be_enabled()
    assert queries[-1] == applied
    expect(field("q")).to_have_value("")
    expect(field("sort")).to_have_value("price_desc")
    field("market").select_option("TOKEN_API")
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", offset="0", limit="25")
    expect(page.locator(".selection-bar")).to_contain_text("已选 0 个报价")
    expect(field("sort")).to_be_disabled()
    field("currency").select_option("USD")
    expect(field("unit").locator('[value="GPU_HOUR"]')).to_have_count(0)
    expect(field("unit").locator('[value="IMAGE"]')).to_have_count(1)
    field("unit").select_option("IMAGE")
    expect(field("min_price")).to_have_value("")
    expect(field("max_price")).to_have_value("")
    submit.click()
    expect(field("sort")).to_have_value("price_asc")
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", currency="USD", unit="IMAGE",
                               sort="price_asc", offset="0", limit="25")
    field("q").fill("none")
    field("q").press("Enter")
    expect(results).to_contain_text("暂无")
    page.get_by_role("button", name="清空筛选").click()
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == dict(market="TOKEN_API", offset="0", limit="25")
    field("q").fill("retry")
    field("q").press("Enter")
    results.get_by_role("button", name="重试").click()
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert queries[-1] == queries[-2] and queries[-1]["q"] == "retry"
    page.set_viewport_size({"width": 568, "height": 320})
    results.locator('a[href="#product/api"]').click()
    expect(page.get_by_role("button", name="重试")).to_be_visible()
    page.locator('#content a[href="#market/api"]').tap()
    expect(results.locator('a[href="#product/api"]')).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    print(entry, "passed", len(queries), "catalog requests")


if __name__ == "__main__":
    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.webkit.launch() if os.environ.get("AIX_QA_WEBKIT") else pw.chromium.launch(
            executable_path=os.environ.get("AIX_QA_CHROME"), args=["--disable-background-networking"])
        page = browser.new_page(viewport={"width": 768, "height": 1024})
        check(page, "/mobile/", client, operator=True)
        page.close()
        for entry in ("/", "/mobile/"):
            page = browser.new_page(viewport={"width": 320, "height": 568}, is_mobile=True, has_touch=True)
            check(page, entry, client)
            page.close()
        browser.close()
