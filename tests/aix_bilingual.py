"""Bilingual switch tests using the existing scratch-only workspace fixture."""

import json
import re

from playwright.sync_api import expect

from tests.aix_i18n import VISIBLE, check_labels
from tests.aix_workspace_browser import check_detail, main, picture, profile, seed, sign_in, sign_out


# Keep session values and typed data in the page. Only a boolean leaves the browser.
SNAPSHOT = """() => {
    const fields = [...document.querySelectorAll('input,textarea,select:not([data-language]),details,button,form')];
    const state = () => JSON.stringify([
        location.href, sessionStorage['aix.token'], sessionStorage['aix.workspace'],
        document.body.dataset.mode, document.body.dataset.page,
        fields.map(f => [f.isConnected, f.value, f.checked, f.disabled, f.open, f.files?.[0]?.name])
    ]);
    const before = state();
    window.matchesBefore = () => state() === before;
}"""

def exercise(page, entry, data, output, calls):
    mobile = entry.endswith("/mobile/")
    switch = page.locator("button[data-language]")
    root = page.locator("html")
    report = []

    def pair(name, anchor):
        expect(anchor).to_be_visible()
        expect(root).to_have_attribute("lang", "zh-CN")
        page.wait_for_load_state("networkidle")
        page.evaluate(SNAPSHOT)
        start = len(calls)
        titles = []
        for lang in ("zh-CN", "en"):
            if lang == "en":
                switch.focus()
                switch.press("Enter")
            expect(root).to_have_attribute("lang", lang)
            assert page.evaluate("matchesBefore()"), name
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            labels = page.evaluate(VISIBLE)
            assert not re.search("[\ue000\ue001]", labels), name
            if lang == "en":
                check_labels(page, allowed=("封面 & {name}.png",))
                if name.startswith("order"):
                    expect(page.locator(".order-total")).to_contain_text("USD 15.00")
            titles.append(page.title())
            page.screenshot(path=output / f"{name}-{lang}.png", full_page=True, animations="disabled")
        assert titles[0] != titles[1], titles
        switch.click()
        expect(root).to_have_attribute("lang", "zh-CN")
        assert page.title() == titles[0] and page.evaluate("matchesBefore()"), name
        assert len(calls) == start, (name, calls[start:])
        report.append(dict(page=name, titles=titles, retained=True, switch_requests=0))
        print(f"PASS {output.name} {name}: zh-CN → en → zh-CN, same controls, session, URL, zero requests")

    page.goto(entry + "#login")
    login = page.locator("[data-auth=login]")
    login.locator("input[name=email]").fill("tester")
    login.locator("input[name=password]").fill("fixture-only")
    login.locator("button[type=submit]").click()
    expect(login.get_by_role("alert")).to_have_text("请输入有效的邮箱地址。")
    pair("login", login)
    switch.click()
    expect(login.get_by_role("alert")).to_have_text("Enter a valid email address.")
    page.reload()
    expect(page.locator(".auth-heading h1")).to_have_text("Sign in to AIX")
    switch.click()
    sign_in(page, entry, data.accounts["buyer"], "buyer")
    if mobile:
        page.locator("[data-market=TOKEN_API]").click()
    else:
        page.locator("select[name=market]").select_option("TOKEN_API")
    item = page.locator(f'[data-products] a[href="#product/{data.sku}"]')
    expect(item).to_be_visible()
    page.locator("input[name=q]").fill("Token")
    pair("market", item)
    item.click()
    if mobile:
        page.get_by_role("link", name="发起询价").click()
    else:
        page.locator(".inquiry-details summary").click()
    page.locator("input[name=quantity]").fill("3")
    notes = page.locator("textarea[name=requirements]")
    notes.fill("Keep <sample> & {count} — 3 units")
    pair("rfq", notes)
    expect(notes).to_have_value("Keep <sample> & {count} — 3 units")

    page.goto(entry + "#orders/" + data.trade["id"])
    check_detail(page, True)
    pair("order", page.locator(".order-total"))
    if not mobile:
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator(".board-header .source-art")).to_have_count(1)
        pair("order-narrow", page.locator(".order-summary"))
        page.set_viewport_size({"width": 1440, "height": 960})
    profile(page)
    settings = page.locator("select[data-language]")
    if mobile:
        settings.select_option("en")
        page.reload()
        expect(settings).to_have_value("en")
        expect(page.locator("body")).to_have_attribute("data-mode", "buyer")
        settings.select_option("zh-CN")
    page.locator("[data-logout]").click()

    sign_in(page, entry, data.accounts["supplier"], "supplier")
    page.locator('.supplier-shortcuts a[href="#supply/products"]').click()
    page.locator('a.secondary[href^="#supply/"]').first.click()
    draft = page.locator("form[data-product]")
    draft.locator("[name=name]").fill("AIX Sample API")
    draft.locator("[name=unit_price]").fill("1.00230004")
    cover = page.locator(f"#sku-{data.sku} form[data-cover]")
    cover.locator('input[type=file]').set_input_files(
        {"name": "封面 & {name}.png", "mimeType": "image/png", "buffer": picture()})
    expect(cover.locator("[data-preview]")).to_be_visible()
    pair("products", draft)
    expect(cover.get_by_role("status")).to_contain_text("封面 & {name}.png")
    sign_out(page)
    return report


def run(client, browser, output):
    data = seed(client)
    base = str(client.base_url).rstrip("/")
    results = {"browser": browser.version, "state": data.trade["state"], "amount": data.trade["amount"]}
    for label, width, height in (("desktop", 1440, 960), ("mobile", 390, 844)):
        mobile = label == "mobile"
        directory = output / label
        directory.mkdir()
        context = browser.new_context(viewport={"width": width, "height": height}, timezone_id="Asia/Shanghai",
                                      locale="en-US", is_mobile=mobile, has_touch=mobile)
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
        page = context.new_page()
        errors, calls = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
        page.on("request", lambda r: calls.append(r.method) if "/api/" in r.url else None)
        try:
            results[label] = exercise(page, base + ("/mobile/" if mobile else "/"), data, directory, calls)
            assert not errors, errors
        finally:
            context.close()
    (output / "evidence.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(run)
