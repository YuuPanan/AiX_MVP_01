"""Render real order views with synthetic responses. No network or database required."""

import os
import sys
from pathlib import Path

if os.environ.get("AIX_QA_BROWSER_DEPS"):
    sys.path.insert(0, os.environ["AIX_QA_BROWSER_DEPS"])
from playwright.sync_api import sync_playwright

app = Path(__file__).resolve().parents[1] / "AIX-UI-SVG-Sources/app"


def check_pagination(page):
    # A page repeated by the server must not inflate totals or keep the reader looping.
    observed = page.evaluate("""async () => {
        const {orderPages} = await import("/purchase-orders.js");
        const full = Array.from({length: 100}, (_, i) => ({id: String(i)}));
        async function read(pages, path = "/orders") {
            const offsets = [];
            const ctx = {
                current: () => true,
                scoped: (path, {offset}) => offsets.push(offset),
                api: () => pages.shift() ?? [],
            };
            try {
                return [(await orderPages(ctx, path)).length, offsets];
            } catch {
                return ["error", offsets];
            }
        }
        const attachments = [{id:"a", order_id:"order"}, {id:"b", order_id:"order"}];
        return [
            await read([full, [{id:"100"}]]), await read([full, full]), await read([{}]),
            await read([[{order_id:"missing-id"}]]),
            await read([attachments], "/orders/order/attachments"),
            await read([attachments], "/billing/statements"),
        ];
    }""")
    assert observed == [
        [101, [0, 100]], ["error", [0, 100]], ["error", [0]],
        ["error", [0]], [2, [0]], ["error", [0]],
    ], observed


def check_cover_queue(page):
    # Hold image completions so no timeout or real network is needed for this ordering check.
    sent = page.evaluate("""async () => {
        const original = window.Image;
        const images = [];
        window.Image = function() {
            const img = document.createElement("img");
            Object.defineProperty(img, "src", {writable: true});
            images.push(img);
            return img;
        };
        try {
            const list = ["first", "second", "skipped", "last"].map(id => ({
                id, has_cover: true, buyer_organization_id: "client",
            }));
            await render({role: "buyer", list});
            const initial = images.length;
            const input = document.querySelector("[data-order-search]");
            input.value = "last";
            input.dispatchEvent(new Event("input"));
            const waiting = images.length;
            images[0].dispatchEvent(new Event("error"));
            images[1].dispatchEvent(new Event("load"));
            // Revisiting a failed cover must wait for explicit refresh, even after a redraw.
            input.value = "first";
            input.dispatchEvent(new Event("input"));
            const orderRequests = images.map(img => img.src.split("/")[4]);
            images.length = 0;
            const {showCover, queueCover} = await import("/product-ui.js");
            const view = new AbortController();
            const ctx = {viewSignal: view.signal, current: () => !view.signal.aborted};
            const results = document.querySelector("main");
            let privateLoads = 0;
            for (let i = 0; i < 16; i++) {
                results.innerHTML = "<span></span><span></span><span></span>";
                for (const [index, slot] of [...results.children].entries()) {
                    showCover(ctx, slot, {id: String(index), has_cover: true});
                }
                queueCover(ctx, results.lastChild, () => privateLoads++);
            }
            const before = images.length;
            images[0].dispatchEvent(new Event("error"));
            images[1].dispatchEvent(new Event("load"));
            const ids = images.map(img => img.src.split("/")[4]);
            const versions = new Set(images.map(img => img.src.split("?")[1]));
            view.abort();
            images[2].dispatchEvent(new Event("error"));
            return [initial, waiting, orderRequests, before, ids, versions.size, privateLoads];
        } finally {
            window.Image = original;
        }
    }""")
    assert sent == [2, 2, ["first", "second", "last"], 2, ["0", "1", "1", "2"], 1, 0], sent


def check_deadline_resume(page):
    # A suspended page can resume with a new wall clock before its timers get a turn.
    seen = page.evaluate("""async () => {
        const {watchDeadlines} = await import("/order-ui.js");
        const controller = new AbortController();
        const ctx = {viewSignal: controller.signal, current: () => !controller.signal.aborted};
        const watch = watchDeadlines(ctx), events = [];
        const visible = () => document.dispatchEvent(new Event("visibilitychange"));
        const clock = Date.now;
        let now = clock();
        try {
            Date.now = () => now;
            watch([now + 20, NaN, now + 10], i => events.push(i));
            now += 10;
            visible();
            visible();
            watch([now + 10, now + 11], i => {
                events.push("new" + i);
                watch([now + 1], () => events.push("replaced"));
            });
            now += 15;
            visible();
            now += 1;
            visible();
            watch([now + 1], () => events.push("cancelled"));
            watch();
            now += 2;
            visible();
            watch([now + 1], () => events.push("aborted"));
            controller.abort();
            now += 2;
            visible();
            return events;
        } finally {
            Date.now = clock;
            controller.abort();
        }
    }""")
    assert seen == [2, "new0", "replaced"], seen


def check_offline_monitor(page):
    # Deadlines must still invalidate readings if the supplier's next sync fails.
    page.evaluate("""async () => {
        const {renderMonitor} = await import("/monitor.js");
        const panel = document.querySelector("main");
        const time = ms => new Date(Date.now() + ms).toISOString();
        const amount = "4.00", currency = "USD", state = "FULFILLING", id = "local";
        const zero = {observed_at: time(0), gpu_percent: 0, cpu_percent: 0, network_mbps: 0, gpu_hours: 0};
        const order = {
            id, amount, currency, state, market: "COMPUTE", provisioned: true, events: [], sla_events: [],
            product_name: "QA", buyer_name: "Customer", rfq_id: "rfq",
            statement: {order_id: id, order_state: state, amount, currency, payment_status: "PAID",
                verified_paid: amount, pending_verification: "0.00", verified_refunded: "0.00"},
            provisioning: {order_id: id, resource_id: "gpu", gpu_count: 2, starts_at: time(-3600000),
                ends_at: time(3600000), opened_at: time(-3600000), instance_reference: "test",
                telemetry: {...zero, order_id: id, resource_id: "gpu", online_gpus: 0,
                    hourly: [zero], valid_until: time(300000)}},
        };
        const signal = new AbortController();
        window.stopSync = () => signal.abort();
        let reads = 0;
        await renderMonitor({
            role: "supplier", organizationId: "vendor", supplierView: {}, navigationIcon: () => "",
            mount: () => ({panel}), viewSignal: signal.signal, current: () => !signal.signal.aborted,
            escape: String, api: async () => {
                if (++reads > 1) throw Object.assign(new Error("offline"), {status: 503});
                return order;
            },
        }, id);
    }""")
    assert page.locator("[data-telemetry] dd").all_text_contents() == ["0%", "0%", "0 Mbps", "0"]
    assert page.locator("[data-sample]").count() == 4
    assert page.locator(".device-metric circle[data-sample]").count() == 3
    assert page.locator(".device-metric path").count() == 0
    assert page.locator('[data-day-usage] rect[data-sample="gpu_hours"]').count() == 1
    assert "1 / 24" in page.locator("[data-day-usage] figcaption").inner_text()
    assert page.locator("[data-sample-notice], [data-contact-support]").count() == 0
    assert not page.locator("[data-renew-order]").count()
    page.clock.fast_forward(301_000)
    assert page.locator("[data-sync-error]").is_visible()
    assert not page.locator("[data-observed],[data-sample]").count()
    assert page.locator("[data-telemetry] dd").all_text_contents() == ["暂无数据"] * 4
    page.clock.fast_forward(3_300_000)
    assert page.locator("[data-resources]").get_attribute("data-phase") == "ended"
    assert page.locator("[data-order-status]").inner_text() == "履约中"
    page.evaluate("stopSync()")


def check(browser):
    page = browser.new_page(viewport={"width": 320, "height": 568}, has_touch=True)
    page.clock.install()
    page.route("**/*", lambda route: route.abort())
    page.route("http://127.0.0.1/", lambda route: route.fulfill(
        content_type="text/html", body='<main class="board-body"></main>'))
    for module in ("monitor.js", "orders.js", "purchase-orders.js", "order-ui.js", "order-resources.js", "product-ui.js", "pricing.js", "supplier-ui.js",
                   "icons.js", "navigation.js", "network.js", "storage.js", "i18n.js", "zh-CN.json", "en.json"):
        page.route(f"http://127.0.0.1/{module}", lambda route: route.fulfill(
            content_type="application/json" if route.request.url.endswith(".json") else "text/javascript",
            path=app / route.request.url.rsplit("/", 1)[-1]))
    page.goto("http://127.0.0.1/")
    page.add_style_tag(path=app / "source.css")
    check_deadline_resume(page)
    check_offline_monitor(page)
    page.evaluate("""async () => {
        const {renderOrders} = await import("/orders.js");
        const panel = document.querySelector("main");
        window.render = async ({state, role, order, receipts = [], usage = [], mobile = false, provision = null,
                                actorRole, organizationId, list, attachments = []}) => {
            const ctx = {
                role, actorRole, mobile, opsState: {}, organizationId: organizationId ?? (role === "supplier" ? "vendor" : "client"),
                supplierView: {}, navigationIcon: () => "", viewSignal: new AbortController().signal, current: () => true,
                modelAttempts: new Map(), escape: String, scoped: path => path, bind() {},
                mount: () => ({panel}),
                api: path => {
                    if (path === "/orders") return (list ?? []).map(item => ({...item, state:"COMPLETED", amount:"4.00", currency:"USD", created_at: new Date(), snapshot:{name:item.id, product_id:item.id}}));
                    if (path === "/organizations/client/supplier-orders") {
                        return list.filter(item => item.supplier_organization_id === "client").map(item => ({
                            ...item, created_at: new Date(), product_name: item.id, buyer_name: "Buyer", state: "CONTRACT_PENDING",
                        }));
                    }
                    if (path === "/orders/local") return {
                        id: "local", rfq_id: "rfq", buyer_organization_id: "client", supplier_organization_id: "vendor",
                        state, snapshot: {name: "测试商品"}, market: "COMPUTE", amount: "4.00", currency: "USD",
                        created_at: "2026-03-01", refunds: [], disputes: [], ...order,
                        statement: {order_id:"local", order_state:state, payment_status:"UNPAID", amount:"4.00", currency:"USD",
                            verified_paid:"0.00", pending_verification:"0.00", verified_refunded:"0.00", ...order?.statement},
                    };
                    if (path.endsWith("payment-receipts")) {
                        if (role === "supplier") throw Error("Supplier requested a private payment receipt");
                        return receipts.map(item => ({...item, order_id:"local"}));
                    }
                    if (path.endsWith("provisioning?allow_unprovisioned=true")) return provision && {...provision, order_id:"local"};
                    if (path === "/usage/summary") return {order_id:"local", billable_units:0, usage_amount:"0.00", unit:"TOKEN", currency:"USD"};
                    if (path.includes("/usage")) return usage;
                    if (path.endsWith("reservation")) return {...order.compute_reservation, order_id:"local"};
                    if (path.endsWith("timeline")) return [];
                    if (path.endsWith("attachments")) return attachments;
                    throw Error(path);
                },
            };
            panel.replaceChildren();
            await renderOrders(ctx, list ? null : "local");
        };
    }""")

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
    def current_step():
        return page.locator("[aria-current=step]").evaluate("node => node.lastChild.textContent")

    assert current_step() == "合同"
    view("CONTRACT_PENDING", "supplier", "确认", "当前操作", {"contract": {"buyer_confirmed_at": "2026-03-01"}})
    view("CONTRACT_PENDING", "buyer", "供应方", "订单进度", {"contract": {"buyer_confirmed_at": "2026-03-01"}})
    contract = {"buyer_confirmed_at": "2026-03-01", "supplier_confirmed_at": "2026-03-02"}
    pending = {"contract": contract, "statement": {"payment_status": "PENDING_VERIFICATION"}}
    view("PAYMENT_PENDING", "supplier", "核验", "订单进度", pending, mobile=True)
    assert "等待采购方或财务提交" not in page.locator("main").inner_text()
    assert current_step() == "回单核验"
    view("PAYMENT_PENDING", "buyer", "核验", "订单进度", pending)
    assert page.locator('[name="channel"]').count() == 0
    view("PAYMENT_PENDING", "finance", "退回", "付款与回单",
         {"contract": dict(contract, payment_instructions="测试")}, receipts=[{"state": "REJECTED"}])
    view("PAYMENT_PENDING", "buyer", "请勿", "付款与回单",
         {"contract": contract, "compute_reservation": {"status": "EXPIRED"}})
    view("PAID", "supplier", "容量", "当前操作", {"compute_capacity_review": "CAPACITY_UNAVAILABLE"})
    credit = {"payment": {"bank_credited_at": "2026-03-02"}}
    view("FULFILLING", "supplier", "开通", "订单进度", credit)
    view("FULFILLING", "supplier", "开通", "订单进度", credit, provision={"opened_at": None})
    assert not page.get_by_role("button", name="提交交付凭证").count()
    assert not page.locator("progress,[data-observed],[data-renew-order]").count()
    view("FULFILLING", "supplier", "交付", "当前操作", credit, provision={
        "opened_at": "2026-03-02T12:00:00Z", "delivery_owner": "测试", "opening_attachment_id": "proof",
        "instance_reference": "QA-01", "gpu_count": 1,
    })
    view("FULFILLING", "supplier", "复核", "模型用量", dict(credit, market="TOKEN_API"),
         usage=[{"status": "RECORDED"}, {"status": "REVIEW_REQUIRED"}])
    assert not page.get_by_role("button", name="提交交付凭证").count()
    image = dict(credit, market="TOKEN_API", snapshot={"name": "图片", "unit": "IMAGE", "specification": {"api_type": "IMAGE"}})
    view("FULFILLING", "buyer", "主站", "当前操作", image, mobile=True)
    original = page.get_by_role("link", name="在主站打开本订单", exact=True)
    assert original.get_attribute("href") == "/#orders/local"
    assert original.get_attribute("target") is None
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
    assert page.locator(".order-overview [data-order-status]").all_text_contents() == ["付款已核验"]
    assert page.locator("[data-resources]").count() == 1
    assert not page.locator("[data-resources] progress, [data-renew-order]").count()
    assert page.locator(".purchase-facts details").count() >= 5
    assert page.locator("select[name=state] option").count() == 14
    view("PAID", "operator", "履约", "当前操作", credit)
    view("DELIVERED", "buyer", "到账", "交易账单", {"payment": {"bank_credited_at": None}})
    assert not page.get_by_role("button", name="确认验收").count()
    view("DELIVERED", "supplier", "退款", "争议与退款", dict(credit, refunds=[{"state": "APPROVED"}]))
    view("COMPLETED", "buyer", "部分退款", "交易账单", {"statement": {"payment_status": "PARTIALLY_REFUNDED"}})
    files = [dict(kind=kind, id=kind, reference=kind, filename=f"{kind}.pdf")
             for kind in ("PAYMENT", "REFUND", "BANK_CREDIT", "DELIVERY")]
    for mobile in (False, True):
        for role, expected in (("buyer", {"PAYMENT", "REFUND", "DELIVERY"}), ("supplier", {"DELIVERY"})):
            view("DELIVERED", role, "验收", "当前操作" if role == "buyer" else "订单进度",
                 dict(credit, contract=dict(contract, payment_instructions="私有收款指引")),
                 actorRole="OWNER", mobile=mobile, attachments=files)
            page.locator("[data-toggle-panels]").click()
            text = page.locator("main").inner_text()
            assert ("私有收款指引" in text) == (role == "buyer")
            assert {f["kind"] for f in files if f["filename"] in text} == expected
            assert bool(page.get_by_role("button", name="确认验收").count()) == (role == "buyer")

    for role, org in (("supplier", "client"), ("buyer", "vendor"), ("buyer", "unrelated")):
        status = page.evaluate("fixture => render(fixture).catch(error => error.status)",
                               dict(role=role, actorRole="OWNER", organizationId=org, state="DELIVERED", order=credit))
        assert status == 404 and not page.locator("main").inner_text()
    rows = [dict(id="buy", buyer_organization_id="client", supplier_organization_id="other"),
            dict(id="sell", buyer_organization_id="other", supplier_organization_id="client"),
            dict(id="hidden", buyer_organization_id="foreign", supplier_organization_id="other")]
    for role, expected in (("buyer", "buy"), ("supplier", "sell")):
        for actor in ("OWNER", role.upper()):
            page.evaluate("fixture => render(fixture)", dict(role=role, actorRole=actor, organizationId="client", list=rows))
            cards = page.locator("[data-order-id]")
            assert cards.count() == 1 and cards.get_attribute("data-order-id") == expected
    check_pagination(page)
    check_cover_queue(page)
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        engine = os.environ.get("AIX_QA_ENGINE", "chromium")
        with getattr(pw, engine).launch(executable_path=os.environ.get("AIX_QA_BROWSER")) as browser:
            check(browser)
            print(f"PASS {engine} offline monitoring, order guidance, section navigation, pagination and cover queue")
