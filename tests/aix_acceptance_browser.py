"""Order, RFQ and navigation regression. Use the isolated workspace browser harness only."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from tests.aix02_authorization import issue_quote, request
from tests.aix05_compute import (
    confirm_contract, contract_payload, create_order, expire_hold, independent_credit, reservation,
)
from tests.aix_i18n import catalog
from tests.aix_supplier_v02_browser import capture, setup
from tests.aix_workspace_browser import expect, main, sign_in


def prepare(client, data=None):
    if data is None:
        data = setup(client)
    now = datetime.now(UTC)

    def payment_order(day):
        row = create_order(client, data.product, data.customer, data.buyer, data.seller, now + timedelta(days=day))
        request(client, "POST", f"/orders/{row['id']}/contract", data.operator,
                json=contract_payload(client, row, data.operator))
        confirm_contract(client, row, data.buyer, data.seller)
        return row

    data.held = payment_order(6)
    data.expires_at = datetime.fromisoformat(reservation(client, data.held, data.buyer)["expires_at"])
    data.pending = payment_order(7)
    independent_credit(client, data.pending, data.buyer, data.operator)
    expire_hold(data.pending)
    data.expired = payment_order(8)
    expire_hold(data.expired)
    payload = {"organization_id": data.customer, "product_id": data.product,
               "compute_schedule": {"gpu_count": 1, "duration_hours": 2, "starts_at": (now - timedelta(days=1)).isoformat()}}
    with patch("aix.services.quotes.utcnow", return_value=now - timedelta(days=2)):
        data.stale = request(client, "POST", "/rfqs", data.buyer, status=201, json=payload).json()
        data.old_quote = issue_quote(client, payload, data.buyer, data.seller)
    request(client, "POST", f"/quotes/{data.old_quote['id']}/accept", data.buyer, status=409)
    request(client, "POST", f"/rfqs/{data.stale['id']}/quotes", data.seller, status=409, json={
        "unit_price": "5", "terms": "QA", "expires_at": (now + timedelta(hours=1)).isoformat(),
    })
    data.start_at = (now + timedelta(hours=3)).replace(microsecond=0)
    payload["compute_schedule"]["starts_at"] = data.start_at.isoformat()
    data.future = issue_quote(client, payload, data.buyer, data.seller)
    data.edge = request(client, "POST", "/rfqs", data.buyer, status=201, json=payload).json()
    no_window = request(client, "POST", "/rfqs", data.buyer, status=201, json={
        "organization_id": data.customer, "product_id": data.product, "quantity": 1, "requirements": "Flexible",
    }).json()

    def queue(at):
        path = f"/organizations/{data.org}/supplier-overview"
        with patch("aix.supplier_monitor.utcnow", return_value=at), patch("aix.procurement.utcnow", return_value=at):
            total = request(client, "GET", path, data.seller).json()["pending_quotes"]
            rows = request(client, "GET", "/rfqs", data.seller,
                           params={"state": "SUBMITTED", "open_window": True}).json()
        assert total == len(rows)
        ids = {row["id"] for row in rows}
        assert data.stale["id"] not in ids and no_window["id"] in ids
        return ids

    before = queue(data.start_at - timedelta(seconds=1))
    assert data.edge["id"] in before
    assert queue(data.start_at) == queue(data.start_at + timedelta(hours=2)) == before - {data.edge["id"]}
    return data


def check_orders(page, entry, data, role, ui, snap):
    page.goto(entry + "#orders")
    seller = role == "supplier"

    def card(order):
        row = page.locator(f'[data-order-id="{order["id"]}"]')
        return row

    warning = "[data-reservation-warning]" if seller else "[data-hold-expired]"
    expired_label = ui["order.guide.expired"] if seller else ui["buyerorder.no_payment"]
    expect(page.locator("[data-results]:not([aria-busy])")).to_be_visible()
    held = card(data.held)
    expect(held).to_contain_text(ui["order.status.pending_payment"])
    expect(held.locator(warning)).to_be_hidden()
    pending = card(data.pending)
    expect(pending).to_contain_text(ui["payment.status.pending_verification"])
    expect(pending.locator(warning)).to_contain_text(expired_label)
    expired = card(data.expired)
    expect(expired.locator(warning)).to_contain_text(expired_label)
    expect(expired.locator("[data-order-status]")).to_have_text(ui["event.expired_reservation"])
    if not seller:
        expect(expired.locator("[data-payment-instructions]")).to_have_count(0)
    snap("expired", expired.locator(warning))
    page.locator(f'a[href="#orders/{data.expired["id"]}"]').click()
    detail = page.locator(".order-detail" if seller else "[data-focused-order] .order-detail")
    expect(detail.locator(".order-guide")).to_contain_text(ui["order.guide.expired"])
    expect(detail.locator('select[name="channel"]')).to_have_count(0 if seller else 1)
    expect(detail.locator(".order-guide + .purchase-columns .purchase-statement")).to_be_visible()
    snap("guide", detail.locator(".order-guide"))
    page.go_back()
    expect(expired).to_be_visible()
    select = page.locator('select[name="state"]')
    if not seller:
        page.locator("[data-order-more]").click()
    select.select_option("CANCELLED")
    reset = page.locator("[data-reset-orders]")
    expect(reset).to_be_visible()
    expect(page.locator("[data-results]")).to_contain_text(ui["order.status.cancelled"])
    expect(page.locator("[data-results]")).not_to_contain_text(ui["order.empty_company"])
    snap("filtered")
    reset.click()
    expect(select).to_have_value("")
    expect(expired).to_be_visible()
    if seller:
        expect(page.locator('[data-quick-state=""]')).to_have_attribute("aria-pressed", "true")
        expect(page.locator("h1")).not_to_have_text(ui["nav.supplier_orders"])
        page.locator('.supplier-views a[href="#monitor"]').click()
        expect(expired).to_contain_text(ui["order.guide.expired"])
        expired.locator(".inspect-order").click()
        warning = page.locator(f'[data-monitor-id="{data.expired["id"]}"] [data-reservation-warning]')
        expect(warning).to_contain_text(ui["order.guide.expired"])
        snap("monitor", warning)


def check_rfqs(page, entry, data, role, ui, snap):
    page.goto(entry + "#rfqs")
    if role == "supplier":
        expect(page.locator("[data-inquiries]")).to_contain_text(ui["rfq.start_passed"])
        expect(page.locator("h1")).not_to_have_text(ui["nav.incoming_rfqs"])
        stale_card = page.locator(".record").filter(has=page.locator(f'a[href="#rfqs/{data.stale["id"]}"]'))
    else:
        page.locator("[data-state-filter] select").select_option("EXPIRED")
        stale_card = page.locator(f'[data-inquiry="{data.stale["id"]}"]')
        expect(stale_card.locator("[data-rfq-status]")).to_have_text(ui["quote.status.expired"])
        expect(page.locator("[data-inquiry]")).to_have_count(2)
    snap("rfqs", stale_card)
    if role == "supplier":
        expect(page.locator('[data-state="EXPIRED"]')).to_have_count(2)
        page.locator('[data-quick-state="SUBMITTED"]').click()
        expect(page.locator('[data-inquiries] a[href="#rfqs/' + data.edge["id"] + '"]')).to_be_visible()
        expect(page.locator("[data-inquiries]")).not_to_contain_text(ui["rfq.start_passed"])
    for name, rfq_id in (("past", data.stale["id"]), ("quoted", data.old_quote["rfq_id"])):
        page.goto(entry + "#rfqs/" + rfq_id)
        expect(page.locator("[data-rfq-window]")).to_have_text(ui["rfq.reschedule"])
        expect(page.locator("[data-rfq-window]")).to_be_visible()
        expect(page.locator("[data-quote], [data-accept-quote]")).to_have_count(0)
        expect(page.locator(f'a[href="#messages/{rfq_id}"]')).to_be_visible()
        snap(name, page.locator("[data-rfq-window]"))
    page.locator(f'a[href="#messages/{data.old_quote["rfq_id"]}"]').click()
    state = page.locator(".chat-links [data-rfq-status]")
    expect(state).to_have_text(ui["rfq.start_passed"])
    page.locator("[data-reply-context]").select_option(data.future["rfq_id"])
    expect(state).to_have_text(ui["rfq.status.quoted"])
    page.goto(entry + "#rfqs/" + data.future["rfq_id"])
    action = "[data-quote] button[type=submit]" if role == "supplier" else "[data-accept-quote]"
    expect(page.locator(action)).to_be_visible()
    expect(page.locator("[data-rfq-window]")).to_be_hidden()
    page.goto(entry + "#rfqs/" + data.completed["rfq_id"])
    expect(page.locator('[data-rfq-status]')).to_have_text(ui["rfq.status.accepted"])
    expect(page.locator("[data-rfq-window]")).to_be_hidden()


def check_boundary(page, entry, data, role, ui, snap):
    # Freeze the browser independently of the isolated server so the exact cutoff is deterministic.
    page.clock.install(time=data.start_at - timedelta(minutes=2))
    page.clock.pause_at(data.start_at - timedelta(minutes=1))
    page.goto(entry + "#rfqs/" + data.future["rfq_id"])
    action = "[data-quote] button[type=submit]" if role == "supplier" else "[data-accept-quote]"
    expect(page.locator(action)).to_be_visible()
    if role == "supplier":
        page.locator("[data-quote] textarea").fill("Synthetic draft")
    page.clock.fast_forward(59_999)
    expect(page.locator(action)).to_be_visible()
    page.clock.fast_forward(1)
    expect(page.locator(action)).to_be_hidden()
    expect(page.locator("[data-rfq-window]")).to_be_visible()
    expected = "rfq.start_passed" if role == "supplier" else "quote.status.expired"
    expect(page.locator("[data-rfq-status]")).to_have_text(ui[expected])
    if role == "supplier":
        expect(page.locator("[data-quote] textarea")).to_have_value("Synthetic draft")
    snap("boundary", page.locator("[data-rfq-window]"))

    # This hold is still HELD on the server. The visible page must close its own payment guidance on time.
    page.clock.set_system_time(data.expires_at - timedelta(seconds=3))
    if role == "supplier":
        page.goto(entry + "#orders")
        card = page.locator(f'[data-order-id="{data.held["id"]}"]')
        expect(card.locator("[data-order-status]")).to_have_text(ui["order.status.pending_payment"])
        expect(card.locator("[data-reservation-warning]")).to_be_hidden()
        page.clock.fast_forward(3000)
        expect(card.locator("[data-order-status]")).to_have_text(ui["event.expired_reservation"])
        expect(card.locator("[data-reservation-warning]")).to_be_visible()
        snap("hold-boundary", card.locator("[data-reservation-warning]"))
    else:
        page.goto(entry + "#orders")
        card = page.locator(f'[data-order-id="{data.held["id"]}"]')
        expect(card).to_be_visible()
        page.locator("[data-order-search]").fill(data.held["id"])
        badge = card.locator("[data-order-status]")
        expired = page.locator("[data-order-filter=EXPIRED] span")
        expect(badge).to_have_text(ui["order.status.pending_payment"])
        expect(expired).to_have_text("0")
        page.clock.fast_forward(2999)
        expect(card.locator("[data-hold-expired]")).to_have_count(0)
        page.clock.fast_forward(1)
        expect(badge).to_have_text(ui["event.expired_reservation"])
        expect(expired).to_have_text("1")
        expect(card.locator("[data-hold-expired]")).to_be_visible()
        expect(card.locator("[data-hold-expired]")).to_contain_text(ui["buyerorder.no_payment"])
        snap("list-hold-boundary", card.locator("[data-hold-expired]"))
        page.clock.set_system_time(data.expires_at - timedelta(seconds=3))
        page.goto(entry + "#orders/" + data.held["id"])
        instructions = page.locator("dl[data-payment-instructions]")
        expect(instructions).to_be_visible()
        page.locator("select[name=channel]").select_option("custom")
        channel = page.locator("input[name=channel_name]")
        channel.fill("Test transfer")
        page.clock.fast_forward(2999)
        expect(instructions).to_be_visible()
        page.clock.fast_forward(1)
        expect(instructions).to_have_count(0)
        expect(page.locator("[data-hold-expired]")).to_be_visible()
        expect(page.locator("[data-focused-order] .order-guide")).to_contain_text(ui["order.guide.expired"])
        expect(channel).to_have_value("Test transfer")
        expect(page.locator("form:has([name=channel]) button[type=submit]")).to_have_text(ui["payment.submit_paid"])
        snap("hold-boundary", page.locator("[data-hold-expired]"))


def check_resume(page, entry, data, role, ui):
    # Simulate the wall clock advancing while the page's timeout queue is suspended.
    def resume(at):
        page.clock.set_system_time(at)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

    page.clock.set_system_time(data.start_at - timedelta(minutes=1))
    page.goto(entry + "#rfqs/" + data.future["rfq_id"])
    action = page.locator("[data-quote] button[type=submit]" if role == "supplier" else "[data-accept-quote]")
    expect(action).to_be_visible()
    resume(data.start_at)
    expect(action).to_be_hidden()
    expect(page.locator("[data-rfq-window]")).to_be_visible()

    if role == "buyer":
        page.clock.set_system_time(data.expires_at - timedelta(minutes=1))
        page.goto(entry + "#orders/" + data.held["id"])
        card = page.locator("[data-focused-order]")
        expect(card.locator("dl[data-payment-instructions]")).to_be_visible()
        reference = card.locator("[name=external_reference]")
        reference.fill("Resume test")
        resume(data.expires_at)
        expect(card.locator("[data-payment-instructions]")).to_have_count(0)
        expect(card.locator("[data-hold-expired]")).to_contain_text(ui["order.guide.expired"])
        expect(reference).to_have_value("Resume test")


def check_retry(page, entry, role):
    # Fail only one read at a time, then let the real local API serve the retry.
    def unavailable(route):
        route.fulfill(status=503, json={})

    page.route("**/rfqs?*", unavailable, times=1)
    page.goto(entry + "#rfqs")
    inquiries = page.locator("[data-inquiries]" if role == "supplier" else "[data-inquiry-rows]")
    expect(inquiries.locator('[role="alert"]')).to_be_visible()
    expect(inquiries).not_to_have_attribute("aria-busy", "true")
    inquiries.locator("[data-retry]").click()
    expect(inquiries.locator("article" if role == "supplier" else "[data-inquiry]").first).to_be_visible()
    expect(inquiries.locator('[role="status"],[role="alert"]')).to_have_count(0)

    page.route("**/supplier-orders?*" if role == "supplier" else "**/orders?*", unavailable, times=1)
    page.goto(entry + "#orders")
    retry = page.locator("[data-error] [data-retry]")
    expect(retry).to_be_visible()
    expect(page.locator("[data-results]")).not_to_have_attribute("aria-busy", "true")
    retry.click()
    expect(page.locator("[data-order-id]").first).to_be_visible()
    expect(retry).to_be_hidden()
    expect(page.locator("[data-page-loading]")).to_have_count(0)


def check_notice_trace(page, entry, ui, snap):
    page.goto(entry + "#notifications")
    page.locator("[data-category=ORDERS]").click()
    row = page.locator(".notice-event").first
    timestamp = row.locator("time").get_attribute("datetime")
    target = row.get_attribute("href")
    page.clock.set_system_time(datetime.fromisoformat(timestamp) + timedelta(days=7))
    with page.expect_response("**/supplier-notifications?*"):
        page.locator("[data-refresh]").click()
    expect(row.locator("time")).to_have_attribute("datetime", timestamp)
    expect(row.locator("h2")).to_be_visible()

    pending = []
    page.route("**/supplier-notifications/*", lambda route: pending.append(route), times=1)
    page.locator(".notice-trace-link").first.click()
    loading = page.locator("[data-page-loading]")
    expect(loading).to_have_text(ui["common.loading"])
    expect(loading).to_be_visible()
    snap("notice-waiting")
    pending.pop().fulfill(status=503, json={})
    trace = page.locator("[data-notice-trace]")
    expect(trace.locator("[role=alert]")).to_be_visible()
    expect(loading).to_have_count(0)
    trace.locator("[data-retry]").click()
    expect(trace.locator(".notice-event")).to_have_attribute("href", target)
    expect(trace.locator(".notice-message h2")).to_be_visible()
    expect(trace.locator(".notice-message time")).to_have_attribute("datetime", timestamp)
    expect(page.locator("[data-page-loading],[aria-busy=true],[data-retry]")).to_have_count(0)
    snap("notice-recovered")


def check_navigation(page, entry, snap):
    nav = page.locator(".workspace .figma-nav")
    links = ["#supply", "#monitor", "#notifications", "#messages", "#profile"]
    for path in ("orders", "supply/products", "wallet"):
        page.goto(entry + "#profile")
        expect(nav.locator("[aria-current=page]")).to_have_attribute("href", "#profile")
        assert nav.locator("a").evaluate_all("a => a.map(el => el.hash)") == links
        if path == "orders":
            snap("profile")
        page.locator(f'.supplier-profile a[href="#{path}"]').click()
        expect(page).to_have_url(entry + "#" + path)
        expect(page.locator("body")).to_have_attribute("data-page", path.split("/")[0])
        expect(nav.locator("a")).to_have_count(5)
        assert nav.locator("a").evaluate_all("a => a.map(el => el.hash)") == links
        expect(nav.locator("[aria-current]")).to_have_count(0)
        if path == "orders":
            expect(page.locator(".supplier-views [aria-current]")).to_have_attribute("href", "#orders")
    nav.locator('[href="#monitor"]').click()
    expect(nav.locator("[aria-current=page]")).to_have_attribute("href", "#monitor")
    page.reload()
    expect(nav.locator("[aria-current=page]")).to_have_attribute("href", "#monitor")


def run(client, browser, output):
    data = prepare(client)
    base = str(client.base_url).rstrip("/")
    assert base.startswith("http://127.0.0.1:")
    for width, height in ((320, 568), (390, 844), (1280, 800), (1440, 900)):
        mobile = width < 500
        entry = base + ("/mobile/" if mobile else "/")
        for role, account in (("buyer", data.buyer_account), ("supplier", data.seller_account)):
            errors = []
            context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile,
                                          has_touch=mobile, timezone_id="Asia/Shanghai", service_workers="block")
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
            page.set_default_timeout(8000)
            try:
                sign_in(page, entry, account, role)
                for language in ("zh-CN", "en"):
                    folder = output / f"{width}-{role}-{language}"
                    folder.mkdir()
                    if language == "en":
                        page.locator("button[data-language]").first.click()
                    expect(page.locator("html")).to_have_attribute("lang", language)
                    ui = catalog(language)

                    def snap(name, anchor=None):
                        capture(page, folder, name, anchor)

                    check_orders(page, entry, data, role, ui, snap)
                    check_rfqs(page, entry, data, role, ui, snap)
                    if mobile and role == "supplier":
                        check_navigation(page, entry, snap)
                    if language == "en":
                        check_retry(page, entry, role)
                        check_boundary(page, entry, data, role, ui, snap)
                        check_resume(page, entry, data, role, ui)
                        if role == "supplier":
                            check_notice_trace(page, entry, ui, snap)
                    assert not errors, errors
                    print("PASS", folder.name)
            finally:
                context.close()


if __name__ == "__main__":
    main(run)
