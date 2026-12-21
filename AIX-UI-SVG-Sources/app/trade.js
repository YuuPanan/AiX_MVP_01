import { msg, errorText, markup, setLabel, setText, dateText, decimal, amount } from "./i18n.js";
import { bindEstimate, fixedDigits, marketComparison, mobileMarket, mobileProduct, price, productSpecs, quoteCents, searchMarket, showCover } from "./mobile-trade.js";
import { buyerName, quoteBreakdown, usageUnits as units } from "./orders.js";
import { buyerAvatar, markRead, renderInbox, watchMessages } from "./notifications.js";
import { bindStatusFilters, statusFilters, supplierIcon } from "./supplier-ui.js";

const marketplace = "aix_buyer_region_filtered_marketplace.svg";
const productScreen = "aix_product_details_reviews_unified.svg";
const rfqListScreen = "prototype_screens/prototype_quote_01_phone_01_quote_requests.svg";
const rfqDetailScreen = "prototype_screens/prototype_quote_02_phone_02_review_quote.svg";
const threadListScreen = "aix_supplier_messages_unified.svg";
const threadScreen = "aix_supplier_buyer_chat_unified.svg";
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

function localTime(hoursAhead) {
  const date = new Date(Date.now() + hoursAhead * 3_600_000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function isoTime(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error(msg("error.date_time"));
  return date.toISOString();
}

async function optionalProduct(ctx, id) {
  try {
    return await ctx.api(`/products/${itemId(id)}`);
  } catch (error) {
    if (error.status !== 404) throw error;
    return null;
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

function marketArtwork(svg) {
  const group = svg.querySelector('[id="Product_China_Telecom"]');
  const art = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  art.setAttribute("viewBox", "40 306 100 96");
  art.setAttribute("width", "72");
  art.setAttribute("height", "70");
  art.setAttribute("aria-hidden", "true");
  if (group) {
    art.append(...Array.from(group.children).slice(1, 4).map((node) => node.cloneNode(true)));
    group.remove();
  }
  return art;
}

function boardLabel(svg, original, label) {
  const node = Array.from(svg.querySelectorAll("text")).find((text) => text.textContent === original);
  if (node) setText(node, label);
}

async function renderMarket(ctx) {
  const escape = ctx.escape;
  const { header, panel, svg } = await ctx.mount(marketplace, {
    title: msg("market.heading"), top: 101,
    remove: ["Search_Field", "Region_Context", "Product_US_Compute_Hub"],
  });
  boardLabel(svg, "Compute Marketplace", msg("market.heading"));
  const illustration = marketArtwork(svg);
  markup(panel, `<form data-search class="stack">
    <div class="market-search">
      <label><span class="sr-only">${msg("market.search_hint")}</span><input type="search" name="q" maxlength="120" enterkeyhint="search" placeholder="${msg("market.search_hint")}"></label>
      <button class="primary" type="submit">${msg("market.search")}</button>
    </div>
    <label><span class="sr-only">${msg("market.selector")}</span><select name="market"><option value="COMPUTE">${msg("market.gpu")}</option><option value="TOKEN_API">${msg("market.model_api")}</option></select></label>
    <details><summary><span>${msg("market.filters")}</span> ${msg("market.filter_price")}</summary></details>
  </form>
  <section aria-label="${msg("market.compare")}" data-compare hidden></section>
  <section data-products class="stack" aria-label="${msg("market.search_results")}"></section>`, "beforeend");
  const comparison = marketComparison(ctx, panel);
  const search = panel.querySelector("[data-search]");
  const results = panel.querySelector("[data-products]");
  const filters = search.querySelector("details");
  filters.id = "market-filters";
  const expand = document.createElement("button");
  expand.type = "button";
  expand.className = "secondary";
  setLabel(expand, "aria-label", msg("market.filter_label"));
  expand.innerHTML = '<svg viewBox="339 61 24 24" width="24" height="24" aria-hidden="true"></svg>';
  expand.firstElementChild.append(svg.querySelector('[id="Header"] g'));
  expand.setAttribute("aria-expanded", "false");
  expand.setAttribute("aria-controls", filters.id);
  filters.addEventListener("toggle", () => expand.setAttribute("aria-expanded", String(filters.open)));
  expand.addEventListener("click", () => {
    filters.open = !filters.open;
    if (filters.open) filters.querySelector("input").focus();
  });
  header.append(expand);
  return searchMarket(ctx, search, results, (items, offset, changePage) => {
    markup(results, `<p role="status" class="muted">${items.length ? msg("market.results", { count: Math.min(items.length, pageSize) }) : msg("market.no_match")}</p>
      ${items.slice(0, pageSize).map((product) => `<article class="record product-card">
        <div class="row" data-product-item>
          <div><h3>${escape(product.name)}</h3>
            <p class="product-cost"><strong>${escape(money(product.unit_price, product.currency))}</strong> / ${escape(units[product.unit] ?? product.unit)}</p>
          </div>
        </div>
        <div class="product-specs">${productSpecs(product).map(text => `<span>${escape(text)}</span>`).join("")}</div>
        <p class="muted">${escape(product.service_region)} · ${escape(product.supplier_name)}</p>
        <div class="actions">
          <button type="button" class="secondary" data-compare-id="${escape(product.id)}"></button>
          <a class="primary" href="#product/${itemId(product.id)}" aria-label="${msg("market.product_link", { name: product.name })}">${msg("market.details")}</a>
        </div>
      </article>`).join("")}${pager(offset, items.length)}`);
    results.querySelectorAll("[data-product-item]").forEach((card, i) => {
      const placeholder = illustration.cloneNode(true);
      card.prepend(placeholder);
      showCover(placeholder, items[i]);
    });
    comparison.bind(items.slice(0, pageSize));
    bindPager(ctx, results, changePage);
  }, comparison.clear);
}

function productSpec(product) {
  const spec = product.specification;
  return product.market === "COMPUTE" ? [
    [msg("product.gpu_model"), spec.gpu_model], [msg("product.gpu_specs"), msg("product.gpu_summary", { count: spec.gpu_count, memory: spec.vram_gb })],
    [msg("product.physical_region"), spec.physical_region],
  ] : [[spec.api_type === "IMAGE" ? msg("product.image_model") : msg("product.model"), spec.model], [msg("product.version"), spec.model_version]];
}

async function renderTrust(ctx, panel, productId) {
  const body = panel.querySelector("[data-trust-content]");
  try {
    const trust = await ctx.api(`/products/${itemId(productId)}/trust`);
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
    markup(body, `<p role="alert">${msg("trust.failed")}</p>`);
  }
}

async function renderProduct(ctx, id) {
  const escape = ctx.escape;
  const { panel, svg } = await ctx.mount(productScreen, {
    title: msg("product.details"), top: 258, back: "#market", backLabel: msg("product.back"),
    remove: ["Product Summary", "Service Facts", "Tabs", "Reviews Summary", "Buyer Review", "Sticky Actions"],
  });
  svg.setAttribute("viewBox", "24 108 342 142");
  svg.setAttribute("width", "342");
  svg.setAttribute("height", "142");
  const product = await ctx.api(`/products/${itemId(id)}`);
  const profile = await ctx.api(`/suppliers/${itemId(product.supplier_id)}/public-profile`);
  const spec = [...productSpec(product), [msg("product.region"), product.service_region]];
  const scheduled = product.market === "COMPUTE" && product.unit === "GPU_HOUR";
  const step = discrete.has(product.unit) ? "1" : "0.001";
  const blocked = product.paused_at || product.status === "DRAFT"
    ? msg("error.listing_unavailable") : ctx.purchaseBlocked;
  markup(panel, `<section class="stack product-detail">
    <figure class="product-hero"><img src="/mobile/assets/product.jpg" alt="${msg("product.illustration")}"></figure>
    <h2>${escape(product.name)}</h2>
    <p class="product-cost"><strong>${escape(money(product.unit_price, product.currency))}</strong> / ${escape(units[product.unit] ?? product.unit)}</p>
    <p>${escape(profile.name)}${profile.verified ? ` ${msg("product.authorized")}` : ""}</p>
    <dl>${spec.map(([label, value]) => `<div><dt>${label}</dt><dd>${escape(value ?? "—")}</dd></div>`).join("")}</dl>
    ${!blocked ? `<details class="inquiry-details"><summary>${msg("rfq.create")}</summary><form class="stack" data-rfq>
      <p data-procurement-subject>${msg("rfq.buyer", { name: ctx.organizationName })}</p>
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
    <details class="record" data-trust><summary>${msg("trust.profile")}</summary>
      <div class="stack" data-trust-content><p role="status">${msg("trust.loading")}</p></div>
    </details>
  </section>`, "beforeend");

  const hero = panel.querySelector(".product-hero");
  hero.prepend(svg);
  showCover(hero.querySelector("img"), product);
  panel.querySelector("[data-blocked-inquiry]")?.addEventListener("click", () => ctx.showPurchaseIssue(blocked));
  const form = panel.querySelector("[data-rfq]");
  if (form) bindEstimate(form, product, scheduled);
  if (form) ctx.bind(form, async (fields) => {
    const body = {
      organization_id: ctx.organizationId, product_id: product.id, requirements: fields.requirements.trim(),
    };
    if (scheduled) body.compute_schedule = {
      gpu_count: Number(fields.gpu_count), starts_at: isoTime(fields.starts_at), duration_hours: Number(fields.duration_hours),
    };
    else body.quantity = fields.quantity;
    await ctx.submitInquiry(body);
  });
  await renderTrust(ctx, panel, product.id);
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
  const { panel, svg, header } = await ctx.mount(messages ? threadListScreen : rfqListScreen, {
    title, top: messages ? 134 : 114, crop: messages ? 76 : 55,
    back: system ? "#messages" : !messages && ctx.role === "supplier" ? "#supply" : undefined,
    backLabel: system ? msg("message.back") : msg("supplier.back"),
    remove: messages ? [
      "Message Filters", "Conversation Nova AI", "Conversation Pixel Lab",
      "Conversation Sora Compute", "Conversation Global Media", "Conversation Beijing Robotics",
    ] : ["Quote Card Pending", "Quote Card Approved", "Quote Card Declined"],
  });
  boardLabel(svg, messages ? "Messages" : "Quote Requests", title);
  if (messages) svg.querySelector('[id="Header"] text:first-child')?.remove();
  else svg.querySelector('path[d="M128 268 L118 278 L128 288"]')?.remove();
  if (inbox) return renderInbox(ctx, panel, header, system);
  markup(panel, `
    ${messages ? "" : `<form data-state-filter class="stack">
      ${requests ? statusFilters(msg("rfq.status"), states, ["", "SUBMITTED", "QUOTED"]) : `
        <label>${quotes ? msg("rfq.quote_status") : msg("rfq.status")}<select name="state">${Object.entries(states).map(([value, label]) =>
          `<option value="${value}">${label}</option>`).join("")}</select></label>
        <button class="secondary" type="submit">${msg("rfq.filter")}</button>`}
    </form>
    <dialog class="panel rfq-query" id="rfq-query" aria-labelledby="rfq-query-title">
      <h2 id="rfq-query-title">${msg("rfq.lookup")}</h2>
      <form>
        <label>${msg("rfq.id")}<input type="text" role="searchbox" name="rfq_id" maxlength="80" placeholder="${msg("rfq.id_hint")}" autocomplete="off" enterkeyhint="search" required autofocus></label>
        <div class="actions rfq-query-actions">
          <button class="secondary" type="button" data-cancel-query>${msg("cover.cancel")}</button>
          <button class="primary" type="submit">${msg("rfq.query")}</button>
        </div>
      </form>
    </dialog>`}
    <section class="stack" data-inquiries aria-label="${messages ? msg("rfq.conversations") : quotes ? msg("nav.quote_history") : msg("rfq.history")}"></section>`, "beforeend");
  const results = panel.querySelector("[data-inquiries]");
  let activeState = "";
  let activeRfqId = "";
  let loadVersion = 0;
  async function load(state, offset = 0, rfqId = "") {
    const version = ++loadVersion;
    let items;
    if (rfqId) {
      const rfq = await ctx.api(ctx.scoped(`/rfqs/${itemId(rfqId)}`)).catch((error) => {
        if (error.status === 404) return null;
        throw error;
      });
      items = rfq && (!state || rfq.state === state) ? [rfq] : [];
    } else {
      const params = { limit: pageSize + 1, offset, ...(state && { state }) };
      items = await ctx.api(ctx.scoped("/rfqs", params));
    }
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
            ${supplierIcon("quote")}
            <div><h2>${escape(product?.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) }))}</h2>
              <span>${rfq.compute_schedule ? msg("rfq.schedule", { count: rfq.compute_schedule.gpu_count, hours: rfq.compute_schedule.duration_hours })
                : `${decimal(price(rfq.quantity))} ${escape(unit)}`}</span>
              <small>${escape(rfq.id.slice(0, 8).toUpperCase())} · ${time(rfq.created_at)}</small>
            </div>
            <span class="status-pill" data-state="${escape(rfq.state)}">${escape(rfqStates[rfq.state] ?? rfq.state)}</span>
          </a></article>`;
      }
      return `<article class="record stack">
        <h2>${escape(product?.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) }))}</h2>
        <p>${escape(rfqStates[rfq.state] ?? rfq.state)} · ${escape(time(rfq.created_at))}</p>
        ${messages ? "" : `<p class="muted">${decimal(rfq.quantity)} ${escape(units[product?.unit] ?? (rfq.compute_schedule ? msg("unit.gpu_hour") : ""))}</p>`}
        <a class="secondary" href="#${route}/${itemId(rfq.id)}">${messages ? msg("rfq.view_thread") : quotes ? msg("rfq.view_quote") : msg("rfq.view")}</a>
      </article>`;
    }).join("") || `<p>${messages ? msg("rfq.no_messages") : quotes ? msg("rfq.no_quotes") : msg("rfq.empty")}</p>`}
    ${rfqId ? "" : pager(offset, count)}`);
    if (!rfqId) bindPager(ctx, results, (next) => load(activeState, next));
  }
  const form = panel.querySelector("[data-state-filter]");
  if (form) {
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
      query.elements.rfq_id.value = activeRfqId;
      query.querySelector(".form-error").hidden = true;
      dialog.showModal();
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
      if (cancel.disabled) event.preventDefault();
    });
    dialog.addEventListener("close", () => trigger.focus());
    ctx.bind(form, ({ state }) => load(state));
    if (requests) bindStatusFilters(form, () => form.requestSubmit());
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
  await load(quotes ? "QUOTED" : "");
}

function rfqSummary(ctx, rfq, product, quotes) {
  const escape = ctx.escape;
  const name = product?.name ?? quotes[0]?.snapshot.name ?? msg("rfq.reference", { id: rfq.id.slice(0, 8) });
  const schedule = rfq.compute_schedule;
  if (ctx.role === "supplier") {
    const unit = units[product?.unit ?? quotes[0]?.snapshot.unit] ?? (schedule ? msg("unit.gpu_hour") : "");
    return `<section class="request-summary">
      <div class="request-title">${supplierIcon("request")}<div>
        <h2>${escape(name)}</h2><p>${msg("rfq.quantity", { quantity: decimal(price(rfq.quantity)), unit })}</p>
        <strong>${escape(rfqStates[rfq.state] ?? rfq.state)}</strong>
      </div></div>
      <h3>${msg("rfq.requirements")}</h3>
      <div class="request-requirements">
        ${schedule ? `<p>${msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })}<br>
          ${msg("time.range", { start: time(schedule.starts_at), end: time(schedule.ends_at) })}</p>` : ""}
        ${rfq.requirements ? `<p>${escape(rfq.requirements)}</p>` : ""}
        <small>${msg("rfq.id")} <code>${escape(rfq.id)}</code></small>
      </div>
    </section>`;
  }
  return `<section class="record stack">
    <h2>${escape(name)}</h2><p>${escape(rfqStates[rfq.state] ?? rfq.state)}</p>
    <p class="muted">${msg("rfq.id")} <code>${escape(rfq.id)}</code></p>
    <p>${msg("rfq.quantity", { quantity: decimal(rfq.quantity), unit: units[product?.unit ?? quotes[0]?.snapshot.unit] ?? (schedule ? msg("unit.gpu_hour") : "") })}</p>
    ${schedule ? `<p>${msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })}<br>
      ${msg("time.range", { start: time(schedule.starts_at), end: time(schedule.ends_at) })}</p>` : ""}
    ${rfq.requirements ? `<p>${escape(rfq.requirements)}</p>` : ""}
  </section>`;
}

async function renderRfq(ctx, id, route) {
  const escape = ctx.escape;
  const path = `/rfqs/${itemId(id)}`;
  const { panel, svg } = await ctx.mount(rfqDetailScreen, {
    title: ctx.role === "supplier" ? msg("supplier_ui.review") : msg("rfq.heading"), top: 114, crop: 55, back: `#${route}`, backLabel: route === "quotes" ? msg("quote.back") : msg("quote.back_rfqs"),
  });
  svg.querySelector('path[d="M656 268 L646 278 L656 288"]')?.remove();
  boardLabel(svg, "Review Quote Request", msg("rfq.heading"));
  const rfq = await ctx.api(ctx.scoped(path));
  const [quotes, product] = await Promise.all([ctx.api(ctx.scoped(`${path}/quotes`)), optionalProduct(ctx, rfq.product_id)]);
  const canQuote = ctx.role === "operator" || (ctx.role === "supplier" && ctx.organizationId === rfq.supplier_organization_id);
  const canAccept = ctx.role === "buyer" && ctx.organizationId === rfq.buyer_organization_id && rfq.state === "QUOTED";
  let matchingOrder;
  if (rfq.state === "ACCEPTED") {
    const related = await ctx.api(ctx.scoped("/orders", { rfq_id: rfq.id, limit: 1 }));
    matchingOrder = related.find((order) => order.rfq_id === rfq.id);
  }
  markup(panel, `<div class="stack${ctx.role === "supplier" ? " quote-review" : ""}">
    <div class="row"><a href="#messages/${itemId(id)}">${msg("quote.conversation")}</a>
      <button type="button" class="secondary" data-refresh-quotes>${msg("quote.refresh")}</button></div>
    ${rfqSummary(ctx, rfq, product, quotes)}
    <section class="stack quote-history" aria-label="${msg("quote.supplier")}"${ctx.role === "supplier" && !quotes.length && product && rfq.state === "SUBMITTED" ? " hidden" : ""}>
      <h2>${msg("quote.supplier")}</h2>
      ${quotes.map((quote) => {
        let unavailable = "";
        if (rfq.state === "QUOTED" && quote.state === "SENT") {
          if (!product) unavailable = msg("quote.unavailable");
          else if (product.version !== quote.snapshot.product_version) unavailable = msg("error.product_changed");
          else if (Date.parse(quote.expires_at) <= Date.now()) unavailable = msg("quote.expired");
        }
        return `<article class="record stack">
        <h3>${escape(money(quote.amount, quote.snapshot.currency))}</h3>
        <p>${escape(money(quote.snapshot.unit_price, quote.snapshot.currency))} / ${escape(units[quote.snapshot.unit] ?? quote.snapshot.unit)}</p>
        ${quoteBreakdown(quote.snapshot, quote.id, escape)}
        <p>${escape(quote.snapshot.terms)}</p>
        <p>${msg("quote.expiration", { status: quoteStates[quote.state] ?? quote.state, expiry: time(quote.expires_at) })}</p>
        ${unavailable ? `<p class="muted">${escape(unavailable)}</p>` : ""}
        ${canAccept && quote.state === "SENT" && !unavailable ? `<form data-accept-quote="${escape(quote.id)}">
          ${quote.snapshot.buyer_organization_name ? `<p data-procurement-subject>${msg("rfq.buyer", { name: buyerName(quote.snapshot) })}</p>` : ""}
          <button type="submit" class="primary">${msg("quote.accept")}</button>
        </form>` : ""}
      </article>`;
      }).join("") || (canQuote ? `<p>${msg("quote.none_sent")}</p>` : `<p>${msg("quote.pending")}</p>`)}
      ${rfq.state === "ACCEPTED" ? `<a href="#orders${matchingOrder ? "/" + itemId(matchingOrder.id) : ""}" class="secondary">${msg("quote.order")}</a>` : ""}
    </section>
    ${canQuote && product && ["SUBMITTED", "QUOTED"].includes(rfq.state) ? `<section class="record stack quote-editor"><h2>${msg("quote.prepare")}</h2>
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
        <label>${msg("quote.terms")}<textarea name="terms" maxlength="3000" required></textarea></label>
        <button type="submit" class="primary">${msg("quote.send")}</button>
      </form></section>` : ""}
    ${canQuote && rfq.state === "SUBMITTED" ? `<details><summary>${msg("quote.unable")}</summary><form data-decline class="stack">
      <label>${msg("quote.decline_reason")}<textarea name="reason" maxlength="3000" required></textarea></label>
      <button type="submit" class="secondary">${msg("quote.decline")}</button>
    </form></details>` : ""}
  </div>`, "beforeend");
  const refreshQuotes = () => {
    ctx.notify("");
    return ctx.refresh();
  };
  panel.querySelector("[data-refresh-quotes]").addEventListener("click", refreshQuotes);
  const quote = panel.querySelector("[data-quote]");
  if (quote) {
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
      if (ctx.purchaseBlocked) return ctx.showPurchaseIssue(ctx.purchaseBlocked, msg("quote.cannot_accept"));
      let order;
      try {
        order = await post(ctx, `/quotes/${itemId(form.dataset.acceptQuote)}/accept`);
      } catch (error) {
        if (![403, 404, 409, 503].includes(error.status)) throw error;
        ctx.showNotice(msg("quote.cannot_accept"), errorText(error), msg("quote.refresh"), refreshQuotes);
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
  const { panel, svg, header } = await ctx.mount(threadScreen, {
    title: msg("message.title"), top: 99, crop: 36, back: "#messages", backLabel: msg("message.back"),
    remove: ["Order Context", "Messages", "Quick Actions", "Message Composer"],
  });
  const artwork = svg.getElementById("Chat Header");
  if (artwork) {
    const title = artwork.querySelector("text");
    setText(title, msg("message.title"));
    title.setAttribute("x", "54");
    title.setAttribute("y", "72");
    title.setAttribute("font-size", "19");
    artwork.replaceChildren(title);
  }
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
        <span>${escape(rfqStates[current.state] ?? current.state)}</span>
      </div>
    </div>`);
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
    context = `<p class="muted">${msg("message.summary", { id: rfq.id.slice(0, 8).toUpperCase(), status: rfqStates[rfq.state] ?? rfq.state })}</p>`;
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
    if (page === "market") return mobileMarket(ctx);
    if (page === "product" && id) return mobileProduct(ctx, id, location.hash.split("/")[2] === "quote", renderTrust);
  }
  if (page === "market") return renderMarket(ctx);
  if (page === "product") return renderProduct(ctx, id);
  if (page === "messages" && id === "system" && ["supplier", "buyer"].includes(ctx.role)) return renderRfqList(ctx, page, true);
  if (page === "messages" && id) return renderThread(ctx, id);
  if (id && (page === "rfqs" || page === "quotes")) return renderRfq(ctx, id, page);
  return renderRfqList(ctx, page);
}
