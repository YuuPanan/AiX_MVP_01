"""Supplier v0.2 desktop and mobile checks. Run with the loopback-only workspace harness."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import os
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from aix.procurement import Order, Quote, RFQ
from tests.aix02_authorization import authorize, credentials, funded_order, issue_quote, login, request
from tests.aix03_trade import upload
from tests.aix04_gateway import chat
from tests.aix06_after_sales import delivery
from tests.aix09_reorder import finish_order
from tests.aix_supplier_dashboard import seed
from tests.aix_workspace_browser import main, sign_in


def setup(client):
    seller_account, buyer_account, admin = credentials(), credentials(), credentials()
    seller_account["email"] = f"supplier-{uuid4().hex[:6]}@example.com"
    org, seller, buyer, _, customer, start = seed(client, seller_account)
    invitation = request(client, "POST", f"/organizations/{customer}/invitations", buyer, status=201,
                         json={"email": buyer_account["email"], "role": "BUYER"}).json()
    request(client, "POST", "/auth/register", status=201,
            json={**buyer_account, "intent": "join", "invitation_code": invitation["invitation_code"]})
    with Session(engine()) as db, db.begin():
        create_operator(db, **admin)
    op = login(client, admin)
    owner_account = credentials()
    request(client, "POST", "/auth/register", status=201, json=owner_account)
    empty_org = request(client, "POST", "/organizations", op, status=201, json={
        "name": "Orion · QA", "registration_country": "CN", "owner_email": owner_account["email"],
    }).json()["id"]
    request(client, "POST", "/suppliers", login(client, owner_account), status=201,
            json={"name": "Orion QA", "organization_id": empty_org, "market": "TOKEN_API"})
    supplier = request(client, "POST", "/suppliers", seller, status=201, json={
        "organization_id": org, "name": "Model QA", "market": "TOKEN_API",
    }).json()
    evidence = authorize(client, supplier["id"], seller, op)
    sku = request(client, "POST", "/products", seller, status=201, json={
        "supplier_id": supplier["id"], "name": "Atlas Text · QA", "market": "TOKEN_API",
        "specification": {"model": os.environ["AIX_TOKEN_PROVIDER_MODEL"], "model_version": os.environ["AIX_TOKEN_PROVIDER_MODEL_VERSION"],
                          "api_type": "TEXT"},
        "unit": "TOKEN", "currency": "USD", "unit_price": "5.00", "service_region": "Local QA",
    }).json()
    request(client, "POST", f"/products/{sku['id']}/publish", op, json={"evidence_id": evidence})
    os.environ["AIX_TOKEN_PRODUCT_ID"] = sku["id"]
    quote = issue_quote(client, {"organization_id": customer, "product_id": sku["id"], "quantity": "25",
                                 "requirements": "Local token usage"}, buyer, seller)
    path, _, _ = funded_order(client, quote, customer, org, buyer, seller, op)
    chat(client, request(client, "GET", path, buyer).json(), buyer, str(uuid4()))
    delivery(client, path, seller, upload(client, path, "DELIVERY", seller))
    completed = finish_order(client, path, buyer, op)
    api = f"/organizations/{org}"
    cards = request(client, "GET", api + "/supplier-orders", seller).json()
    opened = next(row for row in cards if row["provisioned"])
    # Spread synthetic creation times over several UTC days so 7D and 30D differ.
    compute = [card for card in cards if card["market"] == "COMPUTE"]
    with Session(engine()) as db, db.begin():
        for card, days in zip(compute, (1, 2, 2, 5, 10, 18), strict=True):
            order = db.get(Order, card["id"])
            for record in (order, db.get(Quote, order.quote_id), db.get(RFQ, order.rfq_id)):
                record.created_at -= timedelta(days=days)
    measured = next(row for row in cards if row["id"] == completed["id"])["usage"]
    assert measured["used"] == "15" and measured["unit"] == "TOKEN" and float(measured["quota"]) == 25
    rfq, = request(client, "GET", "/rfqs", seller, params={"state": "SUBMITTED"}).json()
    return SimpleNamespace(seller_account=seller_account, buyer_account=buyer_account, api=api, org=org,
                           seller=seller, buyer=buyer, customer=customer, operator=op, start=start, completed=completed,
                           opened=opened, product=rfq["product_id"], empty_org=empty_org, owner_account=owner_account)


def capture(page, directory, name, anchor=None):
    if anchor:
        anchor.evaluate("el => el.scrollIntoView({block:'center'})")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert not page.evaluate("""() => Array.from(document.querySelectorAll('.board-scroll,.figma-body'))
        .some(el => el.scrollWidth > el.clientWidth + 1)""")
    assert "\ue000" not in page.locator("body").inner_text()
    page.screenshot(path=directory / (name + ".png"), animations="disabled")


def switch(page, language):
    page.locator("button[data-language]").click()
    expect(page.locator("html")).to_have_attribute("lang", language)


def check_request_filters(page, entry, output):
    page.goto(entry + "#rfqs")
    results = page.locator("[data-inquiries]")
    expect(results.locator(".request-card").first).to_be_visible()
    buttons = page.locator("[data-state-filter]")
    submitted = buttons.locator('[data-quick-state="SUBMITTED"]')
    quoted = buttons.locator('[data-quick-state="QUOTED"]')
    delayed = []
    for status in (200, 503):
        page.route("**/rfqs?*state=QUOTED*", lambda route: delayed.append(route), times=1)
        with page.expect_request("**/rfqs?*state=QUOTED*"):
            quoted.click()
        with page.expect_response("**/rfqs?*state=SUBMITTED*", timeout=5000) as latest:
            submitted.click()
        assert latest.value.ok
        expect(results.locator('[data-state="SUBMITTED"]').first).to_be_visible()
        with page.expect_response("**/rfqs?*state=QUOTED*"):
            delayed.pop().fulfill(status=status, json=[])
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        expect(results.locator('.status-pill:not([data-state="SUBMITTED"])')).to_have_count(0)
        expect(results.locator('[data-state="SUBMITTED"]').first).to_be_visible()
        expect(submitted).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".form-error:visible")).to_have_count(0)
    page.route("**/rfqs?*state=SUBMITTED*", lambda route: route.fulfill(status=503, json={}), times=1)
    submitted.click()
    expect(results.locator('[role="alert"]')).to_be_visible()
    results.locator("[data-retry]").click()
    expect(results.locator('[data-state="SUBMITTED"]').first).to_be_visible()
    expect(results.locator('[role="alert"]')).to_have_count(0)
    capture(page, output, "supplier-last-filter")
    print("PASS RFQ filters retain the latest selection after delayed success, failure and manual retry")


def check_quote(client, data, page, buyer, entry, output):
    rfq = request(client, "POST", "/rfqs", data.buyer, status=201, json={
        "organization_id": data.customer, "product_id": data.product, "requirements": "Local handover · 4 × 12 h",
        "compute_schedule": {"gpu_count": 4, "duration_hours": 12,
                             "starts_at": (datetime.now(UTC) + timedelta(days=5)).isoformat()},
    }).json()
    path = f"/rfqs/{rfq['id']}/quotes"
    old = request(client, "POST", path, data.seller, status=201, json={
        "unit_price": "5", "tax_and_fees": "0.25", "terms": "Historical total",
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    }).json()
    page.goto(entry + "#rfqs/" + rfq["id"])
    form = page.locator("[data-quote]")
    expect(form).to_be_visible()
    form.locator("[name=unit_price]").fill("5")
    form.locator("[name=terms]").fill("按约定时段交付 · QA")
    expect(form.locator("[data-quote-total]")).to_have_text("240.00 CNY")
    line = {"name": "验收服务", "purpose": "核对交付清单", "amount": "0.01"}
    form.locator("[data-add-fee]").click()
    for key, value in line.items():
        form.locator(f"[name=fee_{key}]").fill(value)
    form.locator("[data-add-fee]").click()
    second = form.locator("[data-fee-row]").last
    second.locator("[name=fee_amount]").fill("0.99")
    expect(form.locator("[data-quote-total]")).to_have_text("241.00 CNY")
    second.locator("[data-remove-fee]").click()
    expect(form.locator("[data-quote-total]")).to_have_text("240.01 CNY")
    expect(form.locator("[data-line-purpose]")).to_have_text("5 CNY × 48 GPU 小时")
    expect(form.locator("[data-base-charge]")).to_have_text("240.00 CNY")
    capture(page, output, "AC03-quote", form.locator("[data-fee-row]"))
    values = lambda: form.evaluate("f => Array.from(new FormData(f))")
    before = values()
    switch(page, "en")
    assert values() == before
    expect(form.locator("[data-quote-total]")).to_have_text("CNY 240.01")
    capture(page, output, "AC08-draft-en", form.locator("[data-fee-row]"))
    switch(page, "zh-CN")
    assert values() == before and len(request(client, "GET", path, data.seller).json()) == 1
    with page.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as sent:
        form.locator("button[type=submit]").click()
    assert sent.value.status == 201
    quote = sent.value.json()
    assert quote["snapshot"]["fee_items"] == [line] and quote["amount"] == "240.01"
    expect(page.locator("[data-fee-snapshot]")).to_contain_text(line["purpose"])
    capture(page, output, "AC03-sent", page.locator("[data-fee-snapshot]"))
    buyer.goto(entry + "#rfqs/" + rfq["id"])
    block = buyer.locator("[data-fee-snapshot]")
    expect(block).to_contain_text(line["purpose"])
    expect(block).to_contain_text(quote["id"])
    expect(buyer.locator("[data-legacy-quote]")).to_contain_text("历史合计，无分项")
    assert old["amount"] == "240.25" and "fee_items" not in old["snapshot"]
    capture(buyer, output, "AC03-buyer", block)
    capture(buyer, output, "AC03-legacy", buyer.locator("[data-legacy-quote]"))
    with buyer.expect_response("**/quotes/*/accept") as accepted:
        buyer.locator(f'[data-accept-quote="{quote["id"]}"] button').click()
    order = accepted.value.json()
    assert order["quote_id"] == quote["id"] and order["snapshot"]["fee_items"] == [line]
    detail = buyer.locator("[data-focused-order]")
    expect(detail.locator(".purchase-amount")).to_contain_text("240.01 CNY")
    detail.locator('[data-section="resources"] summary').click()
    expect(detail.locator("[data-fee-snapshot]")).to_contain_text(quote["id"])
    capture(buyer, output, "AC03-order", detail.locator("[data-fee-snapshot]"))
    assert len(request(client, "GET", path, data.buyer).json()) == 2
    print(f"PASS {output.name} AC-03/08 one draft submission, legacy 240.25 and 240.01 CNY to {order['id']}")
    return order


def check_monitor(page, entry, output, data, pending):
    page.goto(entry + "#orders")
    state = page.locator("select[name=state]")
    for name, order in (("pending", pending), ("opened", data.opened), ("completed", data.completed)):
        oid = order["id"]
        card = page.locator(f'[data-order-id="{oid}"]')
        state.select_option(order["state"])
        expect(page.locator("[data-results]")).not_to_have_attribute("aria-busy", "true")
        expect(card.locator(".actions a")).to_have_text(["查看订单", "订单检测"])
        if name == "completed":
            expect(card).to_contain_text("15 / 25 Token")
            expect(card).to_contain_text("60%")
        else:
            assert "%" not in card.inner_text()
        markers = {"pending": ["1", "2", "3", "4", "5"], "opened": ["✓", "✓", "3", "4", "5"],
                   "completed": ["✓"] * 5}[name]
        steps = ".figma-order-steps li"
        get_markers = "steps => steps.map(s => s.dataset.marker)"
        assert card.locator(steps).evaluate_all(get_markers) == markers
        expect(card.locator('.figma-order-steps [aria-current="step"]')).to_have_count(1)
        capture(page, output, "AC06-card-" + name, card)
        card.locator(".inspect-order").click()
        current = page.locator(f'[data-monitor-id="{oid}"]')
        expect(current).to_contain_text(oid)
        assert current.locator(steps).evaluate_all(get_markers) == markers
        expect(page.locator(f'a[href="#messages/{order["rfq_id"]}"]')).to_be_attached()
        if name == "pending":
            expect(current).to_contain_text("尚未开始")
        if name == "completed":
            expect(current).to_contain_text("15 / 25 Token")
            expect(page.locator(".monitor-detail .event-timeline")).to_contain_text("采购方已确认合同")
            expect(page.locator(".monitor-detail .event-timeline")).to_contain_text("供应方已确认合同")
            page.locator(".monitor-usage summary").click()
            usage = page.locator(".monitor-usage .usage-entry").first
            expect(usage.locator(".usage-totals")).to_contain_text("15 Token")
            expect(usage.locator(".field-list")).to_contain_text("输入 Token")
            expect(usage.locator(".usage-ids dd").first).to_be_visible()
            capture(page, output, "AC06-model-usage", usage)
        else:
            resource = page.locator(".monitor-health [data-resources]")
            expect(resource.locator("[data-telemetry] dd")).to_have_text(["暂无数据"] * 4)
            expect(resource.locator("[data-observed], [data-sample]")).to_have_count(0)
            if name == "pending":
                expect(resource).to_contain_text("尚未开通")
                expect(resource.locator("progress")).to_have_count(0)
            assert "%" not in current.inner_text()
        # With five fields, fixed CSS row numbers can create a third grid column.
        bill = page.locator(".monitor-billing dl")
        expect(bill.locator("dt")).to_have_count(5)
        assert bill.evaluate("""el => [...el.querySelectorAll("dt")].every(label => {
            const value = label.nextElementSibling;
            const a = label.getBoundingClientRect(), b = value.getBoundingClientRect();
            return value.tagName === "DD" && Math.abs(a.top - b.top) < 1 && a.right <= b.left + 1;
        })""")
        capture(page, output, "AC06-monitor-" + name)
        if name == "opened":
            capture(page, output, "AC06-health", page.locator(".monitor-billing"))
        if name != "pending":
            page.locator(".monitor-contact a").click()
            expect(page.locator(f'a[href="#rfqs/{order["rfq_id"]}"]')).to_be_visible()
            expect(page.locator(".conversation")).to_contain_text(order["rfq_id"][:8].upper())
            page.go_back()
            expect(current).to_contain_text(oid)
        page.locator('a[aria-label="返回供应订单"]').click()
        expect(state).to_have_value(order["state"])
        expect(card).to_be_visible()
        if name == "opened":
            capture(page, output, "AC06-return", card)
        print(f"PASS {output.name} AC-06 {name} list -> {oid} -> {order['state']}")
    card.locator(f'a[href="#orders/{oid}"]').click()
    summary = page.locator(".order-summary")
    expect(summary).to_contain_text(oid[:8].upper())
    # The supplier dashboard used a dark banner. A shared light card must keep its title and badge legible.
    for label in (".purchase-title h3", "[data-order-status]", ".order-reference", ".purchase-amount small"):
        assert summary.locator(label).evaluate(
            """el => getComputedStyle(el).color !== getComputedStyle(el.closest('.order-summary')).backgroundColor"""
        )
    page.locator('[data-step="history"]').click()
    progress = page.locator(".event-timeline")
    expect(progress.locator(".event-heading small")).to_have_count(1)
    expect(progress).to_contain_text("采购方已确认合同")
    expect(progress).to_contain_text("供应方已确认合同")
    assert progress.locator("li").count() == progress.locator("time").count() > 2
    capture(page, output, "AC06-progress", progress)
    page.goto(entry + "#orders")
    state.select_option("")
    expect(page.locator(f'[data-order-id="{pending["id"]}"]')).to_be_visible()
    page.goto(entry + "#monitor")
    state.select_option("FULFILLING")
    card = page.locator(f'[data-order-id="{data.opened["id"]}"]')
    card.locator(".inspect-order").click()
    expect(page.locator(f'[data-monitor-id="{data.opened["id"]}"]')).to_be_visible()
    page.get_by_label("返回履约监控列表").click()
    expect(state).to_have_value("FULFILLING")
    expect(card).to_be_in_viewport()


def check_live_progress(client, data, page, entry, output, pending):
    """Advance a synthetic contract outside the two watching views. No page reload or refresh click."""
    oid = pending["id"]
    path = f"/orders/{oid}"
    page.goto(entry + "#orders")
    card = page.locator(f'[data-order-id="{oid}"]')
    detail = page.context.new_page()
    try:
        sign_in(detail, entry, data.seller_account, "supplier")
        detail.goto(entry + "#monitor/" + oid)
        monitor = detail.locator(f'[data-monitor-id="{oid}"]')
        for view in (card, monitor):
            expect(view.locator('[aria-current="step"]')).to_have_text("合同")
        contract = upload(client, path, "CONTRACT", data.operator)
        request(client, "POST", path + "/contract", data.operator, json={
            "version": "fixture-v1", "evidence_ref": contract["reference"], "sha256": contract["sha256"],
            "payment_instructions": "Synthetic test ledger only",
        })
        for org, headers in ((data.customer, data.buyer), (data.org, data.seller)):
            request(client, "POST", path + "/contract/confirm", headers, json={"organization_id": org})
        for tab, view, label in ((detail, monitor, "monitor"), (page, card, "list")):
            tab.bring_to_front()
            expect(view.locator('[aria-current="step"]')).to_have_text("回单核验", timeout=22000)
            assert "%" not in view.inner_text()
            capture(tab, output, "AC06-live-" + label, view)
        print(f"PASS {output.name} AC-06 live {oid} contract -> payment, monitor + list, no quota")
    finally:
        detail.close()


def check_gpu_fixture(page, entry, output, order):
    # This browser-only fixture never writes a GPU reading into the application or its database.
    sample = {"used": "144", "quota": "240", "unit": "GPU_HOUR", "updated_at": datetime.now(UTC).isoformat()}
    oid = order["id"]

    def inject(route):
        response = route.fetch()
        rows = response.json()
        for row in rows if isinstance(rows, list) else [rows]:
            if row["id"] == oid:
                row["usage"] = sample
        route.fulfill(response=response, json=rows)

    route = re.compile(r"/supplier-orders(?:/|\?|$)")
    page.goto(entry + "#supply")
    expect(page.locator(".supplier-metrics")).to_be_visible()
    page.route(route, inject)
    detail = page.locator(f'[data-monitor-id="{oid}"] [data-order-usage]')
    for label, quota, expected in (("60", "240", "60%"), ("no-quota", None, "无可用配额数据"),
                                   ("over", "120", "120%")):
        sample["quota"] = quota
        page.goto(entry + "#orders")
        card = page.locator(f'[data-order-id="{oid}"]')
        expect(card).to_contain_text(expected)
        assert ("%" in card.inner_text()) == bool(quota)
        if quota:
            expect(card).to_contain_text(f"144 / {quota} GPU 小时")
        capture(page, output, "AC07-synthetic-card-" + label, card)
        card.locator(".inspect-order").click()
        expect(detail).to_contain_text(expected)
        assert ("%" in detail.inner_text()) == bool(quota)
        expect(detail.locator("progress")).to_have_count(int(bool(quota)))
        capture(page, output, "AC07-synthetic-detail-" + label)
    page.unroute(route, inject)
    print(f"PASS {output.name} AC-07 browser-only GPU 144/240, no quota, 144/120. No hardware connected")


def check_analytics(client, data, page, entry, output):
    cards = request(client, "GET", data.api + "/supplier-orders", data.seller).json()
    bills = request(client, "GET", "/billing/statements", data.seller, params={"organization_id": data.org}).json()
    summaries = {}
    for metric in ("orders", "revenue", "usage"):
        summaries[metric] = request(client, "GET", data.api + "/supplier-analytics", data.seller,
                                    params={"period": "30D", "metric": metric}).json()
        for series in summaries[metric]["series"]:
            for rows in ("products", "days"):
                assert Decimal(series["total"]) == sum(Decimal(row["value"]) for row in series[rows])
    assert int(summaries["orders"]["series"][0]["total"]) == len({row["id"] for row in cards})
    paid = {row["unit"]: Decimal(row["total"]) for row in summaries["revenue"]["series"]}
    assert paid == {currency: sum(Decimal(r["verified_paid"]) for r in bills if r["currency"] == currency)
                    for currency in ("CNY", "USD")}
    usage, = summaries["usage"]["series"]
    assert usage["unit"] == "TOKEN" and Decimal(usage["total"]) == 15
    summaries["statements"] = [{k: row[k] for k in ("order_id", "currency", "verified_paid", "verified_refunded")}
                               for row in bills]
    (output / "ledger.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    page.goto(entry + "#wallet")
    receipts = page.locator(".wallet-receipts")
    for currency, total in paid.items():
        receipts.get_by_role("button", name=currency, exact=True).click()
        expect(receipts.locator("strong")).to_have_text(f"{total:,.2f} {currency}")
    capture(page, output, "AC02-wallet")

    # Finish both asynchronous panels during a click. The shortcut must stay under the pointer.
    pending = []
    for path in ("**/supplier-overview", "**/supplier-analytics?*"):
        page.route(path, lambda route: pending.append(route), times=1)
    with page.expect_request("**/supplier-overview"), page.expect_request("**/supplier-analytics?*"):
        page.goto(entry + "#supply")
    link = page.locator('.dashboard-links a[href="#monitor"]')
    link.hover()
    assert len(pending) == 2
    page.mouse.down()
    for route in pending:
        route.continue_()
    expect(page.locator(".fleet-inventory")).to_be_visible()
    expect(page.locator("[data-analysis-results]:not([aria-busy])")).to_be_visible()
    page.mouse.up()
    expect(page).to_have_url(entry + "#monitor")
    expect(page.locator("[data-list]")).to_be_visible()

    page.goto(entry + "#supply")
    results = page.locator("[data-analysis-results]")
    period = page.locator("[data-period]")
    expect(page.locator(".gpu-days button")).to_have_count(7)
    expect(page.locator(".supplier-shortcuts a")).to_have_count(4)
    expect(page.locator(".dashboard-links a")).to_have_count(3)
    period.select_option("7D")
    expect(results.locator(".analysis-totals strong")).to_have_text(f"{len(cards) - 2} 笔")
    capture(page, output, "AC01-week", page.locator(".fleet-charts"))
    page.locator("[data-metric=orders]").click()
    period.select_option("30D")
    expect(results.locator(".analysis-totals strong")).to_have_text(f"{len(cards)} 笔")
    original = results.locator(".analysis-totals").inner_text()
    expect(results.locator(".analysis-trend svg path[stroke]")).to_have_attribute("d", re.compile(r"^M.*C"))
    capture(page, output, "AC01-home", page.locator(".supplier-metrics"))
    page.locator("[data-day='1']").click()
    capture(page, output, "AC01-day", page.locator(".fleet-schedule"))
    expect(page.locator("[data-day-orders] .rental-link").first).to_be_visible()
    capture(page, output, "AC01-schedule", page.locator("[data-day-orders]"))
    page.locator("[data-day-summary] button").click()
    expect(page.locator("[data-day-orders]")).to_be_hidden()
    page.locator(".analysis-link").click()
    expect(page.locator(".analysis-products")).to_be_visible()
    expect(page.locator('[data-range="30D"]')).to_have_attribute("aria-pressed", "true")
    assert results.locator(".analysis-totals").inner_text() == original
    expect(results).to_contain_text("暂未提供上期对比")
    capture(page, output, "AC01-detail")
    page.locator('a[aria-label="返回供应工作台"]').click()
    expect(page.locator(".analysis-card [data-metric=orders]")).to_have_attribute("aria-pressed", "true")
    expect(period).to_have_value("30D")
    expect(results.locator(".analysis-totals")).to_contain_text(f"{len(cards)} 笔")
    capture(page, output, "AC01-return", page.locator(".fleet-charts"))
    page.locator("[data-metric=revenue]").click()
    for currency, amount in paid.items():
        expect(results).to_contain_text(f"{amount:,.2f} {currency}")
    results.locator('[data-series="verified_paid/USD"]').click()
    page.locator(".analysis-link").click()
    expect(results.locator('[data-series="verified_paid/USD"]')).to_have_attribute("aria-pressed", "true")
    expect(results.locator(".analysis-products")).to_contain_text("Atlas Text")
    capture(page, output, "AC02-ledger")
    page.locator("[data-metric=usage]").click()
    expect(results).to_contain_text("15 Token")
    expect(results).to_contain_text("GPU 实耗未接入")
    capture(page, output, "AC02-recorded")
    api = re.compile(r"/supplier-analytics\?")
    # Verify the unit selector against a synthetic future meter, without enabling it in the server.
    def mixed(route):
        response = route.fetch()
        body = response.json()
        day = body["as_of"][:10]
        body["series"].append({"kind": "usage", "unit": "GPU_HOUR", "total": "144",
                               "days": [{"day": day, "value": "144"}],
                               "products": [{"id": data.product, "name": "GPU · QA", "value": "144"}]})
        route.fulfill(response=response, json=body)

    page.route(api, mixed, times=1)
    page.locator('[data-range="90D"]').click()
    expect(results).to_contain_text("144 GPU 小时")
    expect(results).to_contain_text("15 Token")
    results.locator('[data-series="usage/GPU_HOUR"]').click()
    expect(results.locator(".analysis-products")).to_contain_text("144 GPU 小时")
    capture(page, output, "AC02-synthetic-units")
    page.route(api, lambda route: route.fulfill(status=503, json={"detail": "Service unavailable"}), times=1)
    page.locator('[data-range="1Y"]').click()
    expect(results.locator("[data-retry]")).to_be_visible()
    switch(page, "en")
    expect(results.locator("[data-retry]")).to_have_text("Retry")
    assert page.locator("[data-metric=revenue]").evaluate("el => el.scrollWidth <= el.clientWidth && el.clientHeight <= 48")
    capture(page, output, "AC08-error-en")
    results.locator("[data-retry]").click()
    expect(results).to_contain_text("15 Token")
    expect(page.locator('[data-range="1Y"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("[data-metric=usage]")).to_have_attribute("aria-pressed", "true")
    capture(page, output, "AC08-retry-en")
    switch(page, "zh-CN")
    print(f"PASS {output.name} AC-01/02/08 {len(cards)} orders, {paid}, 15 Token, filter roundtrip, failure/retry")


def check_inbox(client, data, page, buyer, entry, output):
    threads = (data.opened["rfq_id"], data.completed["rfq_id"])
    titles = ("请核对交付起始时间 · QA-A", "本次 Token 清单已收到 · QA-B") if output.name == "desktop" else (
        "请确认 A100 排期 · QA-A", "请复核 15 Token 的用量 · QA-B")
    for rfq, text in zip(threads, titles):
        for item in (("Earlier · " + text[-4:], text) if output.name == "desktop" else (text,)):
            request(client, "POST", f"/rfqs/{rfq}/messages", data.buyer, status=201, json={"body": item})
    page.goto(entry + "#messages")
    rows = page.locator("[data-thread-key]")
    person = page.locator(".inbox-row:not(.inbox-system)")
    expect(rows).to_have_count(2)
    expect(person).to_contain_text(titles[1])
    expect(person.locator(".inbox-mark")).to_have_text("合")
    badge = person.locator(".inbox-unread")
    expect(badge).to_have_text("4" if output.name == "desktop" else "2")
    assert badge.evaluate("""node => {
        const b = node.getBoundingClientRect(), r = node.parentElement.getBoundingClientRect();
        return b.left > r.left + r.width / 2 && Math.abs((r.top + r.bottom - b.top - b.bottom) / 2) < 2;
    }""")
    system = page.locator(".inbox-system")
    system_badge = system.locator(".inbox-unread")
    before = system_badge.all_text_contents()
    if output.name == "desktop":
        assert before and int(before[0]) > 0
    capture(page, output, "AC05-all")
    keys = rows.evaluate_all("nodes => nodes.map(n => n.dataset.threadKey)")
    expected = request(client, "GET", data.api + "/supplier-inbox", data.seller, params={"limit": 100}).json()["items"]
    assert keys == [item["key"] for item in expected] and len(set(keys)) == 2
    page.locator("[data-inbox-filter=BUYERS]").click()
    expect(system).to_have_count(0)
    expect(person).to_have_attribute("href", f"#messages/{threads[1]}")
    person.click()
    expect(page.locator(".chat-person .inbox-mark")).to_have_text("合")
    transcript = page.locator("[data-transcript]")
    select = page.locator("select[data-reply-context]")
    expect(select).to_have_value(threads[1])
    replies = []
    for index, rfq in enumerate(threads):
        order = (data.opened, data.completed)[index]
        select.select_option(rfq)
        expect(page.locator(f'.chat-context a[href="#rfqs/{rfq}"]')).to_be_visible()
        expect(page.locator(f'.chat-context a[href="#orders/{order["id"]}"]')).to_be_visible()
        expect(transcript).to_contain_text(titles[index])
        expect(transcript).to_contain_text("Earlier · " + titles[index][-4:])
        reply = f"Reply {output.name} · {index}"
        replies.append(reply)
        page.locator("[data-message] textarea").fill(reply)
        with page.expect_response(lambda r: r.request.method == "POST" and f"/rfqs/{rfq}/messages" in r.url) as sent:
            page.locator("[data-message] button").click()
        assert sent.value.status == 201
        expect(transcript).to_contain_text(reply)
        capture(page, output, f"AC05-thread-{index+1}", transcript)
    for index, rfq in enumerate(threads):
        history = request(client, "GET", f"/rfqs/{rfq}/messages", data.buyer).json()["messages"]
        bodies = [row["body"] for row in history]
        assert replies[index] in bodies and replies[1-index] not in bodies
    page.locator('a[aria-label="返回沟通"]').click()
    expect(page.locator("[data-inbox-filter=BUYERS]")).to_have_attribute("aria-pressed", "true")
    expect(person).to_contain_text(replies[-1])
    expect(badge).to_have_count(0)
    page.locator("[data-inbox-filter=ORDERS]").click()
    expect(person).to_contain_text(replies[-1])
    expect(system).to_have_count(0)
    capture(page, output, "AC05-orders")
    page.locator("[data-inbox-filter=SYSTEM]").click()
    expect(system).to_be_visible()
    expect(person).to_have_count(0)
    assert system_badge.all_text_contents() == before
    capture(page, output, "AC05-system")
    system.click()
    trace = page.locator(".notice-trace-link").first
    expect(trace).to_be_visible()
    event = trace.get_attribute("href").split("/")[-1]
    trace.click()
    expect(page.locator("[data-notice-trace]")).to_contain_text("#" + event)
    capture(page, output, "AC05-notice", page.locator("[data-notice-trace]"))
    page.locator('a[aria-label="返回沟通"]').click()
    expect(trace).to_be_visible()
    page.locator('a[aria-label="返回沟通"]').click()
    expect(page.locator("[data-inbox-filter=SYSTEM]")).to_have_attribute("aria-pressed", "true")
    expect(system).to_be_visible()
    expect(system_badge).to_have_count(0)
    page.route("**/supplier-inbox*", lambda route: route.fulfill(status=503, json={"detail": "Unavailable"}), times=1)
    page.locator("[data-inbox-filter=ALL]").click()
    retry = page.locator("[data-inbox-status] [data-retry]")
    expect(retry).to_be_visible()
    switch(page, "en")
    expect(retry).to_have_text("Retry")
    retry.click()
    expect(person).to_contain_text(replies[-1])
    capture(page, output, "AC05-list-en")
    switch(page, "zh-CN")
    buyer.goto(entry + "#messages")
    supplier = buyer.locator(".inbox-row:not(.inbox-system)")
    expect(supplier).to_have_count(1)
    expect(supplier.locator(".inbox-unread")).to_have_text("2")
    capture(buyer, output, "AC05-buyer")
    supplier.click()
    for reply in replies:
        expect(buyer.locator("[data-transcript]")).to_contain_text(reply)
    buyer.locator('a[aria-label="返回沟通"]').click()
    expect(supplier).to_contain_text(replies[-1])
    expect(supplier.locator(".inbox-unread")).to_have_count(0)
    print(f"PASS {output.name} AC-05 both parties, threads {threads}, scoped replies, independent unread, SYSTEM {event}, retry")
    return {"rfqs": threads, "messages": titles, "event": event, "unique_rows": len(keys)}


def check_profile(client, data, page, entry, output):
    page.goto(entry + "#profile")
    panel = page.locator(".supplier-profile")
    expect(panel).to_contain_text("星桥算力")
    expect(panel).to_contain_text("当前身份")
    expect(panel.locator("[data-team=invite]")).to_have_count(0)
    assert "交易设置" not in panel.inner_text() and "提现" not in panel.inner_text()
    panel.get_by_text("企业信息", exact=True).click()
    expect(panel).to_contain_text("注册地区 CN")
    capture(page, output, "AC04-profile")
    switch(page, "en")
    expect(panel).to_contain_text("Company information")
    capture(page, output, "AC04-profile-en")
    switch(page, "zh-CN")
    for path, selector in (("supply/products", '[aria-label="供应档案"]'), ("wallet", "[data-results] article"),
                           ("notifications", ".supplier-notifications")):
        panel.locator(f'a[href="#{path}"]').click()
        expect(page.locator(selector).first).to_be_visible()
        if path == "supply/products":
            filters = page.locator("[data-catalog]")
            expect(filters).to_have_count(2)
            filters.last.click()
            expect(filters.last).to_have_attribute("aria-pressed", "true")
            filters.first.click()
            link = page.locator(".catalog-link").first
            expect(link).to_have_attribute("href", re.compile("#supply/" + filters.first.get_attribute("data-catalog") + "/"))
            sku = link.get_attribute("href").split("/")[-1]
            link.click()
            expect(page.locator("#sku-" + sku)).to_be_in_viewport()
            page.go_back()
            page.locator(".catalog-list .primary").click()
            expect(page.locator("[data-product] [name=name]")).to_be_focused()
        page.goto(entry + "#profile")
    panel.get_by_text("修改密码", exact=True).click()
    form = panel.locator("[data-password-change]")
    expect(form).to_be_visible()
    capture(page, output, "AC04-security", form)
    new_password = uuid4().hex
    form.locator("[name=current_password]").fill(data.seller_account["password"])
    form.locator("[name=new_password]").fill(new_password)
    with page.expect_response("**/auth/password/change") as changed:
        form.locator('button[type=submit]').click()
    assert changed.value.status == 204
    expect(page.locator("[data-auth=login]")).to_be_visible()
    data.seller_account["password"] = new_password
    sign_in(page, entry, data.seller_account, "supplier")
    page.goto(entry + "#profile")
    with page.expect_response("**/auth/logout") as logout:
        panel.locator("[data-logout]").click()
    assert logout.value.status == 204
    expect(page.locator("[data-auth=login]")).to_be_visible()
    data.seller = login(client, data.seller_account)
    print(f"PASS {output.name} AC-04 company, products, billing, notifications, password change and logout")


def check_empty_owner(page, entry, data, output):
    sign_in(page, entry, data.owner_account, "buyer")
    page.goto(entry + "#profile")
    page.locator("[data-workspace]").select_option(data.empty_org + ":supplier")
    totals = page.locator(".analysis-totals")
    expect(totals).to_contain_text("此时段无新建订单（0 笔）")
    capture(page, output, "AC01-empty", totals)
    page.locator("[data-metric=usage]").click()
    expect(totals).to_have_text("暂无已确认用量")
    switch(page, "en")
    expect(totals).to_have_text("No confirmed usage data")
    capture(page, output, "AC08-no-data-en", totals)
    switch(page, "zh-CN")
    page.goto(entry + "#profile")
    panel = page.locator(".supplier-profile")
    panel.locator(".profile-menu details").filter(has=page.locator("[data-team=invite]")).locator("summary").click()
    expect(panel.locator("[data-team=invite]")).to_be_visible()
    capture(page, output, "AC04-owner", panel.locator("[data-team=invite]"))
    page.goto(entry + "#messages")
    expect(page.locator("[data-inbox-status]")).to_have_text("暂无消息。")
    expect(page.locator(".inbox-row")).to_have_count(0)
    print(f"PASS {output.name} AC-01/04/05/08 empty company, no metrics, owner-only team and no foreign threads")


def run(client, browser, output):
    data = setup(client)
    base = str(client.base_url).rstrip("/")
    results = {"chromium": browser.version, "synthetic": True}
    for label, width, height in (("desktop", 1440, 960), ("mobile", 390, 844)):
        mobile = label == "mobile"
        entry = base + ("/mobile/" if mobile else "/")
        directory = output / label
        directory.mkdir()
        errors = []
        contexts = []
        try:
            for account, role in ((data.seller_account, "supplier"), (data.buyer_account, "buyer")):
                context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile)
                contexts.append(context)
                context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
                tab = context.new_page()
                tab.on("pageerror", lambda error: errors.append(str(error)))
                tab.on("console", lambda msg: errors.append(msg.text) if "Missing translation" in msg.text else None)
                sign_in(tab, entry, account, role)
            page, buyer = (context.pages[0] for context in contexts)
            check_request_filters(page, entry, directory)
            pending = check_quote(client, data, page, buyer, entry, directory)
            check_monitor(page, entry, directory, data, pending)
            check_gpu_fixture(page, entry, directory, data.opened)
            # Inspect the seeded lease at the beginning of its scheduled window.
            with patch("aix.supplier_monitor.utcnow", return_value=data.start):
                check_analytics(client, data, page, entry, directory)
            inbox = check_inbox(client, data, page, buyer, entry, directory)
            check_live_progress(client, data, page, entry, directory, pending)
            check_profile(client, data, page, entry, directory)
            check_empty_owner(page, entry, data, directory)
            results[label] = {"inbox": inbox, "order": pending["id"], "quote": pending["quote_id"], "amount": pending["amount"],
                              "fees": pending["snapshot"]["fee_items"], "opened": data.opened["id"],
                              "completed": data.completed["id"]}
            assert not errors, errors
        except Exception:
            for i, context in enumerate(contexts):
                if context.pages:
                    context.pages[0].screenshot(path=directory / f"debug-{i}.png")
            print("BROWSER ERRORS", errors)
            raise
        finally:
            for context in contexts:
                context.close()
    (output / "evidence.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(run)
