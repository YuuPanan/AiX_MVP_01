"""Verify desktop and mobile workspace isolation against a loopback-only QA instance."""

from argparse import ArgumentParser
from csv import DictReader
from io import StringIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from tests.aix02_permissions import credentials, invite, login, order, product, register, request
from tests.aix03_trade import mock_provider, product as token_product
from tests.aix07_recovery import PROFILE, ROOT, clean_env, read_target
from tests.aix09_reorder import seed_token
from tests.aix10_stream import local_web
from tests.aix_product_covers import picture
from tests.aix_supplier_dashboard import seed as seed_equipment
from tests.aix_workspaces import company
from tests.scratch import verify_scratch


HOME = {"buyer": "market", "supplier": "supply"}
MENU = {
    "buyer": {"market": "市场", "market/suppliers": "供应商", "market/solutions": "解决方案", "rfqs": "采购询价", "orders": "采购订单", "wallet": "采购账单"},
    "supplier": {"supply": "工作台", "rfqs": "询价报价", "orders": "订单履约", "wallet": "供应账单"},
}
NAV = 'nav[aria-label="主导航"] > a'


def seed(client):
    run = uuid4().hex[:10]
    admin = credentials("ops", run)
    with Session(engine()) as db, db.begin():
        create_operator(db, **admin)
    op = login(client, admin)
    a, owner = company(client, op, "A", run)
    b, vendor = company(client, op, "B", run)
    c, outsider = company(client, op, "C", run)
    accounts = {label: credentials(label, run) for label in ("buyer", "supplier", "dual")}
    members = {key: request(client, "POST", "/auth/register", status=201, json=account)
               for key, account in accounts.items()}
    auth = {key: login(client, account) for key, account in accounts.items()}
    for key in ("buyer", "dual"):
        invite(client, owner, a, members[key], auth[key], "BUYER")
    for key in ("supplier", "dual"):
        invite(client, vendor, b, members[key], auth[key], "SUPPLIER")
    buyer, seller = auth["buyer"], auth["supplier"]
    sku = token_product(client, b, seller, op, "TOKEN_API")
    cover = f"/suppliers/{sku['supplier_id']}/products/{sku['id']}/cover"
    request(client, "POST", cover, {**seller, "Content-Type": "image/png", "X-Filename": "qa.png"},
            content=picture(), status=204)
    request(client, "GET", cover, buyer, status=404)

    # Each side also has a distinct order that the opposite workspace must never see.
    member, other_seller = register(client, "other-supplier", run)
    invite(client, outsider, c, member, other_seller, "SUPPLIER")
    other_sku = product(client, other_seller, c, op, run)
    extra = {"buyer": order(client, buyer, a, other_seller, other_sku),
             "supplier": order(client, outsider, c, seller, sku["id"])}
    trade = seed_token(client, sku, a, b, buyer, seller, op)
    path = "/orders/" + trade["id"]
    assert trade["state"] == "COMPLETED" and trade["amount"] == "15.00"
    timeline = request(client, "GET", path + "/timeline", op)
    actors = {event["action"]: event["actor_id"] for event in timeline}
    assert actors["order.delivered"] == members["supplier"]["id"]
    assert actors["delivery.accepted"] == members["buyer"]["id"]
    files = request(client, "GET", path + "/attachments", buyer)
    proof, = [item["id"] for item in files if item["kind"] == "PAYMENT"]
    print(f"PASS synthetic API trade {trade['rfq_id']} → {trade['id']} completed, supplier delivery and buyer acceptance")
    return SimpleNamespace(accounts=accounts, org={"buyer": a, "supplier": b}, vendor=vendor, extra=extra,
                           dual=members["dual"]["id"], sku=sku["id"], trade=trade, proof=proof)


def check_api(client, auth, data, mode):
    buying = mode == "buyer"
    opposite = "supplier" if buying else "buyer"
    other = data.extra[opposite]
    path = "/orders/" + data.trade["id"]
    forbidden = "supplier-notifications" if buying else "procurement"
    request(client, "GET", f"/organizations/{data.org[mode]}/{forbidden}", auth, status=403)
    request(client, "GET", "/admin/suppliers", auth, status=403)
    for url in ("/orders/" + other["id"], f"/rfqs/{other['rfq_id']}/messages",
                "/billing/statements?organization_id=" + data.org[opposite]):
        request(client, "GET", url, auth, status=404)
    request(client, "POST", path + "/contract/confirm", auth, status=404,
            json={"organization_id": data.org[opposite]})
    summary = request(client, "GET", path, auth)
    assert bool(summary["contract"]["payment_instructions"]) == buying
    assert bool(summary["payment"]["external_reference"]) == buying
    usage, = request(client, "GET", "/usage/records?order_id=" + data.trade["id"], auth)
    assert bool(usage["idempotency_key"]) == buying
    if not buying:
        assert not usage["provider_request_id"] and not usage["reconciliation_reference"]
        events = request(client, "GET", path + "/timeline", auth)
        assert all(event["details"] is None for event in events if event["action"].startswith("payment."))
    private = path + "/attachments/" + data.proof
    request(client, "GET", private, auth, status=200 if buying else 404)
    request(client, "GET", path + "/payment-receipts", auth, status=200 if buying else 404)
    expected = {data.trade["id"], data.extra[mode]["id"]}
    assert {row["id"] for row in request(client, "GET", "/orders", auth)} == expected
    bills = {row["order_id"]: row for row in request(client, "GET", "/billing/statements", auth)}
    assert set(bills) == expected
    csv, = DictReader(StringIO(request(client, "GET", path + "/statement.csv", auth).text))
    assert csv == bills[data.trade["id"]] == summary["statement"]
    assert (csv["verified_paid"], csv["currency"], csv["order_state"]) == ("15.00", "USD", "COMPLETED")


def menu_for(page, mode):
    if mode == "supplier" and "/mobile/" in page.url:
        return {"supply": "首页", "monitor": "监控", "notifications": "通知", "messages": "消息", "profile": "个人"}
    return MENU[mode]


def home(page, mode):
    page.wait_for_url("**/#" + HOME[mode])
    expect(page.locator("body")).to_have_attribute("data-mode", mode)
    expected = menu_for(page, mode)
    expect(page.locator(NAV)).to_have_text(list(expected.values()))
    expect(page.locator(NAV + "[aria-current=page]")).to_have_attribute("href", "#" + HOME[mode])
    assert page.locator(NAV).evaluate_all("links => links.map(a => a.hash.slice(1))") == list(expected)
    if mode == "buyer":
        expect(page.locator("[data-search]")).to_be_visible()


def check_wordmark(mark):
    expect(mark).to_have_text("AIX")
    expect(mark).to_have_css("white-space", "nowrap")
    expect(mark.locator("span")).to_have_text("X")
    expect(mark.locator("span")).to_have_css("color", "rgb(255, 100, 26)")
    assert mark.evaluate("el => getComputedStyle(el, '::before').content") == "none"


def sign_in(page, entry, account, mode, code=None):
    page.goto(entry + ("#register" if code else "#login"))
    check_wordmark(page.locator(".auth-cover .wordmark"))
    if code:
        page.get_by_text("使用已有账号接受邀请", exact=True).click()
    form = page.locator('form[data-auth="accept-invitation"]' if code else 'form[data-auth="login"]')
    for field, value in account.items():
        form.locator(f"input[name={field}]").fill(value)
    submit = form.locator('button[type="submit"]')
    if code:
        submit.click()
        expect(form.get_by_role("alert")).to_have_text("请输入邀请码。")
        form.locator("[name=invitation_code]").fill(code)
    with page.expect_response("**/api/v1/auth/login") as login_response:
        submit.click()
    home(page, mode)
    check_wordmark(page.locator(".workspace .wordmark"))
    return {"Authorization": "Bearer " + login_response.value.json()["access_token"]}


def profile(page):
    page.locator('.workspace a[href="#profile"]').click()
    expect(page.locator("[data-logout]")).to_be_visible()
    return page.locator("select[data-workspace]")


def sign_out(page):
    profile(page)
    page.locator("[data-logout]").click()
    expect(page.locator("form[data-auth=login]")).to_be_visible()


def check_detail(page, buying):
    expect(page.locator(".order-summary")).to_contain_text("已完成")
    expect(page.locator(".purchase-amount")).to_contain_text("15.00 USD")
    for text in ("Synthetic test ledger only", "local-payment.pdf"):
        expect(page.get_by_text(text, exact=False)).to_have_count(int(buying))


def expect_supplier_destination(page, desktop, mobile=None):
    current = page.locator(NAV + "[aria-current=page]")
    if "/mobile/" in page.url:
        expect(page.locator(NAV)).to_have_text(list(menu_for(page, "supplier").values()))
        if mobile is None:
            # A secondary screen must not highlight the dashboard or a different destination.
            expect(current).to_have_count(0)
            return
        desktop = mobile
    expect(current).to_have_attribute("href", "#" + desktop)


def check_supplier_navigation(page, output):
    page.locator('.supplier-shortcuts a[href="#supply/products"]').click()
    expect(page.locator('[aria-label="供应档案"]')).to_be_visible()
    expect(page.locator('.catalog-link canvas').first).to_be_visible()
    expect_supplier_destination(page, "supply")
    for parent, child in (("rfqs", "quotes"), ("orders", "monitor")):
        mobile = "/mobile/" in page.url
        if mobile:
            page.locator(f'{NAV}[href="#supply"]').click()
            page.locator(f'.supplier-shortcuts a[href="#{parent}"]').click()
        else:
            page.locator(f'{NAV}[href="#{parent}"]').click()
        tabs = page.locator(".supplier-views")
        expect(tabs.locator("a[aria-current=page]")).to_have_attribute("href", "#" + parent)
        expect_supplier_destination(page, parent)
        tabs.locator(f'a[href="#{child}"]').click()
        expect(tabs.locator("a[aria-current=page]")).to_have_attribute("href", "#" + child)
        expect_supplier_destination(page, parent, "monitor" if child == "monitor" else None)
        page.reload()
        expect(tabs.locator("a[aria-current=page]")).to_have_attribute("href", "#" + child)
        expect_supplier_destination(page, parent, "monitor" if child == "monitor" else None)
        expect(page.locator("[data-inquiries]" if child == "quotes" else "[data-list]")).to_be_visible()
        page.screenshot(path=output / f"supplier-{child}.png")
        page.go_back()
        expect(tabs.locator("a[aria-current=page]")).to_have_attribute("href", "#" + parent)
    page.locator(f'{NAV}[href="#supply"]').click()
    home(page, "supplier")
    print(f"PASS {output.name} supplier navigation, shortcuts, grouped lists, reload and back")


def check_exclusive(page, entry, client, data, mode, output):
    auth = sign_in(page, entry, data.accounts[mode], mode)
    buying = mode == "buyer"
    if not buying:
        expect(page.locator("[data-active-orders]")).to_have_text("1")
        expect(page.locator(".fleet-empty")).to_contain_text("没有登记 GPU")
        expect(page.locator(".fleet-inventory .rental-link")).to_have_count(2)
        expect(page.locator(".gpu-ring")).to_have_count(0)
        expect(page.locator(".supplier-shortcuts a")).to_have_text(
            ["收到的询价", "供应订单", "商品与资质", "经营分析"])
        expect(page.locator(".dashboard-links a")).to_have_text(["报价", "履约", "供应账单"])
    if buying:
        page.locator("a[data-market=TOKEN_API]").click()
        card = page.locator("[data-products] [data-product-item]").filter(has=page.locator(f'a[href="#product/{data.sku}"]'))
        expect(card.locator("img.cover-image")).to_be_visible()
        expect(card.locator(".result-vendor strong")).to_have_css("font-size", "20px")
        expect(card.locator(".catalog-amount")).to_have_css("font-size", "22px")
    page.screenshot(path=output / f"{mode}-home.png")
    if not buying:
        check_supplier_navigation(page, output)
    else:
        expect(page.locator(".supplier-views")).to_have_count(0)
    check_api(client, auth, data, mode)
    wrong = ("supply", "supply/products", "quotes", "monitor", "notifications") if buying else (
        "market", "product/" + data.sku, f"product/{data.sku}/quote")
    for route in (*wrong, "ops"):
        expect(profile(page)).to_have_count(0)
        page.goto(entry + "#" + route)
        home(page, mode)
    # Simulate opening a stale bookmark in the same signed-in tab from a fresh document.
    page.goto("about:blank")
    page.goto(entry + "#" + wrong[1])
    home(page, mode)
    for route in ("rfqs", "messages"):
        page.goto(entry + "#" + route)
        links = page.locator(f'[data-inquiries] a:not(.inbox-system)[href^="#{route}/"]')
        if buying and route == "rfqs":
            rows = page.locator("[data-inquiry]")
            expect(rows).to_have_count(2)
            for item in (data.trade, data.extra[mode]):
                page.locator(f'[data-inquiry="{item["rfq_id"]}"]').click()
                expect(links).to_have_count(1)
                expect(links).to_have_attribute("href", "#rfqs/" + item["rfq_id"])
            continue
        expect(links).to_have_count(2)
        assert {a.get_attribute("href") for a in links.all()} == {
            f"#{route}/{item['rfq_id']}" for item in (data.trade, data.extra[mode])}
    if not buying:
        page.goto(entry + "#quotes")
        page.locator("[data-state-filter] select").select_option("ACCEPTED")
        page.locator("[data-state-filter] button").click()
        expect(page.locator(f'a[href="#quotes/{data.trade["rfq_id"]}"]')).to_be_visible()
        page.locator(f'a[href="#quotes/{data.trade["rfq_id"]}"]').click()
        expect(page.locator("[data-refresh-quotes]")).to_be_visible()
        expect_supplier_destination(page, "rfqs")
        expect(page.locator(".supplier-views")).to_have_count(0)
        page.goto(entry + "#monitor")
        progress = page.locator('[data-list] a[href^="#monitor/"]')
        expect(progress).to_have_count(2)
        assert {a.get_attribute("href") for a in progress.all()} == {
            "#monitor/" + item["id"] for item in (data.trade, data.extra["supplier"])}
        progress.first.click()
        expect(page.get_by_label("返回履约监控列表")).to_be_visible()
        expect(page.locator(NAV + "[aria-current=page]")).to_have_attribute("href", "#monitor" if entry.endswith("/mobile/") else "#orders")
        expect(page.locator(".supplier-views")).to_have_count(0)
        page.goto(entry + "#notifications")
        events = page.locator(".notice-event")
        expect(events.first).to_be_visible()
        allowed = {item[field] for item in (data.trade, data.extra["supplier"]) for field in ("id", "rfq_id")}
        assert all(link.get_attribute("href").split("/")[-1] in allowed for link in events.all())
    other = data.extra["supplier" if buying else "buyer"]["id"]
    with page.expect_response(f"**/api/v1/orders/{other}*") as denied:
        page.goto(entry + "#orders/" + other)
    assert denied.value.status == 404
    home(page, mode)
    for route in ("orders", "wallet"):
        page.goto(entry + "#" + route)
        if route == "wallet":
            expect(page.locator("[data-page-count]")).to_have_text("2")
            expect(page.locator("[data-procurement]")).to_have_count(int(buying))
        results = page.locator("[data-results]")
        if buying and route == "orders":
            cards = results.locator(".purchase-card")
            expect(cards).to_have_count(2)
            for order, action in ((data.trade, "bill"), (data.extra[mode], "overview")):
                card = results.locator(f'.purchase-card[data-order-id="{order["id"]}"]')
                link = "#orders/" + order["id"]
                expect(card).to_have_attribute("data-stage", order["state"])
                expect(card.locator("h2 a")).to_have_attribute("href", link)
                expect(card.locator(":scope > a")).to_have_attribute("href", f"{link}/{action}")
            expect(cards.locator('a[href^="#orders/"]')).to_have_count(4)
            expect(results).to_contain_text("15.00 USD")
        else:
            links = results.locator('a[href^="#orders/"]:not([href$="/bill"],[href$="/manage"])')
            expect(links).to_have_count(2)
            assert {a.get_attribute("href") for a in links.all()} == {
                "#orders/" + data.trade["id"], "#orders/" + data.extra[mode]["id"]}
            expect(results).to_contain_text("15.00 USD")
        expect(results).to_contain_text("已完成")
        page.screenshot(path=output / f"{mode}-{route}.png")
    results.locator(f'a[href="#orders/{data.trade["id"]}"]').click()
    check_detail(page, buying)
    sign_out(page)
    print(f"PASS {output.name} {mode}: menu, wrong links, API, cross-org order, receipt privacy, order and bill")


def check_dual(page, entry, client, data, output):
    account = data.accounts["dual"]
    auth = sign_in(page, entry, account, "buyer")
    path = "/orders/" + data.trade["id"]
    page.goto(entry + "#" + path[1:])
    check_detail(page, True)
    switch = profile(page)
    expect(switch.locator("option")).to_have_count(2)
    page.screenshot(path=output / "dual-switch.png")
    switch.select_option(data.org["supplier"] + ":supplier")
    home(page, "supplier")
    check_api(client, auth, data, "supplier")
    page.go_back()
    if page.url.endswith("#profile"):
        page.go_back()
    check_detail(page, False)
    page.reload()
    check_detail(page, False)
    sign_out(page)
    auth = sign_in(page, entry, account, "supplier")
    page.goto(entry + "#orders")
    seller_order = data.extra["supplier"]["id"]
    expect(page.locator(f'a[href="#orders/{seller_order}"]')).to_be_visible()
    org = "/organizations/" + data.org["supplier"]
    # An already open selector may still offer the identity that is about to be revoked.
    second = page.context.new_page()
    sign_in(second, entry, account, "supplier")
    profile(second).select_option(data.org["buyer"] + ":buyer")
    home(second, "buyer")
    stale = profile(second)
    expect(stale.locator("option")).to_have_count(2)
    request(client, "DELETE", org + "/members/" + data.dual, data.vendor, status=204)
    request(client, "GET", org + "/supplier-overview", auth, status=404)
    request(client, "GET", path, auth, status=404)
    request(client, "POST", f"/rfqs/{data.trade['rfq_id']}/messages", auth, status=404, json={"body": "revoked"})
    with second.expect_response("**/api/v1/auth/workspace") as refused:
        stale.select_option(data.org["supplier"] + ":supplier")
    assert refused.value.status == 403
    home(second, "buyer")
    expect(profile(second)).to_have_count(0)
    sign_out(second)
    second.close()
    page.goto(entry + "#monitor")
    home(page, "buyer")
    expect(page.locator(".supplier-dashboard")).to_have_count(0)
    expect(page.locator(f'a[href="#orders/{seller_order}"]')).to_have_count(0)
    check_api(client, auth, data, "buyer")
    sign_out(page)
    invitation = request(client, "POST", org + "/invitations", data.vendor, status=201,
                         json={"email": account["email"], "role": "SUPPLIER"})
    auth = sign_in(page, entry, account, "supplier", invitation["invitation_code"])
    check_api(client, auth, data, "supplier")
    profile(page).select_option(data.org["buyer"] + ":buyer")
    home(page, "buyer")
    check_api(client, auth, data, "buyer")
    sign_out(page)
    print(f"PASS {output.name} dual: switch, back, reload, re-login, revocation, invitation, switch back")


def check_registration(page, entry, client, data, output):
    run = uuid4().hex[:10]
    for intent in ("buyer", "supplier", "join"):
        page.goto(entry + "#register")
        expect(page.locator(".auth-choices a")).to_have_count(3)
        if intent == "buyer":
            page.screenshot(path=output / "register.png")
        page.locator(f'a[href="#register/{intent}"]').click()
        form = page.locator('[data-auth="register"]')
        expect(form.locator("[name=invitation_code]")).to_have_count(int(intent == "join"))
        expect(form.locator("[name=email]")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=output / f"register-{intent}.png")
        account = credentials("signup-" + intent, run)
        for field, value in account.items():
            form.locator(f"input[name={field}]").fill(value)
        submit = form.locator("button[type=submit]")
        if intent == "join":
            invite = request(client, "POST", f"/organizations/{data.org['supplier']}/invitations", data.vendor,
                             status=201, json={"email": account["email"], "role": "SUPPLIER"})
            submit.click()
            expect(form.get_by_role("alert")).to_have_text("请输入邀请码。")
            form.locator("[name=invitation_code]").fill("0" * 43)
            submit.click()
            expect(form.get_by_role("alert")).to_contain_text("邀请码无效")
            form.locator("[name=invitation_code]").fill(invite["invitation_code"])
        with page.expect_response("**/api/v1/auth/register") as registration:
            submit.click()
        assert registration.value.status == 201
        mode = "buyer" if intent == "buyer" else "supplier"
        page.wait_for_url("**/#" + HOME[mode])
        expect(page.locator(NAV)).to_have_text(list(menu_for(page, mode).values()))
        if intent == "join":
            home(page, "supplier")
            expect(page.locator("[data-active-orders]")).to_have_text("1")
            expect(profile(page)).to_have_count(0)
            expect(page.locator("[data-enable-purchasing]")).to_have_count(0)
        elif intent == "supplier":
            expect(page.get_by_text("登记供应档案", exact=True)).to_be_visible()
            expect(page.locator("[data-active-orders]")).to_have_text("0")
            page.screenshot(path=output / "new-supplier.png")
            page.goto(entry + "#market")
            page.wait_for_url("**/#supply")
            page.reload()
            page.get_by_text("登记供应档案", exact=True).click()
            form = page.locator("[data-register-supplier]")
            form.locator("[name=name]").fill("API " + run)
            form.locator("[name=market]").select_option("TOKEN_API")
            form.locator("button[type=submit]").click()
            expect(page.get_by_text("模型 API · 草稿", exact=True)).to_be_visible()
            sign_out(page)
            sign_in(page, entry, account, "supplier")
            expect(page.get_by_text("开始供应", exact=True)).to_have_count(0)
            expect(profile(page)).to_have_count(0)
            expect(page.get_by_text("个人供应", exact=True)).to_be_visible()
            page.get_by_text("开通个人采购", exact=True).click()
            page.screenshot(path=output / "enable-purchasing.png")
            page.locator("[data-enable-purchasing] button").click()
            home(page, "buyer")
            expect(profile(page).locator("option")).to_have_count(2)
            sign_out(page)
            sign_in(page, entry, account, "buyer")
        else:
            home(page, "buyer")
            expect(profile(page)).to_have_count(0)
            expect(page.get_by_text("个人采购", exact=True)).to_be_visible()
            page.get_by_text("申请个人供应", exact=True).click()
            application = page.locator("[data-register-supplier]")
            application.locator("[name=name]").fill("GPU " + run)
            application.locator("button[type=submit]").click()
            page.wait_for_url("**/#supply")
            expect(profile(page).locator("option")).to_have_count(2)
            sign_out(page)
            sign_in(page, entry, account, "supplier")
            expect(page.locator("[data-active-orders]")).to_have_text("0")
        sign_out(page)
        print(f"PASS {output.name} registration: {intent}, default home, menu and access")


def check_equipment(page, entry, account, output):
    sign_in(page, entry, account, "supplier")
    expect(page.locator(".supplier-metrics strong")).to_have_text(["4", "1", "6", "0"])
    expect(page.locator(".gpu-ring strong")).to_have_text("62.5%")
    expect(page.locator(".gpu-allocation dd")).to_have_text(["40 张", "8 张", "12 张", "4 张"])
    expect(page.locator(".equipment")).to_have_count(4)
    expect(page.locator(".gpu-days button")).to_have_count(7)
    page.screenshot(path=output / "supplier-equipment.png")
    today = page.locator('[data-day="0"]')
    today.click()
    expect(page.locator("[data-day-orders] .rental-link").first).to_be_visible()
    today.click()
    expect(page.locator("[data-day-orders]")).to_be_hidden()
    pool = page.locator(".equipment").filter(has_text="H100")
    pool.locator("summary").click()
    expect(pool.locator(".rental-link")).to_have_count(3)
    pool.locator(".rental-link").first.click()
    page.wait_for_url("**/#monitor/*")
    expect(page.locator(NAV + "[aria-current=page]")).to_have_attribute("href", "#monitor" if entry.endswith("/mobile/") else "#orders")
    expect(page.locator("body")).to_contain_text("H100 算力池")
    page.go_back()
    home(page, "supplier")
    expect(page.locator(".gpu-ring strong")).to_have_text("62.5%")
    with page.expect_response("**/supplier-overview") as refreshed:
        page.locator("[data-reload]").click()
    assert refreshed.value.status == 200
    expect(page.locator(".gpu-ring strong")).to_have_text("62.5%")
    sign_out(page)
    print(f"PASS {output.name} GPU inventory, rental schedule, monitor and refresh")


def check_english(page, entry, account, data, output):
    switch = page.locator("button[data-language]")
    nav = page.locator('nav[aria-label="Main navigation"] > a')
    page.goto(entry + "#login")
    switch.click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    expect(page.locator(".auth-form h1")).to_have_text("Sign in to AIX")
    page.screenshot(path=output / "english-login.png")
    page.goto(entry + "#register/join")
    expect(page.locator("form[data-auth=register] input[name=invitation_code]")).to_have_attribute(
        "placeholder", "Enter your invitation code")
    page.reload()
    expect(page.get_by_text("Join an organization", exact=True).first).to_be_visible()

    for supplier in (True, False):
        page.goto(entry + "#login")
        form = page.locator("form[data-auth=login]")
        for field, value in (account if supplier else data.accounts["buyer"]).items():
            form.locator(f"[name={field}]").fill(value)
        form.locator("button[type=submit]").click()
        if supplier:
            expect(nav).to_have_text(["Home", "Monitor", "Alerts", "Messages", "Profile"]
                                     if entry.endswith("/mobile/") else ["Dashboard", "Quotes", "Orders", "Billing"])
            expect(page.locator(".gpu-ring strong")).to_have_text("62.5%")
            expect(page.locator(".gpu-allocation dt")).to_have_text(["Rented", "Reserved", "Idle", "Unavailable"])
            expect(page.locator(".equipment").first).to_contain_text("上海")
            page.screenshot(path=output / "english-supplier.png")
            if entry.endswith("/mobile/"):
                alerts = nav.nth(2)
                expect(alerts).to_have_attribute("href", "#notifications")
                alerts.click()
                expect(page).to_have_url(entry + "#notifications")
                expect(page.locator("h1")).to_have_text("Notifications")
                expect(alerts).to_have_attribute("aria-current", "page")
                page.screenshot(path=output / "english-alerts.png")
                nav.first.click()
                expect(page).to_have_url(entry + "#supply")
                expect(page.locator(".gpu-ring strong")).to_have_text("62.5%")
            page.goto(entry + "#market")
            expect(page.locator("body")).to_have_attribute("data-page", "supply")
            if entry.endswith("/mobile/"):
                page.locator('.dashboard-links a[href="#wallet"]').click()
            else:
                nav.last.click()
            expect(page.locator('[data-results] a[href^="#orders/"]')).to_have_count(6)
        else:
            expect(nav).to_have_text(["Market", "Suppliers", "Solutions", "RFQs", "Orders", "Billing"])
            expect(page.locator("[data-search]")).to_be_visible()
            page.screenshot(path=output / "english-market.png")
            page.goto(entry + "#orders/" + data.trade["id"])
            expect(page.locator(".purchase-amount")).to_contain_text("USD 15.00")
            expect(page.locator(".order-summary")).to_contain_text("Completed")
            page.screenshot(path=output / "english-order.png")
        switch.click()
        expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
        expect(page.locator(NAV)).to_have_text(list(menu_for(page, "supplier" if supplier else "buyer").values()))
        if supplier:
            expect(page.locator("[data-page-count]")).to_have_text("6")
        else:
            check_detail(page, True)
        sign_out(page)
        if supplier:
            switch.click()
            expect(page.locator("html")).to_have_attribute("lang", "en")
    print(f"PASS {output.name} English registration, language preference, supplier, buyer and billing")


def run(client, browser, output):
    data = seed(client)
    account = credentials("equipment", uuid4().hex[:10])
    *_, start = seed_equipment(client, account)
    base = str(client.base_url).rstrip("/")
    for label, width, height in (("desktop", 1440, 960), ("mobile", 390, 844)):
        mobile = label == "mobile"
        entry = base + ("/mobile/" if mobile else "/")
        directory = output / label
        directory.mkdir()
        context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile)
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            for mode in MENU:
                check_exclusive(page, entry, client, data, mode, directory)
            check_dual(page, entry, client, data, directory)
            check_registration(page, entry, client, data, directory)
            with patch("aix.supplier_monitor.utcnow", return_value=start):
                check_equipment(page, entry, account, directory)
                check_english(page, entry, account, data, directory)
            assert not errors, errors
        finally:
            context.close()
    result = {"chromium": browser.version, "rfq": data.trade["rfq_id"], "order": data.trade["id"],
              "state": data.trade["state"], "verified_paid": "15.00 USD", "menus": MENU}
    (output / "evidence.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


def main(scenario=run):
    parser = ArgumentParser(description=__doc__)
    for option in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Keep evidence outside the development tree on the same local drive")
    _, runtime, scanner = read_target(args.settings)
    env = {**clean_env(), **PROFILE, "DATABASE_URL": runtime.render_as_string(hide_password=False),
           "AIX_CLAMD_PORT": str(scanner)}
    send = httpx.HTTPTransport.handle_request

    def local_only(transport, request):
        assert request.url.host == "127.0.0.1", "No external HTTP permitted"
        return send(transport, request)

    with patch.dict(os.environ, env, clear=True):
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        args.output_dir.mkdir()
        with (patch("aix.token.call_provider", side_effect=mock_provider),
              patch.object(httpx.HTTPTransport, "handle_request", local_only),
              patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=AssertionError("No upstream")),
              local_web() as client, sync_playwright() as playwright):
            browser = playwright.chromium.launch(executable_path=str(args.browser), args=["--disable-background-networking"])
            try:
                scenario(client, browser, args.output_dir)
            finally:
                browser.close()


if __name__ == "__main__":
    main()
