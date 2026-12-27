"""Ops catalog, handover and supplier evidence flows on the loopback-only browser harness."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session

from aix.db import engine
from aix.services.accounts import change_operator_duty, create_operator
from tests.aix02_authorization import create_company, credentials, issue_quote, login, request, rfq_body
from tests.aix03_trade import product, queue
from tests.aix_commercial_catalog import review
from tests.aix_operations_browser import change, inspect, sign_in
from tests.aix_pool_evidence import documents, expire
from tests.aix_workspace_browser import expect, main


def prepare(client):
    operator, old, seller_account, finance = (credentials() for _ in range(4))
    with Session(engine()) as db:
        for account, duty in ((operator, "operations"), (old, "operations"), (finance, "finance")):
            create_operator(db, **account, duty=duty)
        db.commit()
    ops, prior = login(client, operator), login(client, old)
    company, buyer = create_company(client, ops, "QA region buyer")
    request(client, "POST", "/auth/register", status=201, json=seller_account)
    seller = login(client, seller_account)
    vendor = request(client, "POST", "/organizations", ops, status=201, json={
        "name": "QA inventory", "registration_country": "CN", "owner_email": seller_account["email"],
    }).json()["id"]
    gpu = product(client, vendor, seller, ops, "COMPUTE")
    api = product(client, vendor, seller, ops, "TOKEN_API")
    quote = issue_quote(client, rfq_body(company, api["id"]), buyer, seller)
    order = request(client, "POST", f"/quotes/{quote['id']}/accept", buyer).json()
    item = queue(client, prior, order, "PENDING_CONTRACT")
    claim = {k: item[k] for k in ("kind", "record_id", "opened_at")}
    request(client, "PUT", f"/admin/orders/{order['id']}/follow-up", prior, json={
        **claim, "expected_version": 0, "due_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "next_step": "Review this outstanding contract",
    })
    with Session(engine()) as db:
        change_operator_duty(db, old["email"], "disabled", "QA handover")
        db.commit()
    review(client, ops, f"/admin/organizations/{company}/procurement-regions", buyer_country="CN")
    for sku in (api, gpu):
        review(client, ops, f"/admin/products/{sku['id']}/region-scope", service_countries=["CN"], deployment_country="SG")
    supplier = gpu["supplier_id"]
    pool, = request(client, "GET", "/compute/resources", ops, params={"product_id": gpu["id"]}).json()
    documents(client, supplier, seller)
    request(client, "POST", f"/suppliers/{supplier}/submit", seller)
    request(client, "POST", f"/admin/suppliers/{supplier}/review", ops,
            json={"decision": "APPROVED", "reason": "Synthetic ownership"})
    return operator, finance, seller_account, company, vendor, gpu, api, pool["id"], order["id"]


def submit(page):
    # A previous search may still be in flight after navigating back.
    with page.expect_request("**/admin/system/catalog-checks?**") as sent:
        page.locator("[data-inspect] [type=submit]").click()
    response = sent.value.response()
    assert response is not None and response.status == 200
    expect(page.locator("[data-results]")).not_to_have_attribute("aria-busy", "true")
    return parse_qs(urlsplit(sent.value.url).query)


def run(client, browser, output):
    base = str(client.base_url).rstrip("/") + "/"
    assert urlsplit(base).hostname == "127.0.0.1"
    for width in (1440, 390):
        mobile = width == 390
        folder = output / ("mobile" if mobile else "desktop")
        folder.mkdir()
        entry = base + ("mobile/" if mobile else "")
        operator, finance, account, org, vendor, gpu, api, pool, order = prepare(client)
        sku, supplier = gpu["id"], gpu["supplier_id"]
        errors, pages = [], []

        def open_page():
            page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=mobile, has_touch=mobile,
                                    timezone_id="UTC")
            pages.append(page)
            page.set_default_timeout(10000)
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda msg: errors.append(msg.text) if "Missing translation" in msg.text else None)
            return page

        try:
            page = open_page()
            sign_in(page, entry, operator)
            page.locator("[data-assignment=handover]").click()
            item = page.locator(f'[data-case="{order}"]')
            expect(item).to_be_visible()
            item.locator("summary").click()
            handover = item.locator("form")
            handover.locator("input[type=checkbox]").check()
            handover.locator("textarea").fill("Transferred to new owner")
            inspect(page, folder, "handover")
            change(page, handover, "PUT", "/follow-up")
            expect(item).to_have_count(0)
            page.locator('a[href="#ops/catalog"]').click()
            expect(page.locator("[data-inspected]").first).to_be_visible()
            page.locator("[data-pick-buyer]").click()
            search = page.locator(".ops-directory form")
            search.locator("input").fill(org)
            search.locator("button").click()
            page.locator(f'a[href="#ops/catalog/{org}"]').click()
            expect(page.locator("[data-subject]")).to_contain_text("QA region buyer")
            form = page.locator("[data-inspect]")
            form.locator("[name=q]").fill(sku)
            form.locator("[data-window] input").check()
            form.locator("[name=duration_hours]").fill("3")
            form.locator("[name=gpu_count]").fill("2")
            form.locator("[name=starts_at]").fill((datetime.now(UTC) + timedelta(hours=1)).isoformat()[:16])
            form.locator("[name=required_deployment_country]").select_option("SG")
            query = submit(page)
            assert query["buyer_id"] == [org] and query["gpu_count"] == ["2"]
            card = page.locator(f'[data-inspected="{sku}"]')
            expect(card.locator("[data-reason=capacity]")).to_be_visible()
            selected = form.locator("[name=required_deployment_country] option:checked")
            expect(page.locator("[data-required-region]")).to_contain_text(selected.text_content())
            inspect(page, folder, "capacity")
            expect(form.locator("[name=required_deployment_country]")).to_have_value("SG")
            form.locator("[name=gpu_count]").fill("1")
            expect(card).not_to_be_visible()
            expect(page.locator("[data-changed]")).to_be_visible()
            submit(page)
            expect(card).to_be_visible()
            expect(card.locator("[data-reason]")).to_have_count(0)
            card.locator(f'a[href="#ops/scope/{sku}"]').click()
            expect(page.locator(".ops-region")).to_contain_text(sku)
            page.go_back()
            expect(form.locator("[name=q]")).to_have_value(sku)
            expect(form.locator("[name=gpu_count]")).to_have_value("1")
            form.locator("[name=market]").select_option("TOKEN_API")
            form.locator("[name=q]").fill(api["id"])
            query = submit(page)
            assert query["market"] == ["TOKEN_API"] and query["q"] == [api["id"]]
            assert query["buyer_id"] == [org] and query["required_deployment_country"] == ["SG"]
            assert not {"gpu_count", "duration_hours", "starts_at"}.intersection(query)
            expect(page.locator(f'[data-inspected="{api["id"]}"] [data-reason=route_missing]')).to_be_visible()
            expect(form.locator("[name=required_deployment_country]")).to_have_value("SG")
            expect(page.locator("[data-required-region]")).to_contain_text(selected.text_content())
            inspect(page, folder, "model")
            form.locator("[name=q]").fill("no-matching-qa-product")
            submit(page)
            expect(page.locator("[data-inspected]")).to_have_count(0)
            form.locator("[data-clear-inspect]").click()
            expect(form.locator("[name=q]")).to_have_value("")
            expect(page.locator("[data-required-region]")).to_have_count(0)
            expect(card).to_be_visible()
            page.locator("[data-clear-buyer]").click()
            expect(page.locator("[data-clear-buyer]")).to_have_count(0)
            card.locator(f'a[href="#supply/{supplier}/{sku}"]').click()
            details = page.locator(f'[data-resources="{sku}"]')
            expect(details).to_be_visible()
            print("PASS operator handover, scoped GPU stock, exact links, query restoration, API route isolation, reset", width)

            expire(pool)
            seller = open_page()
            seller.goto(entry + "#login")
            for key, value in account.items():
                seller.locator(f"[data-auth=login] [name={key}]").fill(value)
            seller.locator("[data-auth=login] [type=submit]").click()
            seller.wait_for_selector("body[data-mode=buyer],body[data-mode=supplier]")
            if seller.locator("body").get_attribute("data-mode") == "buyer":
                seller.goto(entry + "#profile")
                seller.locator("[data-workspace]").select_option(vendor + ":supplier")
                expect(seller.locator("body")).to_have_attribute("data-mode", "supplier")
            seller.goto(entry + f"#supply/{supplier}/{sku}")
            seller.locator(f'[data-resources="{sku}"] summary').click()
            replace = seller.locator(f'[data-replace-proof="{pool}"]')
            expect(replace).to_be_visible()
            replace.scroll_into_view_if_needed()
            inspect(seller, folder, "replace-proof")
            change(seller, replace, "POST", f"/compute/resources/{pool}/evidence")
            expect(replace).to_have_count(0)
            details.locator("summary").click()
            verify = details.locator(f'[data-check-resource="{pool}"]')
            verify.locator("textarea").fill("Synthetic review after document update")
            result = change(page, verify, "POST", f"/compute/resources/{pool}/verification")
            assert result["id"] == pool and result["verified_at"]
            expect(verify).to_have_count(0)
            reviewer = open_page()
            sign_in(reviewer, entry, finance)
            expect(reviewer.locator('a[href="#ops/catalog"]')).to_have_count(0)
            reviewer.goto(entry + f"#ops/catalog/{org}")
            expect(reviewer.locator(".case-filters")).to_be_visible()
            assert not reviewer.locator("[data-inspect]").count()
            assert not errors, errors
            print("PASS supplier replaced evidence, operations confirmed the original ID, finance denied", width)
        except Exception:
            for i, page in enumerate(pages):
                print("Screen", i, page.url.split("#")[-1], page.locator('[role=alert]:visible').all_text_contents(), errors)
                page.screenshot(path=folder / f"failure-{i}.png")
            raise
        finally:
            for page in pages:
                page.close()


if __name__ == "__main__":
    main(run)
