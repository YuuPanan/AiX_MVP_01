"""Verify mobile renewals and procurement in Chrome against isolated PostgreSQL."""

from argparse import ArgumentParser
from csv import DictReader
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.aix07_recovery import PROFILE, ROOT, clean_env
from tests.aix08_browser import browser_login, button, form, submit, view
from tests.scratch import scratch_url, verify_scratch


def seed(client, operator, owner_account, reader_account):
    from tests.aix02_authorization import create_company, login, request, upload
    from tests.aix02_permissions import invite
    from tests.aix03_trade import product
    from tests.aix06_after_sales import confirmation, delivery, open_gpu, paid_compute, refund_confirmation, refund_request, review
    from tests.aix09_reorder import finish_order, seed_token

    request(client, "POST", "/auth/register", status=201, json=owner_account)
    owner = login(client, owner_account)
    company, alternate = [request(client, "POST", "/organizations", operator, status=201, json={
        "name": label, "registration_country": "CN", "owner_email": owner_account["email"],
    }).json()["id"] for label in ("移动验收采购企业", "移动验收空白企业")]
    reader_user = request(client, "POST", "/auth/register", status=201, json=reader_account).json()
    reader = login(client, reader_account)
    invite(client, owner, company, reader_user, reader, "BUYER")
    seller_company, seller = create_company(client, operator, "移动验收供应商")
    text_sku = product(client, seller_company, seller, operator, "TOKEN_API")
    gpu_sku = product(client, seller_company, seller, operator, "COMPUTE")
    token = seed_token(client, text_sku, company, seller_company, owner, seller, operator)
    start = (datetime.now(UTC) + timedelta(hours=3)).replace(second=0, microsecond=0)
    compute = paid_compute(client, gpu_sku["id"], company, owner, seller, operator, start)
    compute_path = f"/orders/{compute['id']}"
    _, handover = open_gpu(client, compute, owner, seller, operator)
    delivery(client, compute_path, seller, handover)
    compute = finish_order(client, compute_path, owner, operator)
    refund = refund_request(client, compute, owner, "3.25")
    review(client, refund, operator)
    receipt = upload(client, compute_path, "REFUND", operator)
    refund_confirmation(client, refund, operator, confirmation(str(uuid4()), receipt, "3.25", "CNY"))
    return company, alternate, owner, reader, seller, (token, compute)


def switch_company(page, company, name):
    page.locator('.workspace a[href="#profile"]').click()
    expect(page).to_have_url(re.compile(r"/mobile/#profile$"))
    selector = page.locator("select[data-workspace]")
    expect(selector.locator(f'option[value="{company}:buyer"]')).to_contain_text(name)
    selector.select_option(company + ":buyer")
    expect(page).to_have_url(re.compile(r"/mobile/#market$"))
    expect(page.locator("[data-search]")).to_be_visible()


def verify_rejected_renewal(page, message):
    notice = page.get_by_role("dialog", name="暂无法续单")
    expect(notice).to_contain_text(message)
    button(notice, "关闭").click()
    expect(notice).to_have_count(0)


def verify_renewals(page, client, owner, seller, orders, output):
    from aix.catalog import SupplierEvidence
    from aix.db import engine
    from aix.procurement import Order, RFQ
    from tests.aix02_authorization import request
    from tests.aix09_reorder import quote_renewal

    renewed = []
    for source in orders:
        order_id = source["id"]
        path = f"/orders/{order_id}"
        original = request(client, "GET", path, owner).json()
        view(page, path[1:])
        action = "按原规格续单"
        expect(button(page, action)).to_be_visible()
        schedule = source["snapshot"].get("compute_schedule")
        if schedule:
            start = datetime.fromisoformat(schedule["starts_at"])
            tz = timezone(timedelta(hours=8))
            date_input = form(page, action).locator('[name="starts_at"]')
            expect(date_input).to_have_attribute("required", "")
            expect(page.get_by_text("Asia/Shanghai", exact=False).first).to_be_visible()
            for when, message in ((start, "没有足够的已核验算力"),
                                  (start + timedelta(days=3), "授权未覆盖整个服务时段")):
                date_input.fill(when.astimezone(tz).isoformat(timespec="minutes")[:16])
                submit(page, action, path + "/reorder", 409)
                verify_rejected_renewal(page, message)
            fresh = start + timedelta(hours=6)
            local = fresh.astimezone(tz)
            date_input.fill(local.isoformat(timespec="minutes")[:16])
            expect(page.locator("[data-renewal-window]")).to_contain_text(re.compile(rf"\b0?{local.hour}:{local.minute:02}\b"))
            page.locator("[data-renewal-window]").scroll_into_view_if_needed()
            page.screenshot(path=output / "compute-renewal-window.png")
        response = submit(page, action, path + "/reorder", 201)
        inquiry = response.json()
        assert inquiry["state"] == "SUBMITTED" and inquiry["id"] != source["rfq_id"]
        assert Decimal(inquiry["quantity"]) == Decimal(source["snapshot"]["quantity"])
        assert inquiry["requirements"] == source["snapshot"]["requirements"]
        if schedule:
            assert response.request.post_data_json["starts_at"] == fresh.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            new_schedule = inquiry["compute_schedule"]
            assert datetime.fromisoformat(new_schedule["starts_at"]) == fresh
            assert datetime.fromisoformat(new_schedule["ends_at"]) == fresh + timedelta(hours=schedule["duration_hours"])
            assert new_schedule["gpu_count"] == schedule["gpu_count"]
        else:
            assert set(response.request.post_data_json) == {"organization_id"}
            assert inquiry["compute_schedule"] is None
        expect(page).to_have_url(re.compile(rf"/mobile/#rfqs/{inquiry['id']}$"))
        expect(page.get_by_text("暂未收到供应商报价。", exact=True)).to_be_visible()
        with Session(engine()) as db:
            assert db.get(RFQ, inquiry["id"]).reorder_of_order_id == order_id
            assert db.scalar(select(Order.id).where(Order.rfq_id == inquiry["id"])) is None
        assert request(client, "GET", f"/rfqs/{inquiry['id']}/quotes", owner).json() == []
        quote = quote_renewal(client, inquiry, seller)
        assert Decimal(quote["snapshot"]["unit_price"]) != Decimal(source["snapshot"]["unit_price"])
        view(page, "rfqs")
        page.locator(f'a[href="#rfqs/{inquiry["id"]}"]').click()
        expect(button(page, "确认报价并生成订单")).to_be_visible()
        if not schedule:
            with Session(engine()) as db, db.begin():
                evidence = db.get(SupplierEvidence, source["snapshot"]["publication_evidence_id"])
                evidence.valid_until = datetime.now(UTC) - timedelta(seconds=1)
            view(page, path[1:])
            submit(page, action, path + "/reorder", 404)
            verify_rejected_renewal(page, "商品当前不可交易")
        assert request(client, "GET", path, owner).json() == original
        renewed.append({"market": source["market"], "original_order": order_id, "new_rfq": inquiry["id"],
                        "window": inquiry["compute_schedule"]})
        print(f"PASS Mobile {source['market']}: {order_id} → fresh RFQ {inquiry['id']}, original unchanged, fresh quote, "
              + (f"overlap and uncovered window rejected, new UTC start {fresh.isoformat()}" if schedule
                 else "expired authorization rejected"))
    return renewed


def verify_procurement(page, browser, base, client, company, alternate, owner, reader, reader_account, orders, output):
    from tests.aix02_authorization import request

    booked = datetime.fromisoformat(orders[0]["created_at"]).astimezone(UTC)
    month = booked.strftime("%Y-%m")
    next_month = (booked.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    page.clock.set_fixed_time(next_month - timedelta(hours=4))
    view(page, "wallet")
    panel = page.locator("[data-procurement]")
    path = f"/organizations/{company}/procurement"
    with page.expect_response(lambda r: f"/api/v1{path}?" in r.url) as loaded:
        panel.locator("summary").click()
    report = loaded.value.json()
    assert loaded.value.status == 200 and report["month"] == month
    expect(panel.get_by_label("下单月份（UTC）")).to_have_value(month)
    currencies = {row["currency"]: row for row in report["currencies"]}
    assert set(currencies) == {"CNY", "USD"}
    assert [(currencies[code]["verified_paid"], currencies[code]["verified_refunded"], currencies[code]["net_spent"])
            for code in ("USD", "CNY")] == [("15.00", "0.00", "15.00"), ("10.00", "3.25", "6.75")]
    for title in ("移动验收供应商 · USD", "移动验收供应商 · CNY", "历史成交价"):
        expect(panel.get_by_role("heading", name=title, exact=True)).to_be_visible()
    cny = panel.locator(".record").filter(has=page.get_by_role("heading", name="CNY", exact=True))
    expect(cny.locator('dt:text-is("净支出") + dd')).to_have_text("6.75 CNY")
    with page.expect_download() as pending:
        button(page, "下载月度采购明细 CSV").click()
    csv_path = output / f"mobile-procurement-{month}.csv"
    assert pending.value.suggested_filename == f"aix-procurement-{month}.csv"
    pending.value.save_as(csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        exported = {row["order_id"]: row for row in DictReader(stream)}
    assert set(exported) == {order["id"] for order in orders}
    for row in report["history"]:
        assert all(exported[row["order_id"]][field] == row[field] for field in
                   ("currency", "unit_price", "amount", "verified_paid", "verified_refunded"))
    print(f"PASS Mobile procurement: UTC month {month} at Shanghai month boundary, original USD/CNY, refund net, matching CSV")

    panel.get_by_label("预算币种").select_option("CNY")
    panel.get_by_label("预算金额").fill("20.00")
    submit(page, "保存采购预算", path + "/budgets", method="PATCH")
    expect(cny.locator('dt:text-is("预算") + dd')).to_have_text("20.00 CNY")
    expect(cny.locator('dt:text-is("剩余预算") + dd')).to_have_text("13.25 CNY")
    cny.scroll_into_view_if_needed()
    page.screenshot(path=output / "mobile-procurement.png")
    reader_context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        reader_context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        reader_page = reader_context.new_page()
        browser_login(reader_page, base, reader_account, "market", mobile=True)
        view(reader_page, "wallet")
        reader_panel = reader_page.locator("[data-procurement]")
        reader_panel.locator("summary").click()
        expect(reader_panel.get_by_role("heading", name="历史成交价")).to_be_visible()
        expect(button(reader_page, "保存采购预算")).to_have_count(0)
        request(client, "PATCH", path + "/budgets", reader, status=403,
                json={"month": month, "currency": "CNY", "amount": "999.00"})
    finally:
        reader_context.close()
    print("PASS Mobile budget: owner updated CNY budget and saw net balance 13.25; BUYER sees history and API write returns 403")

    switch_company(page, alternate, "移动验收空白企业")
    view(page, "wallet")
    panel.locator("summary").click()
    expect(panel.get_by_text("本月暂无订单或预算。", exact=True)).to_be_visible()
    expect(panel.get_by_text("移动验收供应商", exact=False)).to_have_count(0)
    expect(panel.locator('a[href^="#orders/"]')).to_have_count(0)
    gpu = orders[1]["id"]
    with page.expect_response(lambda r: f"/api/v1/orders/{gpu}?" in r.url) as blocked:
        view(page, f"orders/{gpu}")
    assert blocked.value.status == 404
    expect(page).to_have_url(base + "/mobile/#market")
    expect(page.locator("[data-search]")).to_be_visible()
    request(client, "POST", f"/orders/{gpu}/reorder", owner, status=404,
            json={"organization_id": alternate, "starts_at": (datetime.now(UTC) + timedelta(hours=8)).isoformat()})
    print(f"PASS Mobile enterprise switch: alternate organization has no prior report rows and old order/renewal {gpu} return 404")
    return {"month": month, "orders": list(exported), "verified_usd": "15.00", "net_cny": "6.75", "budget_cny": "20.00"}


def run(browser_path, output):
    from aix.db import engine
    from aix.identity import create_operator
    from tests.aix02_authorization import credentials, login
    from tests.aix03_trade import mock_provider
    from tests.aix10_stream import local_web

    operator_account, owner_account, reader_account = [credentials() for _ in range(3)]
    with Session(engine()) as db, db.begin():
        create_operator(db, **operator_account)
    original = httpx.HTTPTransport.handle_request

    def local_only(transport, request):
        assert request.url.host == "127.0.0.1", "External HTTP is disabled"
        return original(transport, request)

    with (patch.object(httpx.HTTPTransport, "handle_request", local_only),
          patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=AssertionError("External HTTP is disabled")),
          patch("aix.token.call_provider", side_effect=mock_provider), local_web() as client, sync_playwright() as playwright):
        base = str(client.base_url).rstrip("/")
        company, alternate, owner, reader, seller, orders = seed(client, login(client, operator_account), owner_account, reader_account)
        browser = playwright.chromium.launch(executable_path=str(browser_path), args=["--disable-background-networking"])
        try:
            context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                          timezone_id="Asia/Shanghai", accept_downloads=True)
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            browser_login(page, base, owner_account, "market", mobile=True)
            switch_company(page, company, "移动验收采购企业")
            renewal = verify_renewals(page, client, owner, seller, orders, output)
            procurement = verify_procurement(page, browser, base, client, company, alternate, owner, reader, reader_account, orders, output)
            assert not errors, errors
            (output / "evidence.json").write_text(json.dumps({"chrome": browser.version, "renewals": renewal,
                                                             "procurement": procurement}, indent=2) + "\n", encoding="utf-8")
        finally:
            browser.close()
    print("AIX mobile renewal and purchasing: 5 passed, 0 failed, 0 skipped")


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Place artifacts outside the release tree on the project drive")
    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    if settings["scanner"] != 13340:
        parser.error("Use the isolated mobile QA scanner on 13340")
    env = {**clean_env(), **PROFILE, "DATABASE_URL": settings["pilot"], "AIX_CLAMD_PORT": str(settings["scanner"])}
    with patch.dict(os.environ, env, clear=True):
        if scratch_url("DATABASE_URL", "aix", "aix_regression").port != 56141:
            parser.error("Use the isolated mobile QA PostgreSQL on 56141")
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        args.output_dir.mkdir()
        run(args.browser, args.output_dir)


if __name__ == "__main__":
    main()
