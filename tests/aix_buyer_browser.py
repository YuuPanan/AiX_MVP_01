"""Browser contract for buyer pages, using only the loopback PostgreSQL fixture."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.aix02_authorization import create_company
from tests.aix05_compute import supplier_file
from tests.aix_market import listings
from tests.aix_market_browser import expect, main, offers, request, seed_market, shot, sign_in
from tests.aix_workspace_browser import sign_out


def plan_data(client, data):
    sku = data.gpus[0]
    seller, operator = data.seller, data.operator
    sid = sku["supplier_id"]
    path = f"/suppliers/{sid}"
    rights = supplier_file(client, sid, seller, "stage-two-rights")
    benchmark = supplier_file(client, sid, seller, "stage-two-benchmark")
    expiry = (datetime.now(UTC) + timedelta(days=95)).isoformat()
    evidence = request(
        client,
        "POST",
        path + "/evidences",
        seller,
        status=201,
        json={
            "kind": "COMPUTE_RIGHTS",
            "reference": rights,
            "valid_until": expiry,
        },
    ).json()
    request(
        client,
        "POST",
        f"/admin{path}/review",
        operator,
        json={"decision": "SUSPENDED", "reason": "Recheck local synthetic authorization"},
    )
    request(
        client,
        "POST",
        f"/admin{path}/review",
        operator,
        json={"decision": "APPROVED", "reason": "Additional long-term capacity · QA"},
    )
    request(
        client,
        "PUT",
        f"/admin/organizations/{data.customer}/procurement-regions",
        operator,
        json={"buyer_country": "CN", "deployment_countries": ["CN", "SG"]},
    )
    for p in data.models:
        request(
            client,
            "PUT",
            f"/admin/products/{p['id']}/region-scope",
            operator,
            json={"deployment_country": "SG", "service_countries": ["CN"]},
        )
    data.plans = []
    for index, region in enumerate(("SG", "CN", "US")):
        spec = {"gpu_model": "H100 SXM", "vram_gb": 80, "gpu_count": 1, "physical_region": region}
        payload = {
            "supplier_id": sid,
            "market": "COMPUTE",
            "name": f"H100 SXM · {region} QA",
            "currency": "USD",
            "unit": "GPU_HOUR",
            "unit_price": ["2.10", "2.30", "2.20"][index],
            "service_region": "CN",
            "specification": spec,
            "market_info": {
                "industry": "ai",
                "map_latitude": (1, 40, 38)[index],
                "map_longitude": (104, 116, -97)[index],
            },
        }
        gpu = request(client, "POST", "/products", seller, json=payload, status=201).json()
        data.plans.append(gpu)
        pid = gpu["id"]
        request(client, "POST", f"/products/{pid}/publish", operator, json={"evidence_id": evidence["id"]})
        request(
            client,
            "PUT",
            f"/admin/products/{pid}/region-scope",
            operator,
            json={"service_countries": ["CN"], "deployment_country": region},
        )
        pool = request(
            client,
            "POST",
            "/compute/resources",
            seller,
            status=201,
            json={
                **spec,
                "product_id": pid,
                "gpu_count": 8,
                "ownership_reference": rights,
                "benchmark_reference": benchmark,
                "rights_valid_until": expiry,
            },
        ).json()
        request(
            client,
            "POST",
            f"/compute/resources/{pool['id']}/verification",
            operator,
            json={"note": "QA verified capacity"},
        )


def check_layout(p):
    assert p.evaluate(
        """() => {
      const scroll = document.querySelector('.board-scroll,.figma-body');
      return document.documentElement.scrollWidth <= innerWidth && scroll.scrollWidth <= scroll.clientWidth+1 &&
        [...document.querySelectorAll('nav a,.workspace a')].every(a=>{
          const b=a.getBoundingClientRect();
          return b.height>=44 && a.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
        });
    }"""
    ), (p.url, p.viewport_size)
    assert p.locator(".buyer-avatar").first.evaluate(
        "el=>el.offsetWidth>=32 && el.parentElement.scrollWidth<=el.parentElement.clientWidth+1"
    )
    assert "\ue000" not in p.locator("body").inner_text()


def profile(p, entry, data, folder):
    p.locator('.workspace a[href="#profile"]').click()
    menu = p.locator("[data-buyer-menu]")
    expect(menu.locator(":scope > *")).to_have_count(6)
    expect(p.locator(".profile-account")).to_contain_text(data.buyer_account["email"])
    expect(p.locator(".profile-account .profile-monogram")).not_to_be_empty()
    if "/mobile/" in entry:
        expect(p.locator(".profile-cover")).to_contain_text("采购")
        expect(p.locator(".wordmark")).to_have_count(1)
        expect(p.locator(".profile-cover .wordmark")).to_have_attribute("href", "#market")
        for target in ("messages", "orders"):
            p.locator(f'.profile-actions a[href="#{target}"]').click()
            expect(p.locator("body")).to_have_attribute("data-page", target)
            p.locator('.workspace a[href="#profile"]').click()
            expect(menu).to_be_visible()
    else:
        account = p.locator(".profile-account").bounding_box()
        assert menu.bounding_box()["x"] >= account["x"] + account["width"]
    check_layout(p)
    shot(p, folder, "profile")
    menu.locator("summary").first.click()
    expect(menu.locator("[data-account-info]")).to_contain_text(data.buyer_account["email"])
    menu.locator("[data-notice-settings] summary").click()
    menu.locator("[data-inbox-default]").select_option("ORDERS")
    p.locator("select[data-language]").select_option("en")
    expect(menu.locator("[data-inbox-default]")).to_have_value("ORDERS")
    menu.locator("[data-help] summary").click()
    check_layout(p)
    shot(p, folder, "profile-en")
    scroll = p.locator(".board-scroll,.figma-body")
    scroll.evaluate("e => e.scrollTop = e.scrollHeight")
    p.locator('.workspace a[href="#profile"]').click()
    expect(scroll).to_have_js_property("scrollTop", 0)
    expect(menu.locator("[data-help] p").first).to_be_visible()
    expect(menu.locator("[data-release]")).to_be_visible()
    expect(menu.locator("[data-inbox-default]")).to_have_value("ORDERS")
    menu.locator('a[href="#wallet"]').click()
    p.wait_for_url("**/#wallet")
    expect(p.locator("[data-net]")).to_be_visible()
    p.locator('.workspace a[href="#messages"]').click()
    expect(p.locator("[data-inbox-filter=ORDERS]")).to_have_attribute("aria-pressed", "true")
    p.goto(entry + "#profile")
    expect(menu.locator("[data-inbox-default]")).to_have_value("ORDERS")
    p.locator("button[data-language]").click()
    print("PASS profile identity, six sections, inbox default and language", p.viewport_size)


def regions(p, entry, data, folder):
    p.locator('.workspace a[href="#profile"]').click()
    p.locator("[data-preferences]").click()
    form = p.locator("[data-regions]")
    expect(form.locator("input:checked")).to_have_count(0)
    policy = form.locator("[data-current-policy]")
    policy.locator("summary").click()
    expect(policy).to_contain_text(data.customer)
    expect(policy.locator("input,select,button")).to_have_count(0)
    expect(policy).to_contain_text("新加坡")
    form.locator("[name=find]").fill("Hong Kong")
    expect(form.locator("label:visible")).to_have_count(1)
    form.locator("[value=HK]").check()
    # Enter in search must not act as Save and exit the preferences page.
    form.locator("[name=find]").press("Enter")
    expect(form.locator("[type=submit]")).to_be_enabled()
    p.locator("button[data-language]").click()
    expect(form.locator("[name=find]")).to_have_value("Hong Kong")
    expect(policy).to_contain_text("Singapore")
    check_layout(p)
    shot(p, folder, "policy-en")
    policy.locator("summary").click()
    expect(form.locator("[value=HK]")).to_be_checked()
    form.locator("[name=find]").fill("")
    form.locator("[value=MO]").check()
    check_layout(p)
    shot(p, folder, "regions-en")
    p.locator("button[data-language]").click()
    form.locator("[type=submit]").click()
    expect(p.locator("[data-logout]")).to_be_visible()
    sign_out(p)
    sign_in(p, entry, data.buyer_account, "buyer")
    p.locator('nav a[href="#market/suppliers"]').click()
    expect(p.locator("[data-vendors] .empty-state")).to_be_visible()
    expect(p.locator("[data-products] .empty-state")).to_be_visible()
    p.goto(entry + "#profile/regions")
    expect(form.locator("input:checked")).to_have_count(2)
    form.locator("[value=CN]").check()
    check_layout(p)
    shot(p, folder, "regions-zh")
    form.locator("[type=submit]").click()
    expect(p.locator("[data-logout]")).to_be_visible()
    p.goto(entry + "#profile/regions")
    expect(form.locator("input:checked")).to_have_count(3)
    form.locator("[data-unset]").click()
    with p.expect_response("**/users/me/supplier-regions") as saved:
        form.locator("[type=submit]").click()
    assert saved.value.request.post_data_json == {"countries": None}
    expect(p.locator("[data-logout]")).to_be_visible()
    print("PASS bilingual region search, multi-select, re-login, visibility and unset", p.viewport_size)


def supplier_page(p, width, folder):
    nav = p.locator('nav a[href="#market/suppliers"]')
    nav.click()
    expect(p.locator(".vendor-card")).to_have_count(3)
    expect(p.locator(".vendor-cover img").first).to_be_attached()
    expect(nav).to_have_attribute("aria-current", "page")
    expect(p.locator("tr[data-product-item]").first).to_be_visible()
    if width in (320, 390):
        card = p.locator(".vendor-card").last
        grid = p.locator(".vendor-grid")
        for back in ("history", "link"):
            card.evaluate("e => e.scrollIntoView({block:'center', inline:'end', behavior:'instant'})")
            left, top = grid.evaluate("e => [e.scrollLeft, e.closest('.board-scroll').scrollTop]")
            assert left > 0
            card.click()
            expect(p.locator("[data-portfolio]")).to_be_visible()
            if back == "history":
                p.go_back()
            else:
                p.locator(".vendor-back").click()
            expect(p.locator("tr[data-product-item]").first).to_be_visible()
            p.wait_for_function("""([x,y]) => {
                const grid = document.querySelector('.vendor-grid');
                return Math.abs(grid.scrollLeft-x) <= 2 && Math.abs(grid.closest('.board-scroll').scrollTop-y) <= 2;
            }""", arg=[left, top])
    choose = p.locator("[data-inquire]")
    for lang, label in (("zh", "选择商品询价"), ("en", "Choose a product for inquiry")):
        expect(choose).to_have_text(label)
        check_layout(p)
        shot(p, folder, "suppliers-" + lang)
        choose.click()
        expect(p.locator(".vendor-offers [name=q]")).to_be_focused()
        assert p.url.endswith("#market/suppliers")
        p.locator("button[data-language]").click()
    offers(p, p.locator("[data-view=map]").click)
    expect(p.locator(".geo-marker").first).to_be_visible()
    offers(p, lambda: p.locator("[name=market]").select_option("TOKEN_API"))
    expect(p.locator(".is-api")).to_be_visible()
    expect(p.locator("[data-view=map]")).to_have_count(0)
    row = p.locator("tr[data-product-item]").first
    product_id = row.locator("[data-compare-id]").get_attribute("data-compare-id")
    inquiry = row.locator('a[href$="/quote"]')
    url = "#product/" + product_id + "/quote"
    expect(inquiry).to_have_attribute("href", url)
    inquiry.click()
    expect(p.locator("form[data-rfq],.figma-quote-form")).to_be_visible()
    assert p.url.endswith(url)
    print("PASS six targets, uploaded cover, GPU map, API and inquiry via ID", width)


def set_introduction(p, entry, data):
    sign_in(p, entry, data.seller_account, "supplier")
    sid = data.plans[0]["supplier_id"]
    p.goto(entry + "#supply/" + sid)
    editor = p.locator("[data-intro-editor]")
    editor.locator("summary").click()
    data.introduction = "Local QA <GPU> & compute services " + str(p.viewport_size["width"])
    field = editor.locator("textarea")
    field.fill(data.introduction)
    p.locator("button[data-language]").click()
    expect(field).to_have_value(data.introduction)
    with p.expect_response("**/suppliers/" + sid + "/introduction") as saved:
        editor.locator("[type=submit]").click()
    assert saved.value.status == 200 and saved.value.json()["introduction"] == data.introduction
    p.locator("button[data-language]").click()
    sign_out(p)
    print("PASS supplier edit and language-safe public text", p.viewport_size)


def vendor_path(p, entry, data, folder):
    p.goto(entry + "#market/suppliers")
    sid = data.gpus[0]["supplier_id"]
    p.locator(f'.vendor-card[href="#market/suppliers/{sid}"]').click()
    vendor = p.locator("[data-supplier-page]")
    expect(vendor).to_have_attribute("data-supplier-page", sid)
    expect(vendor.locator(".vendor-cover img")).to_be_visible()
    expect(vendor.locator("[data-introduction]")).to_have_text(data.introduction)
    expect(vendor.locator("[data-centers]")).to_contain_text("H100")
    expected = {p["id"] for p in [*data.gpus, *data.plans] if p["supplier_id"] == sid}
    links = vendor.locator("[data-product-item]")
    expect(links).to_have_count(len(expected))
    assert {link.get_attribute("href").split("/")[-1] for link in links.all()} == expected
    check_layout(p)
    shot(p, folder, "vendor")
    vendor.locator("[data-see-products]").click()
    pid = data.product
    vendor.locator(f'[href="#product/{pid}"]').click()
    expect(p.locator("[data-seller]")).to_have_attribute("href", "#market/suppliers/" + sid)
    tabs = p.locator("[data-product-tab]")
    expect(tabs).to_have_count(5)
    for key in ("overview", "spec", "pricing", "availability", "reviews"):
        p.locator(f'[data-product-tab="{key}"]').click()
        expect(p.locator(f'[data-fact-panel="{key}"]')).to_be_visible()
        expect(p.locator("[data-fact-panel]:visible")).to_have_count(1)
        check_layout(p)
    reviews = p.locator("[data-fact-panel=reviews]")
    expect(reviews).to_contain_text("暂无评价")
    p.locator("button[data-language]").click()
    expect(reviews).to_contain_text("No reviews")
    shot(p, folder, "reviews-en")
    p.locator("[data-contact]").click()
    expect(p.locator(".chat-target")).to_be_visible()
    selected = p.locator("[data-reply-context]")
    if selected.count():
        assert selected.input_value() == p.url.rsplit("/", 1)[1]
        assert "L40S" in selected.locator("option:checked").inner_text()
    p.goto(entry + "#market/suppliers/" + sid)
    new = data.plans[1]
    # A late offer used to push both actions away between pointer down and up.
    product_link = vendor.locator(f'[href="#product/{new["id"]}"]')
    expect(product_link).to_be_visible()
    held = []
    lookup = f'**/market/offers?*ids={new["id"]}*'
    p.route(lookup, lambda route: held.append(route), times=1)
    with p.expect_request(lookup):
        product_link.click()
    expect(p.locator("[data-listing-facts] [role=status]")).to_be_visible()
    actions = p.locator("[data-contact], .item-actions summary, .figma-actions a")
    expect(actions).to_have_count(2)
    expect(actions.first).to_be_hidden()
    expect(actions.last).to_be_hidden()
    assert len(held) == 1
    held[0].continue_()
    expect(actions.first).to_be_visible()
    expect(actions.last).to_be_visible()
    p.locator("[data-product-tab=availability]").click()
    check = p.locator("[data-check-time]")
    check.locator("[name=check_hours]").fill("72")
    check.locator("[type=submit]").click()
    expect(check.locator("output")).to_contain_text("8")
    p.locator("[data-contact]").click()
    expect(p.locator("form[data-rfq],.figma-quote-form")).to_be_visible()
    assert new["id"] in p.url
    expect(p.locator("[name=duration_hours]")).to_have_value("72")
    p.locator("button[data-language]").click()
    print("PASS supplier → product → five tabs, empty reviews, scoped contact or first inquiry", p.viewport_size)


def solutions(p, data, folder, send):
    p.locator('nav a[href="#market/solutions"]').click()
    form = p.locator("[data-usage]")
    api = p.locator("[data-api-cost]")
    gpu = p.locator("[data-gpu-cost]")
    expect(api).to_be_visible()
    expect(form).to_be_hidden()
    shot(p, folder, "solutions-summary")
    p.locator("[data-adjust]").click()
    form.locator("[name=model]").select_option(data.models[0]["id"])
    form.locator("[name=gpu]").select_option(data.plans[0]["id"])
    expect(api).to_contain_text("$54.00")
    expect(gpu).to_contain_text("$1,512.00")
    for name in ("model", "gpu"):
        field = form.locator(f"[name={name}]")
        expect(field).to_have_attribute("aria-describedby", "plan-" + name)
        expect(form.locator("#plan-" + name)).to_have_text(field.locator("option:checked").text_content())
    # An invalid estimate must not leave the previous product beside the new selection.
    form.locator("[name=gpu_count]").fill("0")
    expect(gpu).to_have_count(0)
    choice = form.locator("[name=gpu]")
    choice.select_option(data.plans[1]["id"])
    expect(form.locator("#plan-gpu")).to_have_text(choice.locator("option:checked").text_content())
    expect(gpu).to_have_count(0)
    choice.select_option(data.plans[0]["id"])
    form.locator("[name=gpu_count]").fill("1")
    expect(gpu).to_contain_text("$1,512.00")
    expect(p.locator("[data-match] .blocked").first).to_be_attached()
    check_layout(p)
    shot(p, folder, "solutions")
    form.locator("[name=monthly_input]").fill("200000000")
    form.locator("[name=gpu_count]").fill("2")
    expect(api).to_contain_text("$84.00")
    expect(gpu).to_contain_text("$3,024.00")
    form.locator("[name=duration_hours]").fill("24")
    expect(gpu).to_contain_text("$100.80")
    boxes = p.locator("[data-match] [data-compare-id]")
    compare = p.locator("[data-open-compare]")
    clear = p.locator("[data-clear]")
    expect(clear).to_be_disabled()
    boxes.first.check()
    expect(compare).to_be_disabled()
    boxes.nth(1).check()
    compare.click()
    dialog = p.locator("[data-compare]")
    expect(dialog.locator("[data-compare-product]")).to_have_count(2)
    for key in ("gpu_count", "duration_hours", "starts_at"):
        expect(dialog.locator(f"[name={key}]")).to_have_value(form.first.locator(f"[name={key}]").input_value())
    p.keyboard.press("Escape")
    boxes.nth(2).check()
    if boxes.count() > 3:
        expect(boxes.nth(3)).to_be_disabled()
    ids = p.locator("[data-compare-id]:checked").evaluate_all("xs=>xs.map(x=>x.dataset.compareId)")
    search = p.locator("[data-plan-search]")
    search.fill("no-such-local-gpu")
    expect(boxes).to_have_count(0)
    search.fill("")
    expect(p.locator("[data-compare-id]:checked")).to_have_count(3)
    compare.click()
    columns = dialog.locator("[data-compare-product]")
    expect(columns).to_have_count(3)
    assert columns.evaluate_all("xs=>xs.map(x=>x.dataset.compareProduct)") == ids
    shot(p, folder, "solutions-compare")
    columns.first.locator("[data-remove]").click()
    expect(columns).to_have_count(2)
    dialog.locator("[data-clear-all]").click()
    expect(p.locator("[data-compare-id]:checked")).to_have_count(0)
    boxes.first.check()
    clear.click()
    expect(clear).to_be_disabled()
    p.locator("[data-available]").check()
    expect(p.locator("[data-match] .blocked")).to_have_count(0)
    p.locator("button[data-language]").click()
    expect(form.locator("[name=gpu_count]")).to_have_value("2")
    expect(gpu).to_contain_text("$100.80")
    check_layout(p)
    shot(p, folder, "solutions-en")
    form.locator("[name=required_deployment_country]").select_option("SG")
    expect(p.locator("[data-match]")).to_have_count(1)
    p.locator("[data-match] a").last.click()
    expect(p.locator("[name=duration_hours]")).to_have_value("24")
    expect(p.locator("[name=gpu_count]")).to_have_value("2")
    assert data.plans[0]["id"] in p.url
    expect(p.locator("form [data-required-region]")).to_contain_text("Singapore")
    shot(p, folder, "strict-rfq")
    if send:
        with p.expect_response(lambda r: r.url.endswith("/rfqs") and r.request.method == "POST") as sent:
            p.locator("form[data-rfq],.figma-quote-form").locator("[type=submit]").click()
        assert sent.value.status == 201, sent.value.text()
        row = sent.value.json()
        assert row["product_id"] == data.plans[0]["id"] and row["required_deployment_country"] == "SG"
        assert row["compute_schedule"]["gpu_count"] == 2 and row["compute_schedule"]["duration_hours"] == 24
        expect(p.locator("body")).to_contain_text("Singapore")
        print("PASS strict SG inquiry, exact product and rental", p.viewport_size)
    print("PASS 54.00/1512.00, 84.00/3024.00, 24-hour charge, region and exact GPU prefill", p.viewport_size)


def strict_vendor(p, entry, data, folder):
    p.goto(entry + "#market/suppliers")
    form = p.locator(".vendor-offers form")
    # Complete the initial API query before listening for the market change.
    expect(p.locator(".vendor-offers [data-products]:not([aria-busy]) tr[data-product-item]").first).to_be_visible()
    result = offers(p, lambda: form.locator("[name=market]").select_option("COMPUTE"))
    assert {item["market"] for item in result["items"]} == {"COMPUTE"}
    form.locator("[data-advanced]").click()
    form.locator(".filter-more summary").click()
    form.locator("[name=required_deployment_country]").select_option("SG")
    offers(p, form.locator("[type=submit]").first.click)
    sg, cn, _ = data.plans
    sid = sg["supplier_id"]
    p.locator(f'.vendor-card[href="#market/suppliers/{sid}"]').click()
    portfolio = p.locator("[data-portfolio]")
    expect(portfolio.locator(f'[href="#product/{cn["id"]}"] .blocked')).to_be_visible()
    expect(portfolio.locator(f'[href="#product/{sg["id"]}"] .eligible')).to_be_visible()
    expect(portfolio.locator("[data-required-region]")).to_contain_text("Singapore")
    portfolio.locator(f'[href="#product/{cn["id"]}"]').click()
    expect(p.locator("[data-blocked-inquiry]")).to_be_visible()
    expect(p.locator("[data-rfq]")).to_have_count(0)
    shot(p, folder, "strict-supplier")
    p.locator("[data-seller]").click()
    portfolio.locator(f'[href="#product/{sg["id"]}"]').click()
    expect(p.locator(".eligibility.eligible")).to_be_visible()
    if p.viewport_size["width"] <= 768:
        p.locator("a.figma-cta").click()
    expect(p.locator("form [data-required-region]")).to_contain_text("Singapore")
    print("PASS strict region survives vendor, blocked details, return and eligible inquiry", p.viewport_size)


def compare(p, entry, data, folder, send=False):
    p.goto(entry + "#market/api")
    ids = [item["id"] for item in data.models[:3]]
    for pid in ids:
        p.locator(f'[data-compare-id="{pid}"]').check()
    p.locator("[data-open-compare]").click()
    dialog = p.locator("[data-compare]")
    expect(dialog.locator("article")).to_have_count(3)
    photo = dialog.locator("article").first.locator(".compare-photo img")
    expect(photo).to_be_visible()
    assert photo.evaluate(
        "el=>el.getBoundingClientRect().bottom <= el.closest('article').querySelector('header').getBoundingClientRect().top+1"
    )
    photo.click()
    p.locator(".cover-viewer button").click()
    expect(dialog.locator("[name=monthly_input]")).to_be_hidden()
    dialog.locator("summary").click()
    dialog.locator("[name=monthly_input]").fill("200000000")
    expect(dialog.locator("article").first).to_contain_text("84.00")
    expect(dialog.locator("article").nth(1)).to_contain_text("82.00")
    expect(dialog.locator("article").last).to_contain_text("100.00")
    dialog.locator("[data-language]").select_option("en")
    assert dialog.locator("article").evaluate_all("els=>els.map(el=>el.dataset.compareProduct)") == ids
    assert dialog.locator("article").evaluate_all("els=>new Set(els.map(el=>el.offsetLeft)).size===3")
    dialog.locator("summary").click()
    shot(p, folder, "compare-api")
    dialog.locator("[data-remove]").last.click()
    expect(dialog.locator("article")).to_have_count(2)
    if send:
        dialog.locator("[data-batch]").click()
        for field in dialog.locator("[data-batch-form] [type=number]").all():
            field.fill("22")
        dialog.locator("[name=requirements]").fill("Two independent API requests")
        posted = []

        def collect(r):
            if r.method == "POST" and r.url.endswith("/rfqs"):
                posted.append(r.post_data_json)

        p.on("request", collect)
        dialog.locator("[data-batch-form] [type=submit]").dblclick()
        expect(dialog.locator('[data-outcomes] a[href^="#rfqs/"]')).to_have_count(2)
        assert [row["product_id"] for row in posted] == ids[:2]
        assert all(row["quantity"] == "22" and "amount" not in row and "unit_price" not in row for row in posted)
        p.remove_listener("request", collect)
        shot(p, folder, "separate-rfqs")
    p.keyboard.press("Escape")
    p.locator("[data-clear]").click()
    expect(p.locator("[data-compare-id]:checked")).to_have_count(0)
    p.goto(entry + "#market/gpu")
    for sku in data.plans[:2]:
        p.locator(f'[data-compare-id="{sku["id"]}"]').check()
    p.locator("[data-open-compare]").click()
    expect(dialog.locator("article")).to_have_count(2)
    dialog.locator("summary").click()
    dialog.locator("[name=duration_hours]").fill("168")
    expect(dialog.locator("article").first).to_contain_text("352.80")
    expect(dialog.locator("article").last).to_contain_text("386.40")
    dialog.locator("summary").click()
    shot(p, folder, "compare-gpu")
    dialog.locator("[data-clear-all]").click()
    expect(p.locator("[data-compare-id]:checked")).to_have_count(0)
    p.locator("[data-language]").first.click()
    print("PASS 3-column IDs, all costs refresh, remove, clear, GPU rental, batch", send, p.viewport_size)


def paging(client, p, entry, data, folder):
    for index in range(3):
        org, seller = create_company(client, data.operator, f"QA page {index}")
        listings(client, org, seller, data.operator, f"Paging {index}")
    p.goto(entry + "#market/api")
    form = p.locator("[data-search]")
    submit = form.locator("button[type=submit]").first
    boxes = p.locator("[data-products] [data-compare-id]")
    expect(boxes.first).to_be_visible()
    form.locator("[name=q]").fill("Atlas-32B")
    first = offers(p, submit.click)
    assert first["total"] == 28 and len(first["items"]) == 25
    boxes.first.check()
    second = offers(p, p.locator("[data-products] [data-next]").click)
    assert len(second["items"]) == 3
    boxes.last.check()
    pair = [first["items"][0], second["items"][-1]]
    form.locator("[name=q]").fill(pair[0]["name"])
    offers(p, submit.click)
    expect(boxes).to_have_count(1)
    expect(boxes).to_be_checked()
    p.locator("button[data-language]").click()
    p.locator("[data-open-compare]").click()
    cards = p.locator("[data-compare] [data-compare-product]")
    expect(cards).to_have_count(2)
    for i, row in enumerate(pair):
        expect(cards.nth(i)).to_have_attribute("data-compare-product", row["id"])
        expect(cards.nth(i)).to_contain_text(row["name"])
    shot(p, folder, "paging")
    cards.last.locator("a").click()
    expect(p.locator("[data-seller]")).to_have_attribute("href", "#market/suppliers/" + pair[1]["supplier_id"])
    assert p.url == entry + "#product/" + pair[1]["id"]
    print("PASS 28 items, two pages, filter and language, both IDs and supplier-specific detail")


def upload_cover(client, product, seller, filename="list.jpg"):
    image = (Path("AIX-UI-SVG-Sources/app/mobile-assets") / filename).read_bytes()
    request(
        client,
        "POST",
        f"/suppliers/{product['supplier_id']}/products/{product['id']}/cover",
        {**seller, "X-Filename": "QA.jpg", "Content-Type": "image/jpeg"},
        content=image,
        status=204,
    )


def run(client, browser, out):
    data = seed_market(client)
    plan_data(client, data)
    base = str(client.base_url).rstrip("/") + "/"
    for g, seller in ((data.gpus[0], data.seller), (data.models[0], data.model_seller)):
        upload_cover(client, g, seller)
    for width in (1440, 320, 768, 390, 1280):
        mobile = width <= 768
        entry = base + ("mobile/" if mobile else "")
        folder = out / str(width)
        folder.mkdir()
        ctx = browser.new_context(
            is_mobile=mobile,
            has_touch=mobile,
            viewport={"width": width, "height": 844 if width < 768 else 960},
            locale="zh-CN",
        )
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        p = ctx.new_page()
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("console", lambda m: errors.append(m.text) if "Missing translation" in m.text else None)
        try:
            if width in (1440, 390):
                set_introduction(p, entry, data)
            sign_in(p, entry, data.buyer_account, "buyer")
            profile(p, entry, data, folder)
            regions(p, entry, data, folder)
            supplier_page(p, width, folder)
            vendor_path(p, entry, data, folder)
            p.goto(entry + "#market")
            compare(p, entry, data, folder, send=width in (1440, 390))
            solutions(p, data, folder, send=width in (390, 1280))
            strict_vendor(p, entry, data, folder)
            if width == 1280:
                paging(client, p, entry, data, folder)
            assert not errors, errors
        except Exception:
            print("Browser errors", errors)
            shot(p, folder, "failure")
            raise
        finally:
            ctx.close()


if __name__ == "__main__":
    main(run)
