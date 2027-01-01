"""Controlled proxy responses. No browser traffic outside the local test origin."""

from tests.aix_buyer_navigation import NAV, landed, visit
from tests.aix_market_browser import expect, main, seed_market, shot, sign_in


def restricted_browser(browser, entry, account, width, out):
    mobile = width == 320
    page = browser.new_page(viewport={"width": width, "height": 850}, is_mobile=mobile, has_touch=mobile)
    page.set_default_timeout(5000)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(entry.split("mobile/")[0]) else r.abort())
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    if mobile:
        page.add_init_script("""{
            Storage.prototype.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };
        }""")
    else:
        page.add_init_script("""{
            for (const key of ["localStorage", "sessionStorage"])
              Object.defineProperty(window, key, {get(){throw new DOMException("Blocked", "SecurityError");}});
        }""")
    try:
        token = sign_in(page, entry, account, "buyer")["Authorization"].split()[1]
        for route in ("market/suppliers", "market/solutions", "market"):
            visit(page, route, touch=mobile)
        page.locator("button[data-language]").click()
        expect(page.locator("html")).to_have_attribute("lang", "en")
        page.locator('.workspace a[href="#profile"]').click()
        expect(page.locator("[data-storage-warning]")).to_contain_text("browser storage")
        assert token not in page.url and token not in page.content()
        shot(page, out, f"restricted-{width}")
        with page.expect_response("**/api/v1/auth/logout") as logged_out:
            page.locator("[data-logout]").click()
        assert logged_out.value.ok
        page.reload()
        expect(page.locator('form[data-auth="login"]')).to_be_visible()
        assert not errors, errors
        print("PASS restricted storage, all three buyer destinations, language, local session and logout", width)
    except Exception:
        print("Restricted storage errors", errors)
        shot(page, out, f"restricted-failure-{width}")
        raise
    finally:
        page.close()


def script_recovery(page, out, width):
    writes, stalled = [], []
    page.on("request", lambda r: writes.append(r.method) if r.method not in ("GET", "HEAD") else None)
    visit(page, "market/suppliers")
    page.route("**/source/app/navigation.js", lambda r: r.abort(), times=1)
    page.reload()
    expect(page.locator("#content [role=alert]")).to_be_visible()
    shot(page, out, f"navigation-script-{width}")
    page.locator("#content .actions button").click()
    expect(page.locator(".vendor-grid")).to_be_visible(timeout=4500)
    assert page.url.endswith("#market/suppliers")
    page.route("**/source/app/main.js", lambda r: r.abort(), times=1)
    page.reload()
    action = page.locator("[data-startup-retry]")
    expect(action).to_be_visible(timeout=11000)
    expect(page.locator(".workspace a[href]")).to_have_count(0)
    shot(page, out, f"bootstrap-{width}")
    action.click()
    expect(page.locator(".vendor-grid")).to_be_visible()
    assert page.url.endswith("#market/suppliers")
    page.route("**/source/app/solutions.js", lambda r: stalled.append(r), times=1)
    page.evaluate("window.qaShort = true")
    page.locator(NAV + ' a[href="#market/solutions"]').click()
    expect(page.locator("[data-page-reload]")).to_be_visible(timeout=4000)
    assert len(stalled) == 1
    shot(page, out, f"stalled-script-{width}")
    page.evaluate("window.qaShort = false")
    page.locator("[data-page-reload]").click()
    expect(page.locator("[data-api-cost]")).to_be_visible()
    assert page.url.endswith("#market/solutions") and writes == [], writes
    print("PASS initial bundle failure and stalled route script, same buyer destination without writes", width)


def hold_response(page, path, event):
    # Delay a real result until the next link is pressed or its URL takes effect.
    page.evaluate("""([path, event]) => {
        const original = Response.prototype.json;
        delete document.documentElement.dataset.qaReady;
        Response.prototype.json = async function (...args) {
            const result = await original.apply(this, args);
            if (this.url.endsWith(path)) {
                Response.prototype.json = original;
                await new Promise(done => {
                    addEventListener(event, done, {capture:true, once:true});
                    document.documentElement.dataset.qaReady = event;
                });
            }
            return result;
        };
    }""", [path, event])


def leave_while_signing_in(page, entry, account, mobile):
    for event in (("pointerdown",) if mobile else ("popstate", "keydown")):
        page.goto(entry + "#login")
        form = page.locator('form[data-auth="login"]')
        for field, value in account.items():
            form.locator(f"input[name={field}]").fill(value)
        hold_response(page, "/auth/login", event)
        form.locator('button[type="submit"]').click()
        expect(page.locator("html")).to_have_attribute("data-qa-ready", event)
        with page.expect_response("**/api/v1/auth/logout") as logout:
            link = page.locator('.auth-switch a[href="#register"]')
            if event == "keydown":
                link.press("Enter")
            elif mobile:
                link.tap()
            else:
                link.click()
        assert logout.value.status == 204
        expect(page.locator('a[href="#register/buyer"]')).to_be_visible()


def finish_save_during_navigation(page, submit, mobile):
    for event in ("popstate", "pointerdown"):
        hold_response(page, "/users/me/supplier-regions", event)
        submit.click()
        expect(page.locator("html")).to_have_attribute("data-qa-ready", event)
        link = page.locator(NAV + ' a[href="#market"]')
        link.tap() if mobile else link.click()
        landed(page, "market")
        page.locator('.workspace a[href="#profile"]').click()
        page.locator("[data-preferences]").click()
        expect(page.locator('form[data-regions] [value="SG"]')).to_be_checked()


def run(client, browser, out):
    data = seed_market(client)
    base = str(client.base_url).rstrip("/") + "/"
    for width in (1280, 320):
        mobile = width == 320
        entry = base + ("mobile/" if mobile else "")
        restricted_browser(browser, entry, data.buyer_account, width, out)
        page = browser.new_page(viewport={"width": width, "height": 850}, is_mobile=mobile, has_touch=mobile)
        page.set_default_timeout(7000)
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
        # Accelerate only this page's long deadline. Let normal rendering and responses run unmodified.
        page.add_init_script("""{
            const later = window.setTimeout.bind(window);
            window.setTimeout = (fn, ms, ...args) => later(fn, window.qaShort && ms >= 30000 ? 400 : ms, ...args);
        }""")
        errors, calls, held = [], [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            leave_while_signing_in(page, entry, data.buyer_account, mobile)
            sign_in(page, entry, data.buyer_account, "buyer")
            if mobile:
                page.locator("button[data-language]").click()
            page.locator('.workspace a[href="#profile"]').click()
            page.locator("[data-preferences]").click()
            form = page.locator("form[data-regions]")
            choice = form.locator('[value="SG"]')
            choice.check()
            submit = form.locator('button[type="submit"]')
            alert = form.locator(".form-error")
            url = "**/users/me/supplier-regions"
            reference = "20000000-1111-4222-8333-000000000000"

            def intercept(route):
                assert route.request.method == "PUT"
                calls.append(route.request.post_data_json)
                if len(calls) == 1:
                    route.fulfill(status=200, content_type="text/html", body="<h1>Proxy sign in</h1>")
                elif len(calls) == 2:
                    route.fulfill(status=200, content_type="application/json", body='{"cut":')
                elif len(calls) == 3:
                    route.fulfill(status=502, headers={"X-Request-ID": reference}, body="Proxy failure")
                elif len(calls) == 4:
                    route.abort()
                elif len(calls) == 5:
                    held.append(route)
                else:
                    route.continue_()

            page.route(url, intercept, times=6)
            for i in range(1, 6):
                page.evaluate("window.qaShort = true")
                submit.click()
                expect(alert).to_be_visible(timeout=3000)
                expect(submit).to_be_enabled()
                expect(choice).to_be_checked()
                assert len(calls) == i and calls[-1] == {"countries": ["SG"]}, calls
                expect(alert).to_contain_text(reference if i == 3 else "not confirmed" if mobile else "尚未确认")
                if i in (1, 3):
                    shot(page, out, f"submission-{width}-{i}")
            page.evaluate("window.qaShort = false")
            submit.click()
            expect(page.locator("[data-preferences]")).to_be_visible()
            assert len(calls) == 6
            page.locator("[data-preferences]").click()
            expect(choice).to_be_checked()
            finish_save_during_navigation(page, submit, mobile)

            page.route("**/auth/workspaces", lambda route: held.append(route), times=1)
            page.evaluate("window.qaShort = true")
            page.locator(NAV + ' a[href="#market/suppliers"]').click()
            expect(page.locator("#content [role=alert]")).to_be_visible(timeout=3200)
            shot(page, out, f"timeout-{width}")
            page.evaluate("window.qaShort = false")
            page.locator("#content .actions button").click()
            landed(page, "market/suppliers")
            assert len(held) == 2 and not errors, errors
            script_recovery(page, out, width)
            assert not errors, errors
            print("PASS proxy HTML, cut JSON, tracking ID, offline, stalled write and read, no automatic replay", width)
        except Exception:
            shot(page, out, f"failure-{width}")
            raise
        finally:
            page.close()


if __name__ == "__main__":
    main(run)
