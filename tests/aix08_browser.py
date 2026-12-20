"""Exercise the running SVG workbench with Chromium on an isolated PostgreSQL."""

from argparse import ArgumentParser
from csv import DictReader
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
import os
from pathlib import Path
from socket import socket
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session
import uvicorn

from tests.aix07_recovery import PROFILE, ROOT, clean_env
from tests.scratch import verify_scratch


def local_time(hours=0):
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(tzinfo=None).isoformat(timespec="seconds")


def browser_login(page, base, account, target, *, mobile=False):
    entry = "/mobile/" if mobile else "/"
    page.goto(f"{base}{entry}#login")
    page.get_by_label("邮箱").fill(account["email"])
    page.get_by_label("密码").fill(account["password"])
    page.get_by_role("button", name="登录", exact=True).click()
    expect(page).to_have_url(f"{base}{entry}#{target}")
    nav = page.get_by_role("navigation", name="主导航")
    expect(nav.locator('[aria-current="page"]')).to_have_attribute("href", f"#{target}")
    expect(page.locator(".figma-screen" if mobile else ".board")).to_be_visible()
    if target == "market":
        expect(page.locator("[data-search]")).to_be_visible()
        expect(page.locator("[data-products] [role=status]")).to_contain_text("商品")


def button(page, text):
    return page.get_by_role("button", name=text, exact=True)


def view(page, fragment):
    page.evaluate("(fragment) => { location.hash = fragment }", fragment)
    page.wait_for_url(f"**/#{fragment}")


def submit(page, text, route, status=200, method="POST"):
    with page.expect_response(lambda r: r.request.method == method and route in r.url) as response:
        button(page, text).click()
    result = response.value
    assert result.status == status, (text, result.status, result.text())
    return result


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
    trust.locator("summary").click()
    expect(trust.locator("strong")).to_have_text(status)
    expect(trust.get_by_text("最近记录更新", exact=False)).to_be_visible()
    return trust


def create_order(buyer, seller, ops, sku, evidence_dir, *, verify_pause, mobile=False):
    view(buyer, "market")
    market = sku["market"]
    if mobile:
        button(buyer, "GPU" if market == "COMPUTE" else "模型 API").click()
        buyer.locator(".figma-result").filter(has=buyer.get_by_role("heading", name=sku["name"], exact=True)).click()
    else:
        buyer.get_by_label("商品市场").select_option(market)
        button(buyer, "搜索").click()
        buyer.get_by_role("link", name=f"查看详情：{sku['name']}").click()
    view_trust(buyer, "Insufficient Data")
    buyer.get_by_text("发起询价", exact=True).click()
    rfq_form = form(buyer, "提交询价")
    fill(rfq_form, requirements="AIX-08 synthetic browser acceptance")
    if market == "COMPUTE":
        fill(rfq_form, duration_hours="2", starts_at=local_time(3)[:16])
    else:
        fill(rfq_form, quantity="3")
    if verify_pause:
        intake = ops.locator("[data-intake]")
        intake.get_by_text("试点接单 · 已开放", exact=True).click()
        fill(intake.locator("form"), reason="AIX-08 pause smoke")
        submit(ops, "暂停接单", "/admin/intake", method="PATCH")
        try:
            submit(buyer, "提交询价", "/api/v1/rfqs", 409)
            notice = buyer.get_by_role("dialog", name="暂无法发起询价")
            expect(notice).to_contain_text("试点接单已暂停")
            buyer.screenshot(path=evidence_dir / "01-intake-paused.png")
            button(notice, "关闭").click()
            expect(notice).to_have_count(0)
        finally:
            intake.get_by_text("试点接单 · 已暂停", exact=True).click()
            fill(intake.locator("form"), reason="AIX-08 resume smoke")
            submit(ops, "恢复接单", "/admin/intake", method="PATCH")
        print("PASS Chromium: operations pause and resume; buyer sees 409 feedback")
    inquiry = submit(buyer, "提交询价", "/api/v1/rfqs", 201).json()
    view(seller, f"rfqs/{inquiry['id']}")
    quote_form = form(seller, "发送报价")
    fill(quote_form, terms="Synthetic quote for the browser QA")
    price = quote_form.locator("[name=unit_price]")
    original = price.input_value()
    fees = quote_form.locator("[name=tax_and_fees]")
    estimate = quote_form.locator("[data-quote-total]")
    price.fill("1.005")
    fees.fill("0.19")
    subtotal = (Decimal("1.005") * Decimal(str(inquiry["quantity"]))).quantize(Decimal("0.01"), rounding="ROUND_HALF_UP")
    expect(estimate).to_have_text(f"{subtotal + Decimal('0.19'):,.2f} {sku['currency']}")
    price.fill(original)
    fees.fill("0.00")
    expected = estimate.inner_text().split()
    offered = submit(seller, "发送报价", "/quotes", 201).json()
    assert Decimal(expected[0].replace(",", "")) == Decimal(str(offered["amount"]))
    assert expected[1] == offered["snapshot"]["currency"]
    expect(buyer.locator("#notice")).to_contain_text("等待供应商报价")
    button(buyer, "刷新报价").click()
    expect(button(buyer, "确认报价并生成订单")).to_be_visible()
    expect(buyer.locator("#notice")).to_be_hidden()
    order = submit(buyer, "确认报价并生成订单", "/accept").json()
    assert Decimal(str(order["amount"])) == Decimal(str(offered["amount"]))
    order_id = order["id"]
    view(buyer, f"rfqs/{inquiry['id']}")
    link = buyer.get_by_role("link", name="查看订单", exact=True)
    expect(link).to_have_attribute("href", f"#orders/{order_id}")
    link.click()
    if mobile:
        expect(buyer.locator(".figma-order-steps [aria-current=step]")).to_have_text("合同")
    button(ops, "刷新待办").click()
    ops.get_by_role("link", name="归档合同", exact=True).and_(
        ops.locator(f'a[href="#orders/{order_id}"]')
    ).click()
    return order


def verify_credit(buyer, seller, ops, order, evidence_dir):
    order_id, market = order["id"], order["market"]
    fragment = f"orders/{order_id}"
    instructions = "AIX-08 synthetic remittance instruction"
    contract = form(ops, "上传并归档合同")
    fill(contract, version="local-browser-v1", payment_instructions=instructions)
    contract_bytes = file(contract, f"{market}-contract")
    submit(ops, "上传并归档合同", "/contract")
    view(seller, fragment)
    button(buyer, "刷新订单").click()
    expect(button(buyer, "确认合同")).to_be_visible()
    expect(buyer.get_by_text(instructions, exact=True)).to_have_count(0)
    submit(buyer, "确认合同", "/contract/confirm")
    expect(buyer.locator("#notice")).to_have_text("合同已确认")
    expect(buyer.get_by_text("等待供应方确认合同。", exact=False)).to_be_visible()
    expect(buyer.get_by_text(instructions, exact=True)).to_have_count(0)
    submit(seller, "确认合同", "/contract/confirm")
    button(buyer, "刷新订单").click()
    buyer.get_by_text(instructions, exact=True).first.wait_for()
    expect(buyer.locator("#notice")).to_be_hidden()
    with buyer.expect_download() as contract_download:
        button(buyer, "下载当前合同").click()
    assert contract_download.value.path().read_bytes() == contract_bytes

    receipt = form(buyer, "提交付款凭证")
    reference = f"aix08-local-{uuid4()}"
    fill(receipt, channel="local-qa-bank", external_reference=reference)
    receipt_bytes = file(receipt, f"{market}-buyer-receipt")
    submit(buyer, "提交付款凭证", "/payment-receipts", 201)
    view(ops, "ops")
    ops.get_by_role("link", name="处理订单", exact=True).and_(
        ops.locator(f'a[href="#orders/{order_id}"]')
    ).click()
    credit = form(ops, "确认到账")
    fill(credit, channel="local-qa-bank", external_reference=reference, amount=str(Decimal(order["amount"]) + 1),
         currency=order["currency"], credited_at=local_time(), note="Synthetic bank statement checked")
    credit_bytes = file(credit, f"{market}-independent-credit")
    assert receipt_bytes != credit_bytes
    submit(ops, "确认到账", "/review", 422)
    expect(credit.get_by_role("alert")).to_contain_text("与买方回单不一致")
    if market == "TOKEN_API":
        ops.screenshot(path=evidence_dir / "02-credit-mismatch.png")
    fill(credit, amount=order["amount"])
    submit(ops, "确认到账", "/review")
    submit(ops, "开始履约", "/start-fulfillment")
    print(f"PASS Chromium {market} {order_id}: both signatures, original contract download, wrong credit 422, independent credit accepted")


def fulfill(buyer, seller, ops, order, evidence_dir):
    fragment = f"orders/{order['id']}"
    timeout_request = None
    if order["market"] == "TOKEN_API":
        button(buyer, "刷新订单").click()
        call = form(buyer, "调用模型")
        fill(call, prompt="AIX08 simulate timeout")
        first = submit(buyer, "调用模型", "/chat/completions", 504)
        usage_id = first.headers["x-aix-usage-id"]
        timeout_request = first.headers["x-request-id"]
        replay = submit(buyer, "调用模型", "/chat/completions", 409)
        assert replay.headers["x-aix-usage-id"] == usage_id
        button(ops, "刷新订单").click()
        ops.get_by_text(f"对账 · {usage_id[:8].upper()}", exact=True).click()
        fill(form(ops, "登记未收费"), evidence_ref="local-qa:provider-confirmed-no-charge")
        submit(ops, "登记未收费", "/reconciliation")
        button(buyer, "刷新订单").click()
        expect(buyer.get_by_text("未收费", exact=False).first).to_be_visible()
        fill(call, prompt="AIX08 simulate success")
        success = submit(buyer, "调用模型", "/chat/completions").json()
        assert success["usage"]["status"] == "RECORDED"
        expect(call.locator("[data-model-output]")).to_have_text("Synthetic response")
        buyer.screenshot(path=evidence_dir / "03-token-usage.png")
        print(f"PASS Chromium Token: timeout 504, same key 409 and same usage {usage_id}, operations reconcile, next call recorded")
    else:
        provision = form(ops, "登记算力开通")
        fill(provision, instance_reference=f"local-qa-{uuid4()}", opened_at=local_time(), delivery_owner="Synthetic operator")
        file(provision, "compute-opening-evidence")
        submit(ops, "登记算力开通", "/provisioning", 201)
        ops.screenshot(path=evidence_dir / "04-compute-opening.png")
    button(seller, "刷新订单").click()
    delivery = form(seller, "提交交付凭证")
    fill(delivery, summary="Synthetic delivery through the browser")
    file(delivery, f"{order['market']}-delivery")
    submit(seller, "提交交付凭证", "/delivery-evidences")
    button(buyer, "刷新订单").click()
    submit(buyer, "确认验收", "/acceptance")
    view(ops, "ops")
    ops.get_by_role("link", name="完成订单", exact=True).and_(
        ops.locator(f'a[href="#{fragment}"]')
    ).click()
    submit(ops, "完成订单", "/complete")
    button(buyer, "刷新订单").click()
    expect(buyer.locator(".record").get_by_text("已完成", exact=False).first).to_be_visible()
    return timeout_request


def trace_notification(seller, order, request_id, output):
    view(seller, "notifications")
    button(seller, "系统").click()
    reminder = seller.locator("#notice-feed li").filter(has_text="模型用量待复核").filter(
        has=seller.locator(f'a[href="#orders/{order["id"]}"]'),
    )
    reminder.locator("a.notice-trace-link").click()
    trace = seller.locator("[data-notice-trace]")
    expect(trace.get_by_text("请求标识", exact=True)).to_be_visible()
    expect(trace.get_by_text(request_id, exact=True)).to_be_visible()
    expect(trace.locator(f'a[href="#orders/{order["id"]}"]')).to_be_visible()
    seller.screenshot(path=output / "07-notification-trace.png")
    print(f"PASS Chromium notification: scoped timeout event retains request ID {request_id} and original order link")


def verify_refund(buyer, ops, client, order, buyer_headers):
    from tests.aix02_authorization import request

    path = f"/orders/{order['id']}"
    buyer.get_by_text("争议与退款", exact=True).click()
    fill(form(buyer, "申请退款"), amount="2.00", reason="AIX-08 synthetic partial refund")
    refund = submit(buyer, "申请退款", "/refund-requests", 201).json()
    refund_path = f"{path}/refund-requests/{refund['id']}"
    view(ops, "ops")
    ops.get_by_role("link", name="处理订单", exact=True).and_(ops.locator(f'a[href="#{path[1:]}"]')).click()
    ops.get_by_text("争议与退款", exact=True).click()
    fill(form(ops, "审批退款"), decision="APPROVE", note="Synthetic approval")
    assert submit(ops, "审批退款", f"{refund_path}/review").json()["state"] == "APPROVED"
    bill = request(client, "GET", path, buyer_headers).json()["statement"]
    assert Decimal(bill["verified_refunded"]) == 0
    confirm_button = ops.get_by_role("button", name="核验实退", exact=True, include_hidden=True)
    ops.locator("details").filter(has=confirm_button).locator("summary").click()
    confirmation = form(ops, "核验实退")
    fill(confirmation, external_reference=f"local-refund-{uuid4()}", amount="3.00", currency=order["currency"])
    file(confirmation, "compute-synthetic-refund")
    submit(ops, "核验实退", f"{refund_path}/confirm", 422)
    expect(confirmation.get_by_role("alert")).to_contain_text("实际退款金额和币种须与原审批及订单一致")
    fill(confirmation, amount="2.00")
    assert submit(ops, "核验实退", f"{refund_path}/confirm").json()["state"] == "PROCESSED"
    button(buyer, "刷新订单").click()
    expect(buyer.get_by_text("部分退款", exact=True).first).to_be_visible()
    print(f"PASS Chromium Compute {refund['id']}: approved refund still zero, wrong amount 422, independent proof confirms CNY 2.00")


def check_statement(page, client, order, headers, evidence_dir):
    from tests.aix02_authorization import request

    order_path = f"/orders/{order['id']}"
    with page.expect_download() as download:
        button(page, "下载交易账单 CSV").click()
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
                                if mobile and index != 2 else {}))
            for index in range(4)
        )
        errors = []
        for page in (buyer, seller, ops, outsider):
            page.set_default_timeout(8000)
            page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            browser_login(buyer, base, buyer_account, "market", mobile=mobile)
            browser_login(seller, base, seller_account, "market", mobile=mobile)
            seller.get_by_role("navigation", name="主导航").get_by_role("link", name="个人").click()
            seller.get_by_label("工作模式").select_option("supplier")
            seller.get_by_role("navigation", name="主导航").locator('a[href="#supply"]').click()
            browser_login(ops, base, ops_account, "market")
            ops.get_by_role("navigation", name="主导航").get_by_role("link", name="待办", exact=True).click()
            browser_login(outsider, base, outsider_account, "market", mobile=mobile)
            if mobile:
                expect(seller.get_by_role("link", name="处理询价", exact=True)).to_be_visible()
                seller.screenshot(path=output / "00-supplier-home.png")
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
                    expect(outsider.get_by_text("无法访问该订单，请核对当前企业和成员权限。")).to_be_visible()
                    print(f"PASS Chromium cross-company order read 404 for {order['id']}")
                verify_credit(buyer, seller, ops, order, output)
                timeout_request = fulfill(buyer, seller, ops, order, output)
                if sku["market"] == "COMPUTE":
                    verify_refund(buyer, ops, client, order, buyer_headers)
                results.append(check_statement(buyer, client, order, buyer_headers, output))
                if index:
                    buyer.screenshot(path=output / "05-completed-statement.png")
                view(buyer, f"product/{sku['id']}")
                trust = view_trust(buyer, "已有观测记录")
                if timeout_request:
                    timeout_metric = trust.locator("dl > div").filter(has_text="调用超时")
                    expect(timeout_metric.locator("dd")).to_contain_text("1 · 样本 2")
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
    parser = ArgumentParser(description=__doc__)
    for option in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--mobile", action="store_true", help="Use the Figma mobile entry for trading roles")
    args = parser.parse_args()
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Place artifacts outside the release tree on the project drive")
    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    env = {**clean_env(), **PROFILE, "DATABASE_URL": settings["pilot"], "AIX_CLAMD_PORT": str(settings["scanner"])}
    with patch.dict(os.environ, env, clear=True):
        if not 1024 <= int(settings["scanner"]) <= 65535 or int(settings["scanner"]) in {13310, 13311}:
            parser.error("Select a dedicated loopback browser QA scanner")
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        from aix.main import app
        from tests.aix03_trade import mock_provider

        def synthetic(config, messages, maximum):
            if messages[-1].content == "AIX08 simulate timeout":
                raise httpx.ReadTimeout("Synthetic AIX-08 timeout")
            return mock_provider(config, messages, maximum)

        args.output_dir.mkdir()
        with socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="on",
                                               access_log=False, proxy_headers=False))
        thread = Thread(target=server.run, daemon=True)
        with (patch("aix.token.call_provider", side_effect=synthetic),
              patch("httpx.stream", side_effect=AssertionError("Upstream HTTP blocked in browser QA")),
              httpx.Client(base_url=base, trust_env=False, timeout=10) as client):
            thread.start()
            try:
                deadline = monotonic() + 15
                while not server.started and thread.is_alive() and monotonic() < deadline:
                    sleep(0.05)
                assert server.started and client.get("/readyz").status_code == 200
                for entry in ("/", "/source/", "/mobile/"):
                    assert client.get(entry).status_code == 200, entry
                results = run_browser(base, client, args.browser, args.output_dir, mobile=args.mobile)
                (args.output_dir / "evidence.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
            finally:
                server.should_exit = True
                thread.join(10)
                assert not thread.is_alive(), "Browser QA server did not stop"


if __name__ == "__main__":
    main()
