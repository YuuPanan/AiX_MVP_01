import { msg, markup, setText } from "./i18n.js";

export const art = (name) => '/mobile/assets/' + name;

export const icon = (name) => '<img class="figma-icon" src="' + art(name + '.svg') + '" alt="">';

const navigationGlyphs = {
  back: '<path d="m16 4-8 8 8 8"/>',
  company: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h2m4 0h2M8 11h2m4 0h2M10 21v-6h4v6"/>',
  team: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 21v-2a6.5 6.5 0 0 1 13 0v2M16 5a3 3 0 1 1 0 6m2 3c2 .5 3.5 2 3.5 5v2"/>',
  security: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M7 10V7a5 5 0 0 1 10 0v3m-5 4v3"/>',
  supply: '<rect x="3" y="3" width="18" height="8" rx="2"/><rect x="3" y="13" width="18" height="8" rx="2"/><path d="M7 7h.01M7 17h.01M11 7h6m-6 10h6"/>',
  market: '<path d="M4 10v11h16V10M3 10l2-6h14l2 6M3 10a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M9 21v-5h6v5"/>',
  rfqs: '<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M8 12h8m-8 4h5"/>',
  quotes: '<path d="M3 3h9l10 10-9 9L3 12Z"/><circle cx="8" cy="8" r="1.5"/>',
  orders: '<path d="M6 3h8l5 5v13H6zM14 3v5h5M9 12h7m-7 4h7"/>',
  monitor: '<rect x="2" y="3" width="20" height="15" rx="3"/><path d="m5 12 4-4 3 3 5-5 2 2M9 22h6m-3-4v4"/>',
  messages: '<path d="M20.5 11.5a8.5 8.5 0 0 1-12.3 7.6L4 20l.9-4.2a8.5 8.5 0 1 1 15.6-4.3ZM8 11.5h8m-8 3h5"/>',
  notifications: '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9m-8 12a2 2 0 0 0 4 0"/>',
  wallet: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M21 10h-5a2 2 0 0 0 0 4h5m-4-2h.01"/>',
  profile: '<circle cx="12" cy="7.5" r="3.5"/><path d="M4.5 21v-1.5a7.5 7.5 0 0 1 15 0V21"/>',
  ops: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="m7 12 3 3 7-7"/>',
};

export function navigationIcon(tab) {
  return '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
    navigationGlyphs[{'supply/products':'supply', 'market/suppliers':'company', 'market/solutions':'supply'}[tab] ?? tab] + '</svg>';
}

// History keeps catalogue inputs only. Eligibility and prices always come from fresh API reads.
function productTerms(query = {}) {
  const terms = {};
  for (const name of ["monthly_input", "monthly_output", "gpu_count", "duration_hours"]) {
    if (/^\d{1,15}$/.test(query[name])) terms[name] = String(query[name]);
  }
  if (/^[A-Z]{2}$/.test(query.required_deployment_country)) {
    terms.required_deployment_country = String(query.required_deployment_country);
  }
  if (query.starts_at && Number.isFinite(Date.parse(query.starts_at))) {
    terms.starts_at = new Date(query.starts_at).toISOString();
  }
  if (query.renewal) terms.renewal = query.renewal;
  if (query.reschedule) terms.reschedule = true;
  return terms;
}

export function rememberRental(query) {
  const saved = history.state?.productOrigin;
  if (saved?.hash === location.hash) {
    history.replaceState({productOrigin: {...saved, terms: productTerms(query)}}, "");
  }
}

export function rescheduleInquiry(ctx, source, parent) {
  if (ctx.purchaseBlocked) return ctx.showPurchaseIssue();
  const { product_id, compute_schedule, required_deployment_country } = source;
  const { gpu_count, duration_hours } = compute_schedule;
  ctx.marketSearch.returnTo = parent;
  ctx.marketSearch.conditions = { ids: [product_id], query: {
    gpu_count, duration_hours, required_deployment_country, reschedule: true,
  }};
  ctx.route("product/" + encodeURIComponent(product_id) + "/quote");
}

export function productNavigation(search, id, scope) {
  const saved = history.state?.productOrigin;
  const hash = location.hash;
  if (saved?.hash === hash && saved.scope === scope && /^(?:market(?:\/(?:api|gpu|solutions|suppliers(?:\/[\da-f-]+)?))?|(?:orders|rfqs)\/[\da-f-]+)$/.test(saved.parent)) {
    search.returnTo = saved.parent;
    search.productReturn = {from: "#" + saved.parent, top: saved.top};
    search.conditions = {ids: [id], query: productTerms(saved.terms)};
  } else {
    if (/^(orders|rfqs)\//.test(search.returnTo) && !search.conditions?.ids.includes(id)) search.returnTo = "market";
    const top = search.productReturn?.top ?? 0;
    const terms = productTerms(search.conditions?.ids.includes(id) ? search.conditions.query : {});
    history.replaceState({productOrigin: {hash, scope, parent: search.returnTo ?? "market", top, terms}}, "");
  }
  const parent = search.returnTo ?? "market";
  const backLabel = parent.startsWith("orders/") ? msg("renewal.back")
    : parent.startsWith("rfqs/") ? msg("quote.back_rfqs")
    : parent === "market/solutions" ? msg("product.back_solutions")
    : parent === "market/suppliers" ? msg("vendor.back_list")
    : parent.startsWith("market/suppliers/") ? msg("product.back_supplier") : msg("product.back");
  return {back: "#" + parent, backLabel};
}

export function mountMobile(root, {title, back, backLabel = msg("common.back"), nav, active = 'market', hideNav = false}) {
  markup(root, '<section class="figma-screen">' +
    '<header class="figma-header">' +
    (back ? `<a class="figma-icon-link" aria-label="${backLabel}" href="${back}">` + navigationIcon("back") + '</a>' : '') +
    '<h1></h1></header><div class="figma-body" data-figma-content></div>' +
    (hideNav ? '' : `<nav class="figma-nav" aria-label="${msg("nav.main")}">` + nav.map(([key, label]) =>
      '<a href="#' + key + '"' + (key === active ? ' aria-current="page"' : '') + '>' + navigationIcon(key) + label + '</a>'
    ).join('') + '</nav>') + '</section>');
  setText(root.querySelector('.figma-header h1'), title);
  return root.querySelector('[data-figma-content]');
}

export function pageUnavailable(panel) {
  markup(panel, `<section class="panel"><p role="alert">${msg("workspace.page_unavailable")}</p>
    <button class="primary" type="button" data-page-reload>${msg("common.refresh_page")}</button></section>`);
  panel.querySelector("[data-page-reload]").onclick = () => location.reload();
}
