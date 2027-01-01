import { listingFields, bindListing, listingData } from "./listing.js";
import { msg, errorText, markup, setLabel, setText, dateText, dateRange, amount } from "./i18n.js";
import { coverButton, productSpecs, queueCover } from "./product-ui.js";
import { navigationIcon } from "./navigation.js";
import { marketIcon } from "./icons.js";
import { price } from "./pricing.js";
import { watchPaymentLabels, short } from "./order-ui.js";
import { renderAnalytics } from "./analytics.js";
import { supplierIcon } from "./supplier-ui.js";

const markets = { COMPUTE: msg("market.compute"), TOKEN_API: msg("market.model_api") };
const shortcuts = [
  ["rfqs", msg("nav.incoming_rfqs"), navigationIcon("rfqs")], ["orders", msg("nav.supplier_orders"), supplierIcon("orders")],
  ["supply/products", msg("supplier.products"), supplierIcon("catalog")], ["supply/analytics", msg("analytics.title"), supplierIcon("monitor")],
];
const statuses = {
  DRAFT: msg("supplier.status.draft"), SUBMITTED: msg("supplier.status.submitted"), APPROVED: msg("supplier.status.approved"),
  REJECTED: msg("supplier.status.returned"), SUSPENDED: msg("supplier.status.suspended"), PUBLISHED: msg("supplier.status.published"),
};
const evidenceKinds = {
  COMPUTE_RIGHTS: msg("evidence.compute_rights"), TOKEN_AUTHORIZATION: msg("evidence.model_authorization"), BENCHMARK: msg("evidence.benchmark"),
};
const units = {
  GPU_HOUR: msg("unit.gpu_hour"), INSTANCE: msg("unit.instance"), RESERVATION: msg("unit.reservation"), SERVICE: msg("unit.service"),
  TOKEN: "Token", INPUT_TOKEN: msg("unit.input_token"), OUTPUT_TOKEN: msg("unit.output_token"), REQUEST: msg("unit.request"), IMAGE: msg("unit.image"),
};
const textUnits = ["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN", "REQUEST"];
const attachmentAccept = "application/pdf,image/png,image/jpeg";
const post = (ctx, path, body) => ctx.api(path, { method: "POST", body });

function expiry(value) {
  const date = new Date(value);
  if (!(date.getTime() > Date.now())) throw new Error(msg("supplier.future_expiry"));
  return date.toISOString();
}

function labelTime(value) {
  return value ? dateText(value) : msg("supplier.no_expiry");
}

function options(entries, escape) {
  return entries.map(([value, text]) => `<option value="${escape(value)}">${escape(text)}</option>`).join("");
}

const allocation = { rented: msg("fleet.rented"), reserved: msg("fleet.reserved"), idle: msg("fleet.idle"), unavailable: msg("fleet.unavailable") };
const resourceStatus = { UNVERIFIED: msg("fleet.unverified"), EXPIRED: msg("fleet.expired"), OFFLINE: msg("fleet.offline") };
function usageRing(resources) {
  const sum = (key) => resources.reduce((total, item) => total + item[key], 0);
  const total = sum("gpu_count");
  let offset = 0;
  const arcs = Object.keys(allocation).map((key) => {
    const size = sum(key) / total * 100;
    const arc = `<circle class="${key}" cx="60" cy="60" r="52" pathLength="100"
      stroke-dasharray="${size} ${100 - size}" stroke-dashoffset="${-offset}"/>`;
    offset += size;
    return arc;
  }).join("");
  return `<section class="gpu-overview" aria-label="${msg("fleet.rentals")}">
    <div class="dashboard-caption"><h2>${msg("fleet.rentals")}</h2><span>${msg("fleet.total", { count: total })}</span></div>
    <div class="gpu-allocation">
      <div class="gpu-ring">
        <svg viewBox="0 0 120 120" aria-hidden="true">${arcs}</svg>
        <strong>${Number((100 * sum("rented") / total).toFixed(1))}%</strong><span>${msg("fleet.rate")}</span>
      </div>
      <dl>${Object.entries(allocation).map(([key, label]) =>
        `<div><dt><i class="${key}"></i>${label}</dt><dd>${msg("fleet.count", { count: sum(key) })}</dd></div>`).join("")}</dl>
    </div>
  </section>`;
}

function rentalLinks(ctx, periods, now) {
  return periods.map((item) => {
    const label = item.status === "HELD" ? msg("fleet.held") : item.status === "CONFIRMED" ? msg("fleet.confirmed") :
      Date.parse(item.starts_at) <= now ? msg("fleet.rented") : msg("fleet.waiting_start");
    return `<a class="rental-link" href="#monitor/${encodeURIComponent(item.order_id)}">
      <strong>${msg("fleet.lease_gpu", { model: item.gpu_model, count: item.gpu_count })}</strong>
      <span>${dateRange(item.starts_at, item.ends_at)}</span>
      <span>${label} ›</span>
    </a>`;
  }).join("");
}

function schedule(ctx, panel, periods, now) {
  const days = [];
  const boundary = new Date(now);
  let start = now;
  for (let i = 0; i < 7; i++) {
    boundary.setHours(24, 0, 0, 0);
    const end = boundary.getTime();
    const items = periods.filter((p) => Date.parse(p.starts_at) < end && Date.parse(p.ends_at) > start);
    let booked = 0;
    let opened = 0;
    for (const item of items) {
      const overlap = Math.min(end, Date.parse(item.ends_at)) - Math.max(start, Date.parse(item.starts_at));
      const hours = overlap * item.gpu_count / 3600000;
      if (item.status === "PROVISIONED") opened += hours;
      else booked += hours;
    }
    days.push({ label: i === 0 ? msg("fleet.today") : dateText(start, "day"), booked, opened, items });
    start = end;
  }
  const scale = 100 / Math.max(1, ...days.map((day) => day.booked + day.opened));
  const hours = (value) => value > 0 && value < 0.1 ? "<0.1" : Number(value.toFixed(1));
  const total = days.reduce((sum, day) => sum + day.opened + day.booked, 0);
  markup(panel, `<div class="schedule-chart"><div class="dashboard-caption"><h2>${msg("fleet.schedule")}</h2>
      <span>${msg("fleet.scheduled_hours", { total: hours(total) })}</span></div>
    <div class="schedule-key"><span><i class="rented"></i>${msg("fleet.provisioned")}</span><span><i class="reserved"></i>${msg("fleet.booked")}</span></div>
    <div class="gpu-days">${days.map(({ label, booked, opened }, index) => {
      const total = opened + booked;
      const top = 100 - scale * total;
      return `<button type="button" aria-expanded="false" data-day="${index}"
        aria-label="${msg("fleet.day_summary", { day: label, opened: hours(opened), booked: hours(booked) })}">
        <b>${total < 1 ? ctx.escape(hours(total)) : msg("@hours", { total })}</b>
        <svg viewBox="0 0 32 100" preserveAspectRatio="none" aria-hidden="true">
          <rect class="reserved" width="32" y="${top}" height="${scale * booked}"/>
          <rect class="rented" width="32" y="${100 - scale * opened}" height="${scale * opened}"/>
        </svg><span>${label}</span></button>`;
    }).join("")}</div>
    <p class="schedule-note">${msg("fleet.schedule_hint")}</p></div><aside data-day-summary></aside>`);
  const records = panel.parentElement.querySelector("[data-day-orders]");
  const summary = panel.querySelector("[data-day-summary]");
  const buttons = panel.querySelectorAll("[data-day]");
  function select(index, open) {
    const day = days[index];
    buttons.forEach((button, i) => {
      button.setAttribute("aria-expanded", String(i === index && open));
      button.setAttribute("aria-pressed", String(i === index));
    });
    markup(summary, `<strong>${msg("fleet.day_leases", { day: day.label, count: day.items.length })}</strong>
      <div class="row between"><span>${msg("fleet.provisioned")}</span><b>${ctx.escape(hours(day.opened))}</b></div>
      <div class="row between"><span>${msg("fleet.booked")}</span><b>${ctx.escape(hours(day.booked))}</b></div>
      <small>${msg("fleet.gpu_hours")}</small>
      <button class="secondary" type="button" aria-expanded="${open}">${open ? msg("fleet.collapse_day") : msg("fleet.show_day")}</button>`);
    summary.querySelector("button").onclick = () => select(index, !open);
    records.hidden = !open;
    markup(records, open ? `<div class="dashboard-caption">
      <h2>${msg("fleet.day_leases", { day: day.label, count: day.items.length })}</h2>
      <span>${msg("fleet.hours_summary", { opened: hours(day.opened), booked: hours(day.booked) })}</span>
    </div>${rentalLinks(ctx, day.items, now) || `<p>${msg("fleet.no_leases")}</p>`}` : "");
  }
  buttons.forEach((button, i) => {
    button.onclick = () => select(i, button.getAttribute("aria-expanded") !== "true");
  });
  select(0, false);
}

function equipment(ctx, resource, periods, now) {
  let x = 0;
  const segments = Object.keys(allocation).map((key) => {
    const width = resource[key] / resource.gpu_count * 100;
    const rect = `<rect class="${key}" x="${x}" width="${width}" height="8"/>`;
    x += width;
    return rect;
  }).join("");
  const breakdown = Object.entries(allocation).filter(([key]) => resource[key])
    .map(([key, label]) => `${label} ${resource[key]}`).join(" · ");
  const change = Math.min(...periods.map((item) =>
    Date.parse(item.starts_at) <= now ? Date.parse(item.ends_at) : Date.parse(item.starts_at)));
  return `<details class="equipment">
    <summary>
      <span><strong>${ctx.escape(resource.gpu_model)} · ${resource.vram_gb} GB</strong>
        <small>${ctx.escape(resource.physical_region)} · ${ctx.escape(short(resource.id))}</small></span>
      <span class="equipment-bar"><strong>${msg("fleet.in_use", { rented: resource.rented, total: resource.gpu_count })}</strong>
        <svg viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">${segments}</svg></span>
      <span>${breakdown}<small>${resourceStatus[resource.status] ||
        (Number.isFinite(change) ? msg("fleet.next_change", { time: dateText(change, "rental") }) : msg("fleet.unscheduled"))}</small></span>
    </summary>
    <div class="resource-leases"><strong>${ctx.escape(resource.product_name)}</strong>
      ${rentalLinks(ctx, periods, now) || `<p>${msg("fleet.no_leases")}</p>`}</div>
  </details>`;
}

function renderFleet(ctx, panel, resources, now) {
  const rows = resources.map((resource) => resource.periods.map((item) => ({ ...item, gpu_model: resource.gpu_model })));
  markup(panel.querySelector(".fleet-charts"), usageRing(resources), "afterbegin");
  markup(panel, `<section class="fleet-schedule"></section>
    <section data-day-orders hidden></section>
    <section class="fleet-inventory"><div class="dashboard-caption"><h2>${msg("fleet.inventory")}</h2><span>${msg("fleet.pools", { count: resources.length })}</span></div>
      ${resources.map((item, index) => equipment(ctx, item, rows[index], now)).join("")}
    </section>`, "beforeend");
  schedule(ctx, panel.querySelector(".fleet-schedule"), rows.flat().sort((a, b) =>
    Date.parse(a.starts_at) - Date.parse(b.starts_at)), now);
}

async function dashboard(ctx) {
  const title = ctx.isPersonal ? msg("dashboard.personal") : msg("dashboard.title");
  const { panel } = ctx.mount({ title });
  markup(panel, `<section class="stack supplier-dashboard" aria-label="${msg("dashboard.overview")}">
    <div class="dashboard-caption dashboard-meta">
      <strong>${ctx.escape(ctx.organizationName ?? msg("dashboard.team"))}</strong>
      <span><time></time><button type="button" class="secondary" data-reload>${msg("dashboard.refresh")}</button></span>
    </div>
    <div class="dashboard-top">
      <div class="supplier-dashboard-grid supplier-metrics">
        <div><span>${msg("dashboard.live")}</span><strong data-products-count>…</strong></div>
        <div><span>${msg("dashboard.awaiting")}</span><strong data-pending-quotes>…</strong></div>
        <div><span>${msg("dashboard.active")}</span><strong data-active-orders>…</strong></div>
        <div><span>${msg("dashboard.completed")}</span><strong data-completed>…</strong></div>
        <a href="#supply/analytics" data-summary-trend aria-label="${msg("analytics.open")}">…</a>
      </div>
      <div class="supplier-dashboard-grid supplier-shortcuts" role="group" aria-label="${msg("dashboard.shortcuts")}">
        ${shortcuts.map(([path, label, glyph]) => `<a class="secondary" href="#${path}">
          <span aria-hidden="true">${glyph}</span>${label}</a>`).join("")}
      </div>
    </div>
    <div class="dashboard-links">
      <a href="#quotes">${navigationIcon("quotes")}${msg("supplier.quotes")}</a>
      <a href="#monitor">${navigationIcon("monitor")}${msg("supplier.fulfillment")}</a>
      <a href="#wallet">${navigationIcon("wallet")}${msg("nav.sales_billing")}</a>
    </div>
    <div class="fleet"><div class="fleet-charts" aria-busy="true">
      <section class="analysis-card" aria-label="${msg("analytics.title")}"></section>
    </div></div>
    ${ctx.needsSupplierProfile ? `<section class="record stack">
      <h2>${msg("dashboard.start")}</h2>
      <p class="muted">${msg("dashboard.guide")}</p>
      <a class="primary" href="#supply/products">${msg("dashboard.create")}</a>
    </section>` : ""}
  </section>`, "beforeend");
  const fleet = panel.querySelector(".fleet");
  void renderAnalytics(ctx, fleet.querySelector(".analysis-card"));
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}`;
  panel.querySelector("[data-reload]").addEventListener("click", ctx.refresh);
  try {
    const data = await ctx.api(path + "/supplier-overview");
    if (!ctx.current()) return;
    panel.querySelector("[data-products-count]").textContent = data.published_products;
    panel.querySelector("[data-pending-quotes]").textContent = data.pending_quotes;
    panel.querySelector("[data-active-orders]").textContent = data.active_orders;
    panel.querySelector("[data-completed]").textContent = data.completed_orders;
    const now = Date.parse(data.as_of);
    setText(panel.querySelector("time"), msg("dashboard.updated", { time: dateText(now, "clock") }));
    if (ctx.needsSupplierProfile) return;
    if (data.resources.length) {
      renderFleet(ctx, fleet, data.resources, now);
    } else {
      markup(fleet.querySelector(".fleet-charts"), `<section class="fleet-empty"><h2>${msg("dashboard.equipment")}</h2>
        <p>${msg("dashboard.empty")}</p>
        <a href="#supply/products">${msg("dashboard.products")}</a></section>`, "afterbegin");
      if (data.active_orders + data.completed_orders) {
        const recent = await ctx.api(path + "/supplier-orders?limit=3");
        if (!ctx.current()) return;
        markup(fleet, `<section class="fleet-inventory"><h2>${msg("dashboard.recent")}</h2>
          ${recent.map((item) => `<a class="rental-link" href="#monitor/${encodeURIComponent(item.id)}">
            <strong>${ctx.escape(item.product_name)}</strong><span data-payment-label></span>
            <span>${msg("dashboard.fulfillment")}</span></a>`).join("")}</section>`, "beforeend");
        watchPaymentLabels(ctx, fleet)(recent);
      }
    }
  } catch (error) {
    if (!ctx.current()) return;
    panel.querySelectorAll(".supplier-metrics strong").forEach((item) => { if (item.textContent === "…") setText(item, "—"); });
    ctx.notify(msg("dashboard.error", { reason: errorText(error) }));
  } finally {
    fleet.querySelector(".fleet-charts").removeAttribute("aria-busy");
  }
}

function productPanel(ctx, options) {
  return ctx.mount({ ...options, loading: true }).panel;
}

async function catalogPreview(ctx, root, suppliers, canManage) {
  const e = ctx.escape;
  const selected = suppliers.find(item => item.id === ctx.supplierView.catalog) ?? suppliers[0];
  markup(root, `${suppliers.length > 1 ? `<div class="supplier-filters" role="group" aria-label="${msg("supplier.goods")}">
    ${suppliers.map(item => `<button type="button" data-catalog="${e(item.id)}">${markets[item.market]}</button>`).join("")}
    </div>` : ""}<div class="catalog-list"></div>`);
  const list = root.querySelector(".catalog-list");
  const tabs = root.querySelectorAll("[data-catalog]");
  let version = 0;
  async function show(supplier) {
    ctx.supplierView.catalog = supplier.id;
    const request = ++version;
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.catalog === supplier.id));
    root.setAttribute("aria-busy", "true");
    setText(list, msg("common.loading"));
    const base = encodeURIComponent(supplier.id);
    try {
      const items = await ctx.api(`/suppliers/${base}/products`);
      if (!ctx.current() || version !== request) return;
      markup(list, `${items.map(item => `<a class="catalog-link" href="#supply/${base}/${encodeURIComponent(item.id)}">
          <span data-current-cover>${marketIcon(item.market)}</span>
          <div><strong>${e(item.name)}</strong>
            <span>${amount(price(item.unit_price), item.currency)} / ${e(units[item.unit] ?? item.unit)}</span></div>
          <span class="status-pill" data-state="${item.paused_at ? "PAUSED" : e(item.status)}">${item.paused_at ? msg("cover.paused") : e(statuses[item.status])}</span>
        </a>`).join("") || `<p class="muted">${msg("product.empty")}</p>`}
        ${canManage && supplier.status === "APPROVED" ? `<a class="primary" href="#supply/${base}/new">${msg("product.create")}</a>` : ""}`);
      list.querySelectorAll(".catalog-link").forEach((card, i) => bindCover(ctx, card, `/suppliers/${base}`, items[i]));
    } catch (error) {
      if (!ctx.current() || version !== request) return;
      markup(list, `<p role="alert">${e(errorText(error))}</p><button type="button" class="secondary">${msg("workspace.retry")}</button>`);
      list.querySelector("button").onclick = () => show(supplier);
    } finally {
      if (version === request) root.removeAttribute("aria-busy");
    }
  }
  for (const tab of tabs) tab.onclick = () => show(suppliers.find(item => item.id === tab.dataset.catalog));
  await show(selected);
}

async function listSuppliers(ctx, operator) {
  const panel = productPanel(ctx, {
    title: operator ? msg("nav.review_suppliers") : ctx.isPersonal ? msg("supplier.personal_application") : msg("supplier.products"),
    back: operator ? undefined : "#supply", backLabel: msg("supplier.back"),
  });
  const e = ctx.escape;
  let suppliers;
  if (operator) {
    const queues = await Promise.all(["SUBMITTED", "APPROVED", "SUSPENDED"].map(
      (status) => ctx.api(`/admin/suppliers?status=${status}&limit=100`)
    ));
    suppliers = queues.flat();
  } else {
    suppliers = await ctx.api(ctx.scoped("/suppliers"));
  }
  const availableMarkets = Object.entries(markets).filter(([market]) => !suppliers.some((item) => item.market === market));
  const canApply = !operator && (!ctx.isPersonal || !ctx.hasCompanies);
  const hasApproved = suppliers.some((item) => item.status === "APPROVED");
  markup(panel, `
    <div class="stack">
      ${ctx.isPersonal ? `<h2>${msg("supplier.application")}</h2>
        ${ctx.hasCompanies ? `<p class="muted">${msg("supplier.history")}</p>` : ""}
      ` : ""}
      ${!operator && (!hasApproved || (ctx.isPersonal && ctx.hasCompanies))
        ? `<button type="button" class="secondary" data-supplier-listing>${msg("supplier.list_product")}</button>` : ""}
      ${!operator && hasApproved ? '<section class="catalog-preview"></section>' : ""}
      <section class="stack" aria-label="${msg("supplier.profile")}">
        ${!operator && hasApproved ? `<h2>${msg("supplier.profile")}</h2>` : ""}
        ${suppliers.length ? suppliers.map((item) => `
          <article class="record stack">
            <strong>${e(item.name)}</strong>
            <span class="muted">${e(markets[item.market])} · ${e(statuses[item.status])}</span>
            <a class="secondary" href="#supply/${encodeURIComponent(item.id)}">${operator ? msg("supplier.review_details") : msg("supplier.manage")}</a>
          </article>
        `).join("") : `<p class="muted">${msg("supplier.empty")}</p>`}
      </section>
      ${canApply && availableMarkets.length ? `
        <form data-register-supplier class="record stack">
          <h2>${ctx.isPersonal ? msg("supplier.create_personal") : msg("dashboard.create")}</h2>
          <label>${ctx.isPersonal ? msg("account.public_name") : msg("supplier.name")}<input name="name" maxlength="120" required></label>
          <label>${msg("nav.market")}<select name="market">${options(availableMarkets, e)}</select></label>
          <button class="primary" type="submit">${msg("dashboard.create")}</button>
        </form>` : ""}
    </div>`, "beforeend");
  const preview = panel.querySelector(".catalog-preview");
  if (preview) void catalogPreview(ctx, preview, suppliers.filter(item => item.status === "APPROVED"), canApply);
  const form = panel.querySelector("[data-register-supplier]");
  panel.querySelector("[data-supplier-listing]")?.addEventListener("click", () => {
    if (ctx.isPersonal && ctx.hasCompanies) {
      ctx.showNotice(msg("supplier.unavailable"), msg("supplier.switch_hint"),
        ctx.openCompanySupply ? msg("supplier.switch_company") : msg("supplier.back_profile"), ctx.openCompanySupply || (() => ctx.route("profile")));
    } else if (suppliers.length) {
      const progress = suppliers.map((item) => msg("common.label_value", { label: markets[item.market], value: statuses[item.status] })).join(msg("common.separator"));
      ctx.showNotice(msg("supplier.unavailable"), msg("supplier.review_progress", { status: progress }),
        msg("supplier.review_details"), () => ctx.route(`supply/${encodeURIComponent(suppliers[0].id)}`));
    } else {
      ctx.showNotice(msg("supplier.unavailable"), ctx.isPersonal ? msg("supplier.require_personal") : msg("supplier.require_company"),
        ctx.isPersonal ? msg("account.apply_individual") : msg("supplier.create_company"), () => form?.elements.name.focus());
    }
  });
  if (form) ctx.bind(form, async (fields) => {
    const supplier = await post(ctx, "/suppliers", {
      organization_id: ctx.organizationId, name: fields.name.trim(), market: fields.market,
    });
    ctx.notify(msg("supplier.registered"));
    await ctx.route(`supply/${supplier.id}`);
  });
}

function productForm(compute, e, allowImages) {
  const marketUnits = compute ? ["GPU_HOUR", "INSTANCE", "RESERVATION", "SERVICE"] : textUnits;
  return `<form class="record stack" data-product>
    <h2>${msg("product.create")}</h2>
    <label>${msg("product.name")}<input name="name" maxlength="120" required></label>
    ${compute ? `
      <label>${msg("product.gpu_model")}<input name="gpu_model" maxlength="120" required></label>
      <label>${msg("product.gpu_count")}<input name="gpu_count" type="number" min="1" max="10000" required></label>
      <label>${msg("product.vram")}<input name="vram_gb" type="number" min="1" max="1024" required></label>
      <label>${msg("product.location")}<input name="physical_region" maxlength="80" placeholder="${msg("product.location_hint")}" required></label>
    ` : `
      ${allowImages ? `<label>${msg("product.model_type")}<select name="api_type"><option value="TEXT">${msg("product.text")}</option><option value="IMAGE">${msg("product.image")}</option></select></label>` : ""}
      <label>${msg("product.model_name")}<input name="model" maxlength="120" required></label>
      <label>${msg("product.version")}<input name="model_version" maxlength="120" required></label>
    `}
    <label>${msg("product.region")}<input name="service_region" maxlength="80" placeholder="${msg("product.region_hint")}" required></label>
    <label>${msg("product.unit")}<select name="unit">${options(marketUnits.map((unit) => [unit, units[unit]]), e)}</select></label>
    <label>${msg("product.currency")}<select name="currency"><option>USD</option><option>CNY</option></select></label>
    <label>${msg("product.price")}<input name="unit_price" type="number" min="0.00000001" step="0.00000001" required></label>
    <details class="listing-editor"><summary>${msg("listing.editor")}</summary>
      ${listingFields(compute, e)}
    </details>
    <p class="muted">${msg("product.draft_hint")}</p>
    <button class="primary" type="submit">${msg("product.save_draft")}</button>
  </form>`;
}

async function coverCanvas(file, label) {
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.setAttribute("role", "img");
    setLabel(canvas, "aria-label", label);
    const context = canvas.getContext("2d");
    // Match the white background used when the server converts transparent PNGs to JPEG.
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas;
  } finally {
    bitmap.close();
  }
}

function bindCover(ctx, card, path, product) {
  const endpoint = `${path}/products/${encodeURIComponent(product.id)}/cover`;
  const current = card.querySelector("[data-current-cover]");
  let loadId = 0;
  async function loadSaved() {
    const id = ++loadId;
    try {
      const blob = await ctx.api(endpoint, { download: true });
      const image = await coverCanvas(blob, msg("cover.current"));
      if (ctx.current() && id === loadId) current.replaceChildren(card.matches("a") ? image : coverButton(image));
    } catch {
      if (ctx.current() && id === loadId && !card.matches("a")) setText(current, msg("cover.failed"));
    }
  }
  if (product.has_cover) {
    queueCover(ctx, card, done => {
      // A manual upload may already have refreshed this card while it was waiting.
      if (loadId) done();
      else loadSaved().finally(done);
    });
  }
  const form = card.querySelector("[data-cover]");
  if (!form) return;
  const input = form.elements.file;
  const pick = form.querySelector("[data-pick]");
  const preview = form.querySelector("[data-preview]");
  const cancel = form.querySelector("[data-cancel]");
  const message = form.querySelector("[role=status]");
  function reset() {
    input.value = "";
    preview.hidden = true;
    preview.querySelector(".cover-open")?.remove();
    form.querySelector("[role=alert]").hidden = true;
    message.textContent = "";
  }
  pick.onclick = () => input.click();
  cancel.onclick = () => { reset(); pick.focus(); };
  input.onchange = async () => {
    const file = input.files[0];
    preview.hidden = true;
    form.querySelector("[role=alert]").hidden = true;
    if (!file) return reset();
    if (!["image/jpeg", "image/png"].includes(file.type) || !file.size) {
      setText(message, msg("cover.choose"));
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      setText(message, msg("cover.size"));
      return;
    }
    setText(message, msg("cover.loading"));
    try {
      const image = await coverCanvas(file, msg("cover.preview"));
      if (!ctx.current() || input.files[0] !== file) return;
      preview.querySelector(".cover-open")?.remove();
      preview.prepend(coverButton(image));
      preview.hidden = false;
      setText(message, msg("cover.pending", { name: file.name }));
      preview.scrollIntoView({ block: "nearest" });
    } catch {
      if (input.files[0] === file) setText(message, msg("cover.invalid"));
    }
  };
  ctx.bind(form, async () => {
    if (preview.hidden) return;
    pick.disabled = cancel.disabled = true;
    setText(message, msg("cover.scanning"));
    try {
      await ctx.upload(endpoint, input.files[0]);
      if (!ctx.current()) return;
      reset();
      setText(pick, msg("cover.replace"));
      await loadSaved();
      setText(message, msg("cover.saved"));
    } catch (error) {
      message.textContent = "";
      if (error.status === 503) throw new Error(msg("cover.scan_failed"));
      throw error;
    } finally {
      pick.disabled = cancel.disabled = false;
    }
    pick.focus();
  });
}

const reviewOptions = {
  SUBMITTED: [["APPROVED", msg("review.approve")], ["REJECTED", msg("review.reject")]],
  APPROVED: [["SUSPENDED", msg("review.suspend")]],
  SUSPENDED: [["APPROVED", msg("review.resume")]],
};

async function supplierDetails(ctx, id, operator, target) {
  const e = ctx.escape;
  const path = `/suppliers/${encodeURIComponent(id)}`;
  const supplier = await ctx.api(path);
  if (!operator && supplier.organization_id !== ctx.organizationId) throw new Error(msg("supplier.denied"));
  const compute = supplier.market === "COMPUTE";
  const rightKind = compute ? "COMPUTE_RIGHTS" : "TOKEN_AUTHORIZATION";
  const panel = productPanel(ctx, {
    title: operator ? msg("nav.review_suppliers") : ctx.isPersonal ? msg("supplier.individual_credentials") : msg("supplier.catalog"),
    back: operator ? "#supply" : "#supply/products",
    backLabel: operator ? msg("nav.review_suppliers") : msg("supplier.back_profiles"),
  });
  const [evidence, products, attachments] = await Promise.all([
    ctx.api(`${path}/evidences`), ctx.api(`${path}/products`), ctx.api(`${path}/attachments?limit=100`),
  ]);
  const activeRights = evidence.filter((item) =>
    item.kind === rightKind && !item.revoked_at && Date.parse(item.valid_until) > Date.now());
  const currentReviewed = activeRights.filter((item) => item.reviewed_at);
  const fileByRef = new Map(attachments.map((item) => [item.reference, item]));
  const canManageApplication = !operator && (!ctx.isPersonal || !ctx.hasCompanies);
  const canEditEvidence = canManageApplication && supplier.status !== "SUBMITTED";
  const canSubmit = canManageApplication && activeRights.length && ["DRAFT", "REJECTED", "APPROVED"].includes(supplier.status);
  const canCreateProduct = canManageApplication && supplier.status === "APPROVED" && currentReviewed.length > 0;
  const review = reviewOptions[supplier.status];
  const supplierAction = review?.length === 1 ? review[0][1] : null;
  markup(panel, `<div class="stack">
    <div class="record stack">
      <h2>${e(supplier.name)}</h2>
      <span class="muted">${e(markets[supplier.market])} · ${e(statuses[supplier.status])}</span>
      ${supplier.review_reason ? `<p>${e(supplier.review_reason)}</p>` : ""}
      ${canManageApplication ? `<details data-intro-editor>
        <summary>${msg("vendor.intro")}</summary>
        <form class="stack">
          <label>${msg("vendor.public_intro")}<textarea name="introduction" maxlength="500">${e(supplier.introduction)}</textarea></label>
          <button class="secondary" type="submit">${msg("vendor.save_intro")}</button>
        </form>
      </details>` : ""}
    </div>
    <details class="record" data-credentials aria-label="${msg("supplier.documents")}" ${operator || !canCreateProduct ? "open" : ""}>
      <summary>${msg("supplier.document_count", { count: evidence.length })}</summary>
      <div class="stack">
      ${evidence.length ? evidence.map((item) => {
        const file = fileByRef.get(item.reference);
        return `<div class="stack">
          <strong>${e(evidenceKinds[item.kind])} · ${item.revoked_at ? msg("evidence.revoked") : item.reviewed_at ? msg("evidence.reviewed") : msg("evidence.pending")}</strong>
          <span class="muted">${e(labelTime(item.valid_until))}</span>
          ${file ? `<button class="secondary" type="button" data-file="${e(file.id)}">${msg("evidence.download", { filename: file.filename })}</button>` : `<span class="muted">${e(item.reference)}</span>`}
        </div>`;
      }).join("") : `<p class="muted">${msg("evidence.empty")}</p>`}
      ${canEditEvidence ? `<form class="stack" data-evidence>
        <label>${msg("evidence.type")}<select name="kind">${options((compute ? [rightKind, "BENCHMARK"] : [rightKind]).map(
          (kind) => [kind, evidenceKinds[kind]]
        ), e)}</select></label>
        <label>${msg("evidence.validity")}<input name="valid_until" type="datetime-local" required></label>
        <label>${msg("evidence.file")}<input name="file" type="file" accept="${attachmentAccept}" required></label>
        <button type="submit" class="secondary">${msg("evidence.upload")}</button>
      </form>` : ""}
      ${canSubmit ? `<form data-submit><button type="submit" class="primary">${msg("evidence.submit")}</button></form>` : ""}
      ${operator && review ? `<form data-review class="stack">
        <label>${msg("review.decision")}<select name="decision">${options(review, e)}</select></label>
        <label>${supplierAction ? msg("review.reason", { action: supplierAction }) : msg("review.notes")}<textarea name="reason" maxlength="500" required></textarea></label>
        <button type="submit" class="primary">${supplierAction ? msg("review.action_supplier", { action: supplierAction }) : msg("review.save")}</button>
      </form>` : ""}
      </div>
    </details>
    <section class="stack supplier-catalog" aria-label="${msg("supplier.goods")}">
      <h2>${msg("supplier.goods")}</h2>
      ${canManageApplication ? `<p class="muted">${msg("cover.rules")}</p>` : ""}
      <div class="stack supplier-cards">
      ${products.length ? products.map((item) => `
        <article class="record stack" id="sku-${e(item.id)}">
          <div class="supplier-product">
            ${!operator ? `<div data-current-cover>${item.has_cover ? msg("cover.reading") : msg("cover.empty")}</div>` : ""}
            <div><h3>${e(item.name)}</h3>
              <p class="product-cost"><strong>${amount(price(item.unit_price), item.currency)}</strong> / ${e(units[item.unit] ?? item.unit)}</p>
            </div>
          </div>
          <p>${e([...productSpecs(item), item.service_region].join(" · "))}</p>
          <strong class="trade-side">${e(statuses[item.status])}${item.paused_at ? ` ${msg("cover.paused")}` : ""}</strong>
          ${canManageApplication ? `<details class="listing-editor"><summary>${msg("listing.editor")}</summary>
            <form data-listing="${e(item.id)}" class="stack">
              ${listingFields(compute, e, item.market_info ?? {})}
              <button type="submit" class="primary">${msg("listing.save")}</button>
            </form></details>` : ""}
          ${canManageApplication ? `<form data-cover>
            <input type="file" name="file" accept="image/jpeg,image/png" aria-label="${msg("cover.title")}" hidden>
            <button type="button" class="secondary" data-pick>${item.has_cover ? msg("cover.replace") : msg("cover.upload")}</button>
            <p role="status" class="muted"></p>
            <div class="stack" data-preview hidden>
              <div class="actions"><button type="button" class="secondary" data-cancel>${msg("cover.cancel")}</button>
                <button type="submit" class="primary">${msg("cover.confirm")}</button></div>
            </div>
          </form>` : ""}
          ${compute ? `
            <details data-resources="${e(item.id)}"><summary>${msg("resource.title")}</summary><div class="stack" data-resources-body></div></details>
          ` : ""}
          ${operator && item.status === "PUBLISHED" && !item.paused_at && supplier.status === "APPROVED"
            ? `<a class="secondary" data-review-scope href="#ops/scope/${encodeURIComponent(item.id)}">${msg("review_area.product")}</a>` : ""}
          ${operator && item.status === "PUBLISHED" ? `<details>
            <summary>${msg("product.trading", { status: item.paused_at ? msg("supplier.status.suspended") : msg("resource.enabled") })}</summary>
            <form data-pause-product="${e(item.id)}" data-paused="${Boolean(item.paused_at)}" class="stack">
              <label>${msg("review.reason", { action: item.paused_at ? msg("review.resume") : msg("review.suspend") })}<textarea name="reason" maxlength="500" required></textarea></label>
              <button type="submit" class="secondary">${msg("product.trading_action", { action: item.paused_at ? msg("review.resume") : msg("review.suspend") })}</button>
            </form>
          </details>` : ""}
          ${operator && supplier.status === "APPROVED" && item.status === "DRAFT" && currentReviewed.length ? `
            <form data-publish="${e(item.id)}" class="stack">
              <label>${msg("product.publish_with")}<select name="evidence_id">${options(currentReviewed.map(
                (entry) => [entry.id, `${fileByRef.get(entry.reference)?.filename ?? entry.reference} · ${labelTime(entry.valid_until)}`]
              ), e)}</select></label>
              <button type="submit" class="primary">${msg("product.publish")}</button>
            </form>
          ` : ""}
        </article>`).join("") : `<p class="muted">${msg("product.empty")}</p>`}
      </div>
    </section>
    ${canCreateProduct ? productForm(compute, e, true) : !operator
      ? `<button type="button" class="secondary" data-supplier-listing>${msg("supplier.list_product")}</button>` : ""}
  </div>`, "beforeend");

  if (!operator) {
    panel.querySelectorAll(".supplier-cards > article").forEach((card, i) => bindCover(ctx, card, path, products[i]));
    if (target) {
      const destination = target === "new" ? panel.querySelector(canCreateProduct ? "[data-product]" : "[data-credentials]")
        : panel.querySelector(`#sku-${CSS.escape(target)}`);
      destination?.scrollIntoView({ block: "start" });
      if (target === "new" && canCreateProduct) destination.elements.name.focus({ preventScroll: true });
    }
  }
  const save = (form, action, text) => {
    if (form) ctx.bind(form, async (fields) => {
      let result;
      try {
        result = await action(fields);
      } catch (error) {
        if (!form.matches("[data-product]") || ![403, 404, 409, 503].includes(error.status)) throw error;
        ctx.showNotice(msg("supplier.unavailable"), errorText(error), msg("supplier.refresh"), () => ctx.refresh());
        return;
      }
      ctx.notify(text);
      await ctx.refresh();
      if (form.matches("[data-product], [data-listing]")) document.getElementById("sku-" + result.id)?.scrollIntoView({ block: "center" });
    });
  };
  const introduction = panel.querySelector("[data-intro-editor] form");
  if (introduction) ctx.bind(introduction, async fields => {
    const result = await ctx.api(path + "/introduction", {method:"PUT",body:{introduction:fields.introduction}});
    introduction.elements.introduction.value = result.introduction ?? "";
    ctx.notify(msg("vendor.intro_saved"));
  });
  const evidenceForm = panel.querySelector("[data-evidence]");
  panel.querySelector("[data-supplier-listing]")?.addEventListener("click", () => {
    if (ctx.isPersonal && ctx.hasCompanies) {
      ctx.showNotice(msg("supplier.unavailable"), msg("supplier.existing_only"),
        ctx.openCompanySupply ? msg("supplier.switch_company") : msg("supplier.back_profile"), ctx.openCompanySupply || (() => ctx.route("profile")));
    } else {
      ctx.showNotice(msg("supplier.unavailable"), msg("supplier.status_help", { status: statuses[supplier.status] }),
        supplier.status === "SUBMITTED" ? msg("supplier.refresh_review") : msg("supplier.credentials"), () => {
          if (supplier.status === "SUBMITTED") return ctx.refresh();
          const credentials = panel.querySelector('[data-credentials]');
          credentials.open = true;
          credentials.scrollIntoView({ block: "start" });
          evidenceForm?.elements.kind.focus();
        });
    }
  });
  if (evidenceForm) {
    const syncValidity = () => {
      evidenceForm.elements.valid_until.required = evidenceForm.elements.kind.value !== "BENCHMARK";
    };
    evidenceForm.elements.kind.addEventListener("change", syncValidity);
    let staged;
    save(evidenceForm, async (fields) => {
      const valid_until = fields.valid_until ? expiry(fields.valid_until) : null;
      if (!staged || staged.file !== fields.file) {
        const uploaded = await ctx.upload(`${path}/attachments`, fields.file);
        staged = { file: fields.file, reference: uploaded.reference };
      }
      await post(ctx, `${path}/evidences`, { kind: fields.kind, reference: staged.reference, valid_until });
    }, msg("supplier.evidence_uploaded"));
  }
  save(panel.querySelector("[data-submit]"), () => post(ctx, `${path}/submit`), msg("supplier.submitted"));
  save(panel.querySelector("[data-review]"), (fields) => post(ctx, `/admin${path}/review`, {
    decision: fields.decision, reason: fields.reason.trim(),
  }), supplierAction ? msg("supplier.reviewed", { action: supplierAction }) : msg("supplier.decision_saved"));
  const productDraft = panel.querySelector("[data-product]");
  productDraft?.elements.api_type?.addEventListener("change", (event) => {
    const available = event.target.value === "IMAGE" ? ["IMAGE"] : textUnits;
    markup(productDraft.elements.unit, options(available.map((unit) => [unit, units[unit]]), e));
  });
  bindListing(productDraft);
  for (const editor of panel.querySelectorAll("[data-listing]")) {
    const id = editor.dataset.listing;
    const product = products.find(item => item.id === id);
    bindListing(editor, product);
    save(editor, fields => ctx.api(`${path}/products/${encodeURIComponent(id)}/market-info`, {
      method: "PATCH", body: listingData(fields, product.market_info),
    }), msg("listing.saved"));
  }
  save(productDraft, (fields) => post(ctx, "/products", {
    market_info: listingData(fields),
    supplier_id: supplier.id, market: supplier.market,
    name: fields.name.trim(), service_region: fields.service_region.trim(),
    unit: fields.unit, currency: fields.currency, unit_price: fields.unit_price,
    specification: compute ? {
      gpu_model: fields.gpu_model.trim(), gpu_count: Number(fields.gpu_count),
      vram_gb: Number(fields.vram_gb), physical_region: fields.physical_region.trim(),
    } : { model: fields.model.trim(), model_version: fields.model_version.trim(), api_type: fields.api_type ?? "TEXT" },
  }), msg("product.draft_saved"));
  for (const form of panel.querySelectorAll("[data-publish]")) {
    save(form, (fields) => post(ctx, `/products/${encodeURIComponent(form.dataset.publish)}/publish`, {
      evidence_id: fields.evidence_id,
    }), msg("product.published"));
  }
  for (const form of panel.querySelectorAll("[data-pause-product]")) {
    const paused = form.dataset.paused !== "true";
    save(form, (fields) => ctx.api(`/admin/products/${encodeURIComponent(form.dataset.pauseProduct)}/pause`, {
      method: "PATCH", body: { paused, reason: fields.reason.trim() },
    }), paused ? msg("product.suspended") : msg("product.resumed"));
  }
  for (const button of panel.querySelectorAll("[data-file]")) {
    button.addEventListener("click", async () => {
      const file = attachments.find((item) => item.id === button.dataset.file);
      try {
        await ctx.download(`${path}/attachments/${encodeURIComponent(file.id)}`, file.filename);
      } catch (error) {
        ctx.notify(errorText(error));
      }
    });
  }

  for (const details of panel.querySelectorAll("[data-resources]")) {
    const product = products.find((item) => item.id === details.dataset.resources);
    let loaded = false;
    details.addEventListener("toggle", async () => {
      if (!details.open || loaded) return;
      loaded = true;
      const body = details.querySelector("[data-resources-body]");
      try {
        await renderResources(ctx, body, product, activeRights, evidence, fileByRef, operator, save);
      } catch (error) {
        loaded = false;
        setText(body, errorText(error));
      }
    });
  }
}

async function renderResources(ctx, body, product, activeRights, evidence, fileByRef, operator, save) {
  const e = ctx.escape;
  const scroll = body.closest(".board-scroll, .figma-body");
  setText(body, msg("resource.loading"));
  const openedAt = scroll.scrollTop;
  const resources = await ctx.api(`/compute/resources?product_id=${encodeURIComponent(product.id)}`);
  if (!ctx.current()) return;
  // Keep the next card under the pointer if the user has scrolled past this request.
  const movedOn = scroll.scrollTop > openedAt && body.getBoundingClientRect().bottom <
    scroll.getBoundingClientRect().top + scroll.clientHeight / 2;
  const remaining = scroll.scrollHeight - scroll.scrollTop;
  const rights = activeRights.filter(item => item.reviewed_at && item.reference.startsWith("attachment:"));
  const benchmarks = evidence.filter((item) => item.kind === "BENCHMARK" && item.reference.startsWith("attachment:") && !item.revoked_at && (
    !item.valid_until || Date.parse(item.valid_until) > Date.now()
  ));
  const fileName = item => fileByRef.get(item.reference)?.filename ?? item.reference;
  const selection = item => `${e(fileName(item))} · ${labelTime(item.valid_until)}`;
  const proofField = (label, name, docs) => {
    if (docs.length === 1) return `<div class="pool-proof">
      <strong>${label}</strong><input type="hidden" name="${name}" value="${e(docs[0].id)}">
      <small>${selection(docs[0])}</small></div>`;
    return `<label class="pool-proof">${label}<select name="${name}">
      ${options(docs.map(item => [item.id, fileName(item)]), e)}</select><small aria-live="polite"></small></label>`;
  };
  const documents = proofField(msg("resource.ownership"), "rights", rights)
    + proofField(msg("resource.benchmark"), "benchmark", benchmarks);
  const ready = rights.length && benchmarks.length;
  const expired = item => Date.parse(item.rights_valid_until) <= Date.now();
  markup(body, `
    ${resources.length ? resources.map((item) => `<div class="record stack">
      <strong>${msg("resource.summary", { model: item.gpu_model, count: item.gpu_count, region: item.physical_region })}</strong>
      <span class="muted">${msg("resource.ownership_until", { status: expired(item) ? msg("resource.expired") :
        item.product_version !== product.version ? msg("resource.recheck") :
        item.verified_at ? msg("resource.verified") : msg("fleet.unverified"), expiry: labelTime(item.rights_valid_until) })}</span>
      <p>${msg("resource.rights_ref", { filename: fileByRef.get(item.ownership_reference)?.filename ?? item.ownership_reference })}<br>
        ${msg("resource.benchmark_ref", { filename: fileByRef.get(item.benchmark_reference)?.filename ?? item.benchmark_reference })}</p>
      <small>${e(item.id)}</small>
      ${!operator && expired(item) && ready ? `<form class="stack" data-replace-proof="${e(item.id)}">
        <p>${msg("resource.replace_note")}</p>${documents}
        <button type="submit" class="primary">${msg("resource.replace")}</button></form>` : ""}
      ${operator && (!item.verified_at || item.product_version !== product.version) && !expired(item) ? `<form class="stack" data-check-resource="${e(item.id)}">
        <label>${msg("resource.notes")}<textarea name="note" maxlength="500" required></textarea></label>
        <button type="submit" class="primary">${msg("resource.verify")}</button></form>` : ""}
      </div>`).join("") : `<p class="muted">${msg("resource.empty")}</p>`}
    ${!operator ? !product.specification.physical_region ? `<p class="muted">${msg("resource.location_required")}</p>` :
      ready ? `
      <form class="stack" data-register-resource>
        ${resources.length ? `<p class="muted">${msg("resource.separate")}</p>` : ""}<label>${msg("resource.available")}<input type="number" name="count" required min="${e(product.specification.gpu_count)}" max="10000"></label>
        ${documents}
        <button type="submit" class="secondary">${msg("resource.register")}</button>
      </form>` : `<p class="muted">${msg("resource.requires_proof")}</p>` : ""}`);
  for (const select of body.querySelectorAll(".pool-proof select")) {
    const docs = select.name === "rights" ? rights : benchmarks;
    const describe = () => markup(select.nextElementSibling, selection(docs.find(doc => doc.id === select.value)));
    select.onchange = describe;
    describe();
  }
  if (movedOn) scroll.scrollTop = scroll.scrollHeight - remaining;
  let registration;
  save(body.querySelector("[data-register-resource]"), (fields) => {
    const proof = rights.find((item) => item.id === fields.rights);
    const benchmark = benchmarks.find((item) => item.id === fields.benchmark);
    const payload = {
      product_id: product.id, gpu_model: product.specification.gpu_model, vram_gb: product.specification.vram_gb,
      physical_region: product.specification.physical_region,
      gpu_count: Number(fields.count), ownership_reference: proof.reference, benchmark_reference: benchmark.reference,
      rights_valid_until: expiry(Math.min(Date.parse(proof.valid_until), Date.parse(benchmark.valid_until || proof.valid_until))),
    };
    registration ??= crypto.randomUUID();
    return ctx.api("/compute/resources", {method:"POST", body:payload, headers:{"Idempotency-Key":registration}});
  }, msg("resource.registered"));
  for (const form of body.querySelectorAll("[data-replace-proof]")) {
    const item = resources.find(row => row.id === form.dataset.replaceProof);
    save(form, fields => post(ctx, `/compute/resources/${encodeURIComponent(item.id)}/evidence`, {
      ownership_id:fields.rights, benchmark_id:fields.benchmark, expected_valid_until:item.rights_valid_until,
      product_version:product.version,
    }), msg("resource.replaced"));
  }
  for (const form of body.querySelectorAll("[data-check-resource]")) {
    save(form, (fields) => post(ctx, `/compute/resources/${encodeURIComponent(form.dataset.checkResource)}/verification`, {
      note: fields.note.trim(), product_version: product.version,
      expected_valid_until: resources.find(row => row.id === form.dataset.checkResource).rights_valid_until,
    }), msg("resource.checked"));
  }
}

export async function renderSupplier(ctx, id, target) {
  const operator = ctx.role === "operator";
  if (!operator && (ctx.role !== "supplier" || !ctx.organizationId)) {
    throw new Error(msg("supplier.need_access"));
  }
  if (!id && !operator) return dashboard(ctx);
  if (id === "analytics" && !operator) {
    const { panel } = ctx.mount({
      title: msg("analytics.title"), back: "#supply", backLabel: msg("supplier.back"),
    });
    markup(panel, `<section class="panel analysis-detail"></section>`);
    return renderAnalytics(ctx, panel.querySelector(".analysis-detail"), true);
  }
  if (!id || id === "products") return listSuppliers(ctx, operator);
  return supplierDetails(ctx, id, operator, target);
}
