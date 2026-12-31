"""Two-market browser and responsive checks. Uses the marked loopback test harness."""

from datetime import timedelta

from tests.aix_product_covers import picture
from tests.aix02_authorization import create_company, request
from tests.aix_market import listings
from tests.aix_supplier_v02_browser import setup
from tests.aix_workspace_browser import main, sign_in, expect


def seed_market(client):
    data = setup(client)
    org, seller = create_company(client, data.operator, "Atlas catalog · QA")
    data.model_seller = seller
    data.models = listings(client, org, seller, data.operator, "QA")
    data.gpus = request(client, "GET", "/market/offers?market=COMPUTE", data.buyer).json()["items"]
    # Coarse synthetic regions, including a pair close enough to overlap on a small screen.
    zones = {"H100": (31, 121), "A100": (40, 116), "L40S": (23, 114)}
    for p in data.gpus:
        coords = zones.get(p["specification"]["gpu_model"])
        if not coords:
            continue
        path = f"/suppliers/{p['supplier_id']}/products/{p['id']}/market-info"
        request(client, "PATCH", path, data.seller, json={
            "map_latitude": coords[0], "map_longitude": coords[1], "industry": "games",
        })
    return data

def fill(form, **fields):
    for key, value in fields.items():
        node = form.locator(f"[name={key}]")
        if node.evaluate("e => e.tagName === 'SELECT'"):
            node.select_option(str(value))
        else:
            node.fill(str(value))


def offers(page, action):
    with page.expect_response("**/api/v1/market/offers?*") as result:
        action()
    assert result.value.status == 200, result.value.status
    expect(page.locator("[data-products]:not([aria-busy])")).to_be_visible()
    return result.value.json()


def shot(page, directory, name):
    page.evaluate("document.fonts.ready")
    page.mouse.move(1, 1)
    page.screenshot(path=directory / (name + ".png"), animations="disabled")


def full(page, directory, name):
    original = page.viewport_size
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(100)
    scroll = page.locator(".board-scroll, .figma-body").first
    delta = scroll.evaluate("e => {e.scrollTop=0;return e.scrollHeight-e.clientHeight}")
    if delta > 0:
        page.set_viewport_size(dict(width=original["width"], height=original["height"]+delta+8))
    shot(page, directory, name)
    page.set_viewport_size(original)


def edit_catalog(client, p, data, entry, directory, mobile):
    sign_in(p, entry, data.seller_account, "supplier")
    expect(p.locator(".gpu-ring")).to_be_visible()
    full(p, directory, "supply")
    p.locator("[data-measure=order_amount]").click()
    expect(p.locator("[data-series='order_amount/USD']")).to_contain_text("125.00 USD")
    expect(p.locator("[data-series='order_amount/CNY']")).to_contain_text("23,600.00 CNY")
    p.locator("[data-series='order_amount/USD']").click()
    p.locator("[data-period]").select_option("90D")
    p.locator(".analysis-link").click()
    expect(p.locator('[data-range="90D"]')).to_have_attribute("aria-pressed", "true")
    expect(p.locator("[data-series='order_amount/USD']")).to_have_attribute("aria-pressed", "true")
    expect(p.locator(".analysis-products")).to_contain_text("Atlas Text")
    shot(p, directory, "separate-currencies")
    p.locator("[data-metric=usage]").click()
    expect(p.locator(".analysis-totals")).to_contain_text("15 Token")
    p.locator("[data-measure=reserved_hours]").click()
    expect(p.locator(".analysis-totals")).to_contain_text("4,288")
    expect(p.locator(".analysis-totals")).not_to_contain_text("Token")
    expect(p.locator(".analysis-products .analysis-product")).to_have_count(3)
    full(p, directory, "bookings")
    print("PASS order amounts by currency and product, preserved selection, 15 Token vs 4288 booked GPU-hours")

    own = request(client, "GET", "/suppliers", data.seller, params={"organization_id":data.org}).json()
    model = next(s for s in own if s["market"] == "TOKEN_API")
    items = request(client, "GET", f"/suppliers/{model['id']}/products", data.seller).json()
    product = next(row for row in items if row["name"] == "Atlas Text · QA")
    p.goto(entry + "#supply/" + model["id"] + "/" + product["id"])
    card = p.locator("#sku-" + product["id"])
    card.locator("details.listing-editor summary").click()
    editor = card.locator("[data-listing]")
    fill(editor, industry="ai", deployment_region="qa-central-1", context_window=65536,
         rate_unit="MILLION_TOKEN", input_price="0.30", output_price="1.20")
    p.locator("button[data-language]").click()
    expect(editor.locator("[name=input_price]")).to_have_value("0.30")
    expect(editor.locator("[name=industry]")).to_have_value("ai")
    shot(p, directory, "seller-editor-en")
    p.locator("button[data-language]").click()
    with p.expect_response("**/market-info") as updated:
        editor.locator("button[type=submit]").click()
    assert updated.value.status == 200
    assert updated.value.json()["market_info"]["context_window"] == 65536
    assert updated.value.json()["unit_price"] == product["unit_price"]
    expect(editor).to_be_hidden()
    card.locator("details.listing-editor summary").click()
    expect(editor.locator("[name=output_price]")).to_have_value("1.20")
    for value in ("", "1.20"):
        fill(editor, output_price=value)
        with p.expect_response("**/market-info") as result:
            editor.locator("button[type=submit]").click()
        assert result.value.request.post_data_json == {"output_price": value or None}
        assert result.value.json()["market_info"]["input_price"] == "0.30"
        expect(editor).to_be_hidden()
        card.locator("details.listing-editor summary").click()
        expect(editor.locator("[name=output_price]")).to_have_value(value)
    draft = p.locator("[data-product]")
    draft.locator("details.listing-editor summary").click()
    fill(draft, api_type="IMAGE")
    expect(draft.locator("[data-rates]")).to_be_hidden()
    expect(draft.locator("[name=unit]")).to_have_value("IMAGE")
    fill(draft, api_type="TEXT", unit="TOKEN", name="QA hidden " + directory.name, model="Atlas-Draft", model_version="v2",
         service_region="QA", unit_price="0.00000100", currency="USD", deployment_region="qa-south",
         rate_unit="THOUSAND_TOKEN", input_price="0.0003", output_price="0.0012", context_window="32768")
    with p.expect_response(lambda r: r.url.endswith("/products") and r.request.method == "POST") as created:
        draft.locator("button[type=submit]").click()
    assert created.value.status == 201
    item = created.value.json()
    assert item["market_info"]["input_price"] == "0.0003"
    assert item["status"] == "DRAFT"
    hidden = request(client, "GET", f"/market/offers?market=TOKEN_API&ids={item['id']}", data.buyer).json()
    assert hidden["total"] == 0
    gpu = next(p for p in data.gpus if p["specification"]["gpu_model"] == "H100")
    p.goto(entry + "#supply/" + gpu["supplier_id"] + "/" + gpu["id"])
    card = p.locator("#sku-" + gpu["id"])
    card.locator("details.listing-editor summary").click()
    geo = card.locator("[data-listing]")
    fill(geo, map_latitude=31, map_longitude="")
    geo.locator("button[type=submit]").click()
    expect(geo.get_by_role("alert")).to_contain_text("经纬度")
    fill(geo, map_longitude=121)
    with p.expect_response("**/market-info") as geo_saved:
        geo.locator("button[type=submit]").click()
    assert geo_saved.value.status == 200
    expect(geo).to_be_hidden()
    upload = card.locator("[data-cover]")
    upload.locator("input[type=file]").set_input_files({
        "name": "local-test.png", "mimeType":"image/png", "buffer":picture(size=(230,380)),
    })
    expect(upload.locator("[data-preview]")).to_be_visible()
    upload.locator("button[type=submit]").click()
    expect(card.locator("[data-current-cover] canvas")).to_be_visible()
    shot(p, directory, "seller-upload")
    print("PASS supplier metadata edit, text and image draft controls, listing visibility, public coordinate pair, cover upload")
    return product["id"], gpu["id"]


def test_api(p, data, entry, directory, model_id):
    sign_in(p, entry, data.buyer_account, "buyer")
    expect(p.locator("[data-featured] a").first).to_be_visible()
    full(p, directory, "home")
    for key in ("low", "latest", "performance", "popular"):
        with p.expect_response("**/market/featured?tab=" + key) as updated:
            p.locator(f"[data-tab={key}]").click()
        assert updated.value.status == 200
        expect(p.locator("[data-featured] a")).to_have_count(len(updated.value.json()))
    p.locator("[data-start]").click()
    expect(p.locator("[name=q]")).to_be_focused()
    industries = ["games", "marketing", "design", "mobility", "ai", "training", "other"]
    for origin in (".industry-bar", "[data-solutions]"):
        items = p.locator(origin + " [data-industry]")
        expect(items).to_have_count(len(industries))
        displayed = items.evaluate_all("items => items.map(item => item.dataset.industry)")
        assert sorted(displayed) == sorted(industries)
        assert displayed[:4] == (industries[:4] if origin == ".industry-bar" else [*industries[:3], "ai"])
        for key in industries:
            p.locator(f"{origin} [data-industry={key}]").click()
            expect(p).to_have_url(entry + "#market/solutions")
            expect(p.locator("[data-industry][aria-pressed=true]")).to_have_attribute("data-industry", key)
            expect(p.locator("[name=task]")).to_have_value(key)
            expect(p.locator("[data-open-market]")).to_have_count(2)
            p.go_back()
            expect(p).to_have_url(entry + "#market")
    p.locator('[data-solutions] a[href="#market/solutions"]').click()
    expect(p.locator(".plans [data-industry]")).to_have_count(len(industries))
    p.locator(".industry-bar [data-industry=ai]").click()
    offers(p, p.locator("[data-open-market=TOKEN_API]").click)
    expect(p.locator("[name=industry]")).to_have_value("ai")
    p.goto(entry + "#market")
    p.locator("[data-vendor]").filter(has_text="Atlas · Lab").first.click()
    expect(p.locator("[name=supplier_id]")).to_have_value(data.models[0]["supplier_id"])
    p.goto(entry + "#market")
    form = p.locator("[data-search]")
    fill(form, market="TOKEN_API", q="Atlas-32B")
    form.locator("[data-advanced]").click()
    fill(form, service_region="SG", physical_region="ap-southeast-1", api_type="TEXT", currency="USD",
         unit="MILLION_TOKEN", monthly_input="10000000", monthly_output="2000000")
    response = offers(p, form.locator("button[type=submit]").first.click)
    assert p.url == entry + "#market/api"
    assert [r["monthly_estimate"] for r in response["items"]] == ["5.40", "5.70", "6.00", None]
    ids = [item["id"] for item in data.models]
    items = p.locator("[data-products] [data-product-item]")
    expect(items).to_have_count(4)
    expect(items.first).to_contain_text("5.40 USD")
    expect(items.last).to_contain_text("无法估算")
    expect(items.last).not_to_contain_text("0.00 USD")
    expect(items.first.locator(".offer-picture img")).to_be_visible()
    boxes = items.locator("[data-compare-id]")
    boxes.first.check()
    boxes.nth(1).check()
    expect(p.locator("[name=sort]")).to_have_value("estimate_asc")
    full(p, directory, "api")
    p.locator("button[data-language]").click()
    expect(items.first).to_contain_text("USD 5.40")
    expect(form.locator("[name=monthly_input]")).to_have_value("10,000,000")
    expect(boxes.nth(1)).to_be_checked()
    p.locator("[data-open-compare]").click()
    modal = p.locator("[data-compare]")
    expect(modal.locator("article")).to_have_count(2)
    for index in range(2):
        expect(modal.locator("article").nth(index)).to_contain_text(ids[index])
    expect(modal).to_contain_text("USD 5.70")
    expect(modal).to_contain_text("USD 0.00000078")
    expect(modal).to_contain_text("32,768")
    expect(modal.locator("article").first).to_contain_text("Quoted unit price × quantity")
    expect(modal.locator("article").nth(1)).to_contain_text("Quoted unit price × quantity")
    shot(p, directory, "api-compare-en")
    modal.locator("[data-remove]").first.click()
    expect(boxes.first).not_to_be_checked()
    p.locator("[data-clear]").click()
    expect(boxes.nth(1)).not_to_be_checked()
    p.locator("button[data-language]").click()
    submit = form.locator("button[type=submit]").last
    for incoming, outgoing, cheapest in (("0", "2000000", 2), ("10000000", "0", 1)):
        fill(form, monthly_input=incoming, monthly_output=outgoing)
        offers(p, submit.click)
        expect(boxes.first).to_have_attribute("data-compare-id", ids[cheapest])
        shot(p, directory, f"api-lowest-{cheapest}")
    fill(form, monthly_input="0.5")
    submit.click()
    expect(form.get_by_role("alert")).to_be_visible()
    fill(form, monthly_input="10000000", monthly_output="2000000", currency="")
    res = offers(p, submit.click)
    assert {r["currency"] for r in res["items"]} == {"USD", "CNY"}
    expect(p.locator("[name=sort]")).to_be_disabled()
    shot(p, directory, "api-currencies")
    fill(form, currency="USD", unit="")
    offers(p, submit.click)
    expect(p.locator("[name=sort]")).to_be_disabled()
    fill(form, q="Atlas Text", service_region="", physical_region="qa-central-1", unit="MILLION_TOKEN")
    offers(p, submit.click)
    expect(boxes).to_have_attribute("data-compare-id", model_id)
    items.locator("a").click()
    expect(p.locator("[data-listing-facts]")).to_contain_text("5.40 USD")
    expect(p.locator("[data-listing-facts]")).to_contain_text("65,536")
    expect(p.locator("[data-listing-facts]")).to_contain_text("报价单价 × 数量")
    expect(p.locator(".product-cost, .figma-price")).to_contain_text("5 USD")
    shot(p, directory, "model-detail")
    p.locator(".board-back,.figma-icon-link").click()
    expect(form.locator("[name=physical_region]")).to_have_value("qa-central-1")
    print("PASS recommendations, filters, 5.40 / 5.70 / 6.00 / missing, ID comparison, reorder by volumes, language, mixed currency and units, details")


def test_gpu(p, data, entry, directory, gpu_id, mobile):
    p.locator('.market-title a[href="#market/gpu"]').click()
    form = p.locator("[data-search]")
    items = p.locator("[data-products] [data-product-item]")
    boxes = items.locator("[data-compare-id]")
    expect(items).to_have_count(4)
    target = items.filter(has=p.locator(f'[data-compare-id="{gpu_id}"]'))
    expect(target).to_contain_text("已登记 32 卡")
    expect(target).to_contain_text("请选择租期")
    expect(target.locator("img.cover-image")).to_be_visible()
    target.locator(".cover-open").click()
    expect(p.locator("dialog canvas")).to_be_visible()
    p.keyboard.press("Escape")
    expect(p.locator("dialog")).to_have_count(0)
    expect(p.locator("[name=sort]")).to_be_disabled()
    submit = form.locator("button[type=submit]").last
    fill(form, currency="CNY", unit="GPU_HOUR", min_price="2.0", max_price="4.0")
    low, high = form.locator("[data-low]"), form.locator("[data-high]")
    expect(low).to_have_value("400")
    expect(high).to_have_value("800")
    high.press("End")
    low.press("Home")
    expect(form.locator("[name=min_price]")).to_have_value("0")
    expect(form.locator("[name=max_price]")).to_have_value("5")
    fill(form, min_price="2.00", max_price="5.00")
    offers(p, submit.click)
    expect(p.locator("[name=sort]")).to_have_value("price_asc")
    offers(p, lambda: p.locator("[name=sort]").select_option("price_desc"))
    boxes.first.check()
    target.locator("[data-compare-id]").check()
    full(p, directory, "gpu")
    offers(p, p.locator("[data-view=map]").click)
    expect(items).to_have_count(3)
    expect(p.locator(".geo-marker").first).to_be_visible()
    expect(p.locator("[data-products] .filter-hint")).to_contain_text("1 个报价未提供位置")
    expect(p.locator("[data-compare-id]:checked")).to_have_count(2)
    full(p, directory, "map")
    p.locator(".geo-marker").first.click()
    if p.locator(".market-dialog").count():
        p.locator("[data-index]").first.click()
    expect(p.locator("tr.mapped").first).to_be_visible()
    offers(p, p.locator("[data-view=list]").click)
    expect(p.locator("[data-compare-id]:checked")).to_have_count(2)
    fill(form, gpu_model="H800")
    offers(p, submit.click)
    offers(p, p.locator("[data-view=map]").click)
    expect(p.locator(".geo-marker")).to_have_count(0)
    expect(p.locator("[data-products]")).to_contain_text("匹配商品未提供公开位置")
    offers(p, p.locator("[data-view=list]").click)
    fill(form, gpu_model="No such GPU")
    offers(p, submit.click)
    expect(p.locator("[data-products]")).to_contain_text("暂无符合条件的商品")
    shot(p, directory, "gpu-empty")
    fill(form, q="H100", gpu_model="H100", service_region="华东 · 上海", physical_region="华东 · 上海")
    form.locator("summary").click()
    for offset, free in [(1, 0), (25, 8)]:
        date = data.start + timedelta(hours=offset)
        local = p.evaluate("""v=>{const d=new Date(v);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}""",
                           date.isoformat())
        fill(form, starts_at=local, duration_hours=2)
        res = offers(p, submit.click)
        assert res["total"] == 1 and res["items"][0]["available_gpus"] == free
        expect(target.locator("td").nth(4).locator("strong")).to_contain_text(str(free))
        shot(p, directory, "gpu-free-" + str(free))
        p.locator("[data-open-compare]").click()
        modal = p.locator("[data-compare]")
        offer = modal.locator("article").filter(has_text=gpu_id)
        expect(offer).to_contain_text("报价单价 × 卡数 × 小时")
        expect(offer).to_contain_text("所选租期无可订卡" if not free else "在售，可询价")
        expect(modal).to_contain_text("起租")
        if not free:
            shot(p, directory, "gpu-compare")
        p.keyboard.press("Escape")
        expect(p.locator(".market-dialog")).to_have_count(0)
    p.locator("[data-clear]").click()
    expect(p.locator("[data-open-compare]")).to_be_disabled()
    target.locator("a").click()
    expect(p.locator("[data-listing-facts]")).to_contain_text("起租")
    expect(p.locator("[data-listing-facts]")).to_contain_text("报价单价 × 卡数 × 小时")
    expect(p.locator("[data-listing-facts]")).to_contain_text("32")
    expect(p.locator("[data-listing-facts]")).to_contain_text("8")
    expect(p.locator(".product-hero img.cover-image,.figma-hero img.cover-image")).to_be_visible()
    shot(p, directory, "gpu-detail")
    p.get_by_text("发起询价", exact=True).click()
    expect(p.locator("[name=starts_at]")).to_have_value(local)
    expect(p.locator("[name=duration_hours]")).to_have_value("2")
    if mobile:
        p.locator(".figma-icon-link").click()
        expect(p.locator("[data-trust]")).to_be_visible()
    p.locator(".board-back,.figma-icon-link").click()
    expect(form.locator("[name=starts_at]")).to_have_value(local)
    expect(p.locator("[name=sort]")).to_have_value("price_desc")
    print("PASS cover roundtrip, GPU range sliders, sort, list/map with shared selections, empty state, rental 0 vs 8 of 32, RFQ prefill")


def run(client, browser, output):
    data = seed_market(client)
    base = str(client.base_url).rstrip("/") + "/"
    for width in (1440, 390):
        mobile = width == 390
        entry = base + ("mobile/" if mobile else "")
        directory = output / ("mobile" if mobile else "desktop")
        directory.mkdir()
        errors = []

        def launch():
            ctx = browser.new_context(
                viewport={"width": width, "height": 844 if mobile else 1024}, is_mobile=mobile,
                has_touch=mobile, locale="zh-CN", timezone_id="Asia/Shanghai",
            )
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
            page = ctx.new_page()
            page.set_default_timeout(6500)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
            return page

        seller, buyer = launch(), launch()
        try:
            model_id, gpu_id = edit_catalog(client, seller, data, entry, directory, mobile)
            test_api(buyer, data, entry, directory, model_id)
            test_gpu(buyer, data, entry, directory, gpu_id, mobile)
            assert not errors, errors
            print("PASS", directory.name, browser.version)
        except Exception:
            print("Browser errors", errors)
            shot(seller, directory, "seller-failure")
            shot(buyer, directory, "buyer-failure")
            raise
        finally:
            seller.context.close()
            buyer.context.close()


if __name__ == "__main__":
    main(run)
