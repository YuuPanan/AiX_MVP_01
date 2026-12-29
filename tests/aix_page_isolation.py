"""A missing page must not disable login, unrelated workspaces or navigation."""

from tests.aix_market_browser import expect, main, seed_market, shot, sign_in


def check_refresh(button):
    expect(button).to_be_visible()
    box = button.bounding_box()
    assert box and min(box["width"], box["height"]) >= 44, box


def run(client, browser, output):
    data = seed_market(client)
    base = str(client.base_url).rstrip("/") + "/"
    for width, route in ((1280, ""), (390, "mobile/")):
        entry = base + route
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        page = context.new_page()
        page.set_default_timeout(8000)
        errors, posts, requests = [], [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)

        def unavailable(request):
            requests.append(request.request.url)
            request.fulfill(status=503, content_type="text/plain", body="QA unavailable")

        for script in ("orders", "solutions", "compare"):
            page.route(f"**/source/app/{script}.js", unavailable)
        try:
            sign_in(page, entry, data.buyer_account, "buyer")
            page.locator("[data-market=COMPUTE]").click()
            expect(page.locator("[data-products] [data-product-item]").first).to_be_visible()
            assert not requests
            original_posts = posts.copy()
            boxes = page.locator("[data-products] [data-compare-id]")
            boxes.nth(0).check()
            boxes.nth(1).check()
            page.locator("[data-open-compare]").click()
            check_refresh(page.locator("dialog [data-page-reload]"))
            page.locator("dialog button").first.click()
            expect(page.locator("[data-compare-id]:checked")).to_have_count(2)
            with page.expect_request("**/source/app/solutions.js"):
                page.goto(entry + "#market/solutions")
            check_refresh(page.locator("[data-page-reload]"))
            with page.expect_request("**/source/app/orders.js"):
                page.goto(entry + "#orders")
            check_refresh(page.locator("[data-page-reload]"))
            assert {url.rsplit("/", 1)[-1] for url in requests} == {"orders.js", "compare.js", "solutions.js"}
            shot(page, output, f"missing-orders-{width}")
            page.goto(entry + "#wallet")
            expect(page.locator("[data-wallet]")).to_be_visible()
            page.goto(entry + "#profile")
            expect(page.locator("[data-logout]")).to_be_visible()
            page.goto(entry + "#orders")
            check_refresh(page.locator("[data-page-reload]"))
            page.unroute("**/source/app/orders.js", unavailable)
            page.locator("[data-page-reload]").click()
            page.locator(".purchase-list [data-order-more]").click()
            expect(page.locator(".purchase-list select[name=state]")).to_be_visible()
            expect(page.locator(".purchase-list [data-results]:not([aria-busy])")).to_be_visible()
            assert posts == original_posts and not errors, (posts, errors)
            shot(page, output, f"recovered-orders-{width}")
            print(f"PASS {width} login, market, wallet and profile isolated from 3 failed modules, recovery without POST")
        finally:
            context.close()


if __name__ == "__main__":
    main(run)
