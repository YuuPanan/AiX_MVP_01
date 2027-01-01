"""Exercise the running SVG workbench with Chromium on an isolated PostgreSQL."""

from argparse import ArgumentParser
from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from tests.aix07_recovery import PROFILE, ROOT, clean_env
from tests.scratch import verify_scratch
from tests.aix_i18n import catalog, check_labels


language = "zh-CN"
labels = catalog(language)


def ui(key, **values):
    return labels[key].format(**values)


def local_time(hours=0):
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(tzinfo=None).isoformat(timespec="seconds")


def browser_login(page, base, account, target, *, mobile=False):
    entry = "/mobile/" if mobile else "/"
    page.goto(f"{base}{entry}#login")
    expect(page.locator("button[data-language]")).to_be_visible()
    if page.locator("html").get_attribute("lang") != language:
        page.locator("button[data-language]").click()
    expect(page.locator("html")).to_have_attribute("lang", language)
    page.get_by_label(ui("auth.email")).fill(account["email"])
    page.get_by_label(ui("auth.password"), exact=True).fill(account["password"])
    page.get_by_role("button", name=ui("auth.login"), exact=True).click()
    expect(page).to_have_url(f"{base}{entry}#{target}")
    nav = page.get_by_role("navigation", name=ui("nav.main"))
    expect(nav.locator('[aria-current="page"]')).to_have_attribute("href", f"#{target}")
    expect(page.locator(".figma-screen" if mobile and target not in ("ops", "market") else ".board")).to_be_visible()
    if target == "market":
        expect(page.locator("[data-search]")).to_be_visible()
        expect(page.locator("[data-featured][aria-busy=false]")).to_be_visible()
        if language == "en":
            check_labels(page)


def button(page, text):
    return page.get_by_role("button", name=text, exact=True)


def view(page, fragment):
    page.evaluate("(fragment) => { location.hash = fragment }", fragment)
    page.wait_for_url(f"**/#{fragment}")


def submit(page, text, route, status=200, method="POST"):
    if language == "en":
        check_labels(page)
    with page.expect_response(lambda r: r.request.method == method and route in r.url) as response:
        button(page, text).click()
    result = response.value
    assert result.status == status, (text, result.status, result.text())
    return result


def expect_local_rejection(page, action, error):
    if language == "en":
        check_labels(page)
    writes = []

    def observe(request):
        if request.method == "POST":
            writes.append(request.url.split("?")[0])

    page.on("request", observe)
    try:
        target = form(page, ui(action))
        button(target, ui(action)).click()
        expect(target.get_by_role("alert")).to_contain_text(ui(error))
        assert not writes, writes
    finally:
        page.remove_listener("request", observe)


def form(page, label):
    return page.locator("form").filter(has=button(page, label))


def fill(form, **fields):
    for name, value in fields.items():
        field = form.locator(f'[name="{name}"]')
        if field.evaluate("(element) => element.tagName") == "SELECT":
            field.select_option(value)
        else:
            field.fill(value)


def file(form, name):
    data = f"%PDF-1.4\nAIX-08 local browser fixture {name} {uuid4()}\n%%EOF\n".encode("ascii")
    form.locator('input[type="file"]').set_input_files({
        "name": f"{name}.pdf", "mimeType": "application/pdf", "buffer": data,
    })
    return data


def view_trust(page, status):
    trust = page.locator("[data-trust]")
    expect(trust).to_be_visible()
    expect(trust.locator("[data-trust-content]")).to_be_empty()
    with page.expect_response(lambda response: response.url.endswith("/trust")) as result:
        trust.locator("summary").click()
    assert result.value.status == 200
    expect(trust.locator("strong")).to_have_text(status)
    expect(trust.get_by_text(ui("trust.updated", time="").strip(), exact=False)).to_be_visible()
    return trust


def create_order(buyer, seller, ops, sku, evidence_dir, *, verify_pause, mobile=False):
    view(buyer, "market")
    market = sku["market"]
    if mobile:
        buyer.locator(f'a[data-market="{market}"]').click()
    else:
        buyer.locator('select[name="market"]').select_option(market)
        button(buyer, ui("market.search")).click()
    buyer.get_by_role("link", name=ui("market.product_link", name=sku["name"]), exact=True).click()
    trust = view_trust(buyer, ui("trust.insufficient"))
    expect(trust).to_contain_text(ui("trust.metrics"))
    buyer.screenshot(path=evidence_dir / f"{market}-product.png")
    buyer.get_by_text(ui("rfq.create"), exact=True).click()
    rfq_form = form(buyer, ui("rfq.send"))
    fill(rfq_form, requirements="AIX-08 synthetic browser acceptance")
    if market == "COMPUTE":
        fill(rfq_form, duration_hours="2", starts_at=local_time(3)[:16])
    else:
        fill(rfq_form, quantity="3")
    if verify_pause:
        intake = ops.locator("[data-intake]")
        intake.get_by_text(ui("ops.status", status=ui("resource.enabled")), exact=True).click()
        fill(intake.locator("form"), reason="AIX-08 pause smoke")
        submit(ops, ui("ops.toggle", action=ui("review.suspend")), "/admin/intake", method="PATCH")
        try:
            submit(buyer, ui("rfq.send"), "/api/v1/rfqs", 409)
            notice = buyer.get_by_role("dialog", name=ui("workspace.inquiry_failed"))
            expect(notice).to_contain_text(ui("error.intake_paused"))
            buyer.screenshot(path=evidence_dir / "01-intake-paused.png")
            button(notice, ui("common.close")).click()
            expect(notice).to_have_count(0)
        finally:
            intake.get_by_text(ui("ops.status", status=ui("supplier.status.suspended")), exact=True).click()
            fill(intake.locator("form"), reason="AIX-08 resume smoke")
            submit(ops, ui("ops.toggle", action=ui("review.resume")), "/admin/intake", method="PATCH")
        print("PASS Chromium: operations pause and resume; buyer sees 409 feedback")
    inquiry = submit(buyer, ui("rfq.send"), "/api/v1/rfqs", 201).json()
    view(seller, f"rfqs/{inquiry['id']}")
    quote_form = form(seller, ui("quote.send"))
    fill(quote_form, terms="Synthetic quote for the browser QA")
    price = quote_form.locator("[name=unit_price]")
    original = price.input_value()
    quote_form.locator("[data-add-fee]").click()
    fill(quote_form, fee_name="Review", fee_purpose="Synthetic handover check")
    fees = quote_form.locator("[name=fee_amount]")
    estimate = quote_form.locator("[data-quote-total]")
    price.fill("1.005")
    fees.fill("0.19")
    subtotal = (Decimal("1.005") * Decimal(str(inquiry["quantity"]))).quantize(Decimal("0.01"), rounding="ROUND_HALF_UP")
    expect(estimate).to_have_text(ui("common.money", value=f"{subtotal + Decimal('0.19'):,.2f}", currency=sku["currency"]))
    price.fill(original)
    quote_form.locator("[data-remove-fee]").click()
    expect(quote_form.locator("[data-fee-row]")).to_have_count(0)
    expected = estimate.inner_text().split()
    if language == "en":
        expected.reverse()
    seller.screenshot(path=evidence_dir / f"{market}-quote.png")
    offered = submit(seller, ui("quote.send"), "/quotes", 201).json()
    assert Decimal(expected[0].replace(",", "")) == Decimal(str(offered["amount"]))
    assert expected[1] == offered["snapshot"]["currency"]
    expect(buyer.locator("#notice")).to_contain_text(ui("workspace.inquiry_sent"))
    button(buyer, ui("quote.refresh")).click()
    expect(button(buyer, ui("quote.accept"))).to_be_visible()
    heading = buyer.locator(f'article.record:has([data-accept-quote="{offered["id"]}"]) > h3')
    expect(heading).to_have_text(ui("common.money", value=expected[0], currency=expected[1]))
    expect(buyer.locator("#notice")).to_be_hidden()
    requests = []

    def switch_while_saving(route):
        requests.append(route.request.method)
        try:
            assert buyer.evaluate("""() => {
                const button = document.querySelector('[data-accept-quote] button[type=submit]');
                const lang = document.documentElement.lang;
                const toggle = document.querySelector('button[data-language]');
                toggle.click();
                const changed = document.documentElement.lang !== lang && button.disabled;
                toggle.click();
                return changed && button.isConnected && button.disabled && document.documentElement.lang === lang;
            }""")
        finally:
            route.continue_()

    buyer.route("**/quotes/*/accept", switch_while_saving)
    try:
        order = submit(buyer, ui("quote.accept"), "/accept").json()
    finally:
        buyer.unroute("**/quotes/*/accept", switch_while_saving)
    assert requests == ["POST"]
    print(f"PASS Chromium {market} switched twice with quote acceptance pending, one POST")
    assert Decimal(str(order["amount"])) == Decimal(str(offered["amount"]))
    order_id = order["id"]
    view(buyer, f"rfqs/{inquiry['id']}")
    link = buyer.get_by_role("link", name=ui("quote.order"), exact=True)
    expect(link).to_have_attribute("href", f"#orders/{order_id}")
    link.click()
    step = buyer.locator("[data-focused-order] .purchase-stages [aria-current=step]")
    expect(step).to_have_attribute("data-marker", "1")
    expect(step).to_have_text("1" + ui("attachment.contract"))
    button(ops, ui("ops.refresh")).click()
    ops.get_by_role("link", name=ui("ops.archive"), exact=True).and_(
        ops.locator(f'a[href="#orders/{order_id}"]')
    ).click()
    return order


def verify_credit(buyer, seller, ops, order, evidence_dir):
    order_id, market = order["id"], order["market"]
    fragment = f"orders/{order_id}"
    instructions = "AIX-08 synthetic remittance instruction"
    contract = form(ops, ui("contract.archive"))
    fill(contract, version="local-browser-v1", payment_instructions=instructions)
    contract_bytes = file(contract, f"{market}-contract")
    submit(ops, ui("contract.archive"), "/contract")
    view(seller, fragment)
    button(buyer, ui("order.refresh")).click()
    expect(button(buyer, ui("contract.confirm"))).to_be_visible()
    expect(buyer.get_by_text(instructions, exact=True)).to_have_count(0)
    buyer.screenshot(path=evidence_dir / f"{market}-contract.png")
    submit(buyer, ui("contract.confirm"), "/contract/confirm")
    expect(buyer.locator("#notice")).to_have_text(ui("contract.confirmed"))
    expect(buyer.get_by_text(ui("contract.waiting_for", parties=ui("contract.parties.supplier")).strip(), exact=False)).to_be_visible()
    expect(buyer.get_by_text(instructions, exact=True)).to_have_count(0)
    submit(seller, ui("contract.confirm"), "/contract/confirm")
    button(buyer, ui("order.refresh")).click()
    buyer.get_by_text(instructions, exact=True).first.wait_for()
    expect(buyer.locator("[data-focused-order] .order-summary")).to_contain_text(ui("order.status.pending_payment"))
    expect(buyer.locator("#notice")).to_be_hidden()
    buyer.screenshot(path=evidence_dir / f"{market}-awaiting-payment.png")
    with buyer.expect_download() as contract_download:
        button(buyer, ui("order.download_contract")).click()
    assert contract_download.value.path().read_bytes() == contract_bytes

    receipt = form(buyer, ui("payment.submit"))
    reference = f"aix08-local-{uuid4()}"
    fill(receipt, channel="custom", channel_name="local-qa-bank", external_reference=reference)
    receipt_bytes = file(receipt, f"{market}-buyer-receipt")
    submit(buyer, ui("payment.submit"), "/payment-receipts", 201)
    expect(buyer.locator("[data-focused-order] .order-summary")).to_contain_text(ui("payment.status.pending_verification"))
    view(seller, "orders")
    listed = seller.locator("[data-results] article").filter(has=seller.locator(f'a[href="#orders/{order_id}"]'))
    expect(listed).to_contain_text(ui("payment.status.pending_verification"))
    seller.screenshot(path=evidence_dir / f"{market}-orders.png")
    view(seller, f"monitor/{order_id}")
    expect(seller.locator(f'[data-monitor-id="{order_id}"] [role=status]')).to_have_text(ui("payment.status.pending_verification"))
    expect(seller.get_by_text(reference, exact=False)).to_have_count(0)
    if language == "en":
        check_labels(seller)
    seller.screenshot(path=evidence_dir / f"{market}-pending.png")
    view(seller, fragment)
    view(ops, "ops")
    ops.get_by_role("link", name=ui("ops.manage"), exact=True).and_(
        ops.locator(f'a[href="#orders/{order_id}"]')
    ).click()
    credit = form(ops, ui("payment.confirm"))
    fill(credit, channel="local-qa-bank", external_reference=reference, amount=str(Decimal(order["amount"]) + 1),
         currency=order["currency"], credited_at=local_time(), note="Synthetic bank statement checked")
    credit_bytes = file(credit, f"{market}-independent-credit")
    assert receipt_bytes != credit_bytes
    expect_local_rejection(ops, "payment.confirm", "error.payment_mismatch")
    fill(credit, amount=order["amount"], external_reference=str(uuid4()))
    expect_local_rejection(ops, "payment.confirm", "error.deposit_mismatch")
    if market == "TOKEN_API":
        ops.screenshot(path=evidence_dir / "02-credit-mismatch.png")
    fill(credit, external_reference=reference)
    ops.screenshot(path=evidence_dir / f"{market}-credit.png")
    submit(ops, ui("payment.confirm"), "/review")
    submit(ops, ui("ops.start"), "/start-fulfillment")
    print(f"PASS Chromium {market} {order_id}: both signatures, original contract download, wrong credit blocked before upload, independent credit accepted")


def resolve_dispute(buyer, ops, output):
    buyer.get_by_text(ui("order.after_sales"), exact=True).click()
    fill(form(buyer, ui("dispute.open")), reason="Confirm the included support period")
    dispute = submit(buyer, ui("dispute.open"), "/disputes", 201).json()
    expect(buyer.locator("[data-focused-order] .order-summary")).to_contain_text(ui("order.status.disputed"))
    attachment = form(buyer, ui("dispute.add"))
    buyer.get_by_text(ui("order.after_sales"), exact=True).click()
    fill(attachment, summary="Local test statement of work")
    file(attachment, "scope-confirmation")
    buyer.screenshot(path=output / "dispute-evidence.png")
    submit(buyer, ui("dispute.add"), f"/disputes/{dispute['id']}/evidences", 204)
    button(ops, ui("order.refresh")).click()
    expect(ops.locator(".order-summary")).to_contain_text(ui("order.status.disputed"))
    ops.get_by_text(ui("order.after_sales"), exact=True).click()
    fill(form(ops, ui("dispute.resolve")), decision="Scope verified. Delivery can be accepted.")
    ops.screenshot(path=output / "dispute-decision.png")
    result = submit(ops, ui("dispute.resolve"), f"/disputes/{dispute['id']}/resolve").json()
    assert result["resolved_at"]
    button(buyer, ui("order.refresh")).click()
    expect(buyer.locator("[data-focused-order] .order-summary")).to_contain_text(ui("order.status.delivered"))
    print("PASS Chromium disputed delivery, file evidence, resolution and return to acceptance")


def fulfill(buyer, seller, ops, order, evidence_dir):
    fragment = f"orders/{order['id']}"
    timeout_request = None
    if order["market"] == "TOKEN_API":
        button(buyer, ui("order.refresh")).click()
        call = form(buyer, ui("model.run"))
        fill(call, prompt="AIX08 simulate timeout")
        first = submit(buyer, ui("model.run"), "/chat/completions", 504)
        usage_id = first.headers["x-aix-usage-id"]
        timeout_request = first.headers["x-request-id"]
        replay = submit(buyer, ui("model.run"), "/chat/completions", 409)
        assert replay.headers["x-aix-usage-id"] == usage_id
        button(ops, ui("order.refresh")).click()
        ops.get_by_text(ui("usage.reconciliation", id=usage_id[:8].upper()), exact=True).click()
        fill(form(ops, ui("usage.submit_no_charge")), evidence_ref="local-qa:provider-confirmed-no-charge")
        submit(ops, ui("usage.submit_no_charge"), "/reconciliation")
        button(buyer, ui("order.refresh")).click()
        expect(buyer.get_by_text(ui("usage.no_charge"), exact=False).first).to_be_visible()
        fill(call, prompt="AIX08 simulate success")
        success = submit(buyer, ui("model.run"), "/chat/completions").json()
        assert success["usage"]["status"] == "RECORDED"
        expect(call.locator("[data-model-output]")).to_have_text("Synthetic response")
        buyer.screenshot(path=evidence_dir / "03-token-usage.png")
        print(f"PASS Chromium Token: timeout 504, same key 409 and same usage {usage_id}, operations reconcile, next call recorded")
    else:
        provision = form(ops, ui("provisioning.submit"))
        fill(provision, instance_reference=f"local-qa-{uuid4()}", opened_at=local_time(), delivery_owner="Synthetic operator")
        file(provision, "compute-opening-evidence")
        submit(ops, ui("provisioning.submit"), "/provisioning", 201)
        ops.screenshot(path=evidence_dir / "04-compute-opening.png")
    button(seller, ui("order.refresh")).click()
    delivery = form(seller, ui("delivery.submit"))
    fill(delivery, summary="Synthetic delivery through the browser")
    file(delivery, f"{order['market']}-delivery")
    submit(seller, ui("delivery.submit"), "/delivery-evidences")
    button(buyer, ui("order.refresh")).click()
    if order["market"] == "COMPUTE":
        expect(button(buyer, ui("delivery.accept"))).to_be_visible()
        resolve_dispute(buyer, ops, evidence_dir)
    submit(buyer, ui("delivery.accept"), "/acceptance")
    view(ops, "ops")
    ops.get_by_role("link", name=ui("ops.complete"), exact=True).and_(
        ops.locator(f'a[href="#{fragment}"]')
    ).click()
    submit(ops, ui("ops.complete"), "/complete")
    button(buyer, ui("order.refresh")).click()
    complete = buyer.locator("[data-focused-order] .order-summary [data-order-status]")
    expect(complete).to_be_visible()
    expect(complete).to_have_attribute("data-state", "COMPLETED")
    expect(complete).to_have_text(ui("order.status.completed"))
    return timeout_request


def trace_notification(seller, order, request_id, output):
    view(seller, "notifications")
    button(seller, ui("notification.system")).click()
    reminder = seller.locator("#notice-feed li").filter(has_text=ui("event.usage_review")).filter(
        has=seller.locator(f'a[href="#orders/{order["id"]}"]'),
    )
    reminder.locator("a.notice-trace-link").click()
    trace = seller.locator("[data-notice-trace]")
    expect(trace.get_by_text(ui("notification.request_id"), exact=True)).to_be_visible()
    expect(trace.get_by_text(request_id, exact=True)).to_be_visible()
    expect(trace.locator(f'a[href="#orders/{order["id"]}"]')).to_be_visible()
    seller.screenshot(path=output / "07-notification-trace.png")
    print(f"PASS Chromium notification: scoped timeout event retains request ID {request_id} and original order link")


def verify_refund(buyer, ops, client, order, buyer_headers):
    from tests.aix02_authorization import request

    path = f"/orders/{order['id']}"
    buyer.get_by_text(ui("order.after_sales"), exact=True).click()
    fill(form(buyer, ui("refund.request")), amount="2.00", reason="AIX-08 synthetic partial refund")
    refund = submit(buyer, ui("refund.request"), "/refund-requests", 201).json()
    refund_path = f"{path}/refund-requests/{refund['id']}"
    view(ops, "ops")
    ops.get_by_role("link", name=ui("ops.manage"), exact=True).and_(ops.locator(f'a[href="#{path[1:]}"]')).click()
    ops.get_by_text(ui("order.after_sales"), exact=True).click()
    fill(form(ops, ui("refund.review")), decision="APPROVE", note="Synthetic approval")
    assert submit(ops, ui("refund.review"), f"{refund_path}/review").json()["state"] == "APPROVED"
    bill = request(client, "GET", path, buyer_headers).json()["statement"]
    assert Decimal(bill["verified_refunded"]) == 0
    confirm_button = ops.get_by_role("button", name=ui("refund.verify"), exact=True, include_hidden=True)
    ops.locator("details").filter(has=confirm_button).locator("summary").click()
    confirmation = form(ops, ui("refund.verify"))
    fill(confirmation, external_reference=f"local-refund-{uuid4()}", received_at=local_time(), amount="3.00", currency=order["currency"])
    file(confirmation, "compute-synthetic-refund")
    expect_local_rejection(ops, "refund.verify", "error.refund_mismatch")
    fill(confirmation, amount="2.00")
    assert submit(ops, ui("refund.verify"), f"{refund_path}/confirm").json()["state"] == "PROCESSED"
    button(buyer, ui("order.refresh")).click()
    expect(buyer.get_by_text(ui("payment.status.partial"), exact=True).first).to_be_visible()
    print(f"PASS Chromium Compute {refund['id']}: approved refund still zero, wrong amount blocked before upload, independent proof confirms CNY 2.00")


def check_statement(page, client, order, headers, evidence_dir):
    from tests.aix02_authorization import request

    order_path = f"/orders/{order['id']}"
    with page.expect_download() as download:
        button(page, ui("billing.download")).click()
    path = evidence_dir / f"{order['market']}.csv"
    download.value.save_as(path)
    row, = DictReader(StringIO(path.read_text(encoding="utf-8-sig")))
    detail = request(client, "GET", order_path, headers).json()
    listed = request(client, "GET", "/billing/statements", headers,
                     params={"organization_id": order["buyer_organization_id"]}).json()
    assert row == detail["statement"] == next(x for x in listed if x["order_id"] == order["id"])
    assert row["order_state"] == "COMPLETED" and Decimal(row["verified_paid"]) == Decimal(order["amount"])
    expected_refund = Decimal("2.00") if order["market"] == "COMPUTE" else Decimal(0)
    assert Decimal(row["verified_refunded"]) == expected_refund
    print(f"PASS Chromium {order['market']}: detail, list and browser CSV match {row['currency']} "
          f"{row['verified_paid']} credited and {row['verified_refunded']} refunded")
    return row


def run_browser(base, client, browser_path, output, *, mobile=False):
    from aix.db import engine
    from aix.identity import create_operator
    from tests.aix02_authorization import credentials, login, request
    from tests.aix03_trade import product

    buyer_account, seller_account, ops_account, outsider_account = (credentials() for _ in range(4))
    with Session(engine()) as db:
        create_operator(db, **ops_account)
        db.commit()
    ops_headers = login(client, ops_account)
    seed_headers = []
    for account, name in ((buyer_account, "AIX08 Browser Buyer"), (seller_account, "AIX08 Browser Seller"),
                          (outsider_account, "AIX08 Browser Outside Company")):
        request(client, "POST", "/auth/register", status=201, json=account)
        headers = login(client, account)
        company = request(client, "POST", "/organizations", ops_headers, status=201,
                          json={"name": name, "registration_country": "CN", "owner_email": account["email"]}).json()
        seed_headers.append((headers, company["id"]))
    (buyer_headers, _), (seller_headers, seller_company), (outsider_headers, outsider_company) = seed_headers
    skus = [product(client, seller_company, seller_headers, ops_headers, market) for market in ("TOKEN_API", "COMPUTE")]
    os.environ["AIX_TOKEN_PRODUCT_ID"] = skus[0]["id"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(browser_path), headless=True,
                                            args=["--disable-background-networking", "--no-proxy-server"])
        print(f"Chromium {browser.version}, Playwright, real browser against {base}")
        buyer, seller, ops, outsider = (
            browser.new_page(timezone_id="UTC", accept_downloads=True,
                             **({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
                                if mobile else {}))
            for index in range(4)
        )
        errors = []
        for page in (buyer, seller, ops, outsider):
            page.set_default_timeout(12000)
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
            page.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
            page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            browser_login(buyer, base, buyer_account, "market", mobile=mobile)
            browser_login(seller, base, seller_account, "market", mobile=mobile)
            seller.locator('.workspace a[href="#profile"]').click()
            seller.locator("select[data-workspace]").select_option(seller_company + ":supplier")
            expect(seller.locator(".supplier-shortcuts")).to_be_visible()
            browser_login(ops, base, ops_account, "ops", mobile=mobile)
            browser_login(outsider, base, outsider_account, "market", mobile=mobile)
            if mobile:
                expect(seller.locator('.supplier-shortcuts a[href="#rfqs"]')).to_have_text(ui("nav.incoming_rfqs"))
                seller.screenshot(path=output / "00-supplier-home.png")
            ops.screenshot(path=output / "operations.png")
            results = []
            for index, sku in enumerate(skus):
                if index:
                    view(ops, "ops")
                order = create_order(buyer, seller, ops, sku, output, verify_pause=index == 0, mobile=mobile)
                if mobile:
                    filters = {"rfq_id": order["rfq_id"], "limit": 1}
                    visible = request(client, "GET", "/orders", buyer_headers, params=filters).json()
                    assert [item["id"] for item in visible] == [order["id"]]
                    isolated = request(client, "GET", "/orders", outsider_headers,
                                       params={**filters, "organization_id": outsider_company}).json()
                    assert isolated == []
                    print("PASS mobile RFQ links to its exact order; unrelated buyer finds no matching order")
                if not index:
                    with outsider.expect_response(lambda res: f"/api/v1/orders/{order['id']}?" in res.url) as blocked:
                        view(outsider, f"orders/{order['id']}")
                    assert blocked.value.status == 404
                    expect(outsider).to_have_url(base + ("/mobile/" if mobile else "/") + "#market")
                    expect(outsider.locator("[data-search]")).to_be_visible()
                    print(f"PASS Chromium cross-company order read 404 for {order['id']}")
                verify_credit(buyer, seller, ops, order, output)
                timeout_request = fulfill(buyer, seller, ops, order, output)
                if sku["market"] == "COMPUTE":
                    verify_refund(buyer, ops, client, order, buyer_headers)
                results.append(check_statement(buyer, client, order, buyer_headers, output))
                view(seller, "wallet")
                detail_link = f"#orders/{order['id']}"
                billing_link = seller.locator(f'a[href="{detail_link}"]')
                expect(billing_link).to_be_visible()
                bill = seller.locator("[data-results] article").filter(has=billing_link)
                expect(bill).to_contain_text(ui("common.money", value=order["amount"], currency=order["currency"]))
                if language == "en":
                    check_labels(seller)
                seller.screenshot(path=output / f"{sku['market']}-supplier-bill.png")
                if index:
                    buyer.screenshot(path=output / "05-completed-statement.png")
                view(buyer, f"product/{sku['id']}")
                trust = view_trust(buyer, ui("trust.observed"))
                if timeout_request:
                    title = buyer.get_by_text(ui("trust.metric.token_timeouts"), exact=True)
                    timeout_metric = trust.locator("dl > div").filter(has=title)
                    expect(timeout_metric.locator("dd")).to_contain_text(ui("trust.metric_sample", value=1, count=2))
                    timeout_metric.scroll_into_view_if_needed()
                    buyer.screenshot(path=output / "06-token-trust.png")
                    trace_notification(seller, order, timeout_request, output)
                print(f"PASS Chromium {sku['market']} Trust: no data before trading, observed evidence after trading")
            assert not errors, errors
            return results
        except Exception:
            for name, page in (("buyer", buyer), ("seller", seller), ("ops", ops), ("outsider", outsider)):
                page.screenshot(path=output / f"failure-{name}.png")
            raise
        finally:
            browser.close()


def main():
    global language, labels
    parser = ArgumentParser(description=__doc__)
    for option in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--mobile", action="store_true", help="Use the Figma mobile entry for trading roles")
    parser.add_argument("--language", choices=("zh-CN", "en"), default="zh-CN")
    args = parser.parse_args()
    language = args.language
    labels = catalog(language)
    print(f"UI language {language}")
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Place artifacts outside the release tree on the project drive")
    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    env = {**clean_env(), **PROFILE, "DATABASE_URL": settings["pilot"], "AIX_CLAMD_PORT": str(settings["scanner"])}
    with patch.dict(os.environ, env, clear=True):
        if not 1024 <= int(settings["scanner"]) <= 65535 or int(settings["scanner"]) in {13310, 13311}:
            parser.error("Select a dedicated loopback browser QA scanner")
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        from tests.aix03_trade import mock_provider
        from tests.aix10_stream import local_web

        def synthetic(config, messages, maximum):
            if messages[-1].content == "AIX08 simulate timeout":
                raise httpx.ReadTimeout("Synthetic AIX-08 timeout")
            return mock_provider(config, messages, maximum)

        args.output_dir.mkdir()
        with (patch("aix.token.call_provider", side_effect=synthetic),
              patch("httpx.stream", side_effect=AssertionError("Upstream HTTP blocked in browser QA")),
              local_web() as client):
            client.timeout = 10
            base = str(client.base_url).rstrip("/")
            for entry in ("/", "/source/", "/mobile/"):
                assert client.get(entry).status_code == 200, entry
            results = run_browser(base, client, args.browser, args.output_dir, mobile=args.mobile)
            (args.output_dir / "evidence.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
