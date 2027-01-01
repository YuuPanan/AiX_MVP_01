import { msg, errorText, markup, setLabel, setText, dateText, decimal, amount } from "./i18n.js";
import { fixedDigits, price, quoteCents, usageUnits as units } from "./pricing.js";
import { mobileProduct } from "./mobile-trade.js";
import { showCover } from "./product-ui.js";
import { glyph, marketIcon } from "./icons.js";
import { restriction, eligibilityNote, productPath, requiredRegion, selectedConditions } from "./regions.js";
import { bindContact, bindInquiry, bindBlockedInquiry, inquiryBlock, detailFacts, capacityText } from "./listing.js";
import { rescheduleInquiry } from "./navigation.js";
import { buyerName, quoteBreakdown, short, watchDeadlines } from "./order-ui.js";
import { buyerAvatar, markRead, renderInbox, watchMessages } from "./notifications.js";
import { bindStatusFilters, statusFilters, supplierIcon } from "./supplier-ui.js";

const rfqStates = { SUBMITTED: msg("rfq.status.submitted"), QUOTED: msg("rfq.status.quoted"), ACCEPTED: msg("rfq.status.accepted"), REJECTED: msg("rfq.status.declined") };
const quoteStates = { SENT: msg("quote.status.sent"), ACCEPTED: msg("quote.status.accepted"), DECLINED: msg("quote.status.closed"), EXPIRED: msg("quote.status.expired") };
const discrete = new Set(["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN", "IMAGE", "REQUEST", "INSTANCE"]);
const trustMetricLabels = {
  token_attempts: msg("trust.metric.token_attempts"), token_successes: msg("trust.metric.token_successes"), token_errors: msg("trust.metric.token_errors"),
  token_timeouts: msg("trust.metric.token_timeouts"), token_unknown: msg("trust.metric.token_unknown"), token_success_rate: msg("trust.metric.token_success_rate"),
  token_success_p95_ms: msg("trust.metric.token_success_p95_ms"),
  token_interruptions: msg("trust.metric.token_interruptions"), token_stream_headers_p95_ms: msg("trust.metric.token_stream_headers_p95_ms"),
  token_stream_first_content_p95_ms: msg("trust.metric.token_stream_first_content_p95_ms"),
  compute_opening_orders: msg("trust.metric.compute_opening_orders"), compute_opened_orders: msg("trust.metric.compute_opened_orders"),
  compute_opening_rate: msg("trust.metric.compute_opening_rate"), compute_accepted_orders: msg("trust.metric.compute_accepted_orders"), compute_capacity_reviews: msg("trust.metric.compute_capacity_reviews"),
  compute_outages: msg("trust.metric.compute_outages"), compute_sla_breaches: msg("trust.metric.compute_sla_breaches"), compute_recoveries: msg("trust.metric.compute_recoveries"),
};
const trustEvidenceKinds = {
  TOKEN_AUTHORIZATION: msg("trust.authorization"), COMPUTE_RIGHTS: msg("trust.ownership"), BENCHMARK: msg("trust.benchmark"),
  GPU_POOL_OWNERSHIP: msg("trust.pool_ownership"), GPU_POOL_BENCHMARK: msg("trust.pool_benchmark"),
};
const trustEvidenceStates = { ACTIVE: msg("trust.active"), EXPIRED: msg("quote.status.expired"), REVOKED: msg("evidence.revoked") };
const trustSampleUnits = { gateway_attempt: msg("trust.sample_attempts"), order_and_event: msg("trust.sample_orders") };
const pageSize = 25;
const itemId = encodeURIComponent;
const time = (value) => dateText(value);
const money = (value, currency) => amount(price(value), currency);
const post = (ctx, path, body) => ctx.api(path, { method: "POST", body });

// The service requires a future start for both issuing and accepting a quote.
// This is distinct from the quote expiry and does not change an RFQ's stored state.
function rfqStart(rfq) {
  return ["SUBMITTED", "QUOTED"].includes(rfq.state)
    ? Date.parse(rfq.compute_schedule?.starts_at ?? rfq.compute_starts_at) : NaN;
}

function schedulePassed(rfq) {
  return rfqStart(rfq) <= Date.now();
}

function acceptanceDeadline(rfq, expiry) {
  const start = rfqStart(rfq), end = Date.parse(expiry);
  return Math.min(Number.isFinite(start) ? start : Infinity, Number.isFinite(end) ? end : Infinity);
}

function offerDeadline(rfq, quote) {
  if (["ACCEPTED", "DECLINED"].includes(quote.state)) return quoteStates[quote.state];
  const end = acceptanceDeadline(rfq, quote.expires_at);
  const expired = quote.state === "EXPIRED" || end <= Date.now();
  const status = expired ? quoteStates.EXPIRED : quoteStates[quote.state] ?? quote.state;
  const key = end === rfqStart(rfq) ? "quote.cutoff_start" : "quote.expiration";
  return msg(key, { status, expiry: time(end) });
}

function rfqStatus(rfq) {
  return schedulePassed(rfq) ? msg("rfq.start_passed") : rfqStates[rfq.state] ?? rfq.state;
}

function localTime(hoursAhead) {
  const date = new Date(Date.now() + hoursAhead * 3_600_000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function isoTime(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error(msg("error.date_time"));
  return date.toISOString();
}

async function optionalProduct(ctx, id, required) {
  try {
    return await ctx.api(`/products/${itemId(id)}` + (required ? "?required_deployment_country=" + encodeURIComponent(required) : ""));
  } catch (error) {
    if (error.status !== 404) throw error;
    return null;
  }
}

function requestPicture(ctx, product) {
  return `<span class="request-picture">${product ? marketIcon(product.market) : ctx.navigationIcon("rfqs")}</span>`;
}

function requestCover(ctx, element, product) {
  if (product?.has_cover && product.status === "PUBLISHED" && !product.paused_at) {
    showCover(ctx, element.querySelector(".market-symbol"), product);
  }
}

function pager(offset, count) {
  if (!offset && count <= pageSize) return "";
  return `<form class="row" aria-label="${msg("common.pagination")}" data-pager>
    <button type="submit" class="secondary" name="offset" value="${offset - pageSize}" ${offset ? "" : "disabled"}>${msg("common.previous")}</button>
    <span>${msg("common.page", { page: 1 + offset / pageSize })}</span>
    <button type="submit" class="secondary" name="offset" value="${offset + pageSize}" ${count <= pageSize ? "disabled" : ""}>${msg("common.next")}</button>
  </form>`;
}

function bindPager(ctx, panel, handler) {
  const form = panel.querySelector("[data-pager]");
  if (!form) return;
  // The submitting button is excluded by FormData(form).
  form.addEventListener("submit", (event) => {
    form.dataset.offset = event.submitter?.value ?? "";
  });
  ctx.bind(form, async (_, current) => {
    if (!current.dataset.offset) return;
    await handler(Number(current.dataset.offset));
    panel.scrollIntoView({ block: "start" });
  });
}

function bindTrust(ctx, panel, productId) {
  const section = panel.querySelector("[data-trust]");
  const body = section.querySelector("[data-trust-content]");
  section.addEventListener("toggle", () => {
    if (section.open && !body.hasAttribute("aria-busy")) void renderTrust(ctx, body, productId);
  });
}

async function renderTrust(ctx, body, productId) {
  body.setAttribute("aria-busy", "true");
  markup(body, `<p role="status">${msg("trust.loading")}</p>`);
  try {
    const trust = await ctx.api(`/products/${itemId(productId)}/trust`);
    if (!ctx.current()) return;
    const escape = ctx.escape;
    const stamp = (value) => value ? dateText(value, "utc") : "—";
    markup(body, `
      <p><strong>${trust.status === "Observed" ? msg("trust.observed") : msg("trust.insufficient")}</strong> ${msg("trust.sample", { count: trust.sample_count, unit: trustSampleUnits[trust.sample_unit] ?? "" })}</p>
      <p class="muted">${msg("trust.product_window", { version: trust.product_version, days: trust.window.days })}<br>
        ${msg("time.range", { start: stamp(trust.window.start), end: stamp(trust.window.end) })}</p>
      <p class="muted">${msg("trust.updated", { time: stamp(trust.updated_at) })}</p>
      <section><h3>${msg("trust.evidence")}</h3>
        ${trust.evidence.map((item) => `<p>${escape(trustEvidenceKinds[item.kind] ?? item.kind)} · ${escape(trustEvidenceStates[item.status])}<br>
          <small>${msg("trust.verification", { reviewed: stamp(item.reviewed_at), expiry: stamp(item.valid_until) })}</small></p>`).join("") || `<p class="muted">${msg("trust.empty")}</p>`}
      </section>
      <section><h3>${msg("trust.metrics")}</h3><dl>${trust.metrics.map((metric) => {
        const unit = metric.key.endsWith("_rate") ? "%" : "";
        const value = metric.value == null ? msg("trust.insufficient") : `${metric.value}${unit}`;
        return `<div><dt>${escape(trustMetricLabels[metric.key] ?? metric.key)}</dt>
          <dd>${msg("trust.metric_sample", { value, count: metric.sample_count })}<br><small>${msg("trust.definition." + metric.key)}</small></dd></div>`;
      }).join("")}</dl></section>`);
  } catch {
    if (ctx.current()) markup(body, `<p role="alert">${msg("trust.failed")}</p>`);
  } finally {
    body.removeAttribute("aria-busy");
  }
}

async function renderProduct(ctx, id) {
  const escape = ctx.escape;
  const { panel } = ctx.mount({
    loading: true, title: msg("product.details"), ...ctx.productBack,
  });
  const product = await ctx.api(productPath(ctx,id));
  const profile = await ctx.api(`/suppliers/${itemId(product.supplier_id)}/public-profile`);
  const scheduled = product.market === "COMPUTE" && product.unit === "GPU_HOUR";
  const step = discrete.has(product.unit) ? "1" : "0.001";
  const blocked = inquiryBlock(ctx, product);
  markup(panel, `<section class="stack product-detail">
    <figure class="product-hero"><img src="/mobile/assets/product.jpg" alt="${msg("product.illustration")}"></figure>
    <h2>${escape(product.name)}</h2>
    <p class="product-cost"><strong>${escape(money(product.unit_price, product.currency))}</strong> / ${escape(units[product.unit] ?? product.unit)}</p>
    <p><a data-seller href="#market/suppliers/${itemId(product.supplier_id)}">${escape(profile.name)}</a>${profile.verified ? ` ${msg("product.authorized")}` : ""}</p>
    ${eligibilityNote(product)}<section data-listing-facts></section>
    <div class="item-actions">
    <button type="button" class="secondary" data-contact>${msg("vendor.contact")}</button>
    ${!blocked ? `<details class="inquiry-details"><summary>${msg("rfq.create")}</summary><form class="stack" data-rfq>
      <p data-procurement-subject>${msg("rfq.buyer", { name: ctx.organizationName })}</p>
      ${requiredRegion(selectedConditions(ctx,id).required_deployment_country)}
      ${scheduled ? `
        <label>${msg("product.count")}<input type="number" name="gpu_count" min="1" max="10000" value="${escape(product.specification.gpu_count)}" required></label>
        <label>${msg("rfq.hours")}<input type="number" name="duration_hours" min="1" max="2160" value="24" required></label>
        <label>${msg("rfq.local_start")}<input type="datetime-local" name="starts_at" value="${localTime(48)}" required></label>
      ` : `<label>${msg("rfq.quantity_label", { unit: units[product.unit] ?? product.unit })}<input type="number" name="quantity" min="${step}" step="${step}" required></label>`}
      <aside class="figma-estimate"><div><strong>${msg("rfq.estimate")}</strong><output data-quote-estimate>${msg("estimate.incomplete")}</output></div>
        <p>${msg("rfq.tax_hint")}</p></aside>
      <label>${msg("rfq.requirements")}<textarea name="requirements" maxlength="3000" ${scheduled ? "" : "required"}></textarea></label>
      <button type="submit" class="primary">${msg("rfq.send")}</button>
    </form></details>` : `<button type="button" class="primary" data-blocked-inquiry>${msg("rfq.create")}</button>`}
    </div>
    <details class="record" data-trust><summary>${msg("trust.profile")}</summary>
      <div class="stack" data-trust-content></div>
    </details>
  </section>`, "beforeend");

  const hero = panel.querySelector(".product-hero");
  showCover(ctx, hero.querySelector("img"), product);
  const explainBlock = bindBlockedInquiry(ctx, panel, blocked, product);
  const form = panel.querySelector("[data-rfq]");
  bindContact(ctx,panel,product.supplier_id,id,() => {
    if (blocked) return explainBlock(true);
    form.closest("details").open = true;
    ctx.notify(msg("vendor.first_item"));
    form.elements.requirements.focus();
  });
  if (form) bindInquiry(ctx, form, product, scheduled);
  bindTrust(ctx, panel, product.id);
  await detailFacts(ctx, product, panel, units[product.unit] ?? product.unit);
  if (!ctx.current()) return;
  if (form && location.hash.endsWith("/quote")) {
    form.closest("details").open = true;
    form.scrollIntoView({block: "center"});
  }
}

function lookupDialog() {
  return `<dialog class="panel rfq-query" id="rfq-query" aria-labelledby="rfq-query-title">
      <h2 id="rfq-query-title">${msg("rfq.lookup")}</h2>
      <form>
        <label>${msg("rfq.id")}<input type="text" role="searchbox" name="rfq_id" maxlength="80" placeholder="${msg("rfq.id_hint")}" autocomplete="off" enterkeyhint="search" required autofocus></label>
        <div class="actions rfq-query-actions">
          <button class="secondary" type="button" data-cancel-query>${msg("cover.cancel")}</button>
          <button class="primary" type="submit">${msg("rfq.query")}</button>
        </div>
      </form>
    </dialog>`;
}

function bindLookup(ctx, panel, header, form, load, activeId) {
  const dialog = panel.querySelector("#rfq-query");
  const query = dialog.querySelector("form");
  const cancel = dialog.querySelector("[data-cancel-query]");
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "secondary rfq-filter-trigger";
  setLabel(trigger, "aria-label", msg("rfq.find"));
  trigger.setAttribute("aria-controls", dialog.id);
  trigger.setAttribute("aria-haspopup", "dialog");
  trigger.innerHTML = '<img src="/mobile/assets/search.svg" width="18" height="18" alt="">';
  header.append(trigger);
  trigger.addEventListener("click", () => {
    query.elements.rfq_id.value = activeId();
    query.querySelector(".form-error").hidden = true;
    dialog.showModal();
  });
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (cancel.disabled) event.preventDefault();
  });
  dialog.addEventListener("close", () => trigger.focus());
  ctx.bind(query, async ({ rfq_id }) => {
    const id = rfq_id.trim();
    if (!id) throw new Error(msg("rfq.id_required"));
    cancel.disabled = true;
    try {
      await load(form.elements.state.value, 0, id);
      dialog.close();
    } finally {
      cancel.disabled = false;
    }
  });
}

const buyerRfqSize = 5;
const inquiryStates = { ...rfqStates, EXPIRED: msg("quote.status.expired") };

function inquiryState(rfq, quotes) {
  if (schedulePassed(rfq)) return "EXPIRED";
  if (rfq.overview) return rfq.state === "QUOTED" && Date.parse(rfq.overview.quoted_until) <= Date.now()
    ? "EXPIRED" : rfq.overview.status;
  if (rfq.state === "QUOTED" && !quotes.some(q => q.state === "SENT" && Date.parse(q.expires_at) > Date.now())) return "EXPIRED";
  return rfq.state;
}

function inquiryBadge(state) {
  return `<span class="purchase-badge" data-rfq-status data-state="${state}">${inquiryStates[state]}</span>`;
}

function requestedQuantity(rfq, product) {
  const count = decimal(price(rfq.quantity));
  const unit = product?.unit ?? rfq.overview?.unit;
  if (rfq.compute_schedule || unit === "GPU_HOUR") return msg("purchase.gpu_hours", { count });
  return `${count} ${units[unit] ?? ""}`;
}

function inquiryProduct(ctx, rfq, product, quotes, detail) {
  const { escape } = ctx;
  const item = product ?? quotes[0]?.snapshot ?? rfq.overview;
  const schedule = rfq.compute_schedule;
  const supplier = rfq.overview?.supplier_name ?? product?.supplier_name ?? quotes[0]?.snapshot.supplier_organization_name;
  const type = item?.market === "COMPUTE" || schedule ? msg("purchase.rental") : item?.market === "TOKEN_API" ? msg("market.model_api") : "";
  const facts = schedule ? [
    [msg("purchase.cards"), msg("unit.gpu_count", { count: decimal(schedule.gpu_count) })],
    [msg("purchase.duration"), msg("purchase.hours", { hours: decimal(schedule.duration_hours) })],
    [msg("purchase.total_usage"), requestedQuantity(rfq, item)],
    [msg("purchase.start"), time(schedule.starts_at)], [msg("purchase.end"), time(schedule.ends_at)],
  ] : [
    ...(item?.specification?.model ? [[msg("product.model_name"), item.specification.model],
      [msg("product.version"), item.specification.model_version]] : []),
    [msg("market.pricing_unit"), units[item?.unit] ?? item?.unit],
    [msg("purchase.requested"), decimal(price(rfq.quantity))],
    [msg("product.region"), item?.service_region],
  ];
  if (rfq.requirements && (detail || !schedule)) facts.push([msg("purchase.notes"), rfq.requirements]);
  return `<div class="inquiry-product">
    ${requestPicture(ctx, item)}
    <div><h2>${escape(item?.name ?? rfq.overview?.product_name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) }))}</h2>
      <p>${type ? type + " · " : ""}${escape(supplier || rfq.supplier_organization_id)}</p>
      ${product ? "" : `<p>${msg("purchase.unlisted")}</p>`}</div>
    ${detail ? inquiryBadge(inquiryState(rfq, quotes)) : ""}
  </div>
  <dl class="inquiry-facts">${facts.filter(([,value]) => value != null).map(([key,value]) =>
    `<div><dt>${key}</dt><dd>${escape(value)}</dd></div>`).join("")}</dl>
  ${requiredRegion(rfq.required_deployment_country)}`;
}

async function buyerInquiries(ctx, panel, header) {
  const { escape } = ctx;
  const saved = ctx.supplierView.buyerInquiries ??= { state: "", offset: 0, id: "" };
  const watch = watchDeadlines(ctx);
  const tips = {
    SUBMITTED: msg("purchase.waiting"), QUOTED: msg("purchase.compare"), ACCEPTED: msg("purchase.ordered"),
    REJECTED: msg("purchase.declined"), EXPIRED: msg("quote.expired"),
  };
  panel.classList.add("purchase-work");
  markup(panel, `<div class="purchase-intro"><p>${msg("purchase.rfq_intro")}</p>
    <a href="#orders" class="secondary">${ctx.navigationIcon("orders")}${msg("purchase.orders")} <span aria-hidden="true">↗</span></a></div>
    <div class="inquiry-board" data-inquiries>
      <section class="purchase-box inquiry-index">
        <div class="purchase-heading"><h2>${msg("rfq.history")}</h2><span data-count></span></div>
        <form data-state-filter>
          <label>${msg("rfq.status")}<select name="state"><option value="">${msg("rfq.all")}</option>
            ${Object.entries(inquiryStates).map(([key,value])=>`<option value="${key}">${value}</option>`).join("")}
          </select></label>
          <button type="submit" class="secondary">${glyph("sliders-horizontal")}${msg("rfq.filter")}</button>
        </form>
        <button type="button" class="purchase-link" data-clear-rfq hidden>${msg("market.reset")} ×</button>
        <div data-inquiry-rows></div>
      </section>
      <section data-inquiry-summary tabindex="-1" aria-live="polite"></section>
    </div>${lookupDialog()}`, "beforeend");
  const rows = panel.querySelector("[data-inquiry-rows]");
  const summary = panel.querySelector("[data-inquiry-summary]");
  const count = panel.querySelector("[data-count]");
  const form = panel.querySelector("[data-state-filter]");
  const clear = panel.querySelector("[data-clear-rfq]");
  let version = 0;
  form.elements.state.value = saved.state;
  function select(rfq, product, focus) {
    saved.selected = rfq.id;
    for (const button of rows.querySelectorAll("[data-inquiry]")) {
      button.setAttribute("aria-pressed", String(button.dataset.inquiry === saved.selected));
    }
    const state = inquiryState(rfq);
    markup(summary, `<div class="purchase-box inquiry-summary">
      <div class="purchase-heading"><h2>${msg("purchase.summary")} <span>${escape(short(rfq.id))}</span></h2>
        ${inquiryBadge(state)}</div>
      ${inquiryProduct(ctx, rfq, product, [], false)}
      <div class="inquiry-tip" data-state="${state}"><span aria-hidden="true">${state === "ACCEPTED" ? "✓" : "i"}</span>
        <p>${schedulePassed(rfq) ? msg("rfq.reschedule") : tips[state]}</p></div>
      <div class="purchase-actions">
        <a class="secondary" href="#messages/${itemId(rfq.id)}">${ctx.navigationIcon("messages")}${msg("vendor.contact")}</a>
        <a class="primary" href="#rfqs/${itemId(rfq.id)}">${msg("purchase.details")} <span aria-hidden="true">→</span></a>
      </div>
    </div>`);
    requestCover(ctx, summary.querySelector(".request-picture"), product);
    if (focus && summary.getBoundingClientRect().top >= rows.getBoundingClientRect().bottom - 1) {
      summary.focus({ preventScroll: true });
      summary.scrollIntoView({ block: "start" });
    }
  }
  async function load(state, offset = 0, id = "") {
    const request = ++version;
    const current = () => ctx.current() && request === version;
    watch();
    Object.assign(saved, { state, offset, id });
    clear.hidden = !(state || id);
    rows.setAttribute("aria-busy", "true");
    markup(rows, `<p role="status" class="empty-state">${msg("common.loading")}</p>`);
    count.replaceChildren();
    summary.replaceChildren();
    try {
      const params = { buyer_status: state || "ALL", rfq_id: id || undefined, offset, limit: buyerRfqSize };
      const items = await ctx.api(ctx.scoped("/rfqs", params));
      if (!current()) return;
      if (!items.length && offset) return load(state);
      const ids = [...new Set(items.map(rfq => rfq.product_id))];
      const products = new Map(await Promise.all(ids.map(async key => [key, await optionalProduct(ctx, key)])));
      if (!current()) return;
      const total = items[0]?.overview.total ?? 0;
      setText(count, msg("purchase.records", { count: decimal(total) }));
      if (!items.length) {
        saved.selected = null;
        markup(rows, `<p class="empty-state">${msg("rfq.empty")}</p>`);
        return;
      }
      const list = items.map(rfq => {
        const product = products.get(rfq.product_id);
        return `<button class="inquiry-row" type="button" data-inquiry="${escape(rfq.id)}">
          <span>${escape(short(rfq.id))}</span><time datetime="${escape(rfq.created_at)}">${dateText(rfq.created_at, "rental")}</time>
          <strong>${escape(product?.name ?? rfq.overview.product_name)}</strong>
          ${inquiryBadge(inquiryState(rfq))}
          <small>${escape(rfq.overview.supplier_name)} · ${requestedQuantity(rfq, product)}</small>
        </button>`;
      }).join("");
      markup(rows, `${list}${total > buyerRfqSize ? `<div class="inquiry-pages" data-pager>
        <button type="button" class="secondary" data-prev aria-label="${msg("common.previous")}" ${offset ? "" : "disabled"}>‹</button>
        <span>${1 + offset / buyerRfqSize} / ${Math.ceil(total / buyerRfqSize)}</span>
        <button type="button" class="secondary" data-next aria-label="${msg("common.next")}" ${offset + items.length >= total ? "disabled" : ""}>›</button>
      </div>` : ""}`);
      const choose = (item, focus) => select(item, products.get(item.product_id), focus);
      rows.querySelectorAll("[data-inquiry]").forEach((button,i) => button.onclick = () => choose(items[i], true));
      choose(items.find(r => r.id === saved.selected) ?? items[0], false);
      for (const [key, step] of [["prev",-1],["next",1]]) {
        const button = rows.querySelector(`[data-${key}]`);
        if (button) button.onclick = async () => {
          await load(state, offset + step * buyerRfqSize);
          panel.scrollIntoView({ block: "start" });
        };
      }
      watch(items.map(rfq => {
        const end = acceptanceDeadline(rfq, rfq.overview.quoted_until);
        return end > Date.now() && rfq.overview.status !== "EXPIRED" ? end : NaN;
      }), () => { if (current()) void load(state, offset, id); });
    } catch (error) {
      if (!current()) return;
      markup(rows, `<p class="form-error" role="alert">${escape(errorText(error))}</p>
        <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
      rows.querySelector("[data-retry]").onclick = () => load(state, offset, id);
    } finally {
      if (current()) rows.removeAttribute("aria-busy");
    }
  }
  clear.onclick = () => {
    form.elements.state.value = "";
    void load("");
  };
  form.elements.state.onchange = event => load(event.target.value);
  ctx.bind(form, ({ state }) => load(state));
  bindLookup(ctx, panel, header, form, load, () => saved.id);
  await load(saved.state, saved.offset, saved.id);
}


async function renderRfqList(ctx, route, system = false) {
  const escape = ctx.escape;
  const messages = route === "messages";
  const quotes = route === "quotes";
  const inbox = messages && ["supplier", "buyer"].includes(ctx.role);
  const requests = !messages && !quotes && ctx.role === "supplier";
  const title = system ? msg("notification.system") : inbox ? msg("nav.messages") : messages ? msg("rfq.messages") : quotes ? msg("supplier.quotes") :
    ctx.role === "supplier" ? msg("nav.incoming_rfqs") : ctx.role === "buyer" ? msg("nav.purchase_rfqs") : msg("rfq.list");
  const states = quotes ? { QUOTED: msg("rfq.status.quoted"), ACCEPTED: msg("rfq.status.accepted") } : { "": msg("rfq.all"), ...rfqStates };
  const { panel, header } = ctx.mount({
    title, back: system ? "#messages" : !messages && ctx.role === "supplier" ? "#supply" : undefined,
    backLabel: system ? msg("message.back") : msg("supplier.back"),
  });
  if (inbox) return renderInbox(ctx, panel, header, system);
  if (route === "rfqs" && ctx.role === "buyer") return buyerInquiries(ctx, panel, header);
  markup(panel, `
    ${messages ? "" : `<form data-state-filter class="stack">
      ${requests ? statusFilters(msg("rfq.status"), states, ["", "SUBMITTED", "QUOTED"]) : `
        <label>${quotes ? msg("rfq.quote_status") : msg("rfq.status")}<select name="state">${Object.entries(states).map(([value, label]) =>
          `<option value="${value}">${label}</option>`).join("")}</select></label>
        <button class="secondary" type="submit">${msg("rfq.filter")}</button>`}
    </form>
    ${lookupDialog()}`}
    <section class="stack" data-inquiries aria-label="${messages ? msg("rfq.conversations") : quotes ? msg("nav.quote_history") : msg("rfq.history")}"></section>`, "beforeend");
  const results = panel.querySelector("[data-inquiries]");
  const watch = watchDeadlines(ctx);
  let activeState = "";
  let activeRfqId = "";
  let loadVersion = 0;
  async function load(state, offset = 0, rfqId = "") {
    const version = ++loadVersion;
    results.setAttribute("aria-busy", "true");
    if (!rfqId) {
      watch();
      markup(results, `<p role="status" class="muted">${msg("common.loading")}</p>`);
    }
    try {
      await renderRows(version, state, offset, rfqId);
    } catch (error) {
      if (!ctx.current() || version !== loadVersion) return;
      if (rfqId) {
        // A lookup can supersede the initial list before its rows arrive.
        if (results.querySelector('[role="status"]')) void load(state, offset);
        throw error;
      }
      markup(results, `<p role="alert" class="form-error">${escape(errorText(error))}</p>
        <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
      results.querySelector("[data-retry]").onclick = () => load(state, offset);
    } finally {
      if (version === loadVersion) results.removeAttribute("aria-busy");
    }
  }
  async function renderRows(version, state, offset, rfqId) {
    let items;
    if (rfqId) {
      const rfq = await ctx.api(ctx.scoped(`/rfqs/${itemId(rfqId)}`)).catch((error) => {
        if (error.status === 404) return null;
        throw error;
      });
      const matches = rfq && (!state || rfq.state === state) && !(state === "SUBMITTED" && schedulePassed(rfq));
      items = matches ? [rfq] : [];
    } else {
      const params = { limit: pageSize + 1, offset, ...(state && { state }) };
      if (state === "SUBMITTED") params.open_window = true;
      items = await ctx.api(ctx.scoped("/rfqs", params));
    }
    if (!ctx.current() || version !== loadVersion) return;
    const count = items.length;
    items = items.slice(0, pageSize);
    const products = await Promise.all([...new Set(items.map((rfq) => rfq.product_id))].map(async (id) => [id, await optionalProduct(ctx, id)]));
    if (!ctx.current() || version !== loadVersion) return;
    const byId = new Map(products);

    activeState = state;
    activeRfqId = rfqId;
    markup(results, `${items.map((rfq) => {
      const product = byId.get(rfq.product_id);
      if (ctx.role === "supplier") {
        const unit = units[product?.unit] ?? (rfq.compute_schedule ? msg("unit.gpu_hour") : "");
        return `<article class="record request-card">
          <a href="#${route}/${itemId(rfq.id)}">
            ${requestPicture(ctx, product)}
            <div><h2>${escape(product?.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) }))}</h2>
              <span>${rfq.compute_schedule ? msg("rfq.schedule", { count: rfq.compute_schedule.gpu_count, hours: rfq.compute_schedule.duration_hours })
                : `${decimal(price(rfq.quantity))} ${escape(unit)}`}</span>
              <small>${escape(rfq.id.slice(0, 8).toUpperCase())} <time datetime="${escape(rfq.created_at)}">${time(rfq.created_at)}</time></small>
            </div>
            <span class="status-pill" data-rfq-status data-state="${escape(rfq.state)}">${escape(rfqStatus(rfq))}</span>
          </a></article>`;
      }
      return `<article class="record stack">
        <h2>${escape(product?.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) }))}</h2>
        <p><span data-rfq-status>${escape(rfqStatus(rfq))}</span> · ${escape(time(rfq.created_at))}</p>
        ${messages ? "" : `<p class="muted">${decimal(rfq.quantity)} ${escape(units[product?.unit] ?? (rfq.compute_schedule ? msg("unit.gpu_hour") : ""))}</p>`}
        <a class="secondary" href="#${route}/${itemId(rfq.id)}">${messages ? msg("rfq.view_thread") : quotes ? msg("rfq.view_quote") : msg("rfq.view")}</a>
      </article>`;
    }).join("") || `<p>${messages ? msg("rfq.no_messages") : quotes ? msg("rfq.no_quotes") : msg("rfq.empty")}</p>`}
    ${rfqId ? "" : pager(offset, count)}`);
    const labels = results.querySelectorAll("[data-rfq-status]");
    watch(items.map(rfqStart), index => {
      labels[index].dataset.state = "EXPIRED";
      setText(labels[index], msg("rfq.start_passed"));
    });
    results.querySelectorAll(".request-picture").forEach((el,i) => requestCover(ctx, el, byId.get(items[i].product_id)));
    if (!rfqId) bindPager(ctx, results, (next) => load(activeState, next));
  }
  const form = panel.querySelector("[data-state-filter]");
  if (form) {
    if (requests) bindStatusFilters(form, state => load(state));
    else ctx.bind(form, ({ state }) => load(state));
    bindLookup(ctx, panel, header, form, load, () => activeRfqId);
  }
  await load(quotes ? "QUOTED" : "");
}

function rfqSummary(ctx, rfq, product, quotes) {
  const escape = ctx.escape;
  const name = product?.name ?? quotes[0]?.snapshot.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) });
  const schedule = rfq.compute_schedule;
  const required = requiredRegion(rfq.required_deployment_country);
  if (ctx.role === "supplier") {
    const unit = units[product?.unit ?? quotes[0]?.snapshot.unit] ?? (schedule ? msg("unit.gpu_hour") : "");
    return `<section class="request-summary">
      <div class="request-title">${requestPicture(ctx, product)}<div>
        <h2>${escape(name)}</h2><p>${msg("rfq.quantity", { quantity: decimal(price(rfq.quantity)), unit })}</p>
        <strong data-rfq-status>${escape(rfqStatus(rfq))}</strong>
      </div></div>
      <h3>${msg("rfq.requirements")}</h3>
      <div class="request-requirements">${required}
        ${schedule ? `<p>${msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })}<br>
          ${msg("time.range", { start: time(schedule.starts_at), end: time(schedule.ends_at) })}</p>` : ""}
        ${rfq.requirements ? `<p>${escape(rfq.requirements)}</p>` : ""}
        <small>${msg("rfq.id")} <code>${escape(rfq.id)}</code></small>
      </div>
    </section>`;
  }
  return `<section class="record stack">
    <h2>${escape(name)}</h2><p data-rfq-status>${escape(rfqStatus(rfq))}</p>
    <p class="muted">${msg("rfq.id")} <code>${escape(rfq.id)}</code></p>${required}
    <p>${msg("rfq.quantity", { quantity: decimal(rfq.quantity), unit: units[product?.unit ?? quotes[0]?.snapshot.unit] ?? (schedule ? msg("unit.gpu_hour") : "") })}</p>
    ${schedule ? `<p>${msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })}<br>
      ${msg("time.range", { start: time(schedule.starts_at), end: time(schedule.ends_at) })}</p>` : ""}
    ${rfq.requirements ? `<p>${escape(rfq.requirements)}</p>` : ""}
  </section>`;
}

async function quoteHistory(ctx, path) {
  const quotes = [];
  while (ctx.current()) {
    const page = await ctx.api(ctx.scoped(path, { limit: 100, offset: quotes.length }));
    quotes.push(...page);
    if (page.length < 100) break;
  }
  return quotes;
}

async function renderRfq(ctx, id, route) {
  const escape = ctx.escape;
  const path = `/rfqs/${itemId(id)}`;
  const buyer = ctx.role === "buyer";
  const { panel } = ctx.mount({
    loading: true, title: ctx.role === "supplier" ? msg("supplier_ui.review") : msg("rfq.heading"),
    back: `#${route}`, backLabel: route === "quotes" ? msg("quote.back") : msg("quote.back_rfqs"),
  });
  const rfq = await ctx.api(ctx.scoped(path));
  const [quotes, product] = await Promise.all([
    buyer ? quoteHistory(ctx, `${path}/quotes`) : ctx.api(ctx.scoped(`${path}/quotes`)),
    optionalProduct(ctx, rfq.product_id, rfq.required_deployment_country),
  ]);
  if (!ctx.current()) return;
  if (buyer) {
    // An unpublished listing has no public detail. Never use the history label to authorize an offer.
    if (!product && !quotes.length) {
      const [record] = await ctx.api(ctx.scoped("/rfqs", { buyer_status: "ALL", rfq_id: id, limit: 1 }));
      if (!ctx.current()) return;
      rfq.overview = record?.overview;
    }
    panel.classList.add("purchase-work", "inquiry-detail");
    if (ctx.supplierView.buyerInquiries) ctx.supplierView.buyerInquiries.selected = rfq.id;
  }
  const canQuote = ctx.role === "operator" || (ctx.role === "supplier" && ctx.organizationId === rfq.supplier_organization_id);
  const passed = schedulePassed(rfq);
  const scheduled = product && rfq.compute_schedule && ["SUBMITTED", "QUOTED"].includes(rfq.state);
  const shortfall = scheduled && rfq.available_gpus != null && rfq.available_gpus < rfq.compute_schedule.gpu_count;
  const canAccept = !shortfall && !passed && buyer && ctx.organizationId === rfq.buyer_organization_id && rfq.state === "QUOTED";
  let matchingOrder;
  if (rfq.state === "ACCEPTED") {
    const related = await ctx.api(ctx.scoped("/orders", { rfq_id: rfq.id, limit: 1 }));
    matchingOrder = related.find((order) => order.rfq_id === rfq.id);
  }
  markup(panel, `<div class="stack${ctx.role === "supplier" ? " quote-review" : ""}">
    ${buyer ? `<div class="purchase-intro">
      <p>${msg("rfq.id")} <code>${escape(rfq.id)}</code></p>
      <a class="primary" href="#messages/${itemId(id)}">${ctx.navigationIcon("messages")}${msg("quote.conversation")} <span aria-hidden="true">→</span></a>
    </div>
    <section class="purchase-box inquiry-need">${inquiryProduct(ctx, rfq, product, quotes, true)}</section>` :
    `<div class="row"><a href="#messages/${itemId(id)}">${msg("quote.conversation")}</a>
      <button type="button" class="secondary" data-refresh-quotes>${msg("quote.refresh")}</button></div>
    ${rfqSummary(ctx, rfq, product, quotes)}`}
    ${buyer && product && restriction(product) && ["SUBMITTED", "QUOTED"].includes(rfq.state)
      ? `<p class="notice">${restriction(product)} <a href="#product/${itemId(product.id)}">${msg("market.details")}</a></p>` : ""}
    <p class="notice" role="status" data-rfq-window${passed ? "" : " hidden"}>${msg("rfq.reschedule")}</p>
    ${scheduled ? `<p data-quote-capacity class="${shortfall ? "notice" : "muted"}"${passed ? " hidden" : ""}>
      ${capacityText(rfq.available_gpus, rfq.compute_schedule.gpu_count)}</p>` : ""}
    ${scheduled && buyer ? `<button type="button" class="secondary" data-reschedule${shortfall || passed ? "" : " hidden"}>${msg("capacity.change")}</button>` : ""}
    <section class="stack quote-history" aria-label="${msg("quote.supplier")}"${!buyer && !quotes.length && (passed || (ctx.role === "supplier" && product && rfq.state === "SUBMITTED")) ? " hidden" : ""}>
      ${buyer ? `<div class="purchase-heading"><h2>${msg("quote.supplier")} <span>${msg("purchase.offers", { count: decimal(quotes.length) })}</span></h2>
        <button type="button" class="secondary" data-refresh-quotes><span aria-hidden="true">↻</span> ${msg("quote.refresh")}</button></div>`
        : `<h2>${msg("quote.supplier")}</h2>`}
      ${quotes.map((quote) => {
        let unavailable = "";
        if (rfq.state === "QUOTED" && quote.state === "SENT") {
          if (!product) unavailable = msg("quote.unavailable");
          else if (restriction(product)) unavailable = restriction(product);
          else if (product.version !== quote.snapshot.product_version ||
            (canAccept && (product.eligibility?.deployment_country ?? null) !== (quote.snapshot.deployment_country ?? null)))
            unavailable = msg("error.product_changed");
          else if (Date.parse(quote.expires_at) <= Date.now()) unavailable = msg("quote.expired");
        }
        return `<article class="record stack">
        ${buyer ? `<div class="purchase-heading"><strong>${escape(quote.snapshot.supplier_organization_name || product?.supplier_name || rfq.supplier_organization_id)}</strong>
          <time>${time(quote.created_at)}</time></div>` : ""}
        <h3>${escape(amount(quote.amount, quote.snapshot.currency))}</h3>
        <p>${escape(money(quote.snapshot.unit_price, quote.snapshot.currency))} / ${escape(units[quote.snapshot.unit] ?? quote.snapshot.unit)}</p>
        ${quoteBreakdown(quote.snapshot, quote.id, escape)}
        <p>${escape(quote.snapshot.terms)}</p>
        <p data-offer-expiry>${offerDeadline(rfq, quote)}</p>
        ${quote.state === "ACCEPTED" || quote.state === "DECLINED" || rfqStart(rfq) < Date.parse(quote.expires_at)
          ? `<details><summary>${msg("quote.original")}</summary>${time(quote.expires_at)}</details>` : ""}
        ${unavailable ? `<p class="muted">${escape(unavailable)}</p>` : ""}
        ${canAccept && quote.state === "SENT" && !unavailable ? `<form data-accept-quote="${escape(quote.id)}">
          ${quote.snapshot.buyer_organization_name ? `<p data-procurement-subject>${msg("rfq.buyer", { name: buyerName(quote.snapshot) })}</p>` : ""}
          <button type="submit" class="primary">${msg("quote.accept")}</button>
        </form>` : ""}
      </article>`;
      }).join("") || (buyer ? `<div class="inquiry-empty">${ctx.navigationIcon("orders")}
        <strong>${msg("quote.pending")}</strong><p>${inquiryState(rfq, quotes) === "SUBMITTED" ? msg("purchase.waiting") : msg("purchase.no_offer")}</p></div>`
        : canQuote ? `<p>${msg("quote.none_sent")}</p>` : `<p>${msg("quote.pending")}</p>`)}
      ${rfq.state === "ACCEPTED" ? `<a href="#orders${matchingOrder ? "/" + itemId(matchingOrder.id) : ""}" class="secondary">${msg("quote.order")}</a>` : ""}
    </section>
    ${canQuote && product && restriction(product) && ["SUBMITTED", "QUOTED"].includes(rfq.state) ? eligibilityNote(product) : ""}
    ${canQuote && !passed && product && !restriction(product) && ["SUBMITTED", "QUOTED"].includes(rfq.state) ? `<section class="record stack quote-editor"><h2>${msg("quote.prepare")}</h2>
      <form class="stack" data-quote>
        <label>${msg("quote.price", { currency: product.currency })}<input name="unit_price" type="number" min="0.00000001" step="any" value="${escape(product.unit_price)}" required></label>
        <div class="fee-editor">
          <div class="row between"><strong>${msg("supplier_ui.breakdown")}</strong>
            <button type="button" class="secondary" data-add-fee>＋ ${msg("quote.add_fee")}</button></div>
          <div class="base-charge"><div><b>${escape(product.name)}</b><small data-line-purpose></small></div><strong data-base-charge></strong></div>
          <div class="stack" data-fee-rows role="group" aria-label="${msg("quote.fees")}"></div>
          <small data-no-fees>${msg("quote.no_fees")}</small>
        </div>
        <aside class="figma-estimate fee-estimate">
          <div><span>${msg("quote.subtotal")}</span><span data-subtotal></span></div>
          <div><span>${msg("quote.fee_sum")}</span><span data-fee-sum></span></div>
          <div><strong>${msg("quote.total")}</strong><output data-quote-total></output></div>
          <p>${msg("quote.explanation", { quantity: decimal(rfq.quantity), unit: units[product.unit] ?? product.unit })}</p></aside>
        <label>${msg("quote.deadline")}<input name="expires_at" type="datetime-local" value="${localTime(24)}" required></label>
        ${rfq.compute_schedule ? '<p class="muted" data-deadline-preview role="status"></p>' : ""}
        <label>${msg("quote.terms")}<textarea name="terms" maxlength="3000" required></textarea></label>
        <button type="submit" class="primary">${msg("quote.send")}</button>
      </form></section>` : ""}
    ${canQuote && rfq.state === "SUBMITTED" ? `<details><summary>${msg("quote.unable")}</summary><form data-decline class="stack">
      <label>${msg("quote.decline_reason")}<textarea name="reason" maxlength="3000" required></textarea></label>
      <button type="submit" class="secondary">${msg("quote.decline")}</button>
    </form></details>` : ""}
  </div>`, "beforeend");
  if (buyer || ctx.role === "supplier") requestCover(ctx, panel.querySelector(".request-picture"), product);
  const watch = watchDeadlines(ctx);
  const reschedule = panel.querySelector("[data-reschedule]");
  const changeWindow = () => rescheduleInquiry(ctx, rfq, "rfqs/" + itemId(id));
  reschedule?.addEventListener("click", changeWindow);
  const deadlines = [rfqStart(rfq), ...quotes.map(q => q.state === "SENT" ? Date.parse(q.expires_at) : NaN)];
  watch(deadlines, index => {
    const badge = panel.querySelector("[data-rfq-status]");
    if (index === 0) {
      panel.querySelector("[data-rfq-window]").hidden = false;
      panel.querySelector("[data-quote-capacity]")?.setAttribute("hidden", "");
      if (reschedule) reschedule.hidden = false;
      if (!buyer && !quotes.length) panel.querySelector(".quote-history").hidden = true;
      for (const action of panel.querySelectorAll("[data-quote] [type=submit], [data-accept-quote]")) action.hidden = true;
      if (!buyer) setText(badge, msg("rfq.start_passed"));
    }
    if (buyer) {
      const state = inquiryState(rfq, quotes);
      badge.dataset.state = state;
      setText(badge, inquiryStates[state]);
    }
    panel.querySelectorAll("[data-offer-expiry]").forEach((row, i) => {
      const q = quotes[i];
      if (q.state !== "SENT" || acceptanceDeadline(rfq, q.expires_at) > Date.now()) return;
      setText(row, offerDeadline(rfq, q));
      row.closest("article").querySelector("[data-accept-quote]")?.remove();
    });
    if (schedulePassed(rfq)) panel.querySelector("[data-deadline-preview]")?.remove();
  });
  const refreshQuotes = () => {
    ctx.notify("");
    return ctx.refresh();
  };
  panel.querySelector("[data-refresh-quotes]").addEventListener("click", refreshQuotes);
  const quote = panel.querySelector("[data-quote]");
  if (quote) {
    const deadline = quote.querySelector("[data-deadline-preview]");
    if (deadline) {
      const expiry = quote.elements.expires_at;
      const previewDeadline = () => {
        if (!expiry.value) return setText(deadline, msg("quote.deadline"));
        const end = acceptanceDeadline(rfq, expiry.value);
        const startsFirst = end === rfqStart(rfq);
        deadline.classList.toggle("notice", startsFirst);
        setText(deadline, msg(startsFirst ? "quote.start_limit" : "quote.accept_limit", { expiry: time(end) }));
      };
      expiry.addEventListener("input", previewDeadline);
      previewDeadline();
    }
    const total = quote.querySelector("[data-quote-total]");
    const rows = quote.querySelector("[data-fee-rows]");
    const add = quote.querySelector("[data-add-fee]");
    const items = () => [...rows.children].map(row => ({
      name: row.querySelector("[name=fee_name]").value.trim(),
      purpose: row.querySelector("[name=fee_purpose]").value.trim(),
      amount: row.querySelector("[name=fee_amount]").value,
    }));
    const display = cents => cents == null ? "—" :
      amount(String(cents / 100n) + "." + String(cents % 100n).padStart(2, "0"), product.currency);
    const preview = () => {
      const unit = quote.elements.unit_price.value;
      const fees = items();
      const subtotal = /^\d{1,12}(\.\d{1,8})?$/.test(unit) ? quoteCents(unit, rfq.quantity) : null;
      const sum = fees.every(row => /^\d{1,21}(\.\d{1,2})?$/.test(row.amount))
        ? fees.reduce((value, row) => value + fixedDigits(row.amount, 2), 0n) : null;
      quote.querySelector("[data-no-fees]").hidden = fees.length > 0;
      setText(quote.querySelector("[data-line-purpose]"), subtotal == null ? msg("quote.check_price") :
        `${money(unit, product.currency)} × ${decimal(price(rfq.quantity))} ${units[product.unit] ?? product.unit}`);
      setText(quote.querySelector("[data-base-charge]"), display(subtotal));
      setText(quote.querySelector("[data-subtotal]"), display(subtotal));
      setText(quote.querySelector("[data-fee-sum]"), display(sum));
      if (subtotal == null || sum == null) {
        setText(total, msg("quote.check_price"));
        return false;
      }
      const cents = subtotal + sum;
      if (cents <= 0n || cents >= 10n ** 23n) {
        setText(total, msg("quote.out_of_range"));
        return false;
      }
      setText(total, display(cents));
      return true;
    };
    add.onclick = () => {
      markup(rows, `<div class="fee-row" data-fee-row>
        <label>${msg("quote.fee_name")}<input name="fee_name" maxlength="160" required></label>
        <label>${msg("quote.fee_purpose")}<input name="fee_purpose" maxlength="500" required></label>
        <label>${msg("quote.fee_amount", { currency: product.currency })}
          <input name="fee_amount" inputmode="decimal" type="number" min="0" step="0.01" required></label>
        <button type="button" class="secondary" data-remove-fee>${msg("quote.remove_fee")}</button>
      </div>`, "beforeend");
      const row = rows.lastElementChild;
      row.querySelector("[data-remove-fee]").onclick = () => {
        quote.dispatchEvent(new Event("input"));
        row.remove();
        preview();
        add.focus();
      };
      row.querySelector("input").focus();
      preview();
    };
    quote.addEventListener("input", preview);
    preview();
    ctx.bind(quote, async ({unit_price, expires_at, terms}) => {
      if (schedulePassed(rfq)) throw new Error(msg("rfq.reschedule"));
      if (!preview()) throw new Error(msg("quote.invalid_total"));
      const fee_items = items();
      if (fee_items.some(row => !row.name || !row.purpose)) throw new Error(msg("quote.fee_required"));
      await post(ctx, `${path}/quotes`, { unit_price, fee_items, expires_at: isoTime(expires_at), terms: terms.trim() });
      ctx.notify(msg("quote.sent"));
      await ctx.refresh();
    });
  }
  const decline = panel.querySelector("[data-decline]");
  if (decline) ctx.bind(decline, async (fields) => {
    await post(ctx, `${path}/decline`, { reason: fields.reason.trim() });
    ctx.notify(msg("quote.declined"));
    await ctx.refresh();
  });
  for (const form of panel.querySelectorAll("[data-accept-quote]")) {
    ctx.bind(form, async () => {
      if (schedulePassed(rfq)) throw new Error(msg("rfq.reschedule"));
      const offer = quotes.find(q => q.id === form.dataset.acceptQuote);
      if (Date.parse(offer.expires_at) <= Date.now()) throw new Error(msg("quote.expired"));
      if (ctx.purchaseBlocked) return ctx.showPurchaseIssue(ctx.purchaseBlocked, msg("quote.cannot_accept"));
      let order;
      try {
        order = await post(ctx, `/quotes/${itemId(form.dataset.acceptQuote)}/accept`);
      } catch (error) {
        if (![403, 404, 409, 503].includes(error.status)) throw error;
        if (reschedule && ["error.capacity_short", "error.authorization_window", "error.start_time"].includes(error.code)) {
          reschedule.hidden = false;
          const preview = panel.querySelector("[data-quote-capacity]");
          preview.className = "notice";
          setText(preview, errorText(error));
          for (const action of panel.querySelectorAll("[data-accept-quote]")) action.remove();
          ctx.showNotice(msg("quote.cannot_accept"), errorText(error), msg("capacity.change"), changeWindow);
        } else ctx.showNotice(msg("quote.cannot_accept"), errorText(error), msg("quote.refresh"), refreshQuotes);
        return;
      }
      ctx.notify(msg("quote.accepted"));
      ctx.route(`orders/${itemId(order.id)}`);
    });
  }
}

async function renderThread(ctx, id) {
  const escape = ctx.escape;
  const rfqPath = `/rfqs/${itemId(id)}`;
  const path = `${rfqPath}/messages`;
  const { panel, header } = ctx.mount({
    loading: true, title: msg("message.title"), back: "#messages", backLabel: msg("message.back"),
  });
  header.classList.add("thread-header");
  const combined = ctx.role === "supplier" || ctx.role === "buyer";
  const selling = ctx.role === "supplier";
  const loadThread = before_id => ctx.api(ctx.scoped(path, { before_id, combined: combined || undefined }));
  if (!combined) markup(header, `<a class="secondary" href="#rfqs/${itemId(id)}">${msg("rfq.view")}</a>`, "beforeend");
  const thread = await loadThread();
  const side = ctx.role === "operator" ? "OPERATOR" : combined ? ctx.role.toUpperCase() : null;
  const partyNames = { BUYER: msg("message.buyer"), SUPPLIER: msg("message.supplier"), OPERATOR: msg("role.operator") };
  let { messages, next_before_id: before, can_send: canSend } = thread;
  let replyId = id;
  let contexts = thread.contexts;
  let context;
  const reference = row => row.order_id ? msg("order.reference", { id: row.order_id.slice(0, 8).toUpperCase() })
    : msg("rfq.reference", { id: row.rfq_id.slice(0, 8).toUpperCase() });
  const watch = watchDeadlines(ctx);
  function showContext() {
    const current = contexts.find(row => row.rfq_id === replyId);
    const box = panel.querySelector(".chat-context");
    markup(box, `<div class="chat-target">
      ${contexts.length > 1 ? `<label>${msg("inbox.reply_to")}
        <select data-reply-context>${contexts.map(row =>
          `<option value="${escape(row.rfq_id)}"${row.rfq_id === replyId ? " selected" : ""}>${reference(row)} · ${escape(row.product_name)}</option>`).join("")}</select>
      </label>` : `<strong>${escape(current.product_name)}</strong>`}
      <div class="chat-links">
        <a href="#rfqs/${itemId(replyId)}">${msg("rfq.reference", { id: replyId.slice(0, 8).toUpperCase() })}</a>
        ${current.order_id ? `<a href="#orders/${itemId(current.order_id)}">${reference(current)}</a>` : ""}
        <span data-rfq-status>${escape(rfqStatus(current))}</span>
      </div>
    </div>`);
    watch([rfqStart(current)], () => setText(box.querySelector("[data-rfq-status]"), msg("rfq.start_passed")));
    const select = box.querySelector("select");
    if (select) select.onchange = () => {
      replyId = select.value;
      showContext();
      box.querySelector("select").focus({ preventScroll: true });
    };
  }
  if (combined) {
    const heading = header.querySelector("h1, .wide-title");
    const name = thread.peer_name || msg("workspace.personal_buyer");
    heading.removeAttribute("aria-hidden");
    markup(heading, `<span class="chat-person">${buyerAvatar(thread.peer_name, escape)}
      <span>${escape(name)}<small>${selling ? msg("message.buyer") : msg("message.supplier")}</small></span></span>`);
    context = '<div class="chat-context"></div>';
  } else {
    const rfq = await ctx.api(ctx.scoped(rfqPath));
    context = `<p class="muted">${msg("message.summary", { id: rfq.id.slice(0, 8).toUpperCase(), status: rfqStatus(rfq) })}</p>`;
  }
  markup(panel, `<div class="stack conversation">
    ${context}
    <form data-older hidden><button type="submit" class="secondary">${msg("message.earlier")}</button></form>
    <section data-transcript class="stack" aria-label="${msg("message.transcript")}"></section>
    <form class="stack" data-message>
      <label><span${combined ? ' class="sr-only"' : ""}>${msg("nav.messages")}</span><textarea name="body" maxlength="2000" placeholder="${combined ? msg("supplier_ui.compose") : msg("message.hint")}" required></textarea></label>
      <button type="submit" class="primary">${combined ? `${supplierIcon("send")}<span class="sr-only">${msg("message.send")}</span>` : msg("message.send")}</button>
    </form>
    <p class="muted" data-read-only>${msg("message.readonly")}</p>
    <form data-refresh-thread><button type="submit" class="secondary">${msg("message.refresh")}</button></form>
  </div>`, "beforeend");
  const transcript = panel.querySelector("[data-transcript]");
  const paginate = panel.querySelector("[data-older]");
  const form = panel.querySelector("[data-message]");
  const refresh = panel.querySelector("[data-refresh-thread]");
  if (combined) {
    header.append(refresh);
    markup(refresh.querySelector("button"), `${supplierIcon("history")}<span class="sr-only">${msg("message.refresh")}</span>`);
  }
  function showLatest() {
    if (combined) transcript.scrollTop = transcript.scrollHeight;
    else refresh.scrollIntoView({ block: "nearest" });
  }
  // A slow refresh must not replace messages sent or paged in the meantime.
  let stamp = 0;
  let busy = false;
  function bindThread(control, action) {
    ctx.bind(control, async (fields) => {
      stamp++;
      busy = true;
      const others = [paginate, form, refresh].filter((other) => other !== control);
      for (const other of others) other.querySelector("button").disabled = true;
      try {
        await action(fields);
      } finally {
        busy = false;
        for (const other of others) other.querySelector("button").disabled = false;
      }
    });
  }
  function sender(message) {
    if (message.sender_side === "OPERATOR") return msg("role.operator");
    if (message.sender_side === "BUYER" && thread.personal_buyer) return msg("workspace.personal_buyer");
    return message.sender_name;
  }
  function show() {
    const byId = new Map(contexts?.map(row => [row.rfq_id, row]));
    markup(transcript, messages.map(message => {
      const source = byId.get(message.rfq_id);
      return `<article class="record${side && side === message.sender_side ? " from-current-party" : ""}" data-message-id="${message.id}">
        <div class="row"><h2>${escape(sender(message))}</h2><span>${escape(partyNames[message.sender_side])}</span>
          <time>${escape(time(message.created_at))}</time></div>
        <p>${escape(message.body).replace(/\r?\n/g, "<br>")}</p>
        ${source && contexts.length > 1 ? `<a class="message-ref" href="#${source.order_id ? "orders/" + itemId(source.order_id) : "rfqs/" + itemId(source.rfq_id)}">
          ${reference(source)} · ${escape(source.product_name)}</a>` : ""}
      </article>`;
    }).join("") || `<p>${msg("message.empty")}</p>`);
    paginate.hidden = !before;
    form.hidden = !canSend;
    panel.querySelector("[data-read-only]").hidden = canSend;
  }

  if (combined) showContext();
  show();
  if (messages.length) showLatest();
  if (combined) void markRead(ctx, "message", messages);
  bindThread(paginate, async () => {
    const older = await loadThread(before);
    const height = transcript.scrollHeight;
    messages = [...older.messages, ...messages];
    before = older.next_before_id;
    canSend = older.can_send;
    show();
    if (combined) {
      transcript.scrollTop += transcript.scrollHeight - height;
      await markRead(ctx, "message", older.messages);
    }
  });
  bindThread(form, async (fields) => {
    if (!fields.body.trim()) throw new Error(msg("message.required"));
    const target = replyId;
    const message = await post(ctx, ctx.scoped(`/rfqs/${itemId(target)}/messages`), { body: fields.body.trim() });
    messages.push({ ...message, rfq_id: target });
    if (form.elements.body.value === fields.body) form.reset();
    show();
    ctx.notify(msg("message.sent"));
    if (combined) showLatest();
    else form.scrollIntoView({ block: "nearest" });
  });

  let polling = false;
  async function update(quiet = false) {
    const sentAt = stamp;
    const latest = await loadThread();
    if (!ctx.current() || (quiet && (busy || stamp !== sentAt || document.hidden))) return;
    const overlap = messages.findIndex(message => message.id === latest.messages[0]?.id);
    const merged = overlap === -1 ? latest.messages : [...messages.slice(0, overlap), ...latest.messages];
    const changed = combined && JSON.stringify(latest.contexts) !== JSON.stringify(contexts);
    if (changed) {
      contexts = latest.contexts;
      showContext();
    }
    if (!quiet || changed || merged.length !== messages.length || merged.at(-1)?.id !== messages.at(-1)?.id) {
      if (overlap === -1) before = latest.next_before_id;
      messages = merged;
      canSend = latest.can_send;
      show();
      showLatest();
    }
    if (combined) await markRead(ctx, "message", latest.messages);
  }
  bindThread(refresh, () => update());
  if (combined) watchMessages(ctx, async () => {
    if (polling || busy || transcript.scrollHeight - transcript.clientHeight - transcript.scrollTop > 36) return;
    polling = true;
    try {
      await update(true);
    } catch (error) {
      if (ctx.current() && [403, 404].includes(error.status)) void ctx.refresh();
    } finally {
      polling = false;
    }
  });
}

export function renderTrade(ctx, page, id) {
  if (ctx.mobile) {
    if (page === "product" && id) return mobileProduct(ctx, id, location.hash.split("/")[2] === "quote", bindTrust);
  }
  if (page === "product") return renderProduct(ctx, id);
  if (page === "messages" && id === "system" && ["supplier", "buyer"].includes(ctx.role)) return renderRfqList(ctx, page, true);
  if (page === "messages" && id) return renderThread(ctx, id);
  if (id && (page === "rfqs" || page === "quotes")) return renderRfq(ctx, id, page);
  return renderRfqList(ctx, page);
}
