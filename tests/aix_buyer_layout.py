"""Capture the local buyer flows with native controls and detect layout defects."""

import json
from datetime import UTC, datetime, timedelta

from tests.aix_market_browser import seed_market, main, sign_in, expect, full, shot, offers, request, fill
from tests.aix_market_layout import PROBE
from tests.aix_buyer_browser import plan_data, upload_cover
from tests.aix_buyer_fulfillment import schedule
from tests.aix_wallet import wallet_fixture

RESET = """() => document.querySelectorAll('.figma-body,.board-scroll,dialog,.vendor-grid,.compare-columns,.region-choices')
              .forEach(e => {e.scrollTop=0;e.scrollLeft=0;})"""


def run(client, browser, out):
    data = seed_market(client)
    schedule(client, data)
    plan_data(client, data)
    wallet_fixture(client, data)
    request(
        client,
        "PUT",
        f"/suppliers/{data.plans[0]['supplier_id']}/introduction",
        data.seller,
        json={"introduction": "Local QA · GPU compute by the hour. H100 SXM, A100 and L40S."},
    )
    tocover = [
        (sku, data.seller, img)
        for sku, img in zip(
            data.plans + data.gpus, ["list.jpg", "product.jpg", "quote.jpg", "product.jpg", "list.jpg", "quote.jpg"]
        )
    ]
    tocover += [
        (sku, data.model_seller, img) for sku, img in zip(data.models, ["product.jpg", "list.jpg", "quote.jpg"])
    ]
    models = request(client, "GET", "/market/offers?market=TOKEN_API", data.buyer).json()["items"]
    own = next(p for p in models if p["supplier_id"] != data.models[0]["supplier_id"])
    tocover.append((own, data.seller, "quote.jpg"))
    for sku, seller, img in tocover:
        upload_cover(client, sku, seller, img)
    base = str(client.base_url).rstrip("/") + "/"
    results = {}
    errors = []
    for width in (1440, 390, 320, 1280, 768):
        mobile = width <= 768
        entry = base + ("mobile/" if mobile else "")
        for lang in ["zh", "en"]:
            ctx = browser.new_context(
                is_mobile=mobile,
                has_touch=mobile,
                viewport={"width": width, "height": 844 if width < 768 else 960},
                locale="zh-CN",
            )
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
            p = ctx.new_page()
            p.set_default_timeout(8000)
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
            key = f"{width}-{lang}"
            folder = out / key
            folder.mkdir()

            def go(route, selector):
                p.goto(entry + "#" + route)
                p.locator(selector).first.wait_for(state="visible")

            def take(label, viewport=False):
                p.evaluate(RESET)
                p.evaluate("document.fonts.ready")
                p.evaluate("() => Promise.all([...document.images].map(e=>e.decode().catch(()=>{})))")
                p.wait_for_timeout(90)
                if viewport:
                    shot(p, folder, label)
                else:
                    full(p, folder, label)
                issues = p.evaluate(PROBE)
                if "\ue000" in p.locator("body").inner_text():
                    issues.append("missing message")
                size = p.locator("h1").first.evaluate("e=>parseFloat(getComputedStyle(e).fontSize)")
                if mobile and label in ("profile", "settings"):
                    # Both workspaces use the compact, centered mobile profile header.
                    header = p.locator(".figma-header h1")
                    expect(header).to_have_css("font-size", "18px" if width <= 360 else "20px")
                    expect(header).to_have_css("text-align", "center")
                elif not 28 <= size <= 32:
                    issues.append(f"page heading {size}px")
                results[key + "/" + label] = issues
                if issues:
                    print("ISSUE", key, label, issues[:8], flush=True)
                p.evaluate(RESET)

            try:
                sign_in(p, entry, data.buyer_account, "buyer")
                if lang == "en":
                    p.locator("button[data-language]").click()
                go("market", "[data-featured] a")
                take("market")
                go("market/suppliers", "tr[data-product-item]")
                expect(p.locator(".vendor-cover img")).to_have_count(3)
                take("suppliers")
                form = p.locator("form[data-search]")
                if not form.locator("[name=starts_at]").is_visible():
                    if (
                        form.locator("[data-advanced]").count()
                        and not form.locator(".filter-more summary").is_visible()
                    ):
                        form.locator("[data-advanced]").click()
                    form.locator(".filter-more summary").click()
                fill(
                    form,
                    starts_at=(datetime.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M"),
                    duration_hours="168",
                    currency="USD",
                    unit="GPU_HOUR",
                )
                offers(p, form.locator("button[type=submit]").last.click)
                take("vendors-gpu")
                offers(p, p.locator("[data-view=map]").click)
                expect(p.locator(".geo-marker").first).to_be_visible()
                take("map")
                offers(p, lambda: form.locator("[name=market]").select_option("TOKEN_API"))
                expect(p.locator(".is-api")).to_be_visible()
                take("vendors-api")
                go("market/suppliers/" + data.plans[0]["supplier_id"], "[data-supplier-page]")
                take("vendor")
                go("market/solutions", "[data-api-cost]")
                p.locator("[data-adjust]").click()
                fill(p.locator("[data-usage]"), model=data.models[0]["id"], gpu=data.plans[0]["id"])
                expect(p.locator("[data-api-cost]")).to_contain_text("$54.00")
                expect(p.locator("[data-gpu-cost]")).to_contain_text("$1,512.00")
                take("usage")
                p.locator("[data-adjust]").click()
                take("solutions")
                p.locator("[data-available]").check()
                take("available")
                for label, skus in [("api", data.models), ("gpu", data.plans)]:
                    go("market/" + label, "[data-compare-id]")
                    take(label)
                    for sku in skus[:3]:
                        p.locator(f'[data-compare-id="{sku["id"]}"]').check()
                    p.locator("[data-open-compare]").click()
                    expect(p.locator("[data-compare] article")).to_have_count(3)
                    expect(p.locator("[data-compare] article img")).to_have_count(3)
                    take("compare" if label == "gpu" else "compare-api", True)
                    p.locator("dialog .compare-tune summary").click()
                    take(label + "-adjust", True)
                    p.locator("dialog .compare-tune summary").click()
                    if label == "api":
                        p.locator("[data-batch]").click()
                        expect(p.locator("[data-batch-form]")).to_be_visible()
                        p.locator("[data-batch-form]").scroll_into_view_if_needed()
                        shot(p, folder, "batch")
                        results[key + "/batch"] = p.evaluate(PROBE)
                    p.keyboard.press("Escape")
                go("product/" + data.plans[0]["id"], "[data-product-tab]")
                for i, tab in enumerate(("overview", "spec", "pricing", "availability", "reviews")):
                    p.locator(f'[data-product-tab="{tab}"]').click()
                    if tab == "availability":
                        check = p.locator("[data-check-time]")
                        check.locator("[name=check_hours]").fill("168")
                        check.locator("[type=submit]").click()
                        expect(check.locator("output")).not_to_be_empty()
                    take("product" if not i else tab)
                go("product/" + data.models[0]["id"], "[data-product-tab]")
                p.locator("[data-product-tab=pricing]").click()
                take("model")
                go("rfqs", 'a[href^="#rfqs/"]')
                take("rfqs")
                p.clock.set_fixed_time(data.at_108)
                go("orders", "[data-order-id]")
                take("orders")
                p.locator("[data-order-more]").click()
                p.locator("select[name=state]").select_option("FULFILLING")
                expect(p.locator(f'[data-order-id="{data.running}"] progress')).to_have_attribute("value", "64.3")
                take("filter")
                go("orders/" + data.running, "[data-resources]")
                take("fulfillment")
                go("orders/" + data.completed["id"], "[data-step=bill]")
                take("completed")
                p.clock.set_fixed_time(datetime.now(UTC))
                go("wallet", "[data-net]")
                expect(p.locator("[data-net]")).to_have_text("$4,034.40")
                expect(p.locator("[data-procurement]")).to_be_visible()
                take("wallet")
                go("messages", ".inbox-row")
                take("messages")
                go("profile", "[data-buyer-menu]")
                take("profile")
                p.locator("[data-buyer-menu] summary").first.click()
                p.locator("[data-notice-settings] summary").click()
                p.locator("[data-help] summary").click()
                take("settings")
                go("profile/regions", "[data-regions] label")
                for code in ("CN", "SG"):
                    p.locator(f"[data-regions] [value={code}]").check()
                take("regions")
                print("CHECKED", key, len(results), flush=True)
            except Exception:
                shot(p, folder, "failure")
                print("ERROR", key, p.url, errors, flush=True)
                raise
            finally:
                ctx.close()
                (out / "layout.json").write_text(json.dumps(results, indent=2), encoding="utf8")
    failures = {k: v for k, v in results.items() if v}
    assert not failures and not errors, (list(failures.items())[:4], errors)
    print(
        "PASS",
        browser.version,
        len(results),
        "buyer scenarios: viewport and control tests with two languages at all five widths",
    )


if __name__ == "__main__":
    main(run)
