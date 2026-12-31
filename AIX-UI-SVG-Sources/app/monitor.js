import { msg, errorText, markup, setText } from "./i18n.js";
import {
  buyerName, date, followOrders, orderStates, orderLabel, orderUsage, reservationLabels, reservationWarning, short, watchOrderCards,
  status, watchDeadlines, orderDeadlines, refreshOrderCard, checkOrderStatement, statementFields, supplierOrderCard, syncTime, timelineLabels, usageRows
} from "./order-ui.js";

import { computeResources, watchServiceProgress } from "./order-resources.js";

const pageSize = 25;
const slaLabels = { OUTAGE: msg("monitor.outage"), RECOVERY: msg("monitor.restored"), SLA_BREACH: msg("monitor.breach") };
const confirmations = { BUYER: msg("event.buyer_confirmed"), SUPPLIER: msg("event.supplier_confirmed") };
function monitorBoard(ctx, order) {
  const fromOrders = order && ctx.supplierView.fromOrder === order.id;
  const { panel } = ctx.mount({
    title: order ? msg("monitor.inspect") : msg("nav.fulfillment"),
    back: fromOrders ? "#orders" : order ? "#monitor" : "#supply",
    backLabel: fromOrders ? msg("monitor.back_orders") : order ? msg("monitor.back") : msg("supplier.back"),
  });
  return panel;
}

async function renderList(ctx, path) {
  ctx.supplierView.fromOrder = null;
  const panel = monitorBoard(ctx);
  const watchCards = watchOrderCards(ctx, panel);
  const { escape } = ctx;
  markup(panel, `<div class="stack">
    <div class="monitor-controls"><label class="order-filter">${msg("order.status_label")}<select name="state"><option value="">${msg("order.all_states")}</option>${orderStates.map((state) => `<option value="${state}">${escape(status(state))}</option>`).join("")}</select></label>
    <button type="button" class="secondary" data-refresh>${msg("monitor.refresh")}</button></div>
    <small data-synced></small>
    <p role="status" data-status class="muted"></p>
    <p role="alert" class="notice" data-error hidden></p>
    <section class="stack" aria-label="${msg("nav.supplier_orders")}" data-list></section>
    <div class="actions" data-pager hidden>
      <button class="secondary" type="button" data-prev>${msg("common.previous")}</button>
      <button class="secondary" type="button" data-next>${msg("common.next")}</button>
    </div>
  </div>`, "beforeend");
  const state = panel.querySelector("select");
  const refresh = panel.querySelector("[data-refresh]");
  const summary = panel.querySelector("[data-status]");
  const error = panel.querySelector("[data-error]");
  const list = panel.querySelector("[data-list]");
  const pager = panel.querySelector("[data-pager]");
  const previous = panel.querySelector("[data-prev]");
  const next = panel.querySelector("[data-next]");
  const query = ctx.supplierView.monitor ??= { offset: 0, state: "" };
  state.value = query.state;
  let offset = query.offset;
  let sequence = 0;

  let previousCards;
  async function load(newOffset = offset, background = false) {
    const current = ++sequence;
    const paging = newOffset !== offset;
    query.offset = offset = newOffset;
    query.state = state.value;
    const params = new URLSearchParams({ limit: pageSize + 1, offset });
    if (state.value) params.set("state", state.value);
    error.hidden = true;
    if (!background) setText(summary, msg("monitor.loading"));
    list.setAttribute("aria-busy", "true");
    refresh.disabled = previous.disabled = next.disabled = true;
    try {
      const rows = await ctx.api(`${path}?${params}`);
      if (current !== sequence) return;
      const orders = rows.slice(0, pageSize);
      const cards = orders.map(order => supplierOrderCard(order, escape, true)).join("");
      if (!background || previousCards !== cards) markup(list, cards);
      previousCards = cards;
      watchCards(orders);
      syncTime(panel);
      setText(summary, orders.length ? msg("monitor.page", { page: offset / pageSize + 1, count: orders.length }) : msg("monitor.empty"));
      pager.hidden = !offset && rows.length <= pageSize;
      previous.disabled = !offset;
      next.disabled = rows.length <= pageSize;
      if (paging) summary.scrollIntoView({ block: "start" });
    } catch (failure) {
      if (current !== sequence) return;
      previousCards = null;
      list.replaceChildren();
      pager.hidden = true;
      summary.textContent = "";
      setText(error, errorText(failure));
      error.hidden = false;
    } finally {
      if (current === sequence) {
        list.removeAttribute("aria-busy");
        refresh.disabled = false;
      }
    }
  }

  state.addEventListener("change", () => { void load(0); });
  refresh.addEventListener("click", () => { void load(); });
  previous.addEventListener("click", () => { void load(offset - pageSize); });
  next.addEventListener("click", () => { void load(offset + pageSize); });
  list.addEventListener("click", event => {
    const link = event.target.closest(".inspect-order");
    if (link) query.selected = link.closest("article").dataset.orderId;
  });
  await load();
  if (query.selected) {
    list.querySelector(`[data-order-id="${CSS.escape(query.selected)}"]`)?.scrollIntoView({ block: "nearest" });
    query.selected = null;
  }
  followOrders(ctx, panel, () => load(offset, true));
}

function drawMonitor(ctx, panel, order) {
  const { escape } = ctx;
  const { events, provisioning, reservation, compute_schedule: planned, sla_events: sla, statement } = order;
  const field = (label, value) => `<dt>${label}</dt><dd>${escape(value)}</dd>`;
  markup(panel, `<div class="stack monitor-detail">
    <section class="monitor-current" data-monitor-id="${escape(order.id)}" aria-label="${msg("monitor.current")}">
      <div class="monitor-identity">
        <small>${msg("monitor.reference")} <code>${escape(order.id)}</code></small>
        <h2>${escape(order.product_name)}</h2>
        <p>${msg("monitor.buyer", { buyer: buyerName(order), id: short(order.id) })}</p>
        <p role="status"><i data-state="${escape(order.state)}" aria-hidden="true"></i><span data-order-status>${escape(orderLabel(order))}</span></p>
      </div>
      ${reservationWarning(order)}
      ${orderUsage(order, escape)}
    </section>
    ${order.market === "COMPUTE" ? `<section class="panel monitor-health">
      <h2>${msg("monitor.health")}</h2>
      <div class="order-work purchase-work">${computeResources(ctx,order,provisioning)}</div>
      <h3>${msg("monitor.events")}</h3>
      ${sla.length ? `<ol class="event-timeline" reversed>${sla.map((event) => `<li>
        <strong>${escape(slaLabels[event.kind] ?? event.kind)}</strong>
        <time datetime="${escape(event.occurred_at)}">${escape(date(event.occurred_at))}</time></li>`).join("")}</ol>`
        : `<p class="muted">${msg("monitor.no_sla")}</p>`}
    </section>` : ""}
    <div class="monitor-billing order-work purchase-work">
      <section class="purchase-box purchase-statement">
        <h2>${msg("nav.sales_billing")}</h2>
        <dl>${statementFields(statement, escape, true)}</dl>
      </section>
    </div>
    <div class="actions monitor-contact"><a class="primary" href="#messages/${encodeURIComponent(order.rfq_id)}">${msg("monitor.contact")}</a></div>
    <div class="monitor-tools">
      <small data-synced></small>
      <button type="button" class="secondary" data-refresh>${msg("monitor.refresh")}</button>
      <a class="secondary" href="#orders/${encodeURIComponent(order.id)}">${msg("monitor.details")}</a>
      <p role="alert" hidden data-sync-error></p>
    </div>
    ${order.market === "COMPUTE" ? `<section class="panel monitor-resources">
      <h2>${msg("monitor.resources")}</h2>
      ${!provisioning && !reservation && planned ? `<dl>
        ${field(msg("product.count"), planned.gpu_count)}
        ${field(msg("monitor.planned"), msg("time.range", { start: date(planned.starts_at), end: date(planned.ends_at) }))}
      </dl>` : ""}
      ${reservation || provisioning ? `<dl>
        ${reservation ? field(msg("monitor.reservation"), reservationLabels[reservation.status] ?? reservation.status) : ""}
        ${field(msg("product.count"), provisioning?.gpu_count ?? reservation.gpu_count)}
        ${field(msg("monitor.period"), msg("time.range", { start: date(provisioning?.starts_at ?? reservation.starts_at), end: date(provisioning?.ends_at ?? reservation.ends_at) }))}
        ${reservation?.status === "HELD" ? field(msg("monitor.held_until"), date(reservation.expires_at)) : ""}
        ${provisioning ? field(msg("unit.instance"), provisioning.instance_reference) : ""}
        ${provisioning?.opened_at ? field(msg("monitor.provisioned_at"), date(provisioning.opened_at)) : ""}
      </dl>` : `<p class="muted">${msg("monitor.no_reservation")}</p>`}
    </section>` : ""}
    ${order.market === "TOKEN_API" ? `<details class="panel monitor-usage">
      <summary>${msg("usage.title")}</summary>
      <p class="muted">${msg("usage.per_request", { note: msg("usage.summary") })}</p>
      <ul data-model-usage></ul>
    </details>` : ""}
    <section class="panel"><h2>${msg("monitor.recent")}</h2>
      ${events.length ? `<ol class="event-timeline" reversed>${events.map((event, index) => `<li>
        <div class="event-heading"><strong>
        ${escape((event.action === "contract.confirmed" ? confirmations[event.event_kind] : null)
          ?? timelineLabels[event.action] ?? (event.action === "COMPUTE_SLA_EVENT" ? slaLabels[event.event_kind] : null) ?? msg("monitor.updated"))}</strong>
        ${event.to_state ? `<span>${escape(status(event.to_state))}</span>` : ""}
        ${index === 0 ? `<small>${msg("progress.latest")}</small>` : ""}</div>
        <time class="muted" datetime="${escape(event.created_at)}">${escape(date(event.created_at))}</time>
      </li>`).join("")}</ol>` : `<p class="muted">${msg("monitor.no_activity")}</p>`}
    </section>
  </div>`);
  syncTime(panel);
}

async function renderDetail(ctx, path, id) {
  const url = `${path}/${encodeURIComponent(id)}`;
  async function readMonitor() {
    const result = await ctx.api(url);
    if (result?.id !== id || [result.provisioning, result.reservation].some(item => item && item.order_id !== id)) {
      throw new Error(msg("order.inconsistent"));
    }
    checkOrderStatement(result);
    return result;
  }
  let order = await readMonitor();
  if (!ctx.current()) return;
  const panel = monitorBoard(ctx, order);
  if (order.market === "COMPUTE") watchServiceProgress(ctx, panel);
  async function loadUsage() {
    const list = panel.querySelector(".monitor-usage[open] [data-model-usage]");
    if (!list || list.hasAttribute("aria-busy")) return;
    list.setAttribute("aria-busy", "true");
    if (!list.children.length) markup(list, `<li>${msg("monitor.loading")}</li>`);
    try {
      const rows = await ctx.api(ctx.scoped("/usage/records", { order_id: id, limit: 200 }));
      if (rows.some(row => row.order_id !== id)) throw new Error(msg("order.inconsistent"));
      if (ctx.current() && list.isConnected) markup(list, usageRows(rows, ctx.escape));
    } catch (error) {
      if (ctx.current() && list.isConnected) markup(list, `<li role="alert">${ctx.escape(errorText(error))}</li>`);
    } finally {
      list.removeAttribute("aria-busy");
    }
  }
  const watch = watchDeadlines(ctx);
  function draw() {
    const readingsOpen = panel.querySelector(".device-values")?.open;
    const expanded = panel.querySelector(".monitor-usage")?.open;
    drawMonitor(ctx, panel, order);
    const readings = panel.querySelector(".device-values");
    if (readings && readingsOpen) readings.open = true;
    // Time and sample validity continue to advance even while synchronization is offline.
    watch(orderDeadlines([order]), () => {
      refreshOrderCard(panel.querySelector(".monitor-current"), order, ctx.escape);
      const health = panel.querySelector(".monitor-health .order-work");
      if (health) markup(health, computeResources(ctx, order, order.provisioning));
    });
    const usage = panel.querySelector(".monitor-usage");
    if (!usage) return;
    usage.addEventListener("toggle", loadUsage);
    if (expanded) usage.open = true;
  }
  draw();
  async function refresh(manual = false) {
    if (!ctx.current() || panel.getAttribute("aria-busy") === "true") return;
    panel.setAttribute("aria-busy", "true");
    try {
      const next = await readMonitor();
      if (!ctx.current()) return;
      if (JSON.stringify(next) !== JSON.stringify(order)) {
        order = next;
        draw();
      } else {
        if (manual) await loadUsage();
        panel.querySelector("[data-sync-error]").hidden = true;
        syncTime(panel);
      }
    } catch (error) {
      if (!ctx.current()) return;
      if ([403, 404].includes(error.status)) return ctx.refresh();
      const alert = panel.querySelector("[data-sync-error]");
      setText(alert, errorText(error));
      alert.hidden = false;
    } finally {
      panel.removeAttribute("aria-busy");
    }
  }
  panel.addEventListener("click", event => {
    if (event.target.closest("[data-refresh]")) void refresh(true);
  });
  followOrders(ctx, panel, refresh);
}

export async function renderMonitor(ctx, id) {
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-orders`;
  if (id) await renderDetail(ctx, path, id);
  else await renderList(ctx, path);
}
