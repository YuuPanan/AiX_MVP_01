"""Local Chromium coverage for operational intake, case management, territorial review and finance."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from tests.aix02_authorization import authorize, create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix03_trade import pdf, product, queue, upload
from tests.aix05_compute import confirm_contract, contract_payload
from tests.aix06_after_sales import refund_request, verify_ledger
from tests.aix_i18n import check_labels
from tests.aix_market_browser import shot
from tests.aix_market_intake import markets
from tests.aix_workspace_browser import expect, main


def sign_in(page, entry, account):
    page.goto(entry + "#login")
    form = page.locator("[data-auth=login]")
    for key, value in account.items():
        form.locator(f"[name={key}]").fill(value)
    form.locator("[type=submit]").click()
    expect(page.locator(".case-filters")).to_be_visible()
    expect(page.locator("[data-intake] summary")).to_be_visible()
    expect(page.locator("[data-assignment=all] b")).not_to_have_text("—")


def change(page, form, method, suffix, code=200):
    with page.expect_response(lambda r: r.request.method == method and r.url.endswith(suffix)) as result:
        form.locator("button[type=submit]").click()
    assert result.value.status == code, (suffix, result.value.status)
    return result.value.json()


def inspect(page, folder, screen):
    initial = page.viewport_size
    toggle = page.locator("button[data-language]")
    for width in ([1440, 1280] if initial["width"] > 1000 else [768, 390, 320]):
        page.set_viewport_size({"width": width, "height": 944 if width > 600 else 844})
        for _ in range(2):
            lang = page.locator("html").get_attribute("lang")
            if lang == "en":
                check_labels(page)
            page.evaluate("document.fonts.ready")
            issues = page.evaluate("""() => {
              const problems = [];
              const scroll = document.querySelector('.board-scroll, .figma-body');
              if (scroll.scrollWidth > scroll.clientWidth+1 || document.documentElement.scrollWidth > innerWidth)
                problems.push('overflow');
              for (const e of document.querySelectorAll('button,a,summary,input,select,textarea')) {
                const r = e.getBoundingClientRect();
                if (r.width && r.height && (r.left < -1 || r.right > innerWidth + 1)) problems.push(e.outerHTML.slice(0,70));
              }
              if (/\\b9:41\\b/.test(document.body.innerText)) problems.push('simulated clock');
              return problems;
            }""")
            assert not issues, (screen, width, lang, issues)
            if screen == "pool":
                page.locator("[data-check-resource] textarea").evaluate(
                    "e => e.scrollIntoView({block: 'center', behavior: 'instant'})"
                )
            shot(page, folder, f"{width}-{lang}-{screen}")
            if screen in ("capacity", "model"):
                page.locator("[data-inspected]").first.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
                shot(page, folder, f"{width}-{lang}-{screen}-result")
                page.locator("[data-inspect]").evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
            toggle.click()
    page.set_viewport_size(initial)


def market_cases(client, page, actor, order, folder):
    for market in ("TOKEN_API", "COMPUTE"):
        switch = page.locator(f"[data-market-switch={market}]")
        for paused in (True, False):
            switch.locator("summary").click()
            form = switch.locator("form")
            form.locator("[name=reason]").fill("QA market review")
            change(page, form, "PATCH", "/admin/intake/markets/" + market)
            expect(switch).to_have_attribute("data-state", "closed" if paused else "open")
            assert markets(client, actor)[market]["effective_paused"] == paused
    item = page.locator(f'[data-case="{order["id"]}"]')
    page.locator("[name=kind]").select_option("PENDING_CONTRACT")
    page.locator("[data-assignment=unassigned]").click()
    expect(item.locator("summary")).to_be_visible()
    item.locator("summary").click()
    form = item.locator("[data-follow-up]")
    due = (datetime.now(UTC) + timedelta(hours=2)).isoformat()[:16]
    form.locator("[name=due_at]").fill(due)
    form.locator("[name=next_step]").fill("Check the archived contract")
    inspect(page, folder, "follow-up")
    expect(form.locator("[name=due_at]")).to_have_value(due)
    change(page, form, "PUT", "/follow-up")
    expect(item).to_have_count(0)
    page.locator("[data-assignment=mine]").click()
    expect(item.locator(".case-next")).to_have_text("Check the archived contract")
    saved = queue(client, actor, order, "PENDING_CONTRACT")["follow_up"]
    assert datetime.fromisoformat(saved["due_at"]).astimezone(UTC).isoformat()[:16] == due
    page.locator("[data-refresh-ops]").click()
    expect(page.locator("[data-results]")).not_to_have_attribute("aria-busy", "true")
    inspect(page, folder, "mine")
    item.locator("a").click()
    expect(page.locator("form:has([name=payment_instructions])")).to_be_visible()
    page.locator(".board-back").click()
    expect(page.locator("[name=kind]")).to_have_value("PENDING_CONTRACT")
    expect(page.locator("[data-assignment=mine]")).to_have_attribute("aria-pressed", "true")
    expect(item).to_have_count(1)
    page.locator("[data-assignment=overdue]").click()
    expect(item).to_have_count(0)
    print("PASS controls for both markets, claim, stored deadline, language, queue filter and exact order return")


def review(page, client, actor, company, api, folder):
    page.locator('a[href="#ops/regions"]').click()
    search = page.locator(".ops-directory form")
    search.locator("input").fill(company)
    search.locator("button").click()
    expect(page.locator("[data-region-org]")).to_have_count(1)
    inspect(page, folder, "directory")
    page.locator("[data-region-org]").click()
    form = page.locator("[data-region-review]")
    form.locator("[name=buyer_country]").select_option("CN")
    suppliers = form.locator("[data-set=supplier_countries]")
    suppliers.locator("summary").click()
    summary = suppliers.locator("[data-selection]")
    initial = summary.inner_text()
    suppliers.locator("[data-deny]").click()
    expect(summary).not_to_have_text(initial)
    form.locator("[name=verification_reference]").fill("QA business scope")
    form.locator(".staff-check input").check()
    policy = f"/admin/organizations/{company}/procurement-regions"
    recorded = request(client, "GET", policy, actor).json()["revision"]
    request(client, "PUT", policy, actor, json={"buyer_country": "JP", "expected_revision": recorded,
                                               "verification_reference": "Concurrent review"})
    change(page, form, "PUT", policy, 409)
    expect(form.locator(".form-error")).to_be_visible()
    form.locator("[data-reread]").click()
    expect(form.locator("[name=buyer_country]")).to_have_value("JP")
    registration = form.locator("[name=registration_country]")
    registration.select_option("JP")
    form.locator("[name=buyer_country]").select_option("CN")
    suppliers.locator("summary").click()
    summary = suppliers.locator("[data-selection]")
    initial = summary.inner_text()
    suppliers.locator("[data-deny]").click()
    expect(summary).not_to_have_text(initial)
    form.locator("[name=verification_reference]").fill("QA business scope")
    form.locator(".staff-check input").check()
    change(page, form, "PUT", policy)
    expect(form.locator("[name=verification_reference]")).to_have_value("")
    current = request(client, "GET", policy, actor).json()
    assert current["policy"]["supplier_countries"] == []
    assert current["registration_country"] == "JP" and current["policy"]["buyer_country"] == "CN"
    expect(registration).to_have_value("JP")
    registration.select_option("CN")
    suppliers.locator("summary").click()
    suppliers.locator("[data-unset]").click()
    places = form.locator("[data-set=deployment_countries]")
    places.locator("summary").click()
    places.locator("[name=find]").fill("SG")
    places.locator("[name=find]").press("Enter")
    places.locator("input[value=SG]").check()
    form.locator("[name=verification_reference]").fill("QA deployment scope")
    form.locator(".staff-check input").check()
    inspect(page, folder, "organization")
    expect(places.locator("input[value=SG]")).to_be_checked()
    change(page, form, "PUT", policy)
    assert request(client, "GET", policy, actor).json()["policy"] == {"buyer_country": "CN", "deployment_countries": ["SG"]}
    expect(form.locator("[name=verification_reference]")).to_have_value("")
    expect(registration).to_have_value("CN")
    page.locator('.board-back[href="#ops/regions"]').click()
    expect(search.locator("input")).to_have_value(company)
    expect(page.locator("[data-region-org]")).to_have_count(1)
    page.locator('.ops-directory a[href="#supply"]').click()
    page.locator(f'a[href="#supply/{api["supplier_id"]}"]').click()
    page.locator(f'a[href="#ops/scope/{api["id"]}"]').click()
    form.locator("[name=deployment_country]").select_option("SG")
    service = form.locator("[data-set=service_countries]")
    service.locator("summary").click()
    service.locator("[name=find]").fill("CN")
    service.locator("input[value=CN]").check()
    form.locator("[name=verification_reference]").fill("QA supplier coverage")
    form.locator(".staff-check input").check()
    inspect(page, folder, "product")
    change(page, form, "PUT", "/region-scope")
    expect(form.locator("[name=verification_reference]")).to_have_value("")
    expect(form.locator("[name=deployment_country]")).to_have_value("SG")
    expect(service.locator("input[value=CN]")).to_be_checked()
    page.locator(".board-back").click()
    expect(page.locator(f'a[href="#ops/scope/{api["id"]}"]')).to_be_visible()
    print("PASS stale review rejection, reload, search, null and empty, stored service and deployment by listing ID")


def recheck_pool(client, page, entry, ops, folder):
    provider, seller = create_company(client, ops, "QA compute provider")
    gpu = product(client, provider, seller, ops, "COMPUTE")
    sku, supplier = gpu["id"], gpu["supplier_id"]
    path = "/compute/resources"
    pool, = request(client, "GET", path, ops, params={"product_id": sku}).json()
    rights = authorize(client, supplier, seller, ops, kind="COMPUTE_RIGHTS")
    current = request(client, "POST", f"/products/{sku}/publish", ops, json={"evidence_id": rights}).json()
    page.goto(entry + "#supply/" + supplier)
    details = page.locator(f'[data-resources="{sku}"]')
    details.locator("summary").click()
    form = details.locator(f'[data-check-resource="{pool["id"]}"]')
    note = form.locator("textarea")
    note.fill("Local evidence checked against the new publication")
    inspect(page, folder, "pool")
    expect(note).to_have_value("Local evidence checked against the new publication")
    updated = change(page, form, "POST", f"{path}/{pool['id']}/verification")
    assert updated["id"] == pool["id"] and updated["product_version"] == current["version"]
    expect(form).to_have_count(0)
    details.locator("summary").click()
    expect(details.locator("[data-resources-body] .record")).to_be_visible()
    expect(form).to_have_count(0)
    print("PASS current product review updates the existing GPU pool once and removes the confirmation button")


def proof(form, role, amount):
    form.locator("[name=amount]").fill(amount)
    form.locator("[name=currency]").select_option("USD")
    form.locator("[name=file]").set_input_files({"name": role + ".pdf", "mimeType": "application/pdf", "buffer": pdf(role)})


def duties(client, page, finance, entry, actor, order, buyer, seller, folder):
    path = "/orders/" + order["id"]
    request(client, "POST", path + "/contract", actor, json=contract_payload(client, order, actor))
    confirm_contract(client, order, buyer, seller)
    received = upload(client, path, "PAYMENT", buyer)
    ref = str(uuid4())
    request(client, "POST", path + "/payment-receipts", buyer, status=201, json={
        "channel": "Synthetic", "external_reference": ref, "evidence_ref": received["reference"],
        "amount": order["amount"], "currency": "USD",
    })
    page.goto(entry + "#orders/" + order["id"])
    expect(page.locator(".order-detail")).to_be_visible()
    expect(page.locator("[name=credited_at]")).to_have_count(0)
    expect(finance.locator('.board-nav a[href="#supply"]')).to_have_count(0)
    expect(finance.locator("[data-intake] form")).to_have_count(0)
    finance.locator("[data-refresh-ops]").click()
    finance.locator(f'[data-case="{order["id"]}"] a').click()
    form = finance.locator("form:has(input[name=credited_at])")
    for key, value in {"channel": "Synthetic", "external_reference": ref, "note": "Independent local bank record",
                       "credited_at": datetime.now(UTC).isoformat()[:19]}.items():
        form.locator(f"[name={key}]").fill(value)
    proof(form, "credit", order["amount"])
    inspect(finance, folder, "credit")
    change(finance, form, "POST", "/review")
    expect(form).to_have_count(0)
    refund = refund_request(client, order, buyer, order["amount"])
    page.reload()
    page.locator("[data-step=support]").click()
    review_form = page.locator("form:has(select[name=decision])")
    review_form.locator("select").select_option("APPROVE")
    review_form.locator("[name=note]").fill("Verified against independent records")
    change(page, review_form, "POST", refund + "/review")
    expect(page.locator("input[name=received_at]")).to_have_count(0)
    finance.reload()
    finance.locator("[data-step=support]").click()
    form = finance.locator("form:has(input[name=received_at])")
    form.locator("[name=external_reference]").fill(str(uuid4()))
    form.locator("[name=received_at]").fill(datetime.now(UTC).isoformat()[:19])
    proof(form, "refund", order["amount"])
    inspect(finance, folder, "refund")
    change(finance, form, "POST", refund + "/confirm")
    verify_ledger(client, order, buyer, "CANCELLED", order["amount"], order["amount"], "REFUNDED")
    print("PASS finance browser proof upload, operations refund review and finance confirmation, correct statement")


def run(client, browser, output):
    base = str(client.base_url).rstrip("/") + "/"
    for width in (1440, 390):
        mobile = width == 390
        folder = output / ("mobile" if mobile else "desktop")
        folder.mkdir()
        entry = base + ("mobile/" if mobile else "")
        actors = [credentials(), credentials()]
        with Session(engine()) as db:
            for account, duty in zip(actors, ("operations", "finance"), strict=True):
                create_operator(db, **account, duty=duty)
            db.commit()
        actor = login(client, actors[0])
        company, buyer = create_company(client, actor, "QA buyer")
        provider, seller = create_company(client, actor, "QA supplier")
        api = product(client, provider, seller, actor, "TOKEN_API")
        quote = issue_quote(client, rfq_body(company, api["id"]), buyer, seller)
        order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
        pages, errors = [], []
        try:
            for account in actors:
                page = browser.new_page(viewport={"width":width, "height":844}, is_mobile=mobile, has_touch=mobile, timezone_id="UTC")
                page.set_default_timeout(10000)
                page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
                pages.append(page)
                sign_in(page, entry, account)
            ops, finance = pages
            inspect(ops, folder, "overview")
            assert not finance.locator("[data-checks]").count()
            checks = ops.locator("[data-checks]")
            with ops.expect_response("**/admin/system/checks") as response:
                checks.locator("summary").click()
            report = response.value.json()
            assert report["status"] == "blocked"
            expect(checks.locator("[data-release]")).to_contain_text(report["release"])
            expect(checks.locator("li")).to_have_count(len(report["blockers"]))
            inspect(ops, folder, "checks")
            checks.locator("summary").click()
            market_cases(client, ops, actor, order, folder)
            review(ops, client, actor, company, api, folder)
            recheck_pool(client, ops, entry, actor, folder)
            duties(client, ops, finance, entry, actor, order, buyer, seller, folder)
            assert not errors, errors
        except Exception:
            for i, p in enumerate(pages):
                print("Page", i, p.url.split("#")[-1], p.locator('[role=alert]:visible').all_text_contents(), errors)
                shot(p, folder, f"failure-{i}")
            raise
        finally:
            for p in pages:
                p.close()


if __name__ == "__main__":
    main(run)
