"""Responsive regression matrix. Run with the isolated aix_workspace_browser harness."""

import json
from tests.aix_market_browser import fill, main, offers, request, seed_market, shot, sign_in

# Scroll to each control before hit testing so sticky headers and bottom navigation are exercised.
# The profile cover intentionally bleeds across its side padding. Test the actual scroller and account.
PROBE = r"""
() => {
  const errors=[];
  const desc=e=> e?.tagName+"."+String(e?.className||"").split(" ").slice(0,2).join(".")+" "+(e?.name||e?.dataset?.page||e?.getAttribute('href')?.split('/')[0]||'');
  const report=(type,e,delta='')=>errors.push(type+' '+desc(e)+' '+delta);
  const rect=e=>e.getBoundingClientRect();
  const root=document.scrollingElement;
  if (root.scrollHeight > innerHeight+2 || root.scrollWidth > innerWidth+2) errors.push('viewport overflow '+root.scrollWidth+'x'+root.scrollHeight);
  const areas='body,main,.workspace,.board,.board-body,.board-scroll,.figma-body,.figma-screen,.board-nav,.figma-nav,.store,.view,.market-dialog,.profile-account,.stack,form,.card,.record,.supplier-dashboard-grid,.fleet,.inbox-content,.offer-table,table,.search-bar,.supplier-filters,.dashboard-top';
  const small='h1,h2,h3,p,.status-pill,main label, .store td, .store th, .inbox-heading, .order-guide, .store strong,dt,dd,summary';
  const click='a[href],summary,button:not(:disabled),textarea,select,input:not([type=hidden],[type=file],[type=range]):not(:disabled)';
  for (const e of (document.querySelector('dialog[open]') || document).querySelectorAll(areas+','+small+','+click)) {
    const r=rect(e);
    if (e.classList.contains("sr-only") || !r.width || !r.height || getComputedStyle(e).visibility==='hidden') continue;
    if (e.closest('details:not([open])') && !e.closest('summary')) continue;
    if (e.clientWidth && e.scrollWidth > e.clientWidth+2 && !e.matches('input,textarea,select')) {
      if (getComputedStyle(e).overflowX!=='auto' && getComputedStyle(e).overflowX!=='scroll')
        report('overflow',e,e.scrollWidth-e.clientWidth);
    }
    if (!e.matches(click)|| e.closest('[inert]') || getComputedStyle(e).pointerEvents==='none') continue;
    if (e.matches('button,select,input') && e.clientHeight && e.scrollHeight>e.clientHeight+3) report('clip',e,e.scrollHeight-e.clientHeight);
    if (r.right>innerWidth+2 || r.left< -2) report('outside',e,Math.ceil(Math.max(r.right-innerWidth,-r.left)));
    if(r.width<10 || r.height<10 || e.closest('.geo') && !e.classList.contains('geo-marker')) continue;
    e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
    const b=rect(e);
    const x=b.x+b.width/2,y=b.y+b.height/2;
    const hit=document.elementFromPoint(x,y);
    if (!e.contains(hit)) report('miss',e,desc(hit));
  }
  if (Math.abs(scrollY)>1 || Math.abs(scrollX)>1) errors.push('workspace moved while scrolling');
  if (document.querySelector('a button,button a,a a')) errors.push('nested links or buttons');
  if (document.querySelectorAll('h1').length!==1) errors.push("page heading count "+document.querySelectorAll("h1").length);
  if (document.body.innerText.match(/(^|\n)9:41(\n|$)/)) errors.push("mock device clock");
  return [...new Set(errors)];
}
"""


def paths(data, role):
    common = [
        ("orders", "orders", "[data-order-id]"),
        ("order", "orders/" + data.opened["id"], "[data-order-refresh]"),
        ("billed", "orders/" + data.completed["id"], "[data-order-refresh]"),
        ("wallet", "wallet", "[data-results] article"),
        ("messages", "messages", ".inbox-row:not(.inbox-system)"),
        ("history", None, "[data-transcript]"),
        ("profile", "profile", ".profile-page"),
    ]
    if role == "buyer":
        return [
            ("home", "market", "[data-featured] a"),
            ("api", "market/api", "[data-compare-id]"),
            ("compare", None, "[data-compare] article"),
            ("gpu", "market/gpu", "[data-compare-id]"),
            ("map", None, ".geo-marker"),
            ("detail", "product/" + data.gpus[0]["id"], "[data-listing-facts]"),
            ("text", "product/" + data.models[0]["id"], "[data-listing-facts]"),
            ("rfqs", "rfqs", 'a[href^="#rfqs/"]'),
        ] + common
    gpu = data.gpus[0]
    return [
        ("supply", "supply", ".gpu-ring"),
        ("analysis", "supply/analytics", ".analysis-products"),
        ("catalog", "supply/products", ".catalog-link"),
        ("editor", f"supply/{gpu['supplier_id']}/{gpu['id']}", "#sku-" + gpu["id"]),
        ("rfqs", "rfqs", ".request-card"),
        ("quote", None, "[data-quote]"),
        ("monitor", "monitor/" + data.opened["id"], "[data-monitor-id]"),
        ("usage", "monitor/" + data.completed["id"], "[data-monitor-id]"),
        ("notifications", "notifications", ".notice-event"),
    ] + common


def open_screen(page, entry, name, path, selector):
    if name == "quote":
        page.locator(".request-card:has([data-state=SUBMITTED]) a").first.click()
    elif name == "map":
        offers(page, page.locator("[data-view=map]").click)
    elif name == "compare":
        page.locator("[data-open-compare]").click()
    elif name == "history":
        page.locator(".inbox-row:not(.inbox-system)").first.click()
    else:
        page.goto(entry + "#" + path)
    page.locator(selector).first.wait_for(state="visible")
    if name in ("api", "gpu"):
        form = page.locator("[data-search]")
        if name == "api":
            fill(form, q="Atlas-32B", currency="USD", unit="MILLION_TOKEN",
                 monthly_input="10000000", monthly_output="2000000")
        else:
            fill(form, currency="CNY", unit="GPU_HOUR", min_price="2.00", max_price="5.00")
        offers(page, form.locator("button[type=submit]").first.click)
        for box in page.locator("[data-compare-id]").all()[:2]:
            box.check()
    if name in ("detail", "text") and page.locator(".inquiry-details").count():
        page.locator(".inquiry-details summary").click()
    if name == "editor":
        page.locator(selector + " .listing-editor summary").click()
    if name == "quote":
        page.locator("[data-add-fee]").click()
    if name == "profile":
        page.locator("[data-password-change]").evaluate("e => e.closest('details').open = true")
    page.evaluate("document.fonts.ready")


def run(client, browser, output):
    data = seed_market(client)
    base = str(client.base_url).rstrip("/") + "/"
    for order, body in ((data.opened, "Please check the GPU schedule."), (data.completed, "请核对这笔订单的用量。")):
        request(client, "POST", f"/rfqs/{order['rfq_id']}/messages", data.buyer, status=201, json={"body": body})
    checks, errors = {}, []
    for mobile in (False, True):
        entry = base + ("mobile/" if mobile else "")
        for role in ("buyer", "supplier"):
            device = "mobile" if mobile else "desktop"
            for lang in ("zh-CN", "en"):
                label = f"{role}-{device}-{lang}"
                ctx = browser.new_context(is_mobile=mobile, has_touch=mobile, locale="zh-CN",
                                          viewport={"width": 390 if mobile else 1440, "height": 844})
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
                page = ctx.new_page()
                page.set_default_timeout(8500)
                page.on("pageerror", lambda e: errors.append(str(e)))
                try:
                    sign_in(page, entry, data.buyer_account if role == "buyer" else data.seller_account, role)
                    if lang == "en":
                        page.locator("button[data-language]").first.click()
                    for name, route, selector in paths(data, role):
                        open_screen(page, entry, name, route, selector)
                        for width in (1440, 1280, 768, 390, 320):
                            page.set_viewport_size({"width": width, "height": 844 if width < 500 else 1024})
                            page.wait_for_timeout(80)
                            key = f"{label}-{width}-{name}"
                            if name in ("home", "api", "gpu", "supply") or width == (390 if mobile else 1440):
                                page.evaluate("""() => document.querySelectorAll('.figma-body,.board-scroll,dialog')
                                              .forEach(e => e.scrollTop=0)""")
                                shot(page, output, key)
                            issues = page.evaluate(PROBE)
                            checks[key] = issues
                            if issues:
                                shot(page, output, "issue-" + key)
                                print("ISSUE", key, issues[:4])
                        if name == "compare":
                            page.keyboard.press("Escape")
                    print("CHECKED", label)
                except Exception:
                    shot(page, output, label + "-failure")
                    raise
                finally:
                    ctx.close()
                    (output / "layout.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    failures = {key: v for key, v in checks.items() if v}
    assert not failures and not errors, (list(failures.items())[:3], errors)
    print("PASS", browser.version, len(checks), "layout checks on two routes, five widths and two languages")


if __name__ == "__main__":
    main(run)
