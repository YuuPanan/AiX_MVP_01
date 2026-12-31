from pathlib import Path
import json, os, runpy, socket, sys, threading, time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.testclient import TestClient
import uvicorn
if os.environ.get("AIX_QA_BROWSER_DEPS"):
    sys.path.insert(0, os.environ["AIX_QA_BROWSER_DEPS"])
from playwright.sync_api import expect, sync_playwright

root=Path(__file__).resolve().parents[1]
evidence=os.environ.get("AIX_QA_EVIDENCE_DIR")
if evidence:
    evidence=Path(evidence).resolve()
    evidence.mkdir(parents=True,exist_ok=True)
app=FastAPI()
runpy.run_path(str(root / "aix" / "portal.py"))["install_portal"](app)

calls=[]
product=dict(id="qa-compute",supplier_id="qa-vendor",supplier_name="QA Compute",market="COMPUTE",name="QA H100",unit="GPU_HOUR",unit_price="2.10",currency="USD",service_region="QA region",specification=dict(gpu_model="H100",gpu_count=8,vram_gb=80,physical_region="qa-1"))
token=dict(product,id="qa-token",name="QA Model",market="TOKEN_API",unit="REQUEST",specification=dict(model="qa-text",model_version="v1"))
products=[product]+[dict(product,id=f"qa-compute-{i}",name=f"QA A100 {i}",service_region=f"region-{i}") for i in range(1,4)]
qa_id="qa-buyer"


def workspace(org, name, mode, role, personal=False):
    return dict(organization_id=org, name=name, mode=mode, role=role, personal=personal, registration_country=None)


def personal(account):
    return workspace(f"qa-personal-{account}", "个人采购", "buyer", "OWNER", True)


profiles = {
    "buyer": [workspace(qa_id, "QA Buyer", mode, "OWNER") for mode in ("buyer", "supplier")] + [personal("buyer")],
    "finance": [workspace(qa_id, "QA Buyer", "finance", "FINANCE"), personal("finance")],
    "independent": [personal("independent")],
    "operator": [workspace(None, "平台运营", "operator", "OPERATOR")],
}
current = {}
rfq_id="a0000000-0000-4000-8000-000000000025"
rfq=dict(id=rfq_id,buyer_organization_id=qa_id,supplier_organization_id="qa-vendor-org",
         product_id=product["id"],state="SUBMITTED",quantity="48",requirements="QA only",
         created_at="2026-12-08T00:00:00Z")
# Keep the target outside the first page to distinguish exact lookup from filtering visible cards.
inquiries=[dict(rfq,id=f"a0000000-0000-4000-8000-{i:012d}") for i in range(25)] + [rfq]
assets=root/"AIX-UI-SVG-Sources"/"app"/"mobile-assets"
phone_sizes = [(320, 568), (390, 844), (430, 932), (440, 956), (844, 390), (568, 320)]


def check_phone_layout(tab, *, navigation=True):
    original = tab.viewport_size
    for width, height in phone_sizes:
        tab.set_viewport_size({"width": width, "height": height})
        assert tab.evaluate("""(navigation) => {
            const doc = document.documentElement;
            const scroll = document.querySelector('.board-scroll,.figma-body');
            if (document.querySelector('.source-art,svg text')) return false;
            if (doc.scrollWidth > innerWidth || doc.scrollHeight > innerHeight ||
                scroll.scrollWidth > scroll.clientWidth) return false;
            const nav = document.querySelector('nav[aria-label="主导航"]');
            if (navigation && (!nav || nav.getBoundingClientRect().bottom > innerHeight + 1 ||
                scroll.getBoundingClientRect().bottom > nav.getBoundingClientRect().top + 1)) return false;
            return [...document.querySelectorAll('nav a,.workspace a,.board-header a,.board-header button,.figma-header a,.figma-header button')]
                .filter(el => !el.closest('.market-links') || el.getClientRects().length)
                .every(el => {
                    const b = el.getBoundingClientRect();
                    return b.height >= 44 && el.contains(document.elementFromPoint(b.x+b.width/2, b.y+b.height/2));
                });
        }""", navigation), (tab.url, width, height)
    tab.set_viewport_size(original)


with TestClient(app) as c:
    assert 'class="aix-mobile"' not in c.get("/").text
    assert 'class="aix-mobile"' in c.get("/mobile/").text
    assert c.head("/mobile/").status_code==200 and c.get("/source/").status_code==200
    for file in assets.iterdir():
        r=c.get("/mobile/assets/"+file.name)
        assert r.content==file.read_bytes() and r.headers["x-content-type-options"]=="nosniff"
        assert c.head("/mobile/assets/"+file.name).status_code==200
    assert c.get("/mobile/assets/mobile.html").status_code==404

@app.api_route("/api/v1/{part:path}",methods=["GET","POST"])
async def fixture(part:str, request:Request):
    if part=="auth/register" and request.method=="POST":
        registration = await request.json()
        name, domain = registration["email"].split("@")
        assert domain == "example.test" and name not in profiles
        if registration["intent"] == "join":
            assert registration["invitation_code"] == "qa-profile-invitation"
            profiles[name] = [workspace(qa_id, "Z 企业", "buyer", "BUYER")]
        else:
            assert registration["intent"] == "buyer" and "invitation_code" not in registration
            profiles[name] = [personal(name)]
        return JSONResponse({"id":name},201)
    if part=="auth/login":
        email = (await request.json())["email"]
        for name in profiles:
            if email == f"{name}@example.test":
                current[name] = profiles[name][0]
                return {"access_token":f"qa-{name}-local-only"}
    authorization = request.headers.get("authorization")
    account = next((name for name in profiles if authorization == f"Bearer qa-{name}-local-only"), None)
    if account is None:
        return JSONResponse({"detail":"test authorization required"},401)
    operator = account == "operator"
    options = profiles[account]
    if part == "auth/workspaces":
        return {"user":dict(id=account,email=f"{account}@example.test",is_operator=operator),
                "options":options, "current":current[account] if current[account] in options else None}
    if part == "auth/workspace" and request.method == "POST":
        body = await request.json()
        for option in options:
            if body == {key:option[key] for key in ("organization_id", "mode")}:
                current[account] = option
                return option
        return JSONResponse({"detail":"Workspace not permitted"},403)
    if part=="organization-invitations/accept" and request.method=="POST":
        assert (await request.json()) == {"invitation_code":"qa-profile-invitation"}
        current[account] = workspace(qa_id, "Z 企业", "buyer", "BUYER")
        options[:] = [item for item in options if not item["personal"]] + [current[account]]
        return JSONResponse({"role":"BUYER","organization_id":qa_id},201)
    if part in ("auth/logout", "auth/password/change") and request.method=="POST": return Response(status_code=204)
    if part==f"organizations/{current[account]['organization_id']}/supplier-overview":
        return {"active_orders":0,"pending_quotes":0,"completed_orders":0,"published_products":0,
                "as_of":"2026-12-20T12:00:00Z","resources":[]}
    if part==f"organizations/{current[account]['organization_id']}/supplier-analytics":
        return {"start":"2026-11-21","as_of":"2026-12-20T12:00:00Z","series":[]}
    if part in ("orders", f"organizations/{qa_id}/supplier-orders"): return []
    if part==f"organizations/{qa_id}/supplier-notifications":
        return {"items":[],"next_before_id":None}
    if part=="admin/orders/exception-list": return {"items":[],"total":0}
    if part=="admin/intake": return {"paused":False}
    if part=="organizations" and request.method=="POST":
        if not operator: return JSONResponse({"detail":"Operator required"},403)
        body = await request.json()
        assert body == {"name":"QA Enterprise", "registration_country":"CN", "owner_email":"owner@example.test"}
        return JSONResponse({"id":"qa-new-enterprise"},201)
    if part=="suppliers" and request.method=="POST":
        body = await request.json()
        assert body["organization_id"] == current[account]["organization_id"] and current[account]["personal"]
        current[account] = dict(current[account], mode="supplier")
        options.append(current[account])
        return JSONResponse({"id":"personal-supplier"},201)
    if part=="suppliers": return []
    if part==f"organizations/{qa_id}/invitations" and request.method == "POST" and current[account]["role"] == "OWNER":
        return {"invitation_code":"qa-profile-invitation"}
    if part=="market/directory":
        return dict(suppliers=[], service_regions=["QA region"], physical_regions=[], gpu_models=["H100"], prices={})
    if part=="market/featured": return products
    if part=="market/offers":
        items = [token] if request.query_params.get("market")=="TOKEN_API" else products
        q = request.query_params.get("q","").lower()
        region = request.query_params.get("service_region","")
        matched = [dict(p, registered_gpus=8) for p in items if (not q or q in p["name"].lower()) and
                   (not region or p["service_region"] == region)]
        if "ids" in request.query_params:
            matched = [p for p in matched if p["id"] in request.query_params["ids"].split(",")]
        return dict(items=matched, total=len(matched), unmapped=0)
    if part=="products":
        items=[token] if request.query_params.get("market")=="TOKEN_API" else products
        q=request.query_params.get("q","").lower()
        region=request.query_params.get("service_region","")
        return [p for p in items if (not q or q in p["name"].lower()) and (not region or p["service_region"]==region)]
    if part=="products/qa-compute": return product
    if part=="products/qa-token": return token
    if part=="suppliers/qa-vendor/public-profile": return {"name":"QA Compute","verified":True}
    if part=="rfqs" and request.method=="POST":
        calls.append(await request.json())
        if len(calls)==1: return JSONResponse({"detail":"QA mock rejection"},422)
        return JSONResponse({"id":rfq_id},201)
    if part=="rfqs":
        buyer_state=request.query_params.get("buyer_status")
        state=buyer_state or request.query_params.get("state")
        exact=request.query_params.get("rfq_id")
        offset=int(request.query_params.get("offset",0))
        limit=int(request.query_params.get("limit",25))
        matches=[item for item in inquiries if state in (None,"ALL",item["state"]) and (not exact or item["id"]==exact)]
        if buyer_state:
            matches=[dict(item,overview=dict(total=len(matches),status=item["state"],quoted_until=None,
                                            supplier_name=product["supplier_name"], product_name=product["name"],
                                            unit=product["unit"], market=product["market"])) for item in matches]
        return matches[offset:offset+limit]
    if part==f"rfqs/{rfq_id}" and request.query_params.get("organization_id")==qa_id:
        return rfq
    if part==f"rfqs/{rfq_id}/quotes": return []
    if part==f"rfqs/{inquiries[0]['id']}" and request.query_params.get("organization_id")==qa_id:
        return inquiries[0]
    peer = dict(rfq_id=inquiries[0]["id"],order_id=None,product_name=product["name"],state=rfq["state"])
    if part==f"organizations/{qa_id}/buyer-inbox":
        return {"items":[dict(peer,key="qa-vendor-org",peer_name="QA Compute",updated_at=rfq["created_at"],
                              body=None,unread_count=0)],"next_cursor":None}
    if part==f"rfqs/{inquiries[0]['id']}/messages":
        return {"messages":[],"next_before_id":None,"can_send":True,"peer_name":"QA Compute","contexts":[peer]}
    return JSONResponse({"detail":"No fixture for "+part},404)

sock=socket.socket()
sock.bind(("127.0.0.1",0))
origin=f"http://127.0.0.1:{sock.getsockname()[1]}"
server=uvicorn.Server(uvicorn.Config(app,log_level="error"))
th=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
th.start()
try:
    for _ in range(100):
        if server.started: break
        time.sleep(.05)
    assert server.started
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.environ.get("AIX_QA_CHROME"),args=["--disable-background-networking"])
        page=browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
        errors=[]
        page.on("pageerror",lambda failure:errors.append(str(failure)))
        page.route("**/*",lambda route:route.continue_() if route.request.url.startswith(origin+"/") else route.abort())
        page.goto(origin+"/mobile/#profile")
        page.locator("input[name=email]").fill("buyer@example.test")
        page.locator("input[name=password]").fill("QA-demo-password-only")
        page.locator("form[data-auth] button[type=submit]").click()
        expect(page).to_have_url(origin+"/mobile/#market")
        page.locator("a[data-market=COMPUTE]").click()
        expect(page.get_by_text("QA H100",exact=True)).to_be_visible()
        for index in range(3):
            page.locator("[data-compare-id]").nth(index).check()
        expect(page.locator(".selection-bar")).to_contain_text("已选 3 个报价")
        expect(page.locator("[data-compare-id]").nth(3)).to_be_disabled()
        page.locator("[data-open-compare]").click()
        expect(page.locator("[data-compare] article")).to_have_count(3)
        page.get_by_role("button", name="关闭").click()
        page.get_by_role("button",name="清空比较").click()
        expect(page.locator("[data-compare]")).to_be_hidden()
        page.locator("input[name=service_region]").fill("region-3")
        page.get_by_role("button",name="应用筛选").click()
        expect(page.get_by_text("QA A100 3")).to_be_visible()
        expect(page.get_by_text("QA H100")).to_have_count(0)
        page.locator("input[name=service_region]").fill("")
        page.get_by_role("button",name="应用筛选").click()
        expect(page.get_by_text("QA H100")).to_be_visible()
        page.locator("select[name=market]").select_option("TOKEN_API")
        expect(page.get_by_text("QA Model")).to_be_visible()
        page.locator("select[name=market]").select_option("COMPUTE")
        expect(page.get_by_text("QA H100")).to_be_visible()
        page.locator("input[name=q]").fill("no fixture")
        page.get_by_role("button",name="搜索",exact=True).click()
        expect(page.get_by_text("暂无符合条件的商品。")).to_be_visible()
        page.locator("input[name=q]").fill("H100")
        page.get_by_role("button",name="搜索",exact=True).click()
        expect(page.get_by_text("QA H100")).to_be_visible()
        for name in ["market","product","quote"]:
            screen = page.locator(".board" if name == "market" else ".figma-screen")
            expect(screen).to_be_visible()
            screen.locator("img").evaluate_all("ims => Promise.all(ims.map(img => img.decode()))")
            assert screen.locator("img").evaluate_all("(ims) => ims.every(x => x.complete && x.naturalWidth > 0)")
            assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
            if evidence:
                page.screenshot(path=evidence / (name + ".png"))
            if name=="market": page.locator('[data-products] a[href="#product/qa-compute"]').click()
            if name=="product": page.get_by_role("link",name="发起询价").click()
        page.get_by_role("button",name="增加 GPU").click()
        expect(page.locator("input[name=gpu_count]")).to_have_value("2")
        expect(page.locator("[data-quote-estimate]")).to_have_text("100.8 USD")
        page.locator("textarea[name=requirements]").fill("QA only")
        page.get_by_role("button",name="提交询价").click()
        expect(page.get_by_role("alert")).to_have_text("请求失败（422）")
        expect(page.get_by_text("QA mock rejection")).to_have_count(0)
        page.locator("button[data-language]").click()
        expect(page.get_by_role("alert")).to_have_text("Request failed (422)")
        expect(page.locator("textarea[name=requirements]")).to_have_value("QA only")
        page.locator("button[data-language]").click()
        assert len(calls)==1
        page.get_by_role("button",name="提交询价").click()
        expect(page).to_have_url(origin+f"/mobile/#rfqs/{rfq_id}")
        actual=calls[-1]
        assert len(calls)==2 and actual["organization_id"]==qa_id and actual["product_id"]==product["id"]
        assert actual["compute_schedule"]["gpu_count"]==2 and actual["compute_schedule"]["duration_hours"]==24
        assert "T" in actual["compute_schedule"]["starts_at"] and not errors, errors

        def check_nav(tab, active):
            nav = tab.get_by_role("navigation", name="主导航")
            expect(tab.locator("body")).to_have_attribute("data-page", active)
            expect(nav).to_be_visible()
            selected = tab.locator('.workspace a[aria-current=page], nav[aria-label="主导航"] a[aria-current=page]')
            if active == "supply":
                expect(tab.locator(".workspace .wordmark")).to_have_attribute("href", "#supply")
            expect(selected).to_have_count(1)
            mobile_supplier = "/mobile/" in tab.url and tab.locator("body").get_attribute("data-mode") == "supplier"
            parent = active if mobile_supplier else {"quotes": "rfqs", "monitor": "orders"}.get(active, active)
            expect(selected).to_have_attribute("href", "#" + parent)
            profile = tab.locator('.workspace a[href="#profile"]')
            expect(profile).to_have_accessible_name("个人")
            if tab.locator("body").get_attribute("data-mode") == "buyer":
                assert nav.locator("a:visible").evaluate_all("a => a.map(e => e.hash)") == [
                    "#market", "#market/suppliers", "#market/solutions", "#rfqs", "#orders", "#wallet",
                ]
            assert nav.locator("a:visible").evaluate_all("""links => {
                const boxes = links.map(link => link.getBoundingClientRect());
                const columns = document.body.dataset.mode === 'buyer' && innerWidth < 600 ? 3 : boxes.length;
                return boxes.every((box, i) => box.width > 0 && box.top === boxes[i-i%columns].top &&
                    box.left >= 0 && box.right <= innerWidth + 1 && (i%columns===0 || box.left >= boxes[i-1].right - 1) &&
                    (i<columns || box.top>=boxes[i-columns].bottom-1));
            }""")
            assert nav.locator("a:visible").evaluate_all("""links => links.every(link => {
                const icon = link.querySelector('svg.nav-icon');
                return icon && icon.getAttribute('aria-hidden') === 'true' &&
                    (icon.querySelector("use") ? icon.getBoundingClientRect().width === 21 && icon.getBBox().width > 0 :
                      [18, 20].includes(icon.getBoundingClientRect().width) && getComputedStyle(icon).stroke === getComputedStyle(link).color);
            })""")
            assert tab.locator('#content svg g[id="Status_Bar"], #content svg g[id="Status Bar"]').count() == 0
            return nav

        def auth_page(entry, mobile):
            viewport = {"width":390,"height":844} if mobile else {"width":1280,"height":950}
            tab = browser.new_page(viewport=viewport, is_mobile=mobile, has_touch=mobile)
            tab.route("**/*",lambda route:route.continue_() if route.request.url.startswith(origin+"/") else route.abort())
            tab.goto(origin + entry)
            return tab

        def submit_auth(form, email, invitation=False):
            assert form.locator("input[name=email]").evaluate("el => parseFloat(getComputedStyle(el).fontSize) >= 16")
            form.locator("input[name=email]").fill(email)
            form.locator("input[name=password]").fill("QA-demo-password-only")
            if invitation:
                form.locator("input[name=invitation_code]").fill("qa-profile-invitation")
            form.locator("button[type=submit]").click()

        def expect_market(tab, entry):
            expect(tab).to_have_url(origin + entry.split("#")[0] + "#market")
            check_nav(tab, "market")

        def sign_in(entry, mobile=False, email="buyer@example.test"):
            tab = auth_page(entry, mobile)
            submit_auth(tab.locator("form[data-auth=login]"), email)
            home = {"operator@example.test": "ops", "finance@example.test": "orders"}.get(email, "market")
            expect(tab).to_have_url(origin + entry.split("#")[0] + "#" + home)
            check_nav(tab, home)
            return tab

        for mobile in (False, True):
            entry = "/mobile/" if mobile else "/"
            tab = auth_page(entry + "#register", mobile)
            owner_options = profiles["buyer"]
            profiles["buyer"] = [workspace("first", "A 企业", "buyer", "BUYER")]
            tab.locator("summary", has_text="使用已有账号接受邀请").click()
            submit_auth(tab.locator("[data-auth=accept-invitation]"), "buyer@example.test", True)
            expect_market(tab, entry)
            tab.locator("a[data-market=COMPUTE]").click()
            tab.locator('[data-products] a[href="#product/qa-compute"]').click()
            tab.get_by_text("发起询价", exact=True).click()
            expect(tab.locator("[data-procurement-subject]")).to_contain_text("Z 企业")
            with tab.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/rfqs")) as sent:
                tab.get_by_role("button", name="提交询价", exact=True).click()
            assert sent.value.status == 201 and calls[-1]["organization_id"] == qa_id
            expect(tab.locator("[data-refresh-quotes]")).to_be_visible()
            tab.locator('.workspace a[href="#profile"]').click()
            expect(tab.locator("[data-workspace]")).to_have_value(qa_id + ":buyer")
            profiles["buyer"].pop()
            tab.locator('nav a[href="#market"]').click()
            expect(tab.locator("#notice")).to_contain_text("权限已变更")
            expect_market(tab, entry)
            expect(tab.locator("[data-rfq]")).to_have_count(0)
            tab.locator('.workspace a[href="#profile"]').click()
            expect(tab.locator(".profile-page")).to_contain_text("A 企业")
            expect(tab.locator("[data-workspace]")).to_have_count(0)
            delayed = []
            tab.route(origin + "/api/v1/auth/logout", lambda route: delayed.append(route))
            with tab.expect_request(origin + "/api/v1/auth/logout"):
                tab.locator("[data-logout]").click()
            expect(tab.locator("[data-auth=login]")).to_be_visible()
            submit_auth(tab.locator("[data-auth=login]"), "independent@example.test")
            expect_market(tab, entry)
            with tab.expect_response(origin + "/api/v1/auth/logout"):
                delayed.pop().fulfill(status=503, json={"detail": "Simulated delay"})
            expect(tab.locator("[data-featured] a").first).to_be_visible()
            expect(tab.locator("#notice")).to_be_hidden()
            tab.close()
            profiles["buyer"] = owner_options

            tab = sign_in(("/mobile/" if mobile else "/source/") + "#market", mobile)
            nav = check_nav(tab, "market")
            expect(tab.locator("[data-featured] a").first).to_contain_text("QA H100")
            check_phone_layout(tab)
            if not mobile:
                assert tab.locator("[data-featured]").evaluate("el => el.clientWidth >= 900")
                assert tab.locator(".featured-offer").first.evaluate(
                    "el => Math.abs(el.getBoundingClientRect().top - el.nextElementSibling.getBoundingClientRect().top) < 1"
                )
                expect(nav).to_be_in_viewport(ratio=1)
                assert nav.evaluate("el => el.getBoundingClientRect().bottom <= 80")
            tab.locator("a[data-market=COMPUTE]").click()
            expect(tab.locator("[data-products] [data-product-item]")).to_have_count(4)
            tab.locator("[data-advanced]").click()
            expect(tab.locator("[name=service_region]")).to_be_hidden()
            tab.locator("[data-advanced]").click()
            expect(tab.locator("[name=service_region]")).to_be_focused()
            original = tab.viewport_size
            tab.set_viewport_size({"width": 375, "height": 720})
            field = tab.locator("[name=gpu_model]")
            field.click()
            tab.set_viewport_size({"width": 375, "height": 327})
            expect(field).to_be_in_viewport(ratio=1)
            tab.set_viewport_size(original)
            tab.locator("input[name=q]").fill("H100")
            tab.get_by_role("button", name="搜索", exact=True).click()
            expect(tab.get_by_text("QA A100 1", exact=True)).to_have_count(0)
            tab.locator('[data-products] a[href="#product/qa-compute"]').click()
            expect(tab.get_by_text("发起询价", exact=True)).to_be_visible()
            check_phone_layout(tab, navigation=not mobile)
            tab.locator(".board-back,.figma-icon-link").click()
            expect(tab.locator("input[name=q]")).to_have_value("H100")
            expect(tab.get_by_text("QA H100", exact=True)).to_be_visible()
            expect(tab.locator("[data-workspace], [data-market-personal-supply], a[href='#account']")).to_have_count(0)
            if not mobile:
                orders = nav.locator('a[href="#orders"]')
                expect(orders).to_have_text("采购订单")
                orders.click()
                expect(tab.get_by_text("当前企业暂无订单。", exact=True)).to_be_visible()
                expect(tab.locator(".board-header h1")).to_have_text("我的订单")
            tab.locator('.workspace a[href="#profile"]').click()
            check_nav(tab, "profile")
            assert tab.evaluate("document.documentElement.scrollWidth === innerWidth")
            if evidence:
                tab.screenshot(path=evidence / ("profile-mobile.png" if mobile else "profile-desktop.png"))
            expect(tab.locator("[data-team=invite]")).to_have_count(1)
            expect(tab.locator("[data-create-organization]")).to_have_count(0)
            expect(tab.locator("[data-workspace]")).to_have_value(qa_id + ":buyer")
            tab.get_by_text("团队与权限 · 邀请成员", exact=True).click()
            invite = tab.locator("[data-team=invite]")
            invite.locator("input[name=email]").fill("colleague@example.test")
            invite.get_by_role("button", name="生成邀请").click()
            expect(tab.locator("[data-invitation]")).to_contain_text("qa-profile-invitation")
            tab.locator("[data-workspace]").select_option("qa-personal-buyer:buyer")
            check_nav(tab, "market")
            tab.locator('.workspace a[href="#profile"]').click()
            expect(tab.locator("[data-workspace]")).to_have_value("qa-personal-buyer:buyer")
            expect(tab.locator("[data-team=invite], [data-invitation]")).to_have_count(0)
            tab.locator("[data-workspace]").select_option(qa_id + ":buyer")
            check_nav(tab, "market")
            tab.locator('.workspace a[href="#profile"]').click()
            expect(tab.locator("[data-invitation]")).to_be_empty()
            tab.locator("[data-workspace]").select_option(qa_id + ":supplier")
            nav = check_nav(tab, "supply")
            expect(tab.locator(".analysis-totals")).to_contain_text("此时段无新建订单（0 笔）")
            tab.locator("[data-metric=usage]").click()
            expect(tab.locator(".analysis-totals")).to_contain_text("暂无已确认用量")
            shortcuts = tab.locator(".supplier-shortcuts").get_by_role("link")
            expect(shortcuts).to_have_text(["收到的询价", "供应订单", "商品与资质", "经营分析"])
            assert shortcuts.evaluate_all("links => links.map(link => link.hash)") == [
                "#rfqs", "#orders", "#supply/products", "#supply/analytics",
            ]
            assert tab.locator(".dashboard-links a").evaluate_all("links => links.map(link => link.hash)") == [
                "#quotes", "#monitor", "#wallet",
            ]
            expect(nav.locator("a")).to_have_text(["首页", "监控", "通知", "消息", "个人"] if mobile else
                                                ["工作台", "询价报价", "订单履约", "供应账单"])
            for shortcut in shortcuts.all():
                expect(shortcut).to_be_visible()
            check_phone_layout(tab)
            tab.locator('.dashboard-links a[href="#monitor"]').click()
            expect(tab.get_by_text("本页暂无符合条件的供应订单。", exact=True)).to_be_visible()
            check_nav(tab, "monitor")
            tab.locator('.workspace a[href="#notifications"]').click()
            expect(tab.get_by_text("当前分类暂无通知。", exact=True)).to_be_visible()
            check_nav(tab, "notifications")
            tab.locator('.workspace a[href="#profile"]').click()
            tab.locator("[data-workspace]").select_option(qa_id + ":buyer")
            expect(tab.locator("[data-featured] a").first).to_contain_text("QA H100")
            check_nav(tab, "market")
            tab.close()
        operator_tab = sign_in("/source/#ops", email="operator@example.test")
        check_nav(operator_tab, "ops")
        expect(operator_tab.get_by_text("当前没有待办。", exact=True)).to_be_visible()
        expect(operator_tab.locator(".board-header h1")).to_have_text("运营待办")
        operator_tab.close()
        for mobile in (False, True):
            entry = "/mobile/" if mobile else "/source/"
            tab = sign_in(entry + "#profile", mobile, "independent@example.test")
            if mobile:
                tab.set_viewport_size({"width": 320, "height": 720})
            check_nav(tab, "market")
            expect(tab.get_by_text("申请个人供应", exact=True)).to_have_count(0)
            tab.locator('.workspace a[href="#profile"]').click()
            check_nav(tab, "profile")
            expect(tab.locator("[data-workspace]")).to_have_count(0)
            expect(tab.locator("[data-team=invite], [data-create-organization], [data-personal-orders]")).to_have_count(0)
            expect(tab.locator("[data-password-change], [data-logout]")).to_have_count(2)
            tab.get_by_text("申请个人供应", exact=True).click()
            application = tab.locator("[data-register-supplier]")
            application.locator("[name=name]").fill("QA 个人供应")
            application.get_by_role("button").click()
            check_nav(tab, "supply")
            tab.locator('.supplier-shortcuts a[href="#supply/products"]').click()
            expect(tab).to_have_url(origin + entry + "#supply/products")
            expect(tab.locator("[data-register-supplier]")).to_be_visible()
            tab.locator(".board-back,.figma-icon-link").click()
            expect(tab.locator(".supplier-shortcuts")).to_be_visible()
            check_nav(tab, "supply")
            tab.locator('.workspace a[href="#profile"]').click()
            expect(tab.locator("[data-workspace]")).to_have_value("qa-personal-independent:supplier")
            tab.locator("[data-logout]").click()
            expect(tab.locator("form[data-auth=login]")).to_be_visible()
            tab.close()
            profiles["independent"] = [personal("independent")]

            for alias, account in (("team", "finance"), ("account", "operator")):
                tab = sign_in(entry + "#" + alias, mobile, account + "@example.test")
                tab.goto(origin + entry + "#" + alias)
                check_nav(tab, "profile")
                expect(tab).to_have_url(origin + entry + "#profile")
                expect(tab.locator("[data-team=invite]")).to_have_count(0)
                expect(tab.locator("[data-create-organization]")).to_have_count(int(account == "operator"))
                if account == "finance":
                    expect(tab.locator("[data-workspace]")).to_have_value(qa_id + ":finance")
                    tab.locator("[data-workspace]").select_option("qa-personal-finance:buyer")
                    expect_market(tab, entry)
                    tab.locator('.workspace a[href="#profile"]').click()
                    check_nav(tab, "profile")
                    expect(tab.locator("[data-workspace]")).to_have_value("qa-personal-finance:buyer")
                    expect(tab.locator("[data-team=invite]")).to_have_count(0)
                else:
                    expect(tab.locator("[data-register-supplier], [data-workspace]")).to_have_count(0)
                    tab.locator("summary", has_text="创建企业").click()
                    creation = tab.locator("[data-create-organization]")
                    creation.locator("[name=name]").fill("QA Enterprise")
                    creation.locator("[name=registration_country]").fill("cn")
                    creation.locator("[name=owner_email]").fill("owner@example.test")
                    creation.get_by_role("button").click()
                    expect(tab.locator("#notice")).to_have_text("企业已创建。")
                label = "安全与账户" if account == "finance" else "修改密码"
                tab.locator("details:has([data-password-change]) > summary", has_text=label).click()
                change = tab.locator("[data-password-change]")
                change.locator("[name=current_password]").fill("synthetic-current-only")
                change.locator("[name=new_password]").fill("synthetic-updated-only")
                change.get_by_role("button").click()
                expect(tab.locator("form[data-auth=login]")).to_be_visible()
                tab.close()
        for mobile in (False, True):
            entry = "/mobile/" if mobile else "/source/"
            # All three forms can be reached from login while an old profile deep link is in the address history.
            new_user = "signup-" + ("mobile" if mobile else "desktop") + "@example.test"
            for form_name, email, code in (("register", new_user, False),
                                           ("accept-invitation", new_user, True),
                                           ("register", "invited-" + new_user, True)):
                tab = auth_page(entry + "#team", mobile)
                tab.get_by_role("link", name="创建账号", exact=True).click()
                if form_name == "accept-invitation":
                    tab.locator("summary", has_text="使用已有账号接受邀请").click()
                else:
                    intent = "join" if code else "buyer"
                    tab.locator(f'a[href="#register/{intent}"]').click()
                posts = []
                tab.on("request", lambda req: posts.append(req.url.removeprefix(origin + "/api/v1/"))
                       if req.method == "POST" else None)
                submit_auth(tab.locator(f"form[data-auth={form_name}]"), email, code)
                expect_market(tab, entry)
                assert posts == (["auth/register"] if form_name == "register" else []) + ["auth/login"] + (
                    ["organization-invitations/accept"] if form_name == "accept-invitation" else [])
                tab.close()

            tab = sign_in(entry + "#rfqs/" + rfq_id, mobile)
            tab.get_by_role("navigation").locator('a[href="#rfqs"]').click()
            nav = check_nav(tab, "rfqs")
            next_page = tab.get_by_role("button", name="下一页", exact=True)
            expect(next_page).to_be_visible()
            target = tab.locator(f'a[href="#rfqs/{rfq_id}"]')
            expect(target).to_have_count(0)
            check_phone_layout(tab)
            # The compact workspace pages five inquiries at a time. Keep the target on the last page.
            for step in range(5):
                next_page.click()
                expect(tab.locator("[data-inquiry]").first).to_have_attribute("data-inquiry",inquiries[(step+1)*5]["id"])
            expect(target).to_be_visible()
            expect(next_page).to_be_disabled()
            previous = tab.get_by_role("button", name="上一页", exact=True)
            for step in reversed(range(5)):
                previous.click()
                expect(tab.locator("[data-inquiry]").first).to_have_attribute("data-inquiry",inquiries[step*5]["id"])
            expect(next_page).to_be_enabled()
            expect(target).to_have_count(0)
            trigger = tab.get_by_role("button", name="精确筛选询价", exact=True)
            dialog = tab.get_by_role("dialog", name="按编号查询", exact=True)
            number = dialog.get_by_label("询价编号", exact=True)
            query = dialog.get_by_role("button", name="查询", exact=True)
            state = tab.locator("form[data-state-filter] select[name=state]")
            filter_state = tab.get_by_role("button", name="筛选", exact=True)
            empty = tab.get_by_text("暂无符合条件的询价。", exact=True)
            expect(dialog).to_be_hidden()
            expect(tab.get_by_label("询价编号", exact=True)).to_be_hidden()

            trigger.click()
            expect(number).to_be_visible()
            expect(number).to_be_focused()
            number.fill(rfq_id)
            dialog.get_by_role("button", name="取消", exact=True).click()
            expect(dialog).to_be_hidden()
            expect(trigger).to_be_focused()
            expect(next_page).to_be_visible()
            expect(target).to_have_count(0)

            trigger.click()
            expect(number).to_be_focused()
            number.fill(rfq_id)
            number.press("Escape")
            expect(dialog).to_be_hidden()
            expect(trigger).to_be_focused()
            expect(next_page).to_be_visible()
            expect(target).to_have_count(0)

            state.select_option("QUOTED")
            trigger.click()
            expect(number).to_be_focused()
            number.fill("")
            query.click()
            expect(dialog).to_be_visible()
            assert number.evaluate("input => input.validity.valueMissing")
            number.fill(rfq_id)
            query.click()
            expect(dialog).to_be_hidden()
            expect(empty).to_be_visible()

            state.select_option("SUBMITTED")
            trigger.click()
            number.fill(rfq_id)
            query.click()
            expect(dialog).to_be_hidden()
            expect(trigger).to_be_focused()
            expect(target).to_be_visible()
            expect(tab.locator("[data-inquiry]")).to_have_count(1)
            expect(target).to_contain_text("查看询价详情")
            expect(next_page).to_have_count(0)

            filter_state.click()
            expect(next_page).to_be_visible()
            expect(target).to_have_count(0)
            trigger.click()
            number.fill("a0000000-0000-4000-8000-000000000099")
            query.click()
            expect(dialog).to_be_hidden()
            expect(empty).to_be_visible()
            expect(next_page).to_have_count(0)

            if not mobile:
                trigger.click()
                number.fill(rfq_id)
                query.click()
                target.click()
                expect(tab.get_by_text("询价编号")).to_be_visible()
                expect(tab.get_by_text(rfq_id)).to_be_visible()

                tab.locator('.workspace a[href="#messages"]').click()
                conversation = tab.locator(".inbox-row:not(.inbox-system)").first
                expect(conversation).to_be_visible()
                expect(tab.locator('svg [id="Header"] path[d="M342 89 H356 M342 96 H352 M342 103 H348"]')).to_have_count(0)
                expect(tab.locator('svg [id="Header"] rect[x="332"][y="78"]')).to_have_count(0)
                conversation.click()
                expect(tab.get_by_text("暂无消息。",exact=True)).to_be_visible()
                draft = tab.locator("[data-message] textarea")
                draft.fill("未发送的草稿")
                with tab.expect_response(lambda r: "/messages?" in r.url):
                    tab.get_by_role("button", name="刷新对话").click()
                expect(tab.get_by_role("button", name="刷新对话")).to_be_enabled()
                expect(draft).to_have_value("未发送的草稿")
            tab.close()
        browser.close()
    print(json.dumps({"routes":"pass","verified_assets":len(list(assets.iterdir())),"browser":"pass",
                      "viewports":["1280x950","320x720",*[f"{w}x{h}" for w,h in phone_sizes]],
                      "auth_landing":["market","ops","orders"],"mock_rfq_calls":len(calls)}))
finally:
    server.should_exit=True
    th.join(4)

