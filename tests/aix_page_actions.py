"""Buyer navigation, wallet loading, unavailable content and RFQ controls on an isolated server."""

import re
from urllib.parse import urlsplit

from tests.aix_buyer_browser import plan_data
from tests.aix_buyer_navigation import NAV, landed, visit
from tests.aix_market_browser import expect, main, picture, request, seed_market, shot, sign_in


def header_labels(page):
    for language in ("zh-CN", "en"):
        expect(page.locator("html")).to_have_attribute("lang", language)
        for width in (1000, 1024, 1100):
            page.set_viewport_size({"width": width, "height": 768})
            labels = page.locator(NAV + " a").evaluate_all("""links => links.map(link => {
                const range = new Range();
                range.selectNodeContents([...link.childNodes].find(n => n.nodeType === 3 && n.textContent.trim()));
                const boxes = range.getClientRects();
                const r = link.getBoundingClientRect();
                return boxes.length === 1 && boxes[0].x >= r.x - 1 && boxes[0].right <= r.right + 1 &&
                    link.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
            })""")
            assert labels == [True] * 6, (language, width, labels)
        page.locator("button[data-language]").click()
    page.set_viewport_size({"width": 1440, "height": 844})


def wallet_history(page, touch):
    pending = []
    pattern = "**/organizations/*/wallet?*"
    history = page.locator("[data-procurement] > summary")
    for success in (True, False):
        page.route(pattern, lambda route: pending.append(route), times=1)
        with page.expect_request(pattern):
            page.locator('nav a[href="#wallet"]').click()
        expect(page.locator("[data-ledger]")).to_be_visible()
        expect(history).to_be_hidden()
        if success:
            pending.pop().continue_()
            landed(page, "wallet")
        else:
            pending.pop().fulfill(status=503, json={"detail": "Synthetic interruption"})
            expect(page.locator("[data-net]")).to_have_count(0)
        expect(history).to_be_visible()
        history.tap() if touch else history.click()
        expect(page.locator("[data-procurement-export]")).to_be_visible()
        visit(page, "market", touch)


def supplier_return(page, entry, touch):
    visit(page, "market/suppliers", touch)
    item = page.locator('tr[data-product-item] a[href^="#product/"]').last
    expect(item).to_be_visible()
    item.evaluate("e => e.scrollIntoView({block:'center'})")
    scroll = page.locator(".board-scroll")
    before = scroll.evaluate("e => e.scrollTop")
    href = item.get_attribute("href")
    item.click()
    seller = page.locator("a[data-seller]")
    expect(seller).to_be_visible()
    profile = seller.get_attribute("href")
    seller.click()
    expect(page).to_have_url(entry + profile)
    expect(page.locator("[data-supplier-page]")).to_be_visible()
    page.go_back()
    expect(page).to_have_url(entry + href)
    expect(seller).to_be_visible()
    back = page.locator(".figma-header .figma-icon-link, .board-back").first
    expect(back).to_have_attribute("href", "#market/suppliers")
    expect(back).to_have_attribute("aria-label", "返回供应商列表")
    back.click()
    expect(page).to_have_url(entry + "#market/suppliers")
    expect(item).to_have_attribute("href", href)
    expect(scroll).to_have_js_property("scrollTop", before)


def strict_return(page, entry, data):
    first, other = (p["id"] for p in data.plans[:2])
    visit(page, "market/solutions")
    page.locator("[data-adjust]").click()
    usage = page.locator("[data-usage]")
    usage.locator("[name=gpu]").select_option(first)
    usage.locator("[name=gpu_count]").fill("2")
    usage.locator("[name=duration_hours]").fill("72")
    country = usage.locator("[name=required_deployment_country]")
    country.select_option("SG")
    expect(country.locator("option:checked")).to_have_text("SG · 新加坡")
    page.locator("[data-available]").check()
    expect(page.locator("[data-match]")).to_have_count(1)
    page.locator("[data-match] a").click()
    expect(page.locator("form [data-required-region]")).to_contain_text("SG · 新加坡")
    page.locator("a[data-seller]").click()
    page.locator(f'[data-portfolio] a[href="#product/{other}"]').click()
    expect(page.locator("[data-blocked-inquiry]")).to_be_visible()
    page.go_back()
    expect(page.locator("[data-portfolio]")).to_be_visible()
    page.go_back()
    for reread in (False, True):
        if reread:
            page.reload()
        expect(page).to_have_url(entry + "#product/" + first + "/quote")
        expect(page.locator("form [data-required-region]")).to_contain_text("SG · 新加坡")
        expect(page.locator("form [name=gpu_count]")).to_have_value("2")
        expect(page.locator("form [name=duration_hours]")).to_have_value("72")


def unavailable(page, entry, item, touch):
    for status in (403, 404):
        visit(page, "market", touch)
        page.locator("a[data-market=COMPUTE]").click()
        link = page.locator(f'[data-products] a[href="#product/{item}"]').first
        expect(link).to_be_visible()
        api = f"**/api/v1/products/{item}*"
        page.route(api, lambda r: r.fulfill(status=status, json={"detail": "Unavailable"}), times=1)
        with page.expect_response(api) as response:
            link.click()
        assert response.value.status == status
        landed(page, "market")
        notice = page.locator("#notice")
        expect(notice).to_be_visible()
        assert item not in notice.inner_text()
        visit(page, "market/suppliers", touch)
        expect(notice).to_be_hidden()
    card = page.locator("a.vendor-card").first
    for rows in ([], [{"id": "other"}]):
        href = card.get_attribute("href")
        path = "**/market/suppliers?supplier_id=" + href.split("/")[-1]
        page.route(path, lambda r: r.fulfill(json={"items": rows, "total": len(rows)}), times=1)
        card.click()
        expect(page).to_have_url(entry + href)
        expect(page.locator("h1")).to_have_text("暂无可查看的供应商资料")
        expect(page.locator("[data-supplier-page]")).to_have_count(0)
        page.locator('.store a[href="#market/suppliers"]').click()
        landed(page, "market/suppliers")


def quantity(page, item):
    visit(page, "market", True)
    page.locator("a[data-market=COMPUTE]").tap()
    page.locator(f'[data-products] a[href="#product/{item}"]').first.tap()
    page.locator(f'.figma-actions a[href="#product/{item}/quote"]').tap()
    form = page.locator(".figma-quote-form")
    minus = form.locator('[data-step="-1"]')
    plus = form.locator('[data-step="1"]')
    count = form.locator("[name=gpu_count]")
    expect(minus).to_be_disabled()
    plus.tap()
    expect(count).to_have_value("2")
    expect(form.locator("[data-quote-estimate]")).to_contain_text("100.8")
    minus.tap()
    expect(minus).to_be_disabled()
    count.fill("10000")
    expect(plus).to_be_disabled()
    minus.tap()
    expect(count).to_have_value("9999")
    expect(plus).to_be_enabled()


def supplier_pictures(client, page, entry, data):
    sign_in(page, entry, data.seller_account, "supplier")
    page.goto(entry + "#profile")
    profile = page.locator(".supplier-profile")
    expect(profile.locator(".profile-monogram")).to_have_text("星桥")
    page.goto(entry + "#rfqs")
    expect(page.locator(".request-card .layers").first).to_be_visible()
    expect(page.locator(".request-card .rack").first).to_be_visible()
    item = data.product
    sid = request(client, "GET", f"/products/{item}", data.seller).json()["supplier_id"]
    request(
        client, "POST", f"/suppliers/{sid}/products/{item}/cover",
        {**data.seller, "Content-Type": "image/png", "X-Filename": "cover.png"},
        content=picture(size=(480, 260)), status=204,
    )
    page.reload()
    image = page.locator(f'.request-card img[src^="/api/v1/products/{item}/cover"]').first
    expect(image).to_be_visible()
    image.tap()
    preview = page.locator(".request-title .cover-open")
    expect(preview.locator("img")).to_have_attribute("src", re.compile(f"/api/v1/products/{item}/cover[?]"))
    preview.tap()
    page.locator("dialog.cover-viewer button").tap()
    expect(page.locator("dialog.cover-viewer")).to_have_count(0)
    back = page.locator(".figma-header a.figma-icon-link")
    expect(back.locator("svg path")).to_be_visible()
    back.tap()
    expect(page).to_have_url(entry + "#rfqs")
    expect(image).to_be_visible()


def run(client, browser, out):
    base = str(client.base_url).rstrip("/") + "/"
    assert urlsplit(base).hostname == "127.0.0.1"
    data = seed_market(client)
    plan_data(client, data)
    item = data.plans[0]["id"]
    for width, path in ((1440, ""), (390, "mobile/")):
        mobile = bool(path)
        context = browser.new_context(viewport={"width": width, "height": 844}, has_touch=mobile, is_mobile=mobile)
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_default_timeout(7500)
        try:
            sign_in(page, base + path, data.buyer_account, "buyer")
            landed(page, "market")
            if not mobile:
                header_labels(page)
            wallet_history(page, mobile)
            supplier_return(page, base + path, mobile)
            unavailable(page, base + path, item, mobile)
            if mobile:
                quantity(page, item)
                supplier = context.new_page()
                supplier.on("pageerror", lambda exc: errors.append(str(exc)))
                supplier_pictures(client, supplier, base + path, data)
            else:
                strict_return(page, base + path, data)
            assert not errors, errors
            print("PASS wallet history, product history, unavailable pages and RFQ controls", width)
        except Exception:
            shot(page, out, f"failed-actions-{width}")
            raise
        finally:
            context.close()


if __name__ == "__main__":
    main(run)
