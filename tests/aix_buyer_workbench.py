"""Local-only buyer workspace scenarios, built through the existing regression harness."""

import csv
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import StringIO
from types import SimpleNamespace

from sqlalchemy.orm import Session

from aix.db import engine
from aix.models import Quote
from tests.aix02_authorization import credentials, funded_order, issue_quote, request
from tests.aix_acceptance_browser import prepare
from tests.aix_i18n import catalog
from tests.aix_market_browser import full
from tests.aix_workspace_browser import expect, main, sign_in, sign_out


def buyer_data(client, data=None):
    d = prepare(client, data)
    now = datetime.now(UTC)
    d.empty = credentials()
    request(client, "POST", "/auth/register", status=201, json=d.empty)
    model = d.completed["snapshot"]["product_id"]
    model_need = {
        "organization_id": d.customer,
        "product_id": model,
        "quantity": "60",
        "requirements": "Text inference · dedicated API access",
    }
    api_quote = issue_quote(client, model_need, d.buyer, d.seller)
    path, _, _ = funded_order(client, api_quote, d.customer, d.org, d.buyer, d.seller, d.operator)
    d.model_order = path.rsplit("/", 1)[-1]
    d.declined = request(client, "POST", "/rfqs", d.buyer, json=model_need, status=201).json()
    request(client, "POST", f"/rfqs/{d.declined['id']}/decline", d.seller, json={"reason": "Unavailable"})
    q = issue_quote(client, model_need, d.buyer, d.seller)
    d.outdated = q["rfq_id"]
    with Session(engine()) as db, db.begin():
        db.get(Quote, q["id"]).expires_at = now - timedelta(minutes=3)
    d.model_need = model_need
    d.token_request = request(client, "POST", "/rfqs", d.buyer, json=model_need, status=201).json()
    need = {
        "organization_id": d.customer,
        "product_id": d.product,
        "requirements": "Training · 4 GPU × 12 h",
        "compute_schedule": {
            "gpu_count": 4,
            "duration_hours": 12,
            "starts_at": (now + timedelta(days=4)).isoformat(),
        },
    }
    d.multi = request(client, "POST", "/rfqs", d.buyer, status=201, json=need).json()
    d.variants = []
    for price in ("3.40", "3.20"):
        row = request(
            client,
            "POST",
            f"/rfqs/{d.multi['id']}/quotes",
            d.seller,
            status=201,
            json={
                "unit_price": price,
                "terms": "Dedicated cluster · SSH access within 30 minutes",
                "fee_items": [{"name": "Setup", "purpose": "Secure access", "amount": "6.00"}],
                "expires_at": (now + timedelta(hours=36)).isoformat(),
            },
        ).json()
        d.variants.append(row)
    d.ask = request(client, "POST", "/rfqs", d.buyer, status=201, json=need).json()
    assert str(d.ask["quantity"]).split(".")[0] == "48"
    return d


def check_reads(client, data):
    def rfqs(**params):
        return request(client, "GET", "/rfqs", data.buyer, params=params).json()

    base = rfqs()
    assert all("overview" not in row for row in base)
    full = rfqs(buyer_status="ALL")
    assert [row["id"] for row in base] == [row["id"] for row in full]
    overview = {row["id"]: row["overview"] for row in full}
    seen = []
    for state in ["SUBMITTED", "QUOTED", "ACCEPTED", "REJECTED", "EXPIRED"]:
        expected = [key for key, row in overview.items() if row["status"] == state]
        assert expected
        for start in range(0, len(expected), 3):
            block = rfqs(buyer_status=state, limit=3, offset=start)
            assert [row["id"] for row in block] == expected[start : start + 3]
            assert all(
                row["overview"]["total"] == len(expected) and row["overview"]["supplier_name"] for row in block
            )
            seen += [row["id"] for row in block]
        print("PASS RFQ", state, len(expected))
    assert sorted(seen) == sorted(overview)
    assert rfqs(buyer_status="QUOTED", rfq_id=data.ask["id"]) == []
    request(client, "GET", "/rfqs", data.seller, params={"buyer_status": "ALL"}, status=403)
    request(
        client, "GET", "/rfqs", data.buyer, params={"buyer_status": "ALL", "organization_id": data.org}, status=404
    )
    request(client, "GET", "/rfqs", data.buyer, params={"buyer_status": "INVALID"}, status=422)

    path = "/orders/" + data.pending["id"] + "/timeline"

    def events(user, **params):
        return request(client, "GET", path, user, params=params).json()

    seller = events(data.seller)
    assert events(data.seller, include_receipts=True) == seller
    rows = events(data.buyer, include_receipts=True)
    assert rows[:-1] == events(data.buyer)
    assert (
        rows[-1]["action"] == "payment_receipt.submitted" and rows[-1]["details"]["order_id"] == data.pending["id"]
    )
    assert events(data.buyer, include_receipts=True, after_id=rows[-2]["id"]) == rows[-1:]
    print("PASS compatibility, pagination, buyer scope, seller privacy")

    history = request(client, "GET", "/orders/" + data.expired["id"] + "/timeline", data.buyer).json()
    assert [event["action"] for event in history] == [
        "order.created",
        "COMPUTE_RESERVATION_HELD",
        "contract.archived",
        "contract.confirmed",
        "contract.confirmed",
        "payment.awaiting_verification",
    ]
    return SimpleNamespace(
        ask=data.ask["id"],
        multi=data.multi["id"],
        token=data.token_request["id"],
        stale=data.stale["id"],
        declined=data.declined["id"],
        outdated=data.outdated,
        ordered=data.completed["rfq_id"],
        completed=data.completed["id"],
        running=data.opened["id"],
        model=data.model_order,
        held=data.held["id"],
        expired=data.expired["id"],
        pending=data.pending["id"],
        orders=request(client, "GET", "/orders", data.buyer).json(),
        event_ids=[event["id"] for event in history],
        event_times=[event["created_at"] for event in history],
    )


def rfq_controls(p, entry, ids, capture, mobile):
    p.goto(entry + "#rfqs")
    board = p.locator("[data-inquiries]")
    rows = board.locator("[data-inquiry]")
    summary = board.locator("[data-inquiry-summary]")
    details = summary.locator("a.primary")
    state = board.locator("select[name=state]")

    def selected(key):
        expect(details).to_have_attribute("href", "#rfqs/" + key)
        expect(summary.locator("a.secondary")).to_have_attribute("href", "#messages/" + key)
        expect(rows.and_(p.locator("[aria-pressed=true]"))).to_have_attribute("data-inquiry", key)

    def check_state(label):
        expect(board.locator("[data-inquiry-rows]")).not_to_have_attribute("aria-busy", "true")
        expect(rows.first).to_be_visible()
        assert all(el.get_attribute("data-state") == label for el in rows.locator("[data-rfq-status]").all())

    selected(ids.ask)
    expect(summary).to_contain_text("48 GPU")
    expect(rows).to_have_count(5)
    capture("rfqs")

    def press(el):
        if mobile:
            el.tap()
        else:
            el.click()

    press(rows.nth(1))
    selected(ids.multi)
    assert p.url.endswith("#rfqs")
    expect(summary).to_contain_text("48 GPU")
    lang = p.locator("html").get_attribute("lang")
    p.locator("button[data-language]").click()
    selected(ids.multi)
    p.locator("button[data-language]").click()
    assert lang == p.locator("html").get_attribute("lang")
    press(details)
    expect(p.locator("[data-accept-quote]")).to_have_count(2)
    expect(p.locator(".inquiry-need")).to_contain_text("48 GPU")
    expect(p.locator("[data-fee-snapshot]")).to_have_count(2)
    for text in ("169.20", "159.60", "Setup", "Dedicated cluster"):
        expect(p.locator(".quote-history")).to_contain_text(text)
    capture("quotes")
    p.locator("[data-refresh-quotes]").click()
    expect(p.locator("[data-accept-quote]")).to_have_count(2)
    p.locator('.board-header .board-back,.figma-header a[href="#rfqs"]').first.click()
    selected(ids.multi)
    board.locator("[data-next]").click()
    expect(board.locator("[data-prev]")).to_be_enabled()
    selected(rows.first.get_attribute("data-inquiry"))
    assert rows.first.get_attribute("data-inquiry") != ids.multi
    capture("page2")
    for label in ("REJECTED", "EXPIRED", "SUBMITTED", "QUOTED", "ACCEPTED"):
        state.select_option(label)
        check_state(label)
        selected(rows.first.get_attribute("data-inquiry"))
        assert board.locator("[data-prev]:enabled").count() == 0
        capture("state-" + label)
    board.locator("[data-clear-rfq]").click()
    selected(ids.ask)
    trigger = p.locator(".rfq-filter-trigger")

    def lookup(value):
        trigger.click()
        p.locator("#rfq-query [name=rfq_id]").fill(value)
        p.locator("#rfq-query [type=submit]").click()
        expect(p.locator("#rfq-query")).to_be_hidden()

    lookup("00000000-1111-4111-8888-000000000000")
    expect(rows).to_have_count(0)
    expect(summary).to_be_empty()
    capture("no-match")
    lookup(ids.token)
    selected(ids.token)
    expect(summary).to_contain_text("60")
    expect(summary).not_to_contain_text("GPU")
    capture("model-rfq")
    board.locator("[data-clear-rfq]").click()
    expect(rows).to_have_count(5)
    selected(ids.token)
    press(rows.first)
    selected(ids.ask)
    press(details)
    expect(p.locator(".inquiry-empty")).to_be_visible()
    expect(p.locator(".quote-history article")).to_have_count(0)
    capture("no-quote")
    p.locator('.inquiry-detail a[href^="#messages/"]').click()
    expect(p.locator(".chat-links")).to_be_visible()
    assert p.url.endswith("#messages/" + ids.ask)
    for name in ("stale", "outdated", "declined"):
        p.goto(entry + "#rfqs/" + getattr(ids, name))
        expect(p.locator(".inquiry-need [data-rfq-status]")).to_have_attribute(
            "data-state", "REJECTED" if name == "declined" else "EXPIRED"
        )
        expect(p.locator("[data-accept-quote]")).to_have_count(0)
        capture("detail-" + name)
    p.goto(entry + "#rfqs/" + ids.ordered)
    expect(p.locator(f'.quote-history a[href="#orders/{ids.completed}"]')).to_be_visible()
    expect(p.locator("[data-accept-quote]")).to_have_count(0)
    capture("ordered")
    print("PASS RFQ-A RFQ-B RFQ-C", p.viewport_size, lang)


def choose_order(page, order_id):
    active = page.locator(f'article[data-order-id="{order_id}"]')
    if not active.count():
        choice = page.locator(f'[data-choose-order="{order_id}"]')
        page.locator(".purchase-switch").filter(has=choice).locator("summary").click()
        choice.click()
    expect(active.locator(".order-overview")).to_be_visible()
    return active


def check_list(page, entry, ids, capture):
    page.goto(entry + "#orders")
    ui = catalog(page.locator("html").get_attribute("lang"))
    expect(page.locator("h1")).to_have_text(ui["buyerorder.title"])
    expect(page.locator('[data-order-filter=""] span')).to_have_text(str(len(ids.orders)))
    cards = page.locator(".purchase-card")
    search = page.locator("[data-order-search]")
    select = page.locator("select[name=state]")
    expect(cards.first).to_be_visible()
    expect(page.locator("[data-order-filter]")).to_have_count(4)
    expect(select).to_be_hidden()
    capture("my-orders")
    page.locator("[data-order-more]").click()
    expect(select).to_be_visible()
    for state in ("CONTRACT_PENDING", "PAYMENT_PENDING", "PAID", "FULFILLING", "DELIVERED", "ACCEPTED",
                  "COMPLETED", "CANCELLED", "DISPUTED"):
        select.select_option(state)
        expected = [o["id"] for o in ids.orders if o["state"] == state]
        assert cards.evaluate_all("els => els.map(e=>e.dataset.orderId)") == expected
        if not expected:
            expect(page.locator("[data-reset-orders]")).to_be_visible()
    select.select_option("")
    search.fill(ids.expired[:8].upper())
    expect(cards).to_have_count(1)
    expect(cards).to_have_attribute("data-order-id", ids.expired)
    expect(cards.locator("[data-hold-expired]")).to_be_visible()
    expect(cards).to_contain_text(ui["buyerorder.no_payment"])
    expect(cards).to_contain_text(ui["buyerorder.verification"])
    capture("expiry-card")
    cards.locator(f'a[href="#orders/{ids.expired}"]').click()
    expect(page.locator("[data-focused-order] .order-summary")).to_contain_text(ids.expired)
    select.select_option("COMPLETED")
    expect(page).to_have_url(entry + "#orders")
    expect(select).to_have_value("COMPLETED")
    expect(search).to_have_value("")
    expect(page.locator("[data-order-filter=COMPLETED]")).to_have_attribute("aria-pressed", "true")
    cards.locator(f'a[href="#orders/{ids.completed}/bill"]').click()
    expect(page.locator("[data-step=bill]")).to_be_focused()
    select.select_option("EXPIRED")
    expect(page).to_have_url(entry + "#orders")
    expect(select).to_have_value("EXPIRED")
    expect(page.locator(f'.purchase-card[data-order-id="{ids.expired}"]')).to_be_visible()
    page.locator('[data-order-filter=""]').click()
    search.fill(ids.model)
    expect(cards).to_have_count(1)
    check_card_retries(page, ids.model, ui)
    print("PASS buyer cards, count, all states, search and detail transitions", page.viewport_size)


def check_card_retries(page, order_id, ui):
    # Failed reads must not look like missing bills or zero usage. Retry only the affected read.
    for endpoint in ("billing/statements", "usage/summary"):
        page.route(f"**/{endpoint}?*", lambda route: route.fulfill(status=503, json={}), times=1)
    page.locator("[data-order-more]").click()
    page.locator("[data-order-refresh]").click()
    card = page.locator(f'.purchase-card[data-order-id="{order_id}"]')
    paid = card.locator("[data-payment-status]")
    quota = card.locator("[data-quota]")
    expect(paid.get_by_role("button")).to_have_text(ui["buyerorder.retry_payment"])
    expect(quota.get_by_role("button")).to_have_text(ui["buyerorder.retry_usage"])
    paid.get_by_role("button").click()
    expect(paid).to_have_text(ui["wallet.paid"])
    expect(quota.get_by_role("button")).to_be_visible()
    page.route("**/usage/summary?*", lambda route: route.fulfill(
        json={"order_id": "different-order", "billable_units": 42}), times=1)
    quota.get_by_role("button").click()
    expect(quota.get_by_role("button")).to_be_visible()
    expect(quota.locator("progress")).to_have_count(0)
    quota.get_by_role("button").click()
    expect(quota.locator("progress")).to_be_visible()
    expect(page.locator("[data-order-search]")).to_have_value(order_id)


def check_orders(page, entry, ids, capture, mobile):
    check_list(page, entry, ids, capture)
    # A slow running card must not move the next order switch between press and release.
    pending_usage = []
    page.route("**/usage/summary?*", lambda route: pending_usage.append(route), times=1)
    with page.expect_request("**/usage/summary?*"):
        page.locator(f'a[href="#orders/{ids.model}/overview"]').click()
    switch = page.locator("[data-purchase-group=processing] .purchase-switch")
    expect(switch).to_be_attached()
    expect(switch).to_be_hidden()
    assert len(pending_usage) == 1
    pending_usage[0].continue_()
    expect(switch).to_be_visible()
    ready = page.locator(".order-groups:not([aria-busy])")
    expect(ready.locator(".order-overview")).to_have_count(2)
    active = page.locator("[data-purchase-group=running]")
    processing = page.locator("[data-purchase-group=processing]")
    rows = page.locator(".purchase-table [data-order-id]")
    for section, states in [(active, {"FULFILLING"}), (processing, {"PAYMENT_PENDING", "CONTRACT_PENDING"})]:
        choices = section.locator("[data-choose-order]").evaluate_all("x => x.map(e=>e.dataset.chooseOrder)")
        assert set(choices) == {o["id"] for o in ids.orders if o["state"] in states}
        for order_id in choices:
            item = choose_order(page, order_id)
            order = next(o for o in ids.orders if o["id"] == order_id)
            summary = item.locator(".order-overview")
            expect(summary).to_contain_text(order_id[:8].upper())
            expect(summary).to_contain_text(order["snapshot"]["name"])
            expect(summary).to_contain_text(order["currency"])
            expect(summary).to_contain_text(f'{float(order["amount"]):,.2f}')
            expect(section.locator(f'a[href="#rfqs/{order["rfq_id"]}"]')).to_be_attached()
            expect(summary.locator("[aria-current=step]")).to_have_count(1)
            expect(summary.locator("li")).to_have_count(5)
            # On narrow screens only the stage labels align to the start, never the numbers or ticks.
            markers = summary.locator(".purchase-stages li > span")
            expect(markers).to_have_count(5)
            assert markers.evaluate_all(
                """items => items.every(item => {
                  const box = item.getBoundingClientRect(), text = document.createRange();
                  text.selectNodeContents(item);
                  const glyph = text.getBoundingClientRect();
                  return glyph.width > 0 && Math.abs((glyph.left + glyph.right - box.left - box.right) / 2) <= 1;
                })"""
            )
            if order["state"] == "CONTRACT_PENDING":
                expect(item.locator("li[data-done]")).to_have_count(0)
                expect(item.locator("select[name=channel]")).to_have_count(0)
                expect(item.locator(".purchase-files > button")).to_be_visible()
                capture("contract")
    expect(rows).to_have_count(
        len(ids.orders)
        - active.locator("[data-choose-order]").count()
        - processing.locator("[data-choose-order]").count()
    )
    token = choose_order(page, ids.model)
    expect(token.locator("[data-api-usage]")).to_contain_text("60 Token")
    expect(token).not_to_contain_text("GPU")
    expect(token.locator("[data-resources], [data-telemetry]")).to_have_count(0)
    capture("model-order")
    running = next(o for o in ids.orders if o["id"] == ids.running)
    start = datetime.fromisoformat(running["snapshot"]["compute_schedule"]["starts_at"])
    page.clock.set_fixed_time(start - timedelta(seconds=1))
    gpu = choose_order(page, ids.running)
    expect(gpu.locator("progress")).to_have_count(0)
    expect(gpu.locator("[aria-current=step]")).to_contain_text(
        catalog(page.locator("html").get_attribute("lang"))["fleet.waiting_start"]
    )
    capture("before-start")
    page.clock.set_fixed_time(start + timedelta(hours=1))
    active.locator("[data-order-refresh]").click()
    expect(gpu.locator("progress")).to_be_visible()
    expect(gpu.locator("[data-window]")).to_contain_text("1 / 52")
    expect(gpu.locator("[data-telemetry] dd")).to_have_count(4)
    expect(gpu.locator("[data-api-usage]")).to_have_count(0)
    assert not any(label in gpu.inner_text() for label in ["1.2 Gbps", "92%", "8 / 8"])
    expired = choose_order(page, ids.expired)
    expect(expired.locator("[data-hold-expired]")).to_be_visible()
    expect(expired.locator("[data-payment-instructions]")).to_have_count(0)
    expect(expired.locator("select[name=channel]")).to_be_enabled()
    expect(expired.locator(".purchase-stages li[data-done]")).to_have_count(1)
    expect(expired.locator(".purchase-stages li:nth-child(2)")).to_have_attribute("aria-current", "step")
    expect(expired.locator(".purchase-statement")).to_contain_text("10.00")
    expect(expired.locator("details[open]")).to_have_count(0)
    expect(expired.locator(".file-choice svg")).to_be_visible()
    expect(expired.locator("[name=external_reference]")).to_have_attribute(
        "placeholder", catalog(page.locator("html").get_attribute("lang"))["purchase.reference_hint"]
    )
    expect(expired.locator("[data-resources]")).not_to_be_visible()
    service = expired.locator('[data-section="service"] > summary')
    service.click()
    expect(expired.locator("[data-resources]")).to_be_visible()
    expect(expired.locator("[data-observed], [data-renew-order], progress")).to_have_count(0)
    service.click()
    capture("orders")
    capture("resources")
    capture("expired")
    capture("bill")
    capture("facts")
    all_panels = expired.locator("[data-toggle-panels]")
    history = expired.locator("[data-step=history]")
    if mobile:
        history.tap()
    else:
        history.press("Enter")
    expect(expired.locator("details[open]")).to_have_count(1)
    timeline = expired.locator(".event-timeline")
    events = timeline.locator("li")
    expect(events).to_have_count(6)
    expect(events.last.locator("small")).to_be_visible()
    expect(timeline.locator("small")).to_have_count(1)
    assert events.evaluate_all("x=>x.map(e=>Number(e.dataset.eventId))") == ids.event_ids
    assert events.locator("time").evaluate_all("x=>x.map(e=>e.dateTime)") == ids.event_times
    assert all("GMT" in stamp for stamp in events.locator("time").all_inner_texts())
    capture("timeline")
    all_panels.click()
    expect(expired.locator(".purchase-facts details[open]")).to_have_count(5)
    expect(expired.locator('[data-section="operations"]')).to_contain_text(
        catalog(page.locator("html").get_attribute("lang"))["order.operations"]
    )
    expect(all_panels).to_have_attribute("aria-expanded", "true")
    expect(expired.locator("[data-order-facts]")).to_contain_text("aix05-fixture")
    capture("expanded")
    all_panels.click()
    expect(expired.locator("details[open]")).to_have_count(0)
    expect(all_panels).to_have_attribute("aria-expanded", "false")
    pending = choose_order(page, ids.pending)
    expect(expired).to_have_count(0)
    expect(pending.locator("[data-credit-pending]")).to_be_visible()
    expect(pending.locator(".purchase-statement dd").nth(2)).to_contain_text("0.00")
    expect(pending.locator(".purchase-statement dd").nth(3)).to_contain_text("10.00")
    expect(pending.locator("[name=channel]")).to_have_count(0)
    expect(pending.locator("details[open]")).to_have_count(0)
    capture("pending")
    page.clock.set_fixed_time(datetime.now(UTC))
    held = choose_order(page, ids.held)
    expect(held.locator("dl[data-payment-instructions]")).to_be_visible()
    expect(held.locator("[data-hold-expired]")).to_be_hidden()
    serial = held.locator("[name=external_reference]")
    serial.fill("Local-only QA")
    choose_order(page, ids.model)
    expect(serial).to_have_value("Local-only QA")
    for _ in range(2):
        page.locator("button[data-language]").click()
        expect(serial).to_have_value("Local-only QA")
        expect(held.locator("[data-toggle-panels]")).to_be_attached()
        expect(token).to_be_visible()
    capture("payment")
    processing.locator("[data-order-refresh]").click()
    expect(serial).to_have_value("")
    expect(token).to_be_visible()
    expect(held).to_be_visible()
    capture("other")
    other = page.locator(f'tr[data-order-id="{ids.completed}"]')
    expect(other).to_contain_text("125.00")
    expect(other).to_contain_text("USD")
    other.locator('a[href$="/bill"]').click()
    expect(page.locator("[data-step=bill]")).to_be_visible()
    expect(page.locator("[data-focused-order] .order-summary")).to_contain_text(ids.completed)
    page.go_back()
    expect(held).to_be_visible()
    expect(token).to_be_visible()
    active.locator(f'a[href="#orders/{ids.model}"]').click()
    expect(page.locator("[data-focused-order] .order-summary")).to_contain_text(ids.model)
    expect(page.locator("[data-model-usage]")).to_be_attached()
    page.go_back()
    expect(held.locator(".purchase-statement")).to_be_visible()
    page.locator('.purchase-intro a[href="#wallet"]').click()
    expect(page.locator("[data-results]")).to_be_visible()
    print("PASS ORD-A/B/C/D/F/G", page.viewport_size, page.locator("html").get_attribute("lang"))


def check_downloads(client, page, data, card, order_id):
    path = f"/orders/{order_id}"
    order = request(client, "GET", path, data.buyer).json()
    files = []
    while True:
        params = {"limit": 100, "offset": len(files)}
        page_files = request(client, "GET", path + "/attachments", data.buyer, params=params).json()
        files.extend(page_files)
        if len(page_files) < 100:
            break
    contract = next(f for f in files if f["reference"] == order["contract"]["evidence_ref"])
    with page.expect_download() as contract_file:
        card.locator(".purchase-files > button").click()
    assert contract_file.value.suggested_filename == contract["filename"]
    assert sha256(contract_file.value.path().read_bytes()).hexdigest() == contract["sha256"]
    with page.expect_download() as statement:
        card.locator(".purchase-statement button").click()
    download = statement.value.path().read_bytes()
    assert statement.value.suggested_filename == f"aix-statement-{order_id}.csv"
    assert download == request(client, "GET", path + "/statement.csv", data.buyer).content
    (bill,) = csv.DictReader(StringIO(download.decode("utf-8-sig")))
    assert bill["order_id"] == order_id and bill["buyer_title"] == order["snapshot"]["buyer_organization_name"]
    assert all(str(order["statement"][key]) == value for key, value in bill.items())
    cells = card.locator(".purchase-statement dl").first.locator("dd").all_inner_texts()
    for i, key in enumerate(["amount", "verified_paid", "pending_verification", "verified_refunded"], start=1):
        assert bill[key] in cells[i] and bill["currency"] in cells[i]
    print("PASS CSV", bill["payment_status"], "and contract hash", contract["sha256"])


def check_receipt(client, page, entry, data, capture):
    order_id = data.expired["id"]
    page.goto(entry + "#orders/" + order_id + "/overview")
    path = f"/orders/{order_id}"
    card = choose_order(page, order_id)
    check_downloads(client, page, data, card, order_id)
    receipts = path + "/payment-receipts"
    ui = card.locator("form:has([data-drop-receipt])")
    channel = ui.locator("select[name=channel]")
    serial = ui.locator("[name=external_reference]")
    button = ui.locator("button[type=submit]")
    file = ui.locator("[name=file]")
    channel.select_option("custom")
    ui.locator("[name=channel_name]").fill("local-ledger")
    serial.fill("Synthetic transfer 001")
    file.set_input_files({"name": "invalid.pdf", "mimeType": "application/pdf", "buffer": b"wrong type"})
    button.click()
    expect(ui.locator(".form-error")).to_be_visible()
    assert request(client, "GET", receipts, data.buyer).json() == []
    capture("invalid")
    ui.locator("[data-clear-attachment]").click()
    assert file.evaluate("e => !e.files.length")
    filename = "local-receipt-001.pdf"
    ui.locator("[data-drop-receipt]").evaluate(
        """(e, name) => {
      const transfer = new DataTransfer();
      const file = new File(["%PDF-1.4\\nLocal receipt only\\n%%EOF\\n"], name, {type: "application/pdf"});
      transfer.items.add(file);
      e.dispatchEvent(new DragEvent("drop", {dataTransfer: transfer, bubbles: true, cancelable: true}));
    }""",
        filename,
    )
    expect(ui.locator(".file-choice")).to_contain_text(filename)
    capture("drop")
    writes = []
    page.on(
        "request",
        lambda req: writes.append(req.url.split("?")[0]) if req.method == "POST" and path in req.url else None,
    )
    page.route("**" + receipts, lambda r: r.fulfill(status=503, json={}), times=1)
    button.click()
    expect(ui.locator(".form-error")).to_be_visible()
    expect(serial).to_have_value("Synthetic transfer 001")
    expect(ui.locator(".file-choice")).to_contain_text(filename)
    assert request(client, "GET", receipts, data.buyer).json() == []
    capture("retry")
    held = []
    page.route("**" + receipts, lambda r: held.append(r), times=1)
    with page.expect_request("**" + receipts):
        button.click()
    expect(button).to_be_disabled()
    expect(ui).to_have_attribute("aria-busy", "true")
    ui.evaluate("(e)=>e.requestSubmit()")
    capture("submitting")
    assert len(held) == 1
    held[0].continue_()
    expect(card.locator("[data-credit-pending]")).to_be_visible()
    assert sum(url.endswith("/attachments") for url in writes) == 1
    assert sum(url.endswith("/payment-receipts") for url in writes) == 2
    (receipt,) = request(client, "GET", receipts, data.buyer).json()
    assert receipt["state"] == "PENDING" and receipt["channel"] == "local-ledger"
    assert receipt["external_reference"] == "Synthetic transfer 001"
    detail = request(client, "GET", path, data.buyer).json()
    assert detail["payment"] is None and detail["state"] == "PAYMENT_PENDING"
    assert detail["compute_reservation"]["status"] == "EXPIRED"
    assert detail["statement"]["pending_verification"] == detail["amount"]
    assert detail["statement"]["verified_paid"] == "0.00"
    check_downloads(client, page, data, card, order_id)
    page.reload()
    expect(card.locator("[data-credit-pending]")).to_be_visible()
    capture("submitted")
    request(
        client,
        "POST",
        receipts + "/" + receipt["id"] + "/review",
        data.operator,
        json={"decision": "REJECT", "note": "Synthetic reason"},
    )
    page.locator("[data-purchase-group=processing] [data-order-refresh]").click()
    expect(card).to_contain_text("Synthetic reason")
    card.locator("[data-step=history]").click()
    events = card.locator(".event-timeline li")
    expect(events).to_have_count(8)
    expect(events.last).to_contain_text(
        catalog(page.locator("html").get_attribute("lang"))["payment.returned_status"]
    )
    expect(events.last.locator("small")).to_be_visible()
    capture("returned")
    expect(serial).to_be_visible()
    print("PASS ORD-D/E/F rejected, upload, retry, in-flight repeat, persisted pending and returned")


def check_acceptance(client, page, entry, data, capture):
    # Retain both versions, but only the unexpired one may be accepted.
    old, fresh = data.variants
    with Session(engine()) as db, db.begin():
        db.get(Quote, old["id"]).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    inquiry = data.multi["id"]
    (active,) = request(
        client, "GET", "/rfqs", data.buyer, params={"rfq_id": inquiry, "buyer_status": "QUOTED"}
    ).json()
    assert active["id"] == inquiry
    page.goto(entry + "#rfqs/" + inquiry)
    expect(page.locator(".quote-history article")).to_have_count(2)
    accept = page.locator("[data-accept-quote]")
    expect(accept).to_have_count(1)
    expect(accept).to_have_attribute("data-accept-quote", fresh["id"])
    capture("one-valid")
    with page.expect_response(f"**/quotes/{fresh['id']}/accept") as response:
        accept.locator("button").click()
    assert response.value.status == 200
    order = response.value.json()
    expect(page.locator("[data-focused-order] .order-summary")).to_contain_text(order["id"])
    page.locator(f'a[href="#rfqs/{inquiry}"]').click()
    expect(accept).to_have_count(0)
    expect(page.locator(f'.quote-history a[href="#orders/{order["id"]}"]')).to_be_visible()
    (related,) = request(client, "GET", "/orders", data.buyer, params={"rfq_id": inquiry}).json()
    assert related["quote_id"] == fresh["id"] and related["amount"] == "159.60"
    page.goto(entry + "#orders/" + order["id"] + "/overview")
    item = choose_order(page, order["id"])
    files = item.locator(".purchase-files")
    expect(files.locator("button")).to_have_count(0)
    files.locator("summary").click()
    expect(files.locator("p")).to_be_visible()
    capture("no-attachments")
    print("PASS mixed quote validity, accepted version, one order, real empty attachments")


def exercise(client, browser, output):
    data = buyer_data(client)
    ids = check_reads(client, data)
    host = str(client.base_url).rstrip("/") + "/"
    assert host.startswith("http://127.0.0.1:")
    for width, height in ((1440, 900), (1280, 800), (768, 960), (390, 844), (320, 568)):
        mobile = width <= 768
        entry = host + ("mobile/" if mobile else "")
        for language in ("zh-CN", "en"):
            directory = output / f"{width}-{language}"
            directory.mkdir()
            context = browser.new_context(
                viewport={"width": width, "height": height},
                is_mobile=mobile,
                has_touch=mobile,
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                service_workers="block",
            )
            context.route(
                "**/*", lambda route: route.continue_() if route.request.url.startswith(host) else route.abort()
            )
            page = context.new_page()
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on(
                "console",
                lambda message: errors.append(message.text) if "Missing translation" in message.text else None,
            )

            def capture(name):
                anchors = {
                    "resources": "[data-resources]",
                    "expired": "[data-hold-expired]",
                    "payment": ".receipt-fields",
                    "bill": ".purchase-statement",
                    "facts": ".purchase-facts",
                    "timeline": ".event-timeline li:last-child",
                    "other": ".purchase-table",
                    "expanded": ".purchase-data",
                    "contract": ".purchase-files",
                    "model-order": "[data-api-usage]",
                    "pending": "[data-credit-pending]",
                    "no-attachments": ".purchase-files",
                    "returned": ".event-timeline li:last-child",
                    "submitted": "[data-credit-pending]",
                    "no-match": ".empty-state",
                    "model-rfq": ".inquiry-summary",
                    "quotes": ".quote-history",
                    "no-quote": ".inquiry-empty",
                }
                if name in anchors:
                    page.locator(anchors[name]).first.evaluate("e=>e.scrollIntoView({block:'center'})")
                elif name in ("orders", "rfqs"):
                    page.locator(".board-scroll,.figma-body").first.evaluate("e=>e.scrollTop=0")
                page.evaluate("document.fonts.ready")
                page.wait_for_timeout(60)
                assert not page.evaluate(
                    """() => [...document.querySelectorAll('html,.board-scroll,.figma-body,.purchase-work')]
                    .some(e=>e.scrollWidth>e.clientWidth+1)"""
                ), name
                assert "\ue000" not in page.locator("body").inner_text()
                page.screenshot(path=directory / f"{name}.png")
                if name in (
                    "orders",
                    "rfqs",
                    "quotes",
                    "no-quote",
                    "expanded",
                    "model-order",
                    "payment",
                    "pending",
                    "contract",
                ):
                    full(page, directory, name + "-full")

            try:
                for account in (data.empty, data.buyer_account):
                    sign_in(page, entry, account, "buyer")
                    if page.locator("html").get_attribute("lang") != language:
                        page.locator("button[data-language]").click()
                    expect(page.locator("html")).to_have_attribute("lang", language)
                    if account == data.empty:
                        page.goto(entry + "#rfqs")
                        expect(page.locator("[data-inquiry-rows] .empty-state")).to_be_visible()
                        expect(page.locator("[data-inquiry]")).to_have_count(0)
                        expect(page.locator("[data-inquiry-summary]")).to_be_empty()
                        capture("empty-rfq")
                        page.goto(entry + "#orders")
                        expect(page.locator(".purchase-list [data-results] .empty-state")).to_have_count(1)
                        expect(page.locator("[data-order-id]")).to_have_count(0)
                        capture("empty-orders")
                        if language == "en":
                            page.locator("button[data-language]").click()
                        sign_out(page)
                rfq_controls(page, entry, ids, capture, mobile)
                check_orders(page, entry, ids, capture, mobile)
                if width == 320 and language == "en":
                    check_receipt(client, page, entry, data, capture)
                    check_acceptance(client, page, entry, data, capture)
                assert not errors, errors
                print("PASS UI-A", width, language)
            except Exception:
                page.screenshot(path=directory / "failure.png")
                raise
            finally:
                context.close()


if __name__ == "__main__":
    main(exercise)
