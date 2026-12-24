"""Buyer primary navigation using genuine mouse, keyboard and touch events on loopback."""

from tests.aix_buyer_browser import plan_data
from tests.aix_market_browser import main, expect, seed_market, sign_in, shot


NAV = ":is(.board-nav,.figma-nav)"
PAGES = {
    "market": "[data-featured][aria-busy=false]",
    "market/suppliers": ".vendor-offers [data-products]:not([aria-busy])",
    "market/solutions": "[data-api-cost]",
    "rfqs": "[data-state-filter]",
    "orders": ".purchase-list [data-results]:not([aria-busy])",
    "wallet": "[data-net]",
}


def landed(page, route):
    page.wait_for_url("**/#" + route)
    expect(page.locator(PAGES[route])).to_be_visible()
    expect(page.locator("body")).to_have_attribute("data-page", route)
    selected = page.locator(NAV + ' a[aria-current="page"]')
    expect(selected).to_have_attribute("href", "#" + route)
    expect(page).to_have_title(selected.inner_text().strip() + " · AIX")
    expect(page.locator(".store-hero")).to_have_count(int(route == "market"))
    expect(page.locator(".vendor-grid")).to_have_count(int(route == "market/suppliers"))
    expect(page.locator(".plan-card")).to_have_count(2 if route == "market/solutions" else 0)
    expect(page.locator(".board-scroll,.figma-body").first).to_have_js_property("scrollTop", 0)
    assert page.locator(NAV + " a").evaluate_all("links => links.map(a => a.hash)") == [
        "#" + key for key in PAGES
    ]


def visit(page, route, touch=False, keyboard=False):
    link = page.locator(f'{NAV} a[href="#{route}"]')
    if keyboard:
        link.press("Enter")
    elif touch:
        link.tap()
    else:
        link.click()
    landed(page, route)


def repeat(page, route, touch, requests):
    scroll = page.locator(".board-scroll")
    field = page.locator("[data-plan-search]" if route.endswith("solutions") else "[data-search] input[name=q]")
    field.fill("H100")
    value = field.input_value()
    history = page.evaluate("history.length")
    assert scroll.evaluate("s=>{s.scrollTop=s.scrollHeight; return s.scrollTop}") > 0
    calls = len(requests)
    visit(page, route, touch)
    expect(field).to_have_value(value)
    assert page.evaluate("history.length") == history and not requests[calls:], requests[calls:]


def slow_script(page, out, width):
    script = "**/source/app/solutions.js"
    pending = []
    page.route(script, lambda r: pending.append(r))
    with page.expect_request(script):
        page.locator(NAV + ' a[href="#market/solutions"]').click()
    expect(page.locator(NAV + " a[aria-current]")).to_have_attribute("href", "#market/solutions")
    expect(page.locator(".loading")).to_be_visible()
    shot(page, out, f"pending-{width}")
    visit(page, "market/suppliers")
    with page.expect_event("requestfinished", predicate=lambda r: r.url.endswith("/solutions.js")):
        pending[0].continue_()
    page.unroute(script)
    landed(page, "market/suppliers")
    visit(page, "market")


def product_back(page, section, rows):
    visit(page, section)
    link = page.locator(rows + ' a[href^="#product/"]').last
    link.scroll_into_view_if_needed()
    scroll = page.locator(".board-scroll")
    previous = scroll.evaluate("s=>s.scrollTop")
    assert previous > 0
    link.click()
    expect(page.locator("[data-listing-facts]")).to_be_visible()
    expect(page.locator(NAV + " a[aria-current]")).to_have_attribute("href", "#" + section)
    page.locator(".board-back").click()
    expect(page.locator(PAGES[section])).to_be_visible()
    expect(scroll).to_have_js_property("scrollTop", previous)
    link.click()
    expect(page.locator("[data-listing-facts]")).to_be_visible()
    visit(page, "market")


def run(client, browser, out):
    data = seed_market(client)
    plan_data(client, data)
    base = str(client.base_url).rstrip("/") + "/"
    for width, path in ((1440, ""), (1280, "source/"), (768, ""), (390, "mobile/"), (320, "mobile/")):
        touch = width <= 768
        context = browser.new_context(viewport={"width": width, "height": 820}, is_mobile=touch, has_touch=touch)
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: requests.append(r.method) if r.url.startswith(base + "api/") else None)
        page.set_default_timeout(7000)
        try:
            sign_in(page, base + path, data.buyer_account, "buyer")
            landed(page, "market")
            requests.clear()
            if width in (1280, 390):
                slow_script(page, out, width)
            if width == 1280:
                page.set_viewport_size({"width": width, "height": 480})
                assert page.locator(".board-nav").bounding_box()["y"] == 0
                assert page.locator(".workspace").bounding_box()["width"] == width
            for lang in ("zh-CN", "en"):
                if lang == "en":
                    page.locator("button[data-language]").click()
                expect(page.locator("html")).to_have_attribute("lang", lang)
                for route in PAGES:
                    if route != "market":
                        visit(page, route, touch)
                    if route.startswith("market"):
                        shot(page, out, f"{width}-{lang}-{route.split('/')[-1]}")
                        repeat(page, route, touch, requests)
                visit(page, "market", touch, keyboard=not touch)
                for section in ("market/suppliers", "market/solutions"):
                    page.locator(f'.store-block a[href="#{section}"]').click()
                    landed(page, section)
                    page.go_back()
                    landed(page, "market")
                    page.go_forward()
                    landed(page, section)
                    page.reload()
                    landed(page, section)
                    visit(page, "market", touch)
                print("PASS buyer menu, same link, shortcuts, history, refresh", path or "/", width, lang)
            if not path.startswith("mobile"):
                product_back(page, "market/suppliers", "tr[data-product-item]")
                product_back(page, "market/solutions", "[data-match]")
            assert not errors and set(requests) == {"GET"}, (errors, set(requests))
        except Exception:
            shot(page, out, f"failure-{width}")
            raise
        finally:
            context.close()


if __name__ == "__main__":
    main(run)
