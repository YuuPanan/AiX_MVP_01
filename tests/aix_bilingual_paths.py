"""End-to-end local checks for the English onboarding and supplier review UI."""

from datetime import UTC, datetime, timedelta
import json
from uuid import uuid4

from playwright.sync_api import expect
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from tests.aix02_permissions import credentials
from tests.aix_i18n import catalog, check_labels
from tests.aix_product_covers import picture
from tests.aix_workspace_browser import main

EN = catalog("en")


def fill(form, **values):
    for field, value in values.items():
        element = form.locator(f"[name={field}]")
        if element.evaluate("e => e.tagName === 'SELECT'"):
            element.select_option(value)
        else:
            element.fill(value)


def submit(form):
    form.locator("button[type=submit]").click()


def open_details(form):
    details = form.locator("xpath=ancestor::details[1]")
    if not details.evaluate("e => e.open"):
        details.locator("summary").first.click()
    return form


def notice(page, key):
    expect(page.locator("#notice")).to_contain_text(EN[key])


def sign_up_buyer(page, account):
    page.locator('a[href="#register/buyer"]').click()
    form = page.locator("[data-auth=register]")
    fill(form, **account)
    submit(form)
    expect(page.locator("body")).to_have_attribute("data-mode", "buyer")


def onboard(context, entry, accounts, save):
    def start(intent):
        page = context.new_page()
        page.goto(entry + "#" + intent)
        return page

    ops = start("login")
    ops.locator("button[data-language]").click()
    ops.route("**/source/app/en.json", lambda route: route.fulfill(status=503), times=1)
    ops.reload(wait_until="commit")
    retry = ops.get_by_role("button", name="Unable to load languages. Retry")
    expect(retry).to_be_visible()
    expect(ops.get_by_role("heading")).to_have_text("AIX")
    save(ops, "A01-dictionary")
    retry.press("Enter")
    login = ops.locator("form[data-auth=login]")
    fill(login, email=accounts["operator"]["email"], password="invalid-test-only")
    submit(login)
    expect(login.get_by_role("alert")).to_have_text(EN["error.invalid_login"])
    save(ops, "A01-invalid")
    switch = ops.locator("button[data-language]")
    switch.click()
    expect(login.get_by_role("alert")).to_have_text(catalog("zh-CN")["error.invalid_login"])
    switch.click()
    expect(login.get_by_role("alert")).to_have_text(EN["error.invalid_login"])
    fill(login, **accounts["operator"])
    submit(login)
    expect(ops.locator("[data-intake]")).to_be_visible()
    save(ops, "R01-tasks")
    owner = start("register")
    save(owner, "A02-registration")
    owner.locator('a[href="#register/buyer"]').click()
    signup = owner.locator("[data-auth=register]")
    fill(signup, email=accounts["operator"]["email"], password="short")
    submit(signup)
    expect(signup.get_by_role("alert")).to_have_text(EN["error.password"])
    save(owner, "A03-password")
    fill(signup, password="duplicate-test-only")
    submit(signup)
    expect(signup.get_by_role("alert")).to_have_text(EN["error.account_exists"])
    save(owner, "A03-existing")
    fill(signup, **accounts["owner"])
    submit(signup)
    expect(owner.locator("[data-search]")).to_be_visible()
    ops.goto(entry + "#profile")
    org = open_details(ops.locator("[data-create-organization]"))
    fill(org, name="Northwind Labs", registration_country="US", owner_email=accounts["owner"]["email"])
    save(ops, "A06-organization")
    submit(org)
    notice(ops, "account.created")
    owner.reload()
    expect(owner.locator("[data-search]")).to_be_visible()
    owner.locator('.workspace a[href="#profile"]').click()
    invite = open_details(owner.locator("[data-team=invite]"))
    fill(invite, email=accounts["supplier"]["email"], role="SUPPLIER")
    save(owner, "A06-invitation")
    with owner.expect_response("**/invitations") as created:
        submit(invite)
    code = created.value.json()["invitation_code"]
    expect(owner.locator("[data-invitation]")).to_contain_text(code)
    seller = start("register")
    seller.locator('a[href="#register/join"]').click()
    signup = seller.locator("[data-auth=register]")
    fill(signup, **accounts["supplier"], invitation_code="0" * 43)
    submit(signup)
    expect(signup.get_by_role("alert")).to_have_text(EN["error.invitation_invalid"])
    save(seller, "A04-invalid-invite")
    fill(signup, invitation_code=code)
    submit(signup)
    expect(seller.locator(".supplier-dashboard")).to_be_visible()
    save(seller, "S01-invited-supplier")
    seller.goto(entry + "#profile")
    expect(seller.locator(".profile-page")).to_contain_text("Northwind Labs")
    save(seller, "A05-settings")
    individual = start("register")
    individual.locator('a[href="#register/supplier"]').click()
    signup = individual.locator("[data-auth=register]")
    fill(signup, **accounts["individual"])
    save(individual, "A03-supplier")
    submit(signup)
    expect(individual.locator(".supplier-dashboard")).to_be_visible()
    individual.goto(entry + "#profile")
    enable = open_details(individual.locator("[data-enable-purchasing]"))
    submit(enable)
    expect(individual.locator("[data-search]")).to_be_visible()
    individual.goto(entry + "#profile")
    workspaces = individual.locator("[data-workspace]")
    expect(workspaces.locator("option")).to_have_count(2)
    workspaces.select_option(label=workspaces.locator('option[value$=":supplier"]').inner_text())
    expect(individual.locator(".supplier-dashboard")).to_be_visible()
    individual.reload()
    expect(individual.locator("body")).to_have_attribute("data-mode", "supplier")
    save(individual, "A07-switch-reload")
    individual.close()
    return ops, owner, seller


def review_supplier(ops, seller, entry, save):
    seller.goto(entry + "#supply/products")
    new = seller.locator("[data-register-supplier]")
    fill(new, name="Northwind Compute", market="COMPUTE")
    save(seller, "S02-application")
    submit(new)
    seller.wait_for_url("**/#supply/*")
    form = seller.locator("[data-evidence]")
    expect(form).to_be_visible()
    path = seller.url.split("#")[1]
    expiry = (datetime.now(UTC) + timedelta(days=45)).strftime("%Y-%m-%dT12:00")
    for kind in ("COMPUTE_RIGHTS", "BENCHMARK"):
        open_details(form)
        fill(form, kind=kind, valid_until=expiry)
        name = kind.lower() + ".pdf"
        form.locator('input[type=file]').set_input_files(
            {"name": name, "mimeType": "application/pdf", "buffer": f"%PDF-1.4\nLocal QA {kind}\n%%EOF\n".encode()})
        save(seller, "S03-" + kind.lower())
        submit(form)
        expect(seller.get_by_role("button", name=name, exact=False)).to_be_visible()
    submit(seller.locator("[data-submit]"))
    notice(seller, "supplier.submitted")
    ops.goto(entry + "#supply")
    link = ops.locator(f'a[href="#{path}"]')
    expect(link).to_be_visible()
    save(ops, "R02-review-list")
    link.click()
    review = ops.locator("[data-review]")
    fill(open_details(review), decision="APPROVED", reason="Verified synthetic rights")
    save(ops, "R02-review")
    submit(review)
    notice(ops, "supplier.decision_saved")
    seller.reload()
    draft = seller.locator("[data-product]")
    fill(draft, name="Northwind H100", gpu_model="H100", gpu_count="2", vram_gb="80", physical_region="Oregon",
         service_region="US West", unit="GPU_HOUR", currency="USD", unit_price="1.01230004")
    save(seller, "S03-new-product")
    with seller.expect_response(lambda r: r.url.endswith("/products") and r.request.method == "POST") as created:
        submit(draft)
    assert created.value.status == 201, created.value.status
    product = created.value.json()["id"]
    card = seller.locator(f"#sku-{product}")
    cover = card.locator("[data-cover]")
    file = cover.locator("input[type=file]")
    file.set_input_files({"name": "bad.jpg", "mimeType": "image/jpeg", "buffer": b"Sample only"})
    expect(cover.get_by_role("status")).to_have_text(EN["cover.invalid"])
    save(seller, "S03-invalid-image")
    file.set_input_files({"name": "cover.png", "mimeType": "image/png", "buffer": picture()})
    expect(cover.locator("[data-preview]")).to_be_visible()
    seller.route("**/cover", lambda r: r.fulfill(status=503, json={"detail": "模拟的后端原文"}), times=1)
    submit(cover)
    expect(cover.get_by_role("alert")).to_have_text(EN["cover.scan_failed"])
    save(seller, "S03-upload-retry")
    submit(cover)
    expect(cover.get_by_role("status")).to_have_text(EN["cover.saved"])
    expect(card.locator("[data-current-cover] img, [data-current-cover] canvas").first).to_be_visible()
    save(seller, "S03-uploaded")
    ops.goto(entry + "#" + path)
    ops.reload()
    publish = ops.locator(f'[data-publish="{product}"]')
    expect(publish).to_be_visible()
    save(ops, "R02-publish")
    submit(publish)
    notice(ops, "product.published")
    seller.reload()
    card.locator("[data-resources] > summary").click()
    resource = card.locator("[data-register-resource]")
    fill(resource, count="8")
    save(seller, "S04-register")
    submit(resource)
    notice(seller, "resource.registered")
    ops.reload()
    ops.locator(f'[data-resources="{product}"] > summary').click()
    verify = ops.locator("[data-check-resource]")
    fill(verify, note="Verified synthetic benchmark")
    save(ops, "S04-verify")
    submit(verify)
    notice(ops, "resource.checked")
    fill(draft, name="Northwind H100 B", gpu_model="H100", gpu_count="1", vram_gb="80", physical_region="Oregon",
         service_region="US West", unit="GPU_HOUR", currency="USD", unit_price="1.01")
    with seller.expect_response(lambda r: r.url.endswith("/products") and r.request.method == "POST") as created:
        submit(draft)
    assert created.value.status == 201
    second = created.value.json()["id"]
    ops.reload()
    submit(ops.locator(f'[data-publish="{second}"]'))
    notice(ops, "product.published")
    seller.goto(entry + "#supply")
    expect(seller.locator(".gpu-ring")).to_be_visible()
    save(seller, "S01-rentals")
    return product


def finance(owner, entry, save):
    owner.goto(entry + "#wallet")
    owner.locator("[data-procurement] > summary").click()
    budget = owner.locator("[data-set-budget]")
    fill(budget, currency="USD", amount="1234567.23")
    submit(budget)
    expect(owner.locator("#notice")).to_contain_text("Purchase budget saved")
    expect(owner.locator("[data-procurement-results]")).to_contain_text("1,234,567.23")
    save(owner, "B02-budget")
    with owner.expect_download() as download:
        owner.locator("[data-procurement-export]").click()
    assert b"order_id" in download.value.path().read_bytes()
    for tab, key in (("messages", "message.empty"), ("orders", "order.empty_company")):
        owner.goto(entry + "#" + tab)
        expect(owner.get_by_text(EN[key], exact=True)).to_be_visible()
        save(owner, tab + "-empty")


def search_products(page, product, save):
    search = page.locator("[data-search]")
    page.locator("a[data-market=COMPUTE]").click()
    filters = search.locator("[data-market-filters]")
    fill(filters, gpu_model="H100", currency="USD", unit="GPU_HOUR", min_price="2", max_price="1")
    submit(filters)
    expect(search.get_by_role("alert")).to_have_text(EN["error.price_range"])
    fill(filters, min_price="0.00000001", max_price="1.01230004")
    save(page, "P01-filters")
    with page.expect_response("**/api/v1/market/offers?*") as response:
        submit(filters)
    assert response.value.status == 200
    expect(page.locator("[data-products]:not([aria-busy])")).to_be_visible()
    compare = page.locator(f'[data-compare-id="{product}"]')
    expect(compare).to_be_enabled()
    expect(page.locator("[name=sort]")).to_have_value("price_asc")
    compare.press("Space")
    expect(compare).to_be_checked()
    page.locator('[data-compare-id]:not(:checked)').first.press("Space")
    action = page.locator("[data-open-compare]")
    action.click()
    panel = page.locator("[data-compare]")
    expect(panel).to_contain_text("USD 1.01230004")
    expect(panel.locator("article")).to_have_count(2)
    save(page, "P01-compare")
    page.keyboard.press("Escape")
    page.locator("button[data-language]").click()
    action.click()
    expect(panel).to_contain_text("1.01230004 USD")
    page.keyboard.press("Escape")
    expect(filters.locator("[name=max_price]")).to_have_value("1.01230004")
    expect(compare).to_be_checked()
    page.locator("button[data-language]").click()
    page.locator("[data-clear]").press("Enter")
    expect(compare).not_to_be_checked()
    expect(panel).to_be_hidden()


def conversation(context, ops, seller, entry, product, save):
    buyer = context.new_page()
    buyer.goto(entry + "#register")
    sign_up_buyer(buyer, credentials("individual-buyer", uuid4().hex[:8]))
    expect(buyer.locator("[data-search]")).to_be_visible()
    search_products(buyer, product, save)
    buyer.goto(entry + "#product/" + product)
    buyer.get_by_text(EN["rfq.create"], exact=True).click()
    fill(buyer.locator("form:has(textarea[name=requirements])"), requirements="Test only", duration_hours="3")
    with buyer.expect_response("**/api/v1/rfqs") as sent:
        submit(buyer.locator("form:has(textarea[name=requirements])"))
    assert sent.value.status == 201
    rfq_id = sent.value.json()["id"]
    thread = entry + "#messages/" + rfq_id
    buyer.wait_for_url("**/#rfqs/" + rfq_id)
    buyer.locator('a[href^="#messages/"]').first.click()
    message = "原文保持不变 <hello> & {name}"
    for current, body in ((buyer, message), (seller, "Yes, we can review that."), (ops, "QA check in progress.")):
        if current != buyer:
            current.goto(thread)
        form = current.locator("[data-message]")
        fill(form, body=body)
        submit(form)
        expect(current.locator("[data-transcript]")).to_contain_text(body)
        save(current, "T03-" + current.locator("body").get_attribute("data-mode"), (message,))
    buyer.reload()
    expect(buyer.locator("[data-transcript]")).to_contain_text(EN["role.operator"])
    expect(buyer.locator("[data-transcript]")).to_contain_text(EN["workspace.personal_buyer"])
    buyer.locator("button[data-language]").click()
    expect(buyer.locator("[data-transcript]")).to_contain_text(message)
    buyer.locator("button[data-language]").click()
    seller.goto(entry + "#rfqs")
    seller.locator(f'a[href="#rfqs/{rfq_id}"]').first.click()
    decline = open_details(seller.locator("[data-decline]"))
    fill(decline, reason="No capacity for these dates.")
    save(seller, "T01-decline")
    submit(decline)
    notice(seller, "quote.declined")
    seller.goto(entry + "#quotes")
    expect(seller.locator("[data-inquiries]")).to_be_visible()
    save(seller, "T02-quote-history")
    buyer.goto(entry + "#rfqs/" + rfq_id)
    expect(buyer.get_by_text(EN["rfq.status.declined"], exact=True).first).to_be_visible()
    save(buyer, "T01-declined")
    return buyer


def exceptions(buyer, entry, save):
    def loading(route):
        try:
            expect(buyer.locator("[data-products]")).to_have_attribute("aria-busy", "true")
            expect(buyer.locator(".offer-results h2")).to_have_text(EN["market.searching"])
        finally:
            route.continue_()

    buyer.route("**/api/v1/market/offers?*", loading, times=1)
    buyer.goto(entry + "#market/gpu")
    expect(buyer.locator("[data-products] [data-product-item]").first).to_be_visible()
    buyer.goto(entry + "#profile")
    expect(buyer.locator("[data-logout]")).to_be_visible()
    for status, code, key in ((403, "error.forbidden", "error.forbidden"),
                              (409, "error.conflict", "error.conflict"),
                              (500, "new_code", "error.request")):
        buyer.route("**/api/v1/market/offers?*", lambda route: route.fulfill(
            status=status, headers={"X-AIX-Error-Code": code}, json={"detail": "平台错误原文不可显示"}), times=1)
        buyer.goto(entry + "#market/gpu")
        expect(buyer.get_by_role("alert")).to_have_text(EN[key].format(status=status))
        save(buyer, "error-" + str(status))
        buyer.get_by_role("button", name=EN["workspace.retry"], exact=True).click()
        expect(buyer.locator("[data-products] [data-product-item]").first).to_be_visible()
        buyer.goto(entry + "#profile")
        expect(buyer.locator("[data-logout]")).to_be_visible()
    buyer.evaluate("""() => fetch('/api/v1/auth/logout', {method: 'POST',
        headers: {Authorization: 'Bearer ' + sessionStorage.getItem('aix.token')}})""")
    buyer.goto(entry + "#orders")
    expect(buyer.locator("[data-auth=login]")).to_be_visible()
    notice(buyer, "workspace.sign_in_again")
    assert not buyer.evaluate("sessionStorage.getItem('aix.token') || sessionStorage.getItem('aix.workspace')")
    save(buyer, "A01-expired")


def run(client, browser, output):
    base = str(client.base_url).rstrip("/")
    for label, width, height in (("desktop", 1440, 960), ("mobile", 390, 844)):
        mobile = label == "mobile"
        entry = base + ("/mobile/" if mobile else "/")
        directory = output / label
        directory.mkdir()
        suffix = uuid4().hex[:8]
        accounts = {name: credentials(name, suffix) for name in ("operator", "supplier", "owner", "individual")}
        with Session(engine()) as db, db.begin():
            create_operator(db, **accounts["operator"])
        context = browser.new_context(viewport={"width": width, "height": height}, timezone_id="America/Los_Angeles",
                                      locale="en-US", is_mobile=mobile, has_touch=mobile)
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        errors, evidence = [], []

        def record(page):
            page.set_default_timeout(7000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda msg: errors.append(msg.text) if "Missing translation" in msg.text else None)

        def save(page, name, allowed=()):
            page.wait_for_load_state("networkidle")
            expect(page.locator("html")).to_have_attribute("lang", "en")
            check_labels(page, allowed)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            page.screenshot(path=directory / (name + ".png"), animations="disabled")
            evidence.append(name)
            print("PASS", label, name, flush=True)

        context.on("page", record)
        try:
            ops, owner, seller = onboard(context, entry, accounts, save)
            product = review_supplier(ops, seller, entry, save)
            finance(owner, entry, save)
            buyer = conversation(context, ops, seller, entry, product, save)
            exceptions(buyer, entry, save)
            assert not errors, errors
            (directory / "evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        except Exception:
            for i, page in enumerate(context.pages):
                page.screenshot(path=directory / f"failure-{i}.png")
            raise
        finally:
            context.close()


if __name__ == "__main__":
    main(run)
