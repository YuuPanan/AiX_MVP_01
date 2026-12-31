"""Check the actual buyer's order, window, payment and bill in the isolated browser harness."""

from datetime import UTC, datetime, timedelta

from tests.aix02_authorization import funded_order, issue_quote, request, upload
from tests.aix_buyer_browser import check_layout, plan_data
from tests.aix_wallet import wallet_edges, wallet_fixture
from tests.aix_market_browser import seed_market, shot
from tests.aix_workspace_browser import expect, main, sign_in


def schedule(client, data, *, start=None):
    start = start or datetime.now(UTC).replace(microsecond=0) + timedelta(days=6)
    quote = issue_quote(
        client,
        {
            "organization_id": data.customer,
            "product_id": data.product,
            "requirements": "168h QA",
            "compute_schedule": {"starts_at": start.isoformat(), "duration_hours": 168, "gpu_count": 2},
        },
        data.buyer,
        data.seller,
    )
    path, _, _ = funded_order(client, quote, data.customer, data.org, data.buyer, data.seller, data.operator)
    window = request(client, "GET", "/compute" + path + "/reservation", data.buyer).json()
    proof = upload(client, path, "DELIVERY", data.operator)
    request(
        client,
        "POST",
        "/compute" + path + "/provisioning",
        data.operator,
        status=201,
        json={
            "resource_id": window["resource_id"],
            "instance_reference": "QA-stage-two-" + window["order_id"][:8],
            "starts_at": window["starts_at"],
            "ends_at": window["ends_at"],
            "delivery_owner": "QA operations",
            "opening_attachment_id": proof["id"],
            "opened_at": datetime.now(UTC).isoformat(),
        },
    )
    data.running = window["order_id"]
    data.at_108 = start + timedelta(hours=108)


def renewal_draft(p, entry, data, details):
    writes = []

    def record(req):
        if req.method not in ("GET", "HEAD", "OPTIONS"):
            writes.append((req.method, req.url))

    p.on("request", record)
    details.locator("[data-renew-order]").click()
    expect(p).to_have_url(entry + "#product/" + data.product + "/quote")
    draft = p.locator("form:has([data-renewal-draft])")
    expect(draft).to_contain_text(data.running[:8].upper())
    expect(draft.locator("[name=gpu_count]")).to_have_value("2")
    expect(draft.locator("[name=duration_hours]")).to_have_value("168")
    proposed = draft.locator("[name=starts_at]").evaluate("field => Date.parse(field.value)")
    end = (data.at_108 + timedelta(hours=60)).timestamp() * 1000
    assert end <= proposed < end + 60000, (proposed, end)
    p.locator(f'a[href="#orders/{data.running}"]').first.click()
    expect(details.locator(".order-reference")).to_contain_text(data.running)
    p.remove_listener("request", record)
    assert not writes, writes


def orders(client, p, entry, data, folder):
    p.clock.set_fixed_time(data.at_108)
    p.goto(entry + "#orders")
    select = p.locator("select[name=state]")
    expect(select).to_have_count(1)
    p.locator("[data-order-more]").click()
    select.select_option("FULFILLING")
    cards = p.locator("[data-order-id]")
    expect(cards).to_have_count(3)
    target = cards.and_(p.locator(f'[data-order-id="{data.running}"]'))
    expect(target.locator("progress")).to_have_attribute("value", "64.3")
    expect(target.locator("[data-window]")).to_contain_text("108 / 168")
    expect(target).to_contain_text(data.running)
    check_layout(p)
    shot(p, folder, "orders")
    target.locator(f'a[href="#orders/{data.running}"]').click()
    details = p.locator("[data-focused-order] .order-detail")
    expect(details.locator("[data-resources]")).to_contain_text("QA-stage-two")
    expect(details.locator("[data-resources] progress")).to_have_attribute("value", "64.3")
    expect(details.locator("[data-telemetry] dd")).to_have_text(["暂无数据"] * 4)
    expect(details.locator("[data-step=bill]")).to_be_attached()
    expect(details.locator(".purchase-monitor [data-contact-support]")).to_be_visible()
    expect(details.locator("[data-contact-support]")).to_have_count(1)
    expect(details.locator(".device-metric")).to_have_count(3)
    expect(details.locator("[data-sample-notice], [data-sample]")).to_have_count(0)
    extras = details.locator(".order-docs > summary")
    expect(extras).to_be_visible()
    extras.click()
    expect(details.locator("[data-step=bill]")).to_be_visible()
    assert details.locator(".order-docs").bounding_box()["width"] >= details.bounding_box()["width"] - 2
    details.locator("[data-toggle-panels]").click()
    expect(details.locator("[data-section][open]")).to_have_count(5)
    extras.click()
    details.locator(".order-guide button").click()
    expect(details.locator("[data-step=history]")).to_be_focused()
    expect(details.locator("[data-step=bill]")).to_be_visible()
    extras.click()
    assert data.running in p.url
    check_layout(p)
    shot(p, folder, "order-detail")
    p.clock.set_fixed_time(data.at_108 + timedelta(minutes=12))
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(details.locator("[data-window]")).to_contain_text("108.2 / 168")
    expect(details.locator("[data-resources] progress")).to_have_attribute("value", "64.4")
    if p.viewport_size["width"] == 1440:
        details.locator("[data-renew-order]").click()
        notice = p.get_by_role("dialog")
        expect(notice).to_contain_text("缺少必需的已核验地区")
        expect(p.locator("[data-renewal-draft]")).to_have_count(0)
        shot(p, folder, "renewal-blocked")
        notice.locator("[data-action]").click()
        expect(details.locator(".order-reference")).to_contain_text(data.running)
        request(client, "PUT", f"/admin/products/{data.product}/region-scope", data.operator,
                json={"deployment_country": "CN", "service_countries": ["CN"]})
    renewal_draft(p, entry, data, details)
    p.locator("button[data-language]").click()
    expect(details.locator("[data-telemetry] dd")).to_have_text(["No data"] * 4)
    details.locator("[data-resources]").scroll_into_view_if_needed()
    shot(p, folder, "resources-en")
    p.locator('a[href="#orders"]:not(nav a)').first.click()
    expect(select).to_have_value("FULFILLING")
    expect(cards).to_have_count(3)
    other = cards.locator('[href$="/overview"]').last
    other_id = other.get_attribute("href").split("/")[1]
    assert other_id != data.running
    other.click()
    running = p.locator("[data-purchase-group=running]")
    expect(running.locator(f'[data-order-id="{other_id}"] .order-overview')).to_be_visible()
    running.locator(f'a[href="#orders/{other_id}"]').click()
    expect(details).not_to_contain_text("QA-stage-two")
    p.goto(entry + "#orders/" + other_id + "/manage")
    expect(details.locator(".order-guide button")).to_be_focused()
    assert other_id in p.url and data.running not in p.url
    p.goto(entry + "#orders")
    p.locator("[data-order-filter=COMPLETED]").click()
    expect(select).to_have_value("COMPLETED")
    expect(cards).to_have_count(1)
    complete = data.completed["id"]
    cards.locator(f'a[href="#orders/{complete}/bill"]').click()
    expect(details.locator("[data-step=bill]")).to_be_focused()
    expect(details.locator("[data-resources]")).to_have_count(0)
    with p.expect_download() as csv:
        details.locator("[data-step=bill]").locator("..").locator("button").click()
    assert csv.value.suggested_filename == f"aix-statement-{complete}.csv"
    print("PASS scoped 108/168 elapsed, no telemetry, second order, filter and completed bill", p.viewport_size)


def wallet(p, entry, data, folder):
    p.clock.set_fixed_time(datetime.now(UTC))
    p.goto(entry + "#wallet")
    box = p.locator("[data-wallet]")
    expect(box.locator("[data-net]")).to_have_text("$4,034.40")
    expect(box.locator("[data-paid]")).to_contain_text("4,130.40")
    expect(box.locator("[data-refunded]")).to_contain_text("96.00")
    expect(box.locator("[data-pending]")).to_contain_text("90.00")
    expect(box.locator("[data-entry]")).to_have_count(5)
    expect(box.locator("[data-document]")).to_have_count(4)
    statuses = p.locator("[data-results] article.record > p:first-of-type")
    expect(statuses.first).to_be_visible()
    expect(p.locator("[data-wallet] + h2")).to_contain_text("All periods and currencies")
    for text in statuses.all_inner_texts():
        parts = text.split(" · ")
        assert len(parts) == len(set(parts)), text
    if datetime.now(UTC).day >= 3:
        box.locator(".spend-trend summary").click()
        expect(box.locator(".spend-trend details p")).to_have_count(3)
        expect(box.locator(".spend-trend details p").first).to_contain_text("1,512.00")
        expect(box.locator(".spend-trend details p").last).to_contain_text("4,034.40")
        box.locator(".spend-trend summary").click()
    expect(box.locator('[data-entry="PENDING"] button')).to_have_count(0)
    check_layout(p)
    shot(p, folder, "wallet-en")
    p.locator("button[data-language]").click()
    expect(p.locator("[data-wallet] + h2")).to_contain_text("所有期间和币种")
    assert "付款已核验 · 付款已核验" not in statuses.all_inner_texts()
    check_layout(p)
    shot(p, folder, "wallet")
    refund = box.locator('[data-entry="REFUNDED"]')
    with p.expect_download() as proof:
        refund.locator("button").click()
    assert proof.value.suggested_filename.endswith(".pdf")
    code = refund.locator("a").get_attribute("href")
    refund.locator("a").click()
    expect(p.locator("[data-step=bill]")).to_be_focused()
    assert p.url.endswith(code)
    p.goto(entry + "#wallet")
    box.locator("[name=wallet_month]").fill(data.previous)
    box.locator("[type=submit]").click()
    expect(box.locator("[data-net]")).to_have_text("$45.00")
    expect(box.locator("[data-entry]")).to_have_count(2)
    box.locator("[name=wallet_month]").fill(datetime.now(UTC).strftime("%Y-%m"))
    box.locator("[name=wallet_currency]").select_option("CNY")
    box.locator("[type=submit]").click()
    expect(box.locator("[data-net]")).to_have_text("¥23,120.00")
    expect(p.locator("[data-procurement]")).to_be_visible()
    print("PASS Wallet CNY and USD, refund proof and exact order, previous period", p.viewport_size)


def run(client, browser, out):
    data = seed_market(client)
    schedule(client, data)
    plan_data(client, data)
    wallet_fixture(client, data)
    base = str(client.base_url).rstrip("/") + "/"
    for width in (1440, 320, 768, 390, 1280):
        mobile = width <= 768
        folder = out / str(width)
        folder.mkdir()
        ctx = browser.new_context(
            is_mobile=mobile,
            has_touch=mobile,
            viewport={"width": width, "height": 844 if width < 768 else 960},
            locale="zh-CN",
        )
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        p = ctx.new_page()
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
        try:
            entry = base + ("mobile/" if mobile else "")
            sign_in(p, entry, data.buyer_account, "buyer")
            orders(client, p, entry, data, folder)
            wallet(p, entry, data, folder)
            if width == 1280:
                wallet_edges(client, data)
                p.locator("[name=wallet_currency]").select_option("USD")
                p.locator(".wallet-filters [type=submit]").click()
                expect(p.locator("[data-net]")).to_have_text("$4,034.40")
                expect(p.locator("[data-legacy]")).to_contain_text("$7.25")
                expect(p.locator("[data-entry=REFUNDED]")).to_have_count(2)
                expect(p.locator("[data-legacy]")).to_contain_text("未计入")
                p.locator("button[data-language]").click()
                expect(p.locator("[data-legacy]")).to_contain_text("excluded")
                check_layout(p)
                shot(p, folder, "undated-refund")
            assert not errors, errors
        except Exception:
            print("Browser errors", errors)
            shot(p, folder, "failure")
            raise
        finally:
            ctx.close()


if __name__ == "__main__":
    main(run)
