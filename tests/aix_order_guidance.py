"""Render real order views with synthetic responses. No network or database required."""

import os
import sys
from pathlib import Path

if os.environ.get("AIX_QA_BROWSER_DEPS"):
    sys.path.insert(0, os.environ["AIX_QA_BROWSER_DEPS"])
from playwright.sync_api import sync_playwright

source = Path(__file__).resolve().parents[1] / "AIX-UI-SVG-Sources"
app = source / "app"


def check(browser):
    page = browser.new_page(viewport={"width": 320, "height": 568}, has_touch=True)
    page.route("**/*", lambda route: route.abort())
    page.route("http://127.0.0.1/", lambda route: route.fulfill(
        content_type="text/html", body='<main class="board-body"></main>'))
    page.route("http://127.0.0.1/orders.js", lambda route: route.fulfill(
        content_type="text/javascript", path=app / "orders.js"))
    page.goto("http://127.0.0.1/")
    page.add_style_tag(path=app / "source.css")
    page.evaluate("""async art => {
        const {renderOrders} = await import("/orders.js");
        const panel = document.querySelector("main");
        window.render = async ({state, role, order, receipts = [], usage = [], mobile = false, provision = null,
                                actorRole, organizationId, list}) => {
            const ctx = {
                role, actorRole, mobile, organizationId: organizationId ?? (role === "supplier" ? "vendor" : "client"),
                modelAttempts: new Map(), escape: String, scoped: path => path, bind() {},
                mount: file => ({
                    panel, svg: new DOMParser().parseFromString(art[file], "image/svg+xml").documentElement
                }),
                api: path => {
                    if (path === "/orders") return list.map(item => ({...item, id:"test", snapshot:{name:"商品"}}));
                    if (path === "/orders/local") return {
                        id: "local", rfq_id: "rfq", buyer_organization_id: "client", supplier_organization_id: "vendor",
                        state, snapshot: {name: "测试商品"}, market: "COMPUTE", amount: "4.00", currency: "USD",
                        statement: {}, refunds: [], disputes: [], ...order,
                    };
                    if (path.endsWith("payment-receipts")) {
                        if (role === "supplier") throw Error("Supplier requested a private payment receipt");
                        return receipts;
                    }
                    if (path.endsWith("provisioning")) return provision;
                    if (path.includes("/usage")) return usage;
                    if (path.endsWith("reservation")) return order.compute_reservation;
                    if (path.endsWith("timeline") || path.endsWith("attachments")) return [];
                    throw Error(path);
                },
            };
            panel.replaceChildren();
            await renderOrders(ctx, list ? null : "local");
        };
    }""", {p.relative_to(source).as_posix(): p.read_text("utf-8")
           for p in [*source.glob("aix_wallet_v2_*.svg"), source / "prototype_screens/prototype_supplier_04_04_my_orders.svg"]})

    def view(state, role, hint, section, order=None, **kwargs):
        page.evaluate("fixture => render(fixture)", dict(state=state, role=role, order=order or {}, **kwargs))
        guide = page.locator(".order-guide")
        assert guide.count() == 1, (state, role)
        assert hint in guide.inner_text(), (state, role, guide.inner_text())
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        guide.get_by_role("button").tap()
        target = page.locator(":focus")
        assert target.inner_text() == section, (state, role, target.inner_text())
        if target.evaluate("el => el.matches('summary')"):
            assert target.evaluate("el => el.parentElement.open")

    view("CONTRACT_PENDING", "buyer", "归档", "订单进度")
    assert page.locator("[aria-current=step]").inner_text() == "合同"
    view("CONTRACT_PENDING", "supplier", "确认", "当前操作", {"contract": {"buyer_confirmed_at": "2026-03-01"}})
    view("CONTRACT_PENDING", "buyer", "供应方", "订单进度", {"contract": {"buyer_confirmed_at": "2026-03-01"}})
    contract = {"buyer_confirmed_at": "2026-03-01", "supplier_confirmed_at": "2026-03-02"}
    pending = {"contract": contract, "statement": {"payment_status": "PENDING_VERIFICATION"}}
    view("PAYMENT_PENDING", "supplier", "核验", "订单进度", pending, mobile=True)
    assert "等待采购方或财务提交" not in page.locator("main").inner_text()
    assert page.locator("[aria-current=step]").inner_text() == "回单核验"
    view("PAYMENT_PENDING", "buyer", "核验", "订单进度", pending)
    assert page.locator('input[name="channel"]').count() == 0
    view("PAYMENT_PENDING", "finance", "退回", "付款与回单",
         {"contract": dict(contract, payment_instructions="测试")}, receipts=[{"state": "REJECTED"}])
    view("PAYMENT_PENDING", "buyer", "请勿", "付款与回单",
         {"contract": contract, "compute_reservation": {"status": "EXPIRED"}})
    view("PAID", "supplier", "容量", "当前操作", {"compute_capacity_review": "CAPACITY_UNAVAILABLE"})
    credit = {"payment": {"bank_credited_at": "2026-03-02"}}
    view("FULFILLING", "supplier", "开通", "订单进度", credit)
    view("FULFILLING", "supplier", "交付", "当前操作", credit, provision={"delivery_owner": "测试"})
    view("FULFILLING", "supplier", "复核", "模型用量", dict(credit, market="TOKEN_API"),
         usage=[{"status": "RECORDED"}, {"status": "REVIEW_REQUIRED"}])
    assert not page.get_by_role("button", name="提交交付凭证").count()
    image = dict(credit, market="TOKEN_API", snapshot={"name": "图片", "unit": "IMAGE", "specification": {"api_type": "IMAGE"}})
    view("FULFILLING", "buyer", "主站", "当前操作", image, mobile=True)
    assert page.get_by_role("link", name="打开主站").get_attribute("href") == "/"
    assert not page.get_by_role("button", name="生成图片").count()
    view("FULFILLING", "buyer", "生成图片", "当前操作", image)
    assert page.get_by_role("button", name="生成图片").is_visible()
    view("DELIVERED", "buyer", "验收", "当前操作", credit)
    view("ACCEPTED", "buyer", "结单", "订单进度", credit)
    view("COMPLETED", "buyer", "账单", "交易账单", credit)
    view("COMPLETED", "buyer", "审批", "争议与退款", dict(credit, refunds=[{"state": "REQUESTED"}]))
    view("DISPUTED", "supplier", "争议", "争议与退款", dict(credit, disputes=[{"id": "test"}]))
    assert not page.locator("[aria-current=step]").count()
    view("CANCELLED", "buyer", "容量", "争议与退款",
         dict(credit, refunds=[{"state": "PROCESSED", "capacity_review": "PENDING"}]))
    view("CANCELLED", "buyer", "账单", "交易账单")
    view("PAID", "buyer", "到账", "交易账单")
    view("PAID", "operator", "履约", "当前操作", credit)
    view("DELIVERED", "buyer", "到账", "交易账单", {"payment": {"bank_credited_at": None}})
    assert not page.get_by_role("button", name="确认验收").count()
    view("DELIVERED", "supplier", "退款", "争议与退款", dict(credit, refunds=[{"state": "APPROVED"}]))
    view("COMPLETED", "buyer", "部分退款", "交易账单", {"statement": {"payment_status": "PARTIALLY_REFUNDED"}})
    view("DELIVERED", "supplier", "验收", "订单进度", credit, actorRole="OWNER", organizationId="client")
    assert "采购" in page.locator('a[href="#profile"]').inner_text()
    assert not page.get_by_role("button", name="确认验收").count()
    view("CONTRACT_PENDING", "buyer", "供应方", "订单进度", {"contract": {}}, actorRole="OWNER", organizationId="vendor")
    assert "供应" in page.locator('a[href="#profile"]').inner_text()
    assert not page.get_by_role("button", name="确认合同").count()
    rows = [{"buyer_organization_id": "client"}, {"supplier_organization_id": "client"}, {}]
    for actor in ("OWNER", "BUYER"):
        page.evaluate("fixture => render(fixture)", dict(role="buyer", actorRole=actor, list=rows))
        assert page.locator("article").count() == 3
        assert page.locator(".trade-side").all_inner_texts() == (["我方采购", "我方供应"] if actor == "OWNER" else [])
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        engine = os.environ.get("AIX_QA_ENGINE", "chromium")
        with getattr(pw, engine).launch(executable_path=os.environ.get("AIX_QA_BROWSER")) as browser:
            check(browser)
            print(f"PASS {engine} order guidance and section navigation")
