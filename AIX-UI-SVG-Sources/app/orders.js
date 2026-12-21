import { msg, errorText, markup, setText, dateText, decimal, amount } from "./i18n.js";
import { bindStatusFilters, receiptSummary, statusFilters, supplierIcon } from "./supplier-ui.js";

const statusLabels = {
  CONTRACT_PENDING: msg("order.status.contract_pending"), PAYMENT_PENDING: msg("order.payment_stage"), PAID: msg("event.payment_verified"),
  FULFILLING: msg("order.status.fulfilling"), DELIVERED: msg("order.status.delivered"), ACCEPTED: msg("order.status.accepted"), COMPLETED: msg("order.status.completed"),
  CANCELLED: msg("order.status.cancelled"), DISPUTED: msg("order.status.disputed"), UNPAID: msg("payment.status.unpaid"),
  REFUND_REQUESTED: msg("payment.status.refund_requested"), REFUND_APPROVED: msg("payment.status.refund_approved"),
  PARTIALLY_REFUNDED: msg("payment.status.partial"), REFUNDED: msg("payment.status.refunded"),
  PENDING_VERIFICATION: msg("payment.status.pending_verification"),
};
const reservationLabels = {
  HELD: msg("fleet.held"), CONFIRMED: msg("quote.status.accepted"), EXPIRED: msg("event.expired_reservation"), RELEASED: msg("reservation.released"), PROVISIONED: msg("fleet.provisioned"),
};
const capacityReviewReasons = {
  RESERVATION_EXPIRED: msg("reservation.expired"),
  RESERVATION_MISSING: msg("reservation.missing"),
  AUTHORIZATION_UNAVAILABLE: msg("reservation.authorization"),
  RESOURCE_UNAVAILABLE: msg("reservation.resource"),
  CAPACITY_UNAVAILABLE: msg("reservation.insufficient"),
};
const waiting = {
  PENDING_CONTRACT: msg("ops.queue.contract"), PENDING_START: msg("ops.queue.start"),
  PENDING_PROVISION: msg("ops.queue.provision"), PENDING_COMPLETION: msg("ops.queue.complete"),
  PENDING_RECEIPT: msg("ops.queue.payment"), EXPIRED_RESERVATION: msg("ops.queue.reservation"), OPEN_DISPUTE: msg("ops.queue.dispute"),
  PENDING_REFUND: msg("ops.queue.refund"), TOKEN_REVIEW: msg("ops.queue.reconciliation"), FULFILLMENT_OVERDUE: msg("ops.queue.overdue"),
  AUTHORIZATION_REVIEW: msg("ops.queue.authorization"), COMPUTE_CAPACITY_REVIEW: msg("ops.queue.capacity"),
  GPU_REFUND_REVIEW: msg("ops.queue.gpu_refund"),
};
const opsActions = {
  PENDING_CONTRACT: msg("ops.archive"), PENDING_START: msg("ops.start"),
  PENDING_PROVISION: msg("ops.provision"), PENDING_COMPLETION: msg("ops.complete"),
  AUTHORIZATION_REVIEW: msg("ops.review"), COMPUTE_CAPACITY_REVIEW: msg("ops.capacity"),
  TOKEN_REVIEW: msg("ops.usage"),
  GPU_REFUND_REVIEW: msg("ops.refund"),
};
const timelineLabels = {
  "order.created": msg("event.order_created"), "contract.archived": msg("event.contract_archived"), "contract.confirmed": msg("event.contract_confirmed"),
  "payment.awaiting_verification": msg("event.payment_pending"), "payment.verified": msg("event.verified"),
  "fulfillment.started": msg("event.started"), "order.delivered": msg("event.submitted"), "delivery.accepted": msg("event.delivery_accepted"),
  "order.completed": msg("event.closed"), "dispute.opened": msg("event.dispute_opened"), "dispute.evidence_added": msg("event.dispute_evidence"), "dispute.resolved": msg("event.dispute_resolved"),
  "refund.requested": msg("event.refund_requested"), "refund.reviewed": msg("event.refund_approved"), "refund.verified": msg("event.refund_paid"),
  GPU_REFUND_REVIEW: msg("ops.queue.gpu_refund"), GPU_REFUND_REVIEW_RESOLVED: msg("event.gpu_confirmed"),
  COMPUTE_RESERVATION_HELD: msg("event.reserved"), COMPUTE_RESERVATION_CONFIRMED: msg("event.confirmed"),
  COMPUTE_RESERVATION_RELEASED: msg("event.capacity_released"), COMPUTE_PROVISIONED: msg("event.provisioned"),
  COMPUTE_CAPACITY_REVIEW: msg("event.paid_capacity"), COMPUTE_CAPACITY_REVIEW_RESOLVED: msg("event.original_capacity"),
  TOKEN_CALL_RESERVED: msg("event.request_accepted"), TOKEN_CALL_REVIEW_REQUIRED: msg("event.usage_review"),
  TOKEN_USAGE_RECORDED: msg("event.usage_recorded"),
  TOKEN_CALL_RECONCILED: msg("event.reconciled"),
};
const orderStates = Object.keys(statusLabels).slice(0, 9);
const pageSize = 30;
const latestListRequest = new WeakMap();
const status = (key) => statusLabels[key] ?? key;
export function orderStatus(order) {
  const state = order.state ?? order.order_state;
  if (state !== "PAYMENT_PENDING") return status(state);
  const pending = order.payment_pending_verification || (order.statement ?? order).payment_status === "PENDING_VERIFICATION";
  return pending ? status("PENDING_VERIFICATION") : msg("order.status.pending_payment");
}

export const buyerName = (record) => record.buyer_account_type === "PERSONAL"
  ? msg("workspace.personal_buyer") : record.buyer_organization_name ?? record.buyer_name ?? record.buyer_title;
const date = (value) => value ? dateText(value) : "—";
const short = (value) => value.slice(0, 8).toUpperCase();
export { orderStates, status, reservationLabels, timelineLabels, date, amount, short };
const labelRef = (kind) => ({
  CONTRACT: msg("attachment.contract"), PAYMENT: msg("attachment.receipt"), BANK_CREDIT: msg("attachment.deposit"),
  DELIVERY: msg("attachment.delivery"), REFUND: msg("attachment.refund"), DISPUTE: msg("attachment.dispute"),
})[kind] ?? kind;
const art = {
  orders: "prototype_screens/prototype_supplier_04_04_my_orders.svg",
  ops: "prototype_screens/prototype_supplier_09_09_notifications.svg",
  wallet: "aix_wallet_v2_01_home.svg",
  contract: "aix_wallet_v2_03_contract_protection.svg",
  payment: "aix_wallet_v2_04_protected_payment.svg",
  fulfillment: "aix_wallet_v2_05_order_control.svg",
  acceptance: "aix_wallet_v2_06_acceptance_settlement.svg",
};

function texts(svg, group, values) {
  const el = svg.getElementById(group);
  if (!el) return;
  const entries = [...el.children].filter((child) => child.localName === "text");
  values.forEach((value, i) => {
    if (value !== undefined && entries[i]) setText(entries[i], value);
  });
}

function listPager(panel, hasNext, query, load) {
  panel.querySelector("[data-pager]").hidden = !query.offset && !hasNext;
  panel.querySelector("[data-prev]").disabled = !query.offset;
  panel.querySelector("[data-next]").disabled = !hasNext;
  for (const [selector, shift] of [["[data-prev]", -pageSize], ["[data-next]", pageSize]]) {
    panel.querySelector(selector).onclick = () => {
      query.offset += shift;
      void load();
    };
  }
}

const pager = `<div class="actions" data-pager hidden><button type="button" class="secondary" data-prev>${msg("common.previous")}</button><button type="button" class="secondary" data-next>${msg("common.next")}</button></div>`;

async function records(ctx, panel, path, query, row, empty, onPage, background = false) {
  const results = panel.querySelector("[data-results]");
  const error = panel.querySelector("[data-error]");
  const previous = latestListRequest.get(panel);
  const current = {};
  const reload = () => records(ctx, panel, path, query, row, empty, onPage);
  latestListRequest.set(panel, current);
  results.setAttribute("aria-busy", "true");
  panel.querySelector("[data-prev]").disabled = true;
  panel.querySelector("[data-next]").disabled = true;
  try {
    error.hidden = true;
    const result = await ctx.api(ctx.scoped(path, { limit: pageSize + 1, ...query }));
    if (latestListRequest.get(panel) !== current) return;
    const rows = Array.isArray(result) ? result : result.items;
    const items = rows.slice(0, pageSize);
    syncTime(panel);
    current.content = items.length ? items.map(row).join("") : `<p class="muted">${empty}</p>`;
    if (!background || previous?.content !== current.content) markup(results, current.content);
    onPage?.(items, result);
    listPager(panel, rows.length > pageSize, query, reload);
    if (!background && results.getBoundingClientRect().top < Math.max(0, panel.getBoundingClientRect().top)) {
      results.scrollIntoView({ block: "start" });
    }
  } catch (e) {
    if (latestListRequest.get(panel) === current) {
      results.replaceChildren();
      panel.querySelector("[data-pager]").hidden = true;
      onPage?.(null);
      markup(error, `${ctx.escape(errorText(e))} <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
      error.querySelector("[data-retry]").onclick = reload;
      error.hidden = false;
      if (!background) error.scrollIntoView({ block: "nearest" });
    }
  } finally {
    if (latestListRequest.get(panel) === current) results.removeAttribute("aria-busy");
  }
}

function currentOrder(ctx, order) {
  if (ctx.role === "operator") return true;
  const buyer = ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.organizationId === order.supplier_organization_id;
  return ctx.role === "buyer" ? buyer : ctx.role === "supplier" ? supplier : ctx.role === "finance" && (buyer || supplier);
}

const sideNames = { buyer: msg("role.buyer"), supplier: msg("role.supplier") };
const personalSides = { buyer: msg("workspace.personal_buyer"), supplier: msg("workspace.personal_supplier") };

function orderSteps(order) {
  const phase = { CONTRACT_PENDING: 0, PAYMENT_PENDING: 1, PAID: 2, FULFILLING: 2, DELIVERED: 3, ACCEPTED: 4, COMPLETED: 4 }[order.state];
  if (phase == null) return "";
  const stages = [msg("attachment.contract"), msg("order.verify"), msg("order.deliver"), msg("order.accept"), msg("order.close")];
  return `<ol class="figma-order-steps" aria-label="${msg("order.stage")}">${stages.map((item, index) => {
    const done = index < phase || order.state === "COMPLETED";
    return `<li data-marker="${done ? "✓" : index + 1}"${index === phase ? ' aria-current="step"' : ""}${done ? ' data-done="true"' : ""}>${item}</li>`;
  }).join("")}</ol>`;
}

// Refresh only this visible supplier view. Never reload the page or touch another form.
export function followOrders(ctx, panel, refresh) {
  const signal = ctx.viewSignal;
  if (signal.aborted) return;
  let pending = false;
  async function check() {
    if (pending || document.hidden || !ctx.current() || panel.querySelector('[aria-busy="true"]')) return;
    pending = true;
    try {
      await refresh();
    } finally {
      pending = false;
    }
  }
  const timer = setInterval(check, 15000);
  document.addEventListener("visibilitychange", check, { signal });
  signal.addEventListener("abort", () => clearInterval(timer), { once: true });
}

export function syncTime(panel) {
  const label = panel.querySelector("[data-synced]");
  if (label) setText(label, msg("supplier_ui.synced", { time: dateText(Date.now(), "clock") }));
}

export function orderUsage(order, escape) {
  const { usage } = order;
  const pending = ["CONTRACT_PENDING", "PAYMENT_PENDING", "PAID"].includes(order.state);
  const waiting = order.market === "COMPUTE" && !order.provisioned;
  const stage = pending ? msg("monitor.not_started") : order.state !== "FULFILLING" ? orderStatus(order)
    : waiting ? msg("monitor.waiting") : order.provisioned ? msg("monitor.opened") : orderStatus(order);
  const measured = !pending && !waiting && usage?.used != null && usage.unit && usage.updated_at;
  const unit = measured ? escape(usageUnits[usage.unit] ?? usage.unit) : "";
  const value = number => decimal(String(number).replace(/\.0+$/, ""));
  const percent = measured && Number(usage.quota) > 0 ? Number(usage.used) * 100 / Number(usage.quota) : null;
  return `<div class="order-usage" data-order-usage>
    ${orderSteps(order)}
    ${percent != null ? `<div class="row between">
      <span>${msg("monitor.usage_progress")}</span><strong>${decimal(Number(percent.toFixed(2)))}%</strong></div>
      <progress max="100" value="${Math.min(100, percent)}" aria-label="${msg("monitor.usage_progress")}"></progress>
      <div>${value(usage.used)} / ${value(usage.quota)} ${unit}
        ${percent > 100 ? `<strong class="over-quota">${msg("monitor.over")}</strong>` : ""}</div>`
      : `<div class="row between"><span>${msg("monitor.stage")}</span><strong>${escape(stage)}</strong></div>
         ${measured ? `<div>${msg("monitor.confirmed")} · ${value(usage.used)} ${unit} · ${msg("monitor.no_quota")}</div>`
           : pending ? "" : `<small>${msg("monitor.no_usage")}</small>`}`}
    ${measured ? `<small>${msg("monitor.usage_updated", { time: date(usage.updated_at) })}</small>` : ""}
  </div>`;
}

export function supplierOrderCard(order, escape, monitor = false) {
  const id = encodeURIComponent(order.id);
  return `<article class="record supplier-order" data-order-id="${escape(order.id)}">
    <div class="row between">
      <h2>${msg("order.reference", { id: short(order.id) })}</h2>
      <span class="status-pill" data-state="${escape(order.state)}">${escape(orderStatus(order))}</span>
    </div>
    <p>${escape(order.product_name)} · ${escape(buyerName(order))}</p>
    <p class="row between"><strong>${escape(amount(order.amount, order.currency))}</strong><small>${date(order.created_at)}</small></p>
    ${orderUsage(order, escape)}
    <div class="actions">
      <a class="secondary" href="#orders/${id}">${monitor && order.state === "FULFILLING" ? msg("monitor.manage") : msg("quote.order")}</a>
      <a class="secondary inspect-order" title="${msg("monitor.view")}" href="#monitor/${id}">${msg("monitor.inspect")}</a>
    </div>
  </article>`;
}

export async function renderOrders(ctx, id) {
  if (id) return renderOrder(ctx, id);
  const side = (ctx.isPersonal ? personalSides : sideNames)[ctx.role];
  const title = side ? msg("order.heading", { side }) : msg("nav.orders");
  const { svg, panel } = await ctx.mount(art.orders, {
    title, top: 123,
    remove: ["Bottom Navigation", "Order 01", "Order 02", "Order 03"],
  });
  texts(svg, "04 My Orders Content", ["", title]);
  const supplier = ctx.role === "supplier";
  const query = supplier ? ctx.supplierView.orders ??= { offset: 0 } : { offset: 0 };
  markup(panel, `<div class="stack">
    ${supplier ? statusFilters(msg("order.status_label"), { "": msg("rfq.all"),
      ...Object.fromEntries(orderStates.map(state => [state, status(state)])) }, ["", "FULFILLING", "COMPLETED"])
      : `<label>${msg("order.status_label")}<select name="state"><option value="">${msg("order.all_states")}</option>${orderStates.map((state) => `<option value="${state}">${status(state)}</option>`).join("")}</select></label>`}
    ${supplier ? '<small data-synced></small>' : ""}
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`, "beforeend");
  const path = supplier ? `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-orders` : "/orders";
  panel.querySelector("select").value = query.state ?? "";
  const load = (background = false) => records(ctx, panel, path, query, (order) => {
    if (supplier) return supplierOrderCard(order, ctx.escape);
    if (!currentOrder(ctx, order)) return "";
    const info = order.snapshot;
    return `<article class="record" data-order-id="${ctx.escape(order.id)}">
      <h2>${ctx.escape(info.name)}</h2>
      <p>${ctx.escape(orderStatus(order))} · ${ctx.escape(amount(order.amount, order.currency))}</p>
      ${buyerName(info) ? `<p class="muted">${msg("rfq.buyer", { name: buyerName(info) })}</p>` : ""}
      <p class="muted">${short(order.id)} · ${date(order.created_at)}</p>
      <div class="actions"><a class="secondary" href="#orders/${encodeURIComponent(order.id)}">${msg("quote.order")}</a>
      </div></article>`;
  }, ctx.isPersonal ? msg("order.empty_personal") : msg("order.empty_company"), undefined, background);
  const filter = (value) => {
    query.offset = 0;
    query.state = value || undefined;
    void load();
  };
  if (supplier) bindStatusFilters(panel, filter);
  else panel.querySelector("select").onchange = event => filter(event.target.value);
  if (supplier) panel.addEventListener("click", (event) => {
    const link = event.target.closest(".inspect-order");
    if (link) ctx.supplierView.fromOrder = link.closest("article").dataset.orderId;
  });

  await load();
  if (supplier) followOrders(ctx, panel, () => load(true));
  if (supplier && ctx.supplierView.fromOrder) {
    const card = panel.querySelector(`[data-order-id="${CSS.escape(ctx.supplierView.fromOrder)}"]`);
    card?.scrollIntoView({ block: "nearest" });
    ctx.supplierView.fromOrder = null;
  }
}

function bindProcurement(ctx, panel) {
  const { escape } = ctx;
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/procurement`;
  const maySetBudget = !ctx.isPersonal && ["OWNER", "FINANCE"].includes(ctx.actorRole);
  const pageSize = 20;
  markup(panel, `<div class="stack">
    <form class="stack" data-procurement-month>
      <label>${msg("procurement.month")}<input name="month" type="month" value="${new Date().toISOString().slice(0, 7)}" required></label>
      <button type="submit" class="secondary">${msg("procurement.query")}</button>
    </form><div class="stack" data-procurement-results></div>
  </div>`, "beforeend");
  const filter = panel.querySelector("[data-procurement-month]");
  const results = panel.querySelector("[data-procurement-results]");
  const money = (value, currency) => value == null ? "—" : amount(value, currency);
  const totals = row => `
    ${pair(msg("procurement.field.orders"), decimal(row.order_count), escape)}
    ${row.completed_count != null ? pair(msg("dashboard.completed"), decimal(row.completed_count), escape) : ""}
    ${pair(msg("billing.due"), money(row.ordered_amount, row.currency), escape)}
    ${pair(msg("billing.field.verified"), money(row.verified_paid, row.currency), escape)}
    ${pair(msg("payment.status.refunded"), money(row.verified_refunded, row.currency), escape)}
    ${pair(msg("procurement.field.spent"), money(row.net_spent, row.currency), escape)}`;
  const unit = (row) => usageUnits[row.unit] ?? (row.unit === "GPU_HOUR" ? msg("unit.gpu_hour") : row.unit) ?? "—";
  let requestNumber = 0;

  async function load(month, offset = 0, paging = false) {
    const request = ++requestNumber;
    markup(results, `<p class="muted" role="status">${msg("procurement.loading")}</p>`);
    let report;
    try {
      report = await ctx.api(ctx.scoped(path, { month, offset, limit: pageSize }));
    } catch (error) {
      if (ctx.current() && request === requestNumber) {
        markup(results, `<p role="alert">${escape(errorText(error))}</p>`);
        results.scrollIntoView({ block: "nearest" });
      }
      return;
    }
    if (!ctx.current() || request !== requestNumber) return;
    markup(results, `<section class="stack"><h2>${escape(report.month)} ${ctx.isPersonal ? msg("procurement.personal") : msg("procurement.budget")}</h2>
      <p class="muted">${msg("procurement.month_hint", { note: ctx.isPersonal ? "" : msg("procurement.balance_hint") })}</p>
      ${report.currencies.map((row) => `<div class="record"><h3>${escape(row.currency)}</h3>
        <dl class="field-list">
          ${ctx.isPersonal ? "" : pair(msg("procurement.field.budget"), row.budget == null ? msg("procurement.unset") : money(row.budget, row.currency), escape)
            + pair(msg("procurement.field.remaining"), money(row.remaining_budget, row.currency), escape)}
          ${totals(row)}
        </dl></div>`).join("") || `<p class="muted">${ctx.isPersonal ? msg("procurement.empty_personal") : msg("procurement.empty_company")}</p>`}
      ${maySetBudget ? `<form class="stack" data-set-budget>${currencyField(msg("procurement.currency"))}${input("amount", msg("procurement.limit"), amountAttrs)}
        <button type="submit" class="secondary">${msg("procurement.save")}</button></form>` : ""}</section>
    <section class="stack"><h2>${msg("procurement.analysis")}</h2>
      ${report.suppliers.map((row) => `<div class="record"><h3>${escape(row.supplier_name ?? msg("procurement.suppliers"))} · ${escape(row.currency)}</h3>
        <dl class="field-list">${totals(row)}</dl></div>`).join("") || `<p class="muted">${msg("procurement.empty_suppliers")}</p>`}</section>
    <section class="stack" data-history><h2>${msg("procurement.prices")}</h2>
      <div><button type="button" class="secondary" data-procurement-export>${msg("procurement.download")}</button></div>
      ${report.history.map((row) => `<article class="record"><h3>${escape(row.product_name ?? msg("procurement.products"))}</h3>
        <p>${escape(row.supplier_name ?? msg("procurement.suppliers"))}${row.product_version == null ? "" : ` ${msg("procurement.version", { version: row.product_version })}`} · ${escape(orderStatus(row))}</p>
        <dl class="field-list">
          ${pair(msg("procurement.field.price"), `${money(row.unit_price, row.currency)} / ${unit(row)}`, escape)}
          ${pair(msg("procurement.field.quantity"), row.quantity, escape)}
          ${pair(msg("billing.due"), money(row.amount, row.currency), escape)}
          ${pair(msg("order.created"), date(row.created_at), escape)}
        </dl>
        <a class="secondary" href="#orders/${encodeURIComponent(row.order_id)}">${msg("procurement.view_order")}</a></article>`).join("") || `<p class="muted">${msg("procurement.empty_orders")}</p>`}
      <div class="actions"><button type="button" class="secondary" data-history-prev ${offset ? "" : "disabled"}>${msg("procurement.previous")}</button>
        <button type="button" class="secondary" data-history-next ${report.next_offset == null ? "disabled" : ""}>${msg("procurement.next")}</button></div></section>`);
    if (paging) results.querySelector("[data-history]").scrollIntoView({ block: "start" });
    results.querySelector("[data-history-prev]").onclick = () => load(report.month, Math.max(0, offset - pageSize), true);
    results.querySelector("[data-history-next]").onclick = () => load(report.month, report.next_offset, true);
    results.querySelector("[data-procurement-export]").onclick = async () => {
      try {
        await ctx.download(ctx.scoped(`${path}.csv`, { month: report.month }), `aix-procurement-${report.month}.csv`);
      } catch (error) {
        ctx.notify(errorText(error));
      }
    };
    const budget = results.querySelector("[data-set-budget]");
    if (budget) ctx.bind(budget, async (fields) => {
      await ctx.api(`${path}/budgets`, {
        method: "PATCH", body: { month: report.month, currency: fields.currency, amount: fields.amount.trim() },
      });
      ctx.notify(msg("procurement.saved", { month: report.month, currency: fields.currency }));
      if (request === requestNumber) await load(report.month, offset);
    });
  }

  ctx.bind(filter, ({ month }) => load(month));
  panel.addEventListener("toggle", () => {
    if (panel.open && !requestNumber) void load(filter.elements.month.value);
  });
}

export async function renderWallet(ctx) {
  const side = (ctx.isPersonal ? personalSides : sideNames)[ctx.role];
  const title = side ? msg("billing.heading", { side }) : msg("billing.statement");
  const { svg, panel } = await ctx.mount(art.wallet, {
    title, top: 275, remove: [
      "Status_Bar", "Lifecycle_Status", "Quick_Actions", "Active_Order", "Bottom_Navigation",
    ],
  });
  texts(svg, "Header", [title]);
  texts(svg, "Wallet_Summary", [msg("billing.activity"), msg("billing.statements"), msg("billing.original_currency"), msg("billing.page_count"), "—", msg("billing.pending_receipts"), "—"]);
  const procurement = ctx.organizationId && ["buyer", "finance"].includes(ctx.role);
  const supplier = ctx.role === "supplier";
  markup(panel, `<div class="stack${supplier ? " supplier-wallet" : ""}">
    ${supplier ? '<section class="wallet-receipts"></section>' : ""}
    <div class="record wallet-overview"><span>${supplier ? supplierIcon("orders") : ""}${msg("billing.page_count")}<strong data-page-count>—</strong></span>
      <span>${supplier ? supplierIcon("history") : ""}${msg("billing.pending_receipts")}<strong data-page-pending>—</strong></span></div>
    ${supplier ? `<h2>${msg("billing.statements")}</h2>` : ""}
    ${procurement ? `<details class="record" data-procurement><summary>${ctx.isPersonal ? msg("billing.personal") : msg("billing.history")}</summary></details>` : ""}
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`, "beforeend");
  if (supplier) void receiptSummary(ctx, panel.querySelector(".wallet-receipts"));
  if (procurement) bindProcurement(ctx, panel.querySelector("[data-procurement]"));
  const { escape } = ctx;
  const updateSummary = (items) => {
    const count = items?.length ?? "—";
    const pending = items?.filter((item) => item.payment_status === "PENDING_VERIFICATION").length ?? "—";
    texts(svg, "Wallet_Summary", [undefined, undefined, undefined, undefined, count, undefined, pending]);
    panel.querySelector("[data-page-count]").textContent = count;
    panel.querySelector("[data-page-pending]").textContent = pending;
  };
  const paymentDetails = item => `<dl class="field-list">
    ${supplier ? "" : pair(ctx.role === "buyer" ? msg("billing.due") : msg("billing.total"), amount(item.amount, item.currency), escape)}
    ${pair(msg("fleet.unverified"), amount(item.pending_verification, item.currency), escape)}
    ${pair(msg("billing.field.verified"), amount(item.verified_paid, item.currency), escape)}
    ${pair(msg("payment.status.refunded"), amount(item.verified_refunded, item.currency), escape)}
    ${(!ctx.mobile || supplier) && item.billed_images != null
      ? pair(msg("order.image_count"), msg("fleet.count", { count: item.billed_images }), escape)
        + pair(msg("order.image_charges"), amount(item.image_usage_amount, item.currency), escape) : ""}
  </dl>`;
  await records(ctx, panel, "/billing/statements", { offset: 0, with_buyer_type: true }, (item) => supplier ?
    `<article class="statement-line">
      <a href="#orders/${encodeURIComponent(item.order_id)}">
        <div><h3>${msg("order.reference", { id: short(item.order_id) })}</h3>
          ${item.buyer_title ? `<small>${escape(buyerName(item))}</small>` : ""}</div>
        <div><strong>${escape(amount(item.amount, item.currency))}</strong>
          <small>${escape(orderStatus(item))} · ${escape(status(item.payment_status))}</small></div>
        ${supplierIcon("next")}
      </a>
      <details><summary>${msg("supplier_ui.payments")}</summary>
        ${paymentDetails(item)}
      </details>
    </article>` :
    `<article class="record"><h2>${msg("order.reference", { id: short(item.order_id) })}</h2>
      <p>${escape(orderStatus(item))}${item.payment_status === "PENDING_VERIFICATION" ? "" : ` · ${escape(status(item.payment_status))}`}</p>
      ${item.buyer_title ? `<p class="muted">${msg("rfq.buyer", { name: buyerName(item) })}</p>` : ""}
      ${paymentDetails(item)}
      <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">${msg("billing.details")}</a></article>`,
    ctx.isPersonal ? msg("billing.no_personal") : msg("billing.no_company"), updateSummary);
}

export async function renderOps(ctx) {
  const { svg, panel } = await ctx.mount(art.ops, {
    title: msg("nav.tasks"), top: 123,
    remove: ["Bottom Navigation", "Notice 01", "Notice 02", "Notice 03", "Notice 04"],
  });
  texts(svg, "09 Notifications Content", ["", msg("nav.tasks")]);
  markup(panel, `<h1 class="sr-only">${msg("nav.tasks")}</h1><div class="stack">
    ${ctx.role === "operator" ? `<section class="record" data-intake aria-label="${msg("ops.intake")}"><p class="muted" role="status">${msg("ops.loading")}</p></section>` : ""}
    <label>${msg("ops.type")}<select name="kind"><option value="">${msg("ops.all")}</option>${Object.entries(waiting).map(([key, text]) => `<option value="${key}">${text}</option>`).join("")}</select></label><div class="row between"><p data-total class="muted" role="status"></p>
    <button type="button" class="secondary" data-refresh-ops>${msg("ops.refresh")}</button></div>
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`);
  const query = { offset: 0 };
  const guidance = {
    EXPIRED_RESERVATION: msg("ops.payment_hint"),
    OPEN_DISPUTE: msg("ops.dispute_hint"),
    FULFILLMENT_OVERDUE: msg("ops.overdue_hint"),
    TOKEN_REVIEW: msg("ops.reconciliation_hint"),
    GPU_REFUND_REVIEW: msg("ops.gpu_hint"),
  };
  const load = () => records(ctx, panel, "/admin/orders/exception-list", query, (item) =>
      `<article class="record"><h2>${ctx.escape(item.product_name)}</h2><p>${ctx.escape(waiting[item.kind] ?? item.kind)} · ${ctx.escape(status(item.order_state))}</p>
        <p class="muted">${msg("order.summary", { id: short(item.order_id), detail: date(item.opened_at) })}</p>
        ${item.kind === "PENDING_RECEIPT" ? `<p>${msg("ops.pending_amount", { amount: amount(item.pending_verification, item.currency) })}</p>` : ""}
        ${item.kind === "AUTHORIZATION_REVIEW" ? `<p>${msg("ops.authorization_hint")}</p>` : ""}
        ${item.kind === "COMPUTE_CAPACITY_REVIEW" ? `<p>${msg("ops.capacity_hint", { reason: capacityReviewReasons[item.reason] ?? msg("ops.original_capacity") })}</p>` : ""}
        ${item.kind === "PENDING_REFUND" ? `<p>${item.reason === "APPROVED"
          ? msg("ops.approved_hint")
          : msg("ops.refund_hint")}</p>` : ""}
        ${guidance[item.kind] ? `<p>${ctx.escape(guidance[item.kind])}</p>` : ""}
        <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">${opsActions[item.kind] ?? msg("ops.manage")}</a></article>`, msg("ops.empty"),
      (_, result) => { setText(panel.querySelector("[data-total]"), result ? msg("ops.count", { count: result.total }) : ""); });
  panel.querySelector("select").onchange = (event) => {
    query.offset = 0;
    query.kind = event.target.value || undefined;
    void load();
  };
  panel.querySelector("[data-refresh-ops]").onclick = () => { void load(); };
  const loadIntake = async () => {
    const card = panel.querySelector("[data-intake]");
    if (!card) return;
    let setting;
    try {
      setting = await ctx.api("/admin/intake");
    } catch (error) {
      markup(card, `<p role="alert">${msg("ops.unavailable", { reason: errorText(error) })}</p>`);
      return;
    }
    const action = setting.paused ? msg("review.resume") : msg("review.suspend");
    markup(card, `<details><summary>${msg("ops.status", { status: setting.paused ? msg("supplier.status.suspended") : msg("resource.enabled") })}</summary>
      ${setting.reason ? `<p class="muted">${ctx.escape(setting.reason)}</p>` : ""}
      <p>${msg("ops.pause_hint")}</p>
      <form class="stack">${textarea("reason", msg("review.reason", { action }), 'required maxlength="500"')}
        <button type="submit" class="secondary">${msg("ops.toggle", { action })}</button>
      </form></details>`);
    ctx.bind(panel.querySelector("[data-intake] form"), async (fields) => {
      await ctx.api("/admin/intake", { method: "PATCH", body: { paused: !setting.paused, reason: fields.reason.trim() } });
      ctx.notify(msg("ops.updated", { action }));
      await ctx.refresh();
    });
  };
  await Promise.all([load(), loadIntake()]);
}

const input = (name, title, attrs = "required") => `<label>${title}<input name="${name}" ${attrs}></label>`;
const textarea = (name, title, attrs = "required maxlength=\"3000\"") => `<label>${title}<textarea name="${name}" ${attrs}></textarea></label>`;
const fileField = (title, required = true) => input("file", title,
  `type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" ${required ? "required" : ""}`) +
  `<button type="button" class="secondary" data-clear-attachment hidden>${msg("common.clear_file")}</button>`;
const currencyField = (label) => `<label>${label}<select name="currency" required><option value="">${msg("common.select")}</option><option>USD</option><option>CNY</option></select></label>`;
const timeAttrs = 'type="datetime-local" step="1" required';
const amountAttrs = 'type="text" inputmode="decimal" maxlength="24" required';
const pair = (key, value, escape) => `<dt>${key}</dt><dd>${escape(value ?? "—")}</dd>`;
const confirmation = (value) => value ? msg("contract.confirmed_at", { time: date(value) }) : msg("quote.status.sent");

function creditText(credit) {
  return `${amount(credit.amount, credit.currency)} · ${credit.channel} · ${credit.external_reference}`;
}

const usageLabels = { RECORDED: msg("usage.recorded"), PENDING: msg("usage.running"), REVIEW_REQUIRED: msg("usage.review"), NO_CHARGE: msg("usage.no_charge") };
export const usageUnits = {
  GPU_HOUR: msg("unit.gpu_hour"), INSTANCE: msg("unit.instance"), RESERVATION: msg("unit.period"), SERVICE: msg("unit.service"),
  INPUT_TOKEN: msg("unit.input_token"), OUTPUT_TOKEN: msg("unit.output_token"), TOKEN: "Token", REQUEST: msg("unit.api_call"),
  IMAGE: msg("unit.image"), SECOND: msg("unit.second"),
};

export function quoteBreakdown(snapshot, id, escape) {
  const { currency, fee_items: items, tax_and_fees: fees, subtotal } = snapshot;
  const reference = id ? `<small>${msg("quote.version")} <code>${escape(id)}</code></small>` : "";
  if (!Array.isArray(items)) {
    return `<div class="fee-breakdown" data-legacy-quote>${reference}
      <p class="muted">${msg("quote.legacy")}${fees != null ? " · " + msg("quote.taxes", { fees: amount(fees, currency) }) : ""}</p></div>`;
  }
  const compact = value => String(value).replace(/(\.\d*?[1-9])0+$/, "$1").replace(/\.0+$/, "");
  return `<div class="fee-breakdown" data-fee-snapshot>
    <strong>${msg("supplier_ui.breakdown")}</strong>${reference}
    <div>${escape(snapshot.name)}
      <small>${amount(compact(snapshot.unit_price), currency)} × ${decimal(compact(snapshot.quantity))} ${escape(usageUnits[snapshot.unit] ?? snapshot.unit)}</small>
    </div>
    <div class="row between"><span>${msg("quote.subtotal")}</span><strong>${amount(subtotal, currency)}</strong></div>
    ${items.length ? `<ul>${items.map((item) => `<li>
      <div><strong>${escape(item.name)}</strong><small>${escape(item.purpose)}</small></div>
      <span>${amount(item.amount, currency)}</span></li>`).join("")}</ul>` : `<small>${msg("quote.no_fees")}</small>`}
    <div class="row between"><span>${msg("quote.fee_sum")}</span><strong>${amount(fees, currency)}</strong></div>
  </div>`;
}
const reviewReasons = {
  TIMEOUT: msg("usage.timeout"), INVALID_RESPONSE: msg("usage.invalid_response"), UPSTREAM_ERROR: msg("usage.request_failed"), INTERRUPTED: msg("usage.interrupted"),
  CLIENT_DISCONNECT: msg("usage.disconnect"),
};
const settledUsage = (entry) => entry?.status === "RECORDED" || entry?.status === "NO_CHARGE";

function generatedPng(image) {
  const maxBytes = 4 * 1024 * 1024;
  if (image?.content_type !== "image/png" || typeof image.b64_json !== "string" ||
      image.b64_json.length > 4 * Math.ceil(maxBytes / 3)) {
    throw new Error(msg("usage.image_error"));
  }
  const bytes = Uint8Array.from(atob(image.b64_json), (character) => character.charCodeAt(0));
  if (bytes.length < 33 || bytes.length > maxBytes ||
      ![137, 80, 78, 71, 13, 10, 26, 10].every((value, index) => bytes[index] === value)) {
    throw new Error(msg("usage.image_error"));
  }
  const header = new DataView(bytes.buffer);
  const width = header.getUint32(16), height = header.getUint32(20);
  if (header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452 ||
      !width || !height || width > 2048 || height > 2048) {
    throw new Error(msg("usage.image_error"));
  }
  return new Blob([bytes], { type: "image/png" });
}

function downloadGeneratedPng(blob) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "aix-generated.png";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function readModelStream(response, append) {
  const usageId = response.headers.get("X-AIX-Usage-ID");
  const interrupted = () => Object.assign(new Error(msg("usage.no_terminal")), { usageId });
  if (response.headers.get("content-type")?.split(";")[0] !== "text/event-stream" || !response.body || !usageId) {
    throw interrupted();
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw interrupted();
      pending += decoder.decode(value, { stream: true });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(pending))) {
        const lines = pending.slice(0, boundary.index).split(/\r?\n/);
        pending = pending.slice(boundary.index + boundary[0].length);
        const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        if (!["delta", "done", "review"].includes(event)) continue;
        const data = JSON.parse(lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n"));
        if (event === "delta") {
          if (typeof data?.content !== "string") throw interrupted();
          append(data.content);
        } else {
          if (data?.usage?.id !== usageId || data.usage.status !== (event === "done" ? "RECORDED" : "REVIEW_REQUIRED")) {
            throw interrupted();
          }
          return { event, usage: data.usage };
        }
      }
    }
  } catch {
    throw interrupted();
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export function usageRows(usage, escape, operator = false) {
  if (!usage.length) return `<li class="muted">${msg("usage.empty")}</li>`;
  return usage.map(entry => {
    const unit = usageUnits[entry.unit] ?? entry.unit;
    const profile = entry.gateway_profile;
    // Drop display-only trailing zeroes without converting a decimal amount to a float.
    const charge = value => amount(String(value).replace(/(\.\d{2,}?)0+$/, "$1"), entry.currency);
    const fields = [];
    const add = (label, value) => {
      if (value != null && value !== "") fields.push(pair(label, value, escape));
    };
    const input = entry.input_tokens;
    const output = entry.output_tokens;
    if (input != null) add(msg("unit.input_token"), decimal(input));
    if (output != null) add(msg("unit.output_token"), decimal(output));
    if (entry.unit === "IMAGE" && entry.units != null) add(msg("usage.field.images"), decimal(entry.units));
    if (profile?.unit_price != null) add(msg("usage.field.price"), `${charge(profile.unit_price)} / ${unit}`);
    add(msg("usage.field.model"), profile?.upstream_model ?? entry.provider_model);
    add(msg("usage.field.version"), profile?.model_version);
    add(msg("usage.field.provider"), profile?.provider_id);
    add(msg("usage.field.region"), profile?.processing_region);
    add(msg("usage.field.rate"), profile?.rate_version);
    if (entry.streamed) {
      if (entry.upstream_headers_ms != null) add(msg("usage.field.headers"), `${decimal(entry.upstream_headers_ms)} ms`);
      if (entry.first_content_ms != null) add(msg("usage.field.first"), `${decimal(entry.first_content_ms)} ms`);
      if (entry.elapsed_ms != null) add(msg("usage.field.elapsed"), `${decimal(entry.elapsed_ms)} ms`);
    }
    if (operator && entry.provider_cost != null) add(msg("usage.field.cost"), amount(entry.provider_cost, entry.provider_currency));
    if (operator && entry.unit === "IMAGE" && entry.provider_rate_per_image != null) {
      add(msg("usage.field.per_image"), amount(entry.provider_rate_per_image, entry.provider_currency));
    }
    if (operator && entry.unit !== "IMAGE") {
      if (entry.provider_input_rate != null) add(msg("usage.field.input_rate"), amount(entry.provider_input_rate, entry.provider_currency));
      if (entry.provider_output_rate != null) add(msg("usage.field.output_rate"), amount(entry.provider_output_rate, entry.provider_currency));
    }
    const ids = (entry.id ? pair(msg("usage.field.id"), entry.id, escape) : "") +
      (entry.provider_request_id ? pair(msg("usage.field.response"), entry.provider_request_id, escape) : "");
    return `<li class="usage-entry">
      <div class="usage-meta">
        <strong data-state="${escape(entry.status)}">${escape(usageLabels[entry.status] ?? entry.status)}</strong>
        ${entry.streamed ? `<span>${msg("usage.streaming")}</span>` : ""}
        <time datetime="${escape(entry.created_at)}">${date(entry.created_at)}</time>
      </div>
      ${entry.review_reason ? `<p class="muted">${escape(reviewReasons[entry.review_reason] ?? entry.review_reason)}</p>` : ""}
      ${entry.billable_units != null || entry.amount != null ? `<dl class="usage-totals">
        ${entry.billable_units != null ? `<div><dt>${msg("usage.field.billable")}</dt>
          <dd>${decimal(entry.billable_units)} ${escape(unit)}</dd></div>` : ""}
        ${entry.amount != null ? `<div><dt>${msg("usage.field.amount")}</dt>
          <dd>${charge(entry.amount)}</dd></div>` : ""}
      </dl>` : ""}
      ${fields.length ? `<dl class="field-list">${fields.join("")}</dl>` : ""}
      ${ids ? `<dl class="usage-ids">${ids}</dl>` : ""}
    </li>`;
  }).join("");
}

async function mountOrder(ctx, order) {
  const ref = msg("order.reference", { id: short(order.id) });
  const money = amount(order.amount, order.currency);
  const mount = async (artwork, options) => {
    const stage = await ctx.mount(artwork, { ...options, back: "#orders", backLabel: msg("order.back") });
    stage.svg.getElementById("Header").querySelector("path")?.remove();
    return stage;
  };
  const fitAmount = (label, space) => {
    const width = label.getComputedTextLength();
    if (width > space) label.setAttribute("font-size", Math.floor(label.getAttribute("font-size") * space / width));
  };
  if (order.state === "CONTRACT_PENDING") {
    const stage = await mount(art.contract, { title: msg("order.contract_title"), top: 215, crop: 60,
      remove: ["Status_Bar", "Protection_Terms", "Release_Schedule", "Contract_Document", "Acknowledgement", "CTA_Sign_Continue"] });
    texts(stage.svg, "Header", [msg("order.contract_title"), msg("order.contract_step")]);
    texts(stage.svg, "Order_Summary", [ref, orderStatus(order), "", money]);
    fitAmount(stage.svg.getElementById("Order_Summary").querySelector('text[y="178"]'), 210);
    return stage;
  }
  if (order.state === "PAYMENT_PENDING") {
    const stage = await mount(art.payment, { title: msg("order.payment_title"), top: 284, crop: 60,
      remove: ["Status_Bar", "Partner_Notice", "Payment_Methods", "Coverage", "CTA_Authorize_Payment"] });
    texts(stage.svg, "Header", [msg("order.verification_title"), msg("order.payment_step")]);
    texts(stage.svg, "Amount_Summary", [ctx.role === "supplier" ? msg("billing.total") : msg("order.due"), money, msg("order.id"), short(order.id), msg("billing.payment_status"), orderStatus(order)]);
    fitAmount(stage.svg.getElementById("Amount_Summary").querySelector('text[y="190"]'), 306);
    return stage;
  }
  if (["DELIVERED", "ACCEPTED", "COMPLETED", "CANCELLED", "DISPUTED"].includes(order.state)) {
    const stage = await mount(art.acceptance, { title: msg("order.settlement_title"), top: 209,
      remove: ["Status_Bar", "Contract_Actual", "Evidence", "Settlement", "Decision_Options", "CTA_Accept_Settle"] });
    texts(stage.svg, "Header", [msg("order.settlement_title"), msg("order.acceptance_step")]);
    texts(stage.svg, "Acceptance_Window", [msg("monitor.current"), orderStatus(order), short(order.id)]);
    return stage;
  }
  const stage = await mount(art.fulfillment, { title: msg("order.fulfillment_title"), top: 310,
    remove: ["Status_Bar", "Milestones", "Delivery_Intelligence", "CTA_Review_Acceptance"] });
  texts(stage.svg, "Header", [msg("order.fulfillment_title"), msg("order.fulfillment_step")]);
  texts(stage.svg, "Running_Order", [ref, "", orderStatus(order), "", msg("billing.total"), money, "", ""]);
  const card = stage.svg.getElementById("Running_Order");
  fitAmount(card.querySelector('text[x="43"][y="250"]'), 285);
  for (const element of card?.querySelectorAll('circle, rect[y="117"], rect[y="266"]') ?? []) element.remove();
  return stage;
}

async function maybe(ctx, path) {
  try {
    return await ctx.api(path);
  } catch (e) {
    if (e.status !== 404) throw e;
    return null;
  }
}

async function renderOrder(ctx, id) {
  const orderPath = `/orders/${encodeURIComponent(id)}`;
  const computePath = `/compute/orders/${encodeURIComponent(id)}`;
  const order = await ctx.api(ctx.scoped(orderPath));
  if (!currentOrder(ctx, order)) throw Object.assign(new Error(msg("order.denied")), { status: 404 });
  const { panel } = await mountOrder(ctx, order);
  const { escape } = ctx;
  const operator = ctx.role === "operator";
  const buyer = ctx.role === "buyer" && ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.role === "supplier" && ctx.organizationId === order.supplier_organization_id;
  const finance = ctx.role === "finance" && ctx.organizationId === order.buyer_organization_id;
  const compute = order.market === "COMPUTE";
  const scheduledCompute = compute && Boolean(order.snapshot.compute_schedule || order.compute_reservation);
  const capacityReview = order.compute_capacity_review;
  const tokenOrder = order.market === "TOKEN_API";
  const modelSpec = order.snapshot.specification ?? {};
  const imageOrder = tokenOrder && modelSpec.api_type === "IMAGE" && order.snapshot.unit === "IMAGE";
  const contract = order.contract;
  const contractConfirmed = contract && contract.buyer_confirmed_at && contract.supplier_confirmed_at;
  const pendingParty = !contract || contractConfirmed ? null : contract.buyer_confirmed_at ? msg("contract.parties.supplier")
    : contract.supplier_confirmed_at ? msg("contract.parties.buyer") : msg("contract.parties.both");
  const canConfirm = contract && ((buyer && !contract.buyer_confirmed_at) || (supplier && !contract.supplier_confirmed_at));
  const usagePath = operator ? "/admin/token/usage" : "/usage/records";
  const usePath = ctx.scoped(usagePath, { order_id: order.id, limit: 200 });
  const mayReadPayment = operator || buyer || finance;
  const [files, timeline, reservation, provision, receipts, usage] = await Promise.all([
    ctx.api(ctx.scoped(`${orderPath}/attachments`, { limit: 100 })),
    ctx.api(ctx.scoped(`${orderPath}/timeline`, { limit: 100 })),
    compute && order.compute_reservation ? maybe(ctx, `${computePath}/reservation`) : null,
    compute && !["CONTRACT_PENDING", "PAYMENT_PENDING", "PAID"].includes(order.state)
      ? maybe(ctx, `${computePath}/provisioning`) : null,
    mayReadPayment ? ctx.api(ctx.scoped(`${orderPath}/payment-receipts`, { limit: 50 })) : [],
    tokenOrder ? ctx.api(usePath) : [],
  ]);
  const attachments = files.filter(({kind}) => operator || (kind !== "BANK_CREDIT" &&
    (mayReadPayment || !["PAYMENT", "REFUND"].includes(kind))));
  const activeReceipt = receipts.find((receipt) => receipt.state === "PENDING");
  // Suppliers can read the statement but not the buyer's payment receipts.
  const awaitingCredit = Boolean(activeReceipt) || order.statement.payment_status === "PENDING_VERIFICATION";
  const imageBillDetails = (bill) => pair(msg("order.image_count"), msg("fleet.count", { count: bill.billed_images }), escape) +
    pair(msg("order.image_charges"), amount(bill.image_usage_amount, bill.currency), escape);
  const refreshImageBill = async () => {
    const details = panel.querySelector("[data-image-statement]");
    if (!details) return;
    const fresh = await ctx.api(ctx.scoped(orderPath)).catch(() => null);
    if (ctx.current() && fresh?.statement?.billed_images != null) markup(details, imageBillDetails(fresh.statement));
  };
  const updateUsage = (entry) => {
    const index = usage.findIndex((item) => item.id === entry.id);
    if (index === -1) usage.push(entry);
    else usage[index] = entry;
    markup(panel.querySelector("[data-model-usage]"), usageRows(usage, escape, operator));
    updateGuide();
  };
  const approvedRefund = order.refunds.some((refund) => refund.state === "APPROVED");
  const pendingRefund = approvedRefund || order.refunds.some((refund) => refund.state === "REQUESTED");
  const active = ["PAID", "FULFILLING", "DELIVERED", "ACCEPTED"].includes(order.state);
  const missingCredit = active && !order.payment?.bank_credited_at;
  const unsettledUsage = usage.some((entry) => ["REVIEW_REQUIRED", "PENDING"].includes(entry.status));
  const rejectedReceipt = receipts.find((receipt) => receipt.state === "REJECTED");
  const reservationExpired = reservation?.status === "EXPIRED";
  const paymentInstructions = mayReadPayment && contractConfirmed && !capacityReview && (!scheduledCompute ||
    (reservation && !["EXPIRED", "RELEASED"].includes(reservation.status))) ? contract.payment_instructions : null;
  const contractFile = contract && attachments.find((attachment) => attachment.reference === contract.evidence_ref);
  const actionHandlers = [];
  const form = (fields, label, handler, variant = "primary") => {
    const index = actionHandlers.push(handler) - 1;
    return `<form class="stack" data-order-action="${index}">${fields}<button type="submit" class="${variant}">${label}</button></form>`;
  };
  const post = (path, body, options = {}) => ctx.api(path, { method: "POST", body, ...options });
  const change = (path, body, message) => async (fields, el) => {
    const value = typeof body === "function" ? await body(fields, el) : body;
    await post(path, value);
    ctx.notify(message);
    return ctx.refresh();
  };
  const staged = new WeakMap();
  const upload = async (fields, el, kind) => {
    if (!fields.file?.size) throw new Error(msg("workspace.file_required"));
    const saved = staged.get(el);
    if (saved?.file === fields.file) return saved.attachment;
    const attachment = await ctx.upload(`${orderPath}/attachments`, fields.file, kind);
    staged.set(el, { file: fields.file, attachment });
    return attachment;
  };
  const downloadButtons = [];
  const download = (path, name, label) => {
    const index = downloadButtons.push(() => ctx.download(path, name)) - 1;
    return `<button type="button" class="secondary" data-order-download="${index}">${escape(label)}</button>`;
  };
  const downloadAttachment = (attachment, label) => download(ctx.scoped(`${orderPath}/attachments/${encodeURIComponent(attachment.id)}`), attachment.filename, label);

  let actions = "";
  if (order.state === "CONTRACT_PENDING") {
    if (!contract && operator) {
      actions = `<p class="muted">${msg("contract.archive_hint")}</p>`;
      actions += form(input("version", msg("contract.version"), "required maxlength=160") + textarea("payment_instructions", msg("contract.instructions")) + fileField(msg("contract.file")),
        msg("contract.archive"), change(`${orderPath}/contract`, async (fields, el) => {
          const attachment = await upload(fields, el, "CONTRACT");
          return { version: fields.version, payment_instructions: fields.payment_instructions,
            evidence_ref: attachment.reference, sha256: attachment.sha256 };
        }, msg("contract.archived")));
    } else if (!contract) {
      actions = `<p class="muted">${msg("contract.waiting")}</p>`;
    } else {
      actions = `<dl>${pair(msg("contract.buyer"), confirmation(contract.buyer_confirmed_at), escape)}
        ${pair(msg("contract.supplier"), confirmation(contract.supplier_confirmed_at), escape)}</dl>
        <p class="muted">${msg("contract.receipt_hint", { pending: pendingParty ? msg("contract.waiting_for", { parties: pendingParty }) : "" })}</p>`;
      if (canConfirm) {
        actions += form("", msg("contract.confirm"),
          change(`${orderPath}/contract/confirm`, { organization_id: ctx.organizationId }, msg("contract.confirmed")));
      }
    }
  }
  if (reservationExpired && ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(order.state)) {
    actions += `<p class="notice">${msg("payment.expired", { note: contractConfirmed ? msg("payment.paid_hint") : msg("payment.check_window") })}</p>`;
    if (operator) actions += form("", msg("payment.update"), change(`${computePath}/reservation`, undefined, msg("payment.updated")));
  }
  if (order.state === "PAYMENT_PENDING") {
    if (rejectedReceipt && !awaitingCredit) {
      actions += `<p class="muted">${msg("payment.returned", { reason: rejectedReceipt.review_note })}</p>`;
    }
    if (activeReceipt && operator) {
      const reviewPath = `${orderPath}/payment-receipts/${encodeURIComponent(activeReceipt.id)}/review`;
      const attachment = attachments.find((item) => item.id === activeReceipt.attachment_id);
      actions += `<p>${msg("payment.awaiting", { payment: creditText(activeReceipt) })}</p>${attachment ? downloadAttachment(attachment, msg("payment.download")) : ""}`;
      actions += `<p class="muted">${msg("payment.check_hint")}</p>`;
      actions += form(input("channel", msg("payment.method"), "required maxlength=160") + input("external_reference", msg("payment.reference"), "required maxlength=160") +
        input("amount", msg("payment.credit_amount"), amountAttrs) + currencyField(msg("payment.credit_currency")) + input("credited_at", msg("payment.credited_at"), timeAttrs) +
        fileField(msg("attachment.deposit")) + textarea("note", msg("payment.notes")), reservationExpired ? msg("payment.verify") : msg("payment.confirm"),
        change(reviewPath, async (fields, el) => {
          const creditedAt = new Date(fields.credited_at).toISOString();
          const proof = await upload(fields, el, "BANK_CREDIT");
          return { decision: "APPROVE", note: fields.note, bank_credit: { channel: fields.channel,
            external_reference: fields.external_reference, amount: fields.amount.trim(), currency: fields.currency,
            credited_at: creditedAt, evidence_ref: proof.reference } };
        }, msg("event.payment_verified")));
      actions += form(textarea("note", msg("payment.return_reason")), msg("payment.return"), change(reviewPath,
        (fields) => ({ decision: "REJECT", note: fields.note }), msg("payment.returned_status")), "secondary");
    } else if (awaitingCredit) {
      actions += `<p class="muted">${reservationExpired ? msg("payment.capacity_submitted") : msg("payment.submitted")}</p>`;
    } else if ((buyer || finance) && contractConfirmed && (paymentInstructions || scheduledCompute)) {
      actions += paymentInstructions ? `<p>${msg("payment.instructions")}</p>
        <dl>${pair(msg("payment.due"), amount(order.amount, order.currency), escape)}
        ${pair(msg("contract.instructions"), paymentInstructions, escape)}</dl>` :
        `<p class="muted">${msg("payment.closed")}</p>`;
      actions += form(input("channel", msg("payment.channel"), "required maxlength=160") + input("external_reference", msg("payment.transaction_id"), "required maxlength=160") + fileField(msg("attachment.receipt")),
        paymentInstructions ? msg("payment.submit") : msg("payment.submit_paid"), change(`${orderPath}/payment-receipts`, async (fields, el) => ({
          channel: fields.channel, external_reference: fields.external_reference, amount: order.amount,
          currency: order.currency, evidence_ref: (await upload(fields, el, "PAYMENT")).reference,
        }), msg("payment.submitted")));
    } else if (!reservationExpired) {
      if (buyer || finance) {
        actions += `<p class="muted">${msg("payment.unavailable")}</p>`;
      } else {
        actions += `<p class="muted">${msg("payment.pending")}</p>`;
      }
    }
  }
  const canProceed = !missingCredit && !capacityReview && !approvedRefund;
  if (order.state === "PAID" && canProceed) {
    actions = operator ? form("", msg("ops.start"), change(`${orderPath}/start-fulfillment`, undefined, msg("event.fulfillment_started")))
      : `<p class="muted">${msg("payment.verified")}</p>`;
  }
  if (order.state === "FULFILLING" && canProceed) {
    if (compute && !provision && operator && (!reservation || reservation.status === "CONFIRMED")) {
      let schedule = "";
      if (!reservation) {
        const resources = await ctx.api(`/compute/resources?product_id=${encodeURIComponent(order.snapshot.product_id)}`);
        schedule = `<label>${msg("provisioning.verified")}<select name="resource_id" required><option value="">${msg("common.select")}</option>${resources
          .filter((item) => item.verified_at && Date.parse(item.rights_valid_until) > Date.now())
          .map((item) => `<option value="${escape(item.id)}">${escape(item.gpu_model)} · ${short(item.id)}</option>`).join("")}</select></label>` +
          input("starts_at", msg("provisioning.start"), timeAttrs) + input("ends_at", msg("provisioning.end"), timeAttrs);
      }
      actions = form(schedule + input("instance_reference", msg("provisioning.instance"), "required maxlength=200") + input("opened_at", msg("provisioning.opened"), timeAttrs) +
        input("delivery_owner", msg("provisioning.lead"), "required maxlength=200") + fileField(msg("provisioning.proof")),
        msg("provisioning.submit"), change(`${computePath}/provisioning`, async (fields, el) => {
          const openedAt = new Date(fields.opened_at).toISOString();
          const proof = await upload(fields, el, "DELIVERY");
          return { resource_id: reservation?.resource_id ?? fields.resource_id,
            starts_at: reservation?.starts_at ?? new Date(fields.starts_at).toISOString(),
            ends_at: reservation?.ends_at ?? new Date(fields.ends_at).toISOString(),
            opened_at: openedAt, instance_reference: fields.instance_reference,
            delivery_owner: fields.delivery_owner, opening_attachment_id: proof.id };
        }, msg("provisioning.recorded")));
    }
    if (imageOrder && buyer && !ctx.mobile) {
      actions += form(textarea("prompt", msg("image.prompt"), "required maxlength=2000") +
        `<p class="muted">${msg("image.hint")}</p>` +
        '<p data-image-status role="status" class="muted" hidden></p>' +
        `<figure data-image-preview class="stack" hidden><figcaption>${msg("image.latest")}</figcaption>` +
        `<canvas role="img" aria-label="${msg("image.generated")}" hidden></canvas>` +
        `<button type="button" class="secondary" data-image-download>${msg("image.download")}</button></figure>`, msg("image.generate"),
      async ({ prompt }, el) => {
        const previous = ctx.modelAttempts.get(order.id);
        if (previous && previous.prompt !== prompt &&
            !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
          throw new Error(msg("image.last_pending"));
        }
        const attempt = previous?.prompt === prompt ? previous : { prompt, key: crypto.randomUUID() };
        ctx.modelAttempts.set(order.id, attempt);
        const status = el.querySelector("[data-image-status]");
        const showStatus = (message) => {
          setText(status, message);
          status.hidden = !message;
        };
        const finish = () => {
          if (ctx.modelAttempts.get(order.id) !== attempt) return;
          ctx.modelAttempts.delete(order.id);
          if (el.elements.prompt.value === prompt) el.elements.prompt.value = "";
        };
        ctx.notify("");
        showStatus(msg("image.working"));
        let result;
        try {
          result = await post(`/model-gateway/${encodeURIComponent(modelSpec.model)}/images/generations`,
            { order_id: order.id, prompt }, {
              headers: { "Idempotency-Key": attempt.key }, signal: ctx.viewSignal,
            });
          if (!ctx.current()) return;
          if (result?.usage?.order_id !== order.id || result.usage.idempotency_key !== attempt.key
              || result.usage.unit !== "IMAGE" || result.usage.status !== "RECORDED") {
            throw new Error(msg("image.unverified"));
          }
        } catch (error) {
          if (!ctx.current()) return;
          if (error.usageId) {
            const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
            const records = await ctx.api(recordPath).catch(() => []);
            if (!ctx.current()) return;
            const original = records.find((entry) => entry.idempotency_key === attempt.key);
            if (original) {
              updateUsage(original);
              if (settledUsage(original)) {
                showStatus(original.status === "RECORDED"
                  ? msg("image.replay")
                  : msg("image.no_charge"));
                finish();
                if (original.status === "RECORDED") await refreshImageBill();
                return;
              }
            }
          }
          showStatus("");
          if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt &&
              ctx.modelAttempts.get(order.id) === attempt) ctx.modelAttempts.delete(order.id);
          if (!error.status) throw new Error(msg("image.pending"));
          throw error;
        }
        updateUsage(result.usage);
        finish();
        const billRefresh = refreshImageBill();
        const preview = el.querySelector("[data-image-preview]");
        const canvas = preview.querySelector("canvas");
        let png;
        try {
          png = generatedPng(result.image);
        } catch {
          showStatus(msg("image.display_error"));
          return billRefresh;
        }
        preview.querySelector("[data-image-download]").onclick = () => downloadGeneratedPng(png);
        preview.hidden = false;
        canvas.hidden = true;
        showStatus(msg("image.done"));
        try {
          const bitmap = await createImageBitmap(png);
          try {
            if (!ctx.current()) return;
            canvas.width = bitmap.width;
            canvas.height = bitmap.height;
            canvas.getContext("2d").drawImage(bitmap, 0, 0);
            canvas.hidden = false;
          } finally {
            bitmap.close();
          }
        } catch {
          if (ctx.current()) showStatus(msg("image.download_hint"));
        }
        await billRefresh;
      });
    }
    if (tokenOrder && buyer && modelSpec.api_type !== "IMAGE") {
      const streamControls = `<label class="row" data-model-mode><input type="checkbox" name="stream">${msg("model.stream")}</label>
        <button type="button" class="secondary" data-model-stop hidden>${msg("model.stop")}</button>`;
      actions += form(textarea("prompt", msg("model.prompt"), "required maxlength=8000") + streamControls +
        '<p data-model-status role="status" class="muted" hidden></p><p data-model-output aria-live="polite"></p>', msg("model.run"),
        async (fields, el) => {
          const previous = ctx.modelAttempts.get(order.id);
          if (previous && previous.prompt !== fields.prompt
              && !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
            throw new Error(msg("model.prior_pending"));
          }
          const attempt = previous?.prompt === fields.prompt ? previous : {
            prompt: fields.prompt, key: crypto.randomUUID(), streamed: fields.stream === "on",
          };
          ctx.modelAttempts.set(order.id, attempt);
          if (el.elements.stream) el.elements.stream.checked = Boolean(attempt.streamed);
          const output = el.querySelector("[data-model-output]");
          const status = el.querySelector("[data-model-status]");
          const stop = el.querySelector("[data-model-stop]");
          const controller = attempt.streamed ? new AbortController() : null;
          const stopReceiving = () => controller.abort();
          const showStatus = (message) => {
            setText(status, message);
            status.hidden = !message;
          };
          showStatus("");
          const finish = () => {
            if (ctx.modelAttempts.get(order.id) !== attempt) return;
            ctx.modelAttempts.delete(order.id);
            if (el.elements.prompt.value === fields.prompt) el.elements.prompt.value = "";
          };
          try {
            const path = `/model-gateway/${encodeURIComponent(modelSpec.model)}/chat/completions`;
            const body = { order_id: order.id, messages: [{ role: "user", content: fields.prompt }], max_output_tokens: 128 };
            const headers = { "Idempotency-Key": attempt.key };
            if (controller) {
              output.textContent = "";
              output.setAttribute("aria-busy", "true");
              ctx.notify("");
              showStatus(msg("model.streaming"));
              stop.hidden = false;
              stop.onclick = stopReceiving;
              ctx.viewSignal.addEventListener("abort", stopReceiving, { once: true });
              const response = await post(path, { ...body, stream: true }, {
                stream: true, headers: { ...headers, Accept: "text/event-stream" },
                signal: controller.signal,
              });
              const terminal = await readModelStream(response, (content) => { if (ctx.current()) output.append(content); });
              if (!ctx.current()) return;
              updateUsage(terminal.usage);
              if (terminal.event === "review") {
                showStatus(msg("model.review", { reason: reviewReasons[terminal.usage.review_reason] ?? msg("model.incomplete") }));
                return;
              }
              showStatus(msg("model.done"));
            } else {
              const result = await post(path, body, { headers, signal: ctx.viewSignal });
              if (!ctx.current()) return;
              output.textContent = result.output.content;
              updateUsage(result.usage);
            }
            finish();
            if (!controller) ctx.notify(msg("model.recorded"));
          } catch (error) {
            if (!ctx.current()) return;
            let original;
            if (error.usageId || controller?.signal.aborted) {
              const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
              const records = await ctx.api(recordPath, { signal: ctx.viewSignal }).catch(() => []);
              if (!ctx.current()) return;
              original = records.find((entry) => entry.idempotency_key === attempt.key);
              if (original) updateUsage(original);
              if (settledUsage(original)) {
                showStatus(msg("model.original", { id: original.id, status: usageLabels[original.status] }));
                finish();
                return;
              }
            }
            if (controller?.signal.aborted) {
              showStatus(original?.status === "REVIEW_REQUIRED" ? msg("model.disconnected")
                : msg("model.stopped"));
              return;
            }
            showStatus(controller && original?.status === "REVIEW_REQUIRED" ? msg("model.pending") : "");
            if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt
                && ctx.modelAttempts.get(order.id) === attempt) {
              ctx.modelAttempts.delete(order.id);
            }
            if (!error.status) throw new Error(controller
              ? msg("model.no_terminal")
              : msg("model.no_result"));
            throw error;
          } finally {
            output.removeAttribute("aria-busy");
            if (controller) {
              ctx.viewSignal.removeEventListener("abort", stopReceiving);
              stop.hidden = true;
              stop.onclick = null;
            }
          }
        });
    }
    if ((supplier || operator) && (compute ? provision : !unsettledUsage && usage.some((event) => event.status === "RECORDED"))) {
      actions += form(textarea("summary", msg("delivery.notes")) + fileField(msg("delivery.optional"), false) + input("evidence_ref", msg("delivery.reference"), "maxlength=500"),
        msg("delivery.submit"), change(`${orderPath}/delivery-evidences`, async (fields, el) => {
          const evidence = fields.file?.size ? (await upload(fields, el, "DELIVERY")).reference : fields.evidence_ref.trim();
          if (!evidence) throw new Error(msg("delivery.required"));
          return { summary: fields.summary, evidence_ref: evidence };
        }, msg("delivery.submitted")));
    }
    if (!actions && compute) {
      actions = provision ? `<p class="muted">${msg("delivery.provisioned")}</p>`
        : `<p class="muted">${msg("delivery.waiting")}</p>`;
    } else if (!actions && tokenOrder && unsettledUsage) {
      actions = `<p class="muted">${msg("delivery.usage")}</p>`;
    } else if (imageOrder && buyer && ctx.mobile) {
      actions = `<p>${msg("delivery.desktop_image")}</p>` +
        `<div class="actions"><a class="primary" href="/" target="_blank" rel="noopener noreferrer">${msg("delivery.desktop_link")}</a></div>`;
    } else if (!actions && tokenOrder) {
      actions = `<p class="muted">${imageOrder ? msg("delivery.await_image") : msg("delivery.await_model")}</p>`;
    }
  }
  if (capacityReview && ["PAID", "FULFILLING"].includes(order.state)) {
    actions = `<p class="notice">${msg("delivery.review_capacity", { reason: capacityReviewReasons[capacityReview] ?? msg("delivery.check_period") })}</p>`;
    if (operator && !approvedRefund) actions += form("", msg("delivery.recheck"),
      change(`${computePath}/reservation`, undefined, msg("delivery.reconfirmed")));
  }
  if (order.state === "DELIVERED" && canProceed) {
    actions = buyer ? form(textarea("note", msg("delivery.notes_accept"), "maxlength=3000"), msg("delivery.accept"), change(`${orderPath}/acceptance`,
      (fields) => fields.note.trim() ? { note: fields.note } : {}, msg("delivery.accepted")))
      : `<p class="muted">${msg("delivery.waiting_buyer")}</p>`;
  }
  if (order.state === "ACCEPTED" && canProceed && !pendingRefund) {
    actions = operator ? form("", msg("ops.complete"), change(`${orderPath}/complete`, undefined, msg("event.completed")))
      : `<p class="muted">${msg("delivery.ready")}</p>`;
  }
  if (buyer && order.state === "COMPLETED") {
    const schedule = order.snapshot.compute_schedule;
    if (ctx.purchaseBlocked) {
      actions = `<button type="button" class="secondary" data-blocked-renewal>${msg("renewal.reorder")}</button>`;
    } else if (compute && !schedule) {
      actions = `<p class="muted">${msg("error.schedule_missing")}</p>`;
      if (order.snapshot.product_id) actions +=
        `<a href="#product/${encodeURIComponent(order.snapshot.product_id)}">${msg("renewal.original_product")}</a>`;
    } else {
      const specs = compute ? msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })
        : msg("order.reorder_quantity", { quantity: decimal(order.snapshot.quantity), unit: usageUnits[order.snapshot.unit] ?? order.snapshot.unit });
      const timeZone = compute ? Intl.DateTimeFormat().resolvedOptions().timeZone : "";
      const windowFields = compute
        ? `<p>${msg("renewal.original_period", { start: date(schedule.starts_at), end: date(schedule.ends_at) })}</p>
          <p class="muted" data-time-zone>${msg("renewal.time_zone", { zone: timeZone })}</p>
          ${input("starts_at", msg("renewal.start"), timeAttrs)}<p data-renewal-window class="muted" role="status"></p>`
        : "";
      actions = `<p>${msg("renewal.new_rfq", { specs })}</p>` +
        form(windowFields, msg("renewal.reorder"), async (fields) => {
          const body = { organization_id: ctx.organizationId };
          if (compute) body.starts_at = new Date(fields.starts_at).toISOString();
          let rfq;
          try {
            rfq = await post(`${orderPath}/reorder`, body);
          } catch (error) {
            if (![403, 404, 409, 503].includes(error.status)) throw error;
            ctx.showPurchaseIssue(errorText(error), msg("renewal.unavailable"));
            return;
          }
          ctx.notify(msg("renewal.sent"));
          return ctx.route(`rfqs/${encodeURIComponent(rfq.id)}`);
        });
    }
  }

  if (approvedRefund && active) {
    actions += `<p class="notice">${msg("refund.hold")}</p>`;
  }
  const afterSale = [];
  if (buyer && active) {
    afterSale.push(form(textarea("reason", msg("dispute.reason")) + `<p class="muted">${msg("dispute.hint")}</p>`, msg("dispute.open"),
      change(`${orderPath}/disputes`, (fields) => ({ reason: fields.reason }), msg("event.dispute_opened")), "secondary"));
  }
  if ((buyer || finance) && order.payment && order.state !== "CANCELLED" && !pendingRefund) {
    afterSale.push(form(input("amount", msg("refund.amount"), amountAttrs) + textarea("reason", msg("refund.reason")), msg("refund.request"),
      change(`${orderPath}/refund-requests`, (fields) => ({ amount: fields.amount.trim(), reason: fields.reason }), msg("event.refund_requested")), "secondary"));
  }
  for (const item of order.disputes) {
    const path = `${orderPath}/disputes/${encodeURIComponent(item.id)}`;
    afterSale.push(`<p>${msg("dispute.summary", { reason: item.reason, result: item.resolved_at ? ` · ${item.decision}` : ` ${msg("dispute.pending")}` })}</p>`);
    if (!item.resolved_at) {
      afterSale.push(form(textarea("summary", msg("dispute.notes")) + fileField(msg("attachment.dispute")), msg("dispute.add"),
        change(`${path}/evidences`, async (fields, el) => ({ summary: fields.summary,
          evidence_ref: (await upload(fields, el, "DISPUTE")).reference }), msg("dispute.added")), "secondary"));
      const canRedeliver = order.state === "DISPUTED" && !approvedRefund && !capacityReview &&
        !(tokenOrder && order.refunds.some((refund) => refund.state === "PROCESSED"));
      if (operator) afterSale.push(form(textarea("decision", msg("dispute.decision")) +
        (canRedeliver ? `<label><input type="checkbox" name="redeliver">${msg("dispute.redeliver")}</label>` : ""),
        msg("dispute.resolve"), change(`${path}/resolve`, (fields) => ({ decision: fields.decision, redeliver: fields.redeliver === "on" }), msg("event.dispute_resolved"))));
    }
  }
  for (const item of order.refunds) {
    const path = `${orderPath}/refund-requests/${encodeURIComponent(item.id)}`;
    const states = { REQUESTED: msg("refund.pending"), APPROVED: msg("payment.status.refund_approved"), REJECTED: msg("refund.rejected"), PROCESSED: msg("event.refund_paid") };
    afterSale.push(`<p>${msg("refund.summary", { amount: amount(item.amount, order.currency), state: states[item.state] ?? item.state, reason: item.reason, result: item.confirmed_at ? ` · ${date(item.confirmed_at)}` : "" })}</p>`);
    if (operator && item.state === "REQUESTED") {
      if (tokenOrder && unsettledUsage) afterSale.push(`<p class="notice">${msg("refund.usage")}</p>`);
      const disabled = tokenOrder && unsettledUsage ? " disabled" : "";
      afterSale.push(form(`<label>${msg("refund.decision")}<select name="decision" required><option value="">${msg("common.select")}</option><option value="APPROVE"${disabled}>${msg("refund.approve")}</option><option value="REJECT">${msg("refund.reject")}</option></select></label>` +
        textarea("note", msg("refund.notes")), msg("refund.review"), change(`${path}/review`, ({ decision, note }) => ({ decision, note }), msg("refund.recorded"))));
    } else if (operator && item.state === "APPROVED") {
      afterSale.push(form(input("external_reference", msg("refund.reference"), "required maxlength=160") +
        input("amount", msg("refund.amount_paid"), amountAttrs) + currencyField(msg("refund.currency")) + fileField(msg("refund.proof")),
        msg("refund.verify"), change(`${path}/confirm`, async (fields, el) => ({ external_reference: fields.external_reference.trim(),
          amount: fields.amount.trim(), currency: fields.currency, evidence_ref: (await upload(fields, el, "REFUND")).reference }), msg("refund.verified"))));
    }
    if (item.capacity_review === "PENDING") {
      afterSale.push(`<p class="notice">${msg("refund.manual_review")}</p>`);
      if (operator) afterSale.push(form(textarea("note", msg("refund.outcome")) + fileField(msg("refund.evidence")),
        msg("refund.confirm"), change(`${path}/capacity-review`, async (fields, el) => ({
          note: fields.note, evidence_ref: (await upload(fields, el, "DELIVERY")).reference,
        }), msg("refund.recorded_outcome")), "secondary"));
    } else if (item.capacity_review === "RESOLVED") {
      afterSale.push(`<p class="muted">${msg("refund.original_period")}</p>`);
    }
  }

  const reconcile = operator ? usage.filter((item) => item.status === "REVIEW_REQUIRED" ||
    (item.status === "PENDING" && Date.now() - Date.parse(item.created_at) > 120000)).map((item) => {
      const path = `/admin/token/usage/${encodeURIComponent(item.id)}/reconciliation`;
      const evidence = input("evidence_ref", msg("usage.evidence"), "required maxlength=500");
      const numberAttrs = 'type="number" min="0" step="1" required';
      const image = item.unit === "IMAGE";
      const billable = input("provider_request_id", msg("usage.request_id"), "required maxlength=500") +
        input("provider_model", msg("usage.provider_model"), "required maxlength=500") +
        (image ? `<p class="muted">${msg("usage.verify_image")}</p>` :
          input("prompt_tokens", msg("unit.input_token"), numberAttrs) + input("completion_tokens", msg("unit.output_token"), numberAttrs));
      return `<details><summary>${msg("usage.reconciliation", { id: short(item.id) })}</summary><div class="stack">
        ${form(evidence + billable, msg("usage.submit"), change(path, (fields) => ({
          outcome: "RECORDED", evidence_ref: fields.evidence_ref, provider_request_id: fields.provider_request_id,
          provider_model: fields.provider_model, usage: image ? { images: 1 } : {
            prompt_tokens: Number(fields.prompt_tokens), completion_tokens: Number(fields.completion_tokens),
          },
        }), msg("usage.saved")))}
        ${form(evidence, msg("usage.submit_no_charge"), change(path, (fields) => ({ outcome: "NO_CHARGE", evidence_ref: fields.evidence_ref }),
          msg("usage.confirmed_no_charge")), "secondary")}</div></details>`;
    }).join("") : "";

  const bill = order.statement;
  const details = [
    [msg("message.buyer"), buyerName(order.snapshot)],
    [msg("message.supplier"), order.snapshot.supplier_organization_name], [msg("order.created"), date(order.created_at)],
  ];
  if (tokenOrder) {
    details.push([msg("order.id"), order.id], [imageOrder ? msg("product.image_model") : msg("order.text_model"), modelSpec.model], [msg("product.version"), modelSpec.model_version],
      [msg("order.region"), order.snapshot.service_region], [msg("order.unit"), usageUnits[order.snapshot.unit] ?? order.snapshot.unit]);
  }
  if (compute) {
    details.push([msg("product.gpu_model"), modelSpec.gpu_model], [msg("product.physical_region"), modelSpec.physical_region],
      [msg("product.region"), order.snapshot.service_region]);
  }
  if (order.snapshot.terms) details.push([msg("order.terms"), order.snapshot.terms]);
  if (reservation) {
    details.push([msg("order.reservation_status"), reservationLabels[reservation.status]],
      [msg("order.reserved"), msg("order.schedule", { count: reservation.gpu_count, start: date(reservation.starts_at), end: date(reservation.ends_at) })]);
    if (["HELD", "EXPIRED"].includes(reservation.status)) details.push([msg("order.expires"), date(reservation.expires_at)]);
  }
  if (provision) details.push([msg("order.instance"), provision.instance_reference], [msg("order.provisioned"), date(provision.opened_at)], [msg("provisioning.lead"), provision.delivery_owner]);
  if (contract) {
    details.push([msg("contract.version"), contract.version]);
    if (order.state !== "CONTRACT_PENDING") details.push([msg("contract.buyer"), confirmation(contract.buyer_confirmed_at)], [msg("contract.supplier"), confirmation(contract.supplier_confirmed_at)]);
    if (paymentInstructions && (operator || ((buyer || finance) && (activeReceipt || order.payment)))) {
      details.push([msg("contract.instructions"), paymentInstructions]);
    }
  }
  if (order.payment) details.push([msg("order.verified_at"), date(order.payment.verified_at)], [msg("order.credited_at"), date(order.payment.bank_credited_at)]);
  const actionTitle = order.state === "PAYMENT_PENDING" ? mayReadPayment ? msg("order.receipts") : msg("order.payment_status") : msg("order.next");
  const nextStep = () => {
    const state = order.state;
    const issues = [];
    if (order.disputes.some((item) => !item.resolved_at)) issues.push(msg("order.guide.dispute"));
    if (approvedRefund) issues.push(msg("order.guide.approved_refund"));
    else if (pendingRefund) issues.push(msg("order.guide.pending_refund"));
    if (order.refunds.some((item) => item.capacity_review === "PENDING")) issues.push(msg("order.guide.capacity_refund"));
    if (issues.length) return [issues.join(""), "support"];
    if (state === "CANCELLED" || state === "COMPLETED") {
      return [bill.payment_status === "PARTIALLY_REFUNDED" ? msg("order.guide.partial") : msg("order.guide.closed"), "bill"];
    }
    if (reservationExpired && ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(state)) {
      return [msg("order.guide.expired"), "actions"];
    }
    if (state === "CONTRACT_PENDING") {
      if (!contract) return [msg("order.guide.archive"), operator ? "actions" : "history"];
      if (canConfirm) return [msg("order.guide.confirm"), "actions"];
      return [pendingParty ? msg("order.guide.pending_confirmation", { parties: pendingParty }) : msg("order.guide.confirmed"), "history"];
    }
    if (state === "PAYMENT_PENDING") {
      if (awaitingCredit) return [msg("order.guide.verification"), operator && activeReceipt ? "actions" : "history"];
      if (buyer || finance) {
        if (!paymentInstructions) return [msg("order.guide.closed_instructions"), "actions"];
        return [rejectedReceipt ? msg("order.guide.returned") : msg("order.guide.payment"), "actions"];
      }
      return [msg("order.guide.receipt"), "history"];
    }
    if (capacityReview && ["PAID", "FULFILLING"].includes(state)) return [msg("order.guide.capacity"), "actions"];
    if (missingCredit) return [msg("order.guide.missing_credit"), "bill"];
    if (state === "PAID") return [msg("order.guide.verified"), operator ? "actions" : "history"];
    if (state === "FULFILLING") {
      if (compute && !provision) return [msg("order.guide.provisioning"), operator ? "actions" : "history"];
      if (tokenOrder) {
        if (usage.some((item) => item.status === "REVIEW_REQUIRED")) return [msg("order.guide.usage"), "usage"];
        if (usage.some((item) => item.status === "PENDING")) return [msg("order.guide.running"), "usage"];
        if (!usage.some((item) => item.status === "RECORDED")) {
          if (buyer && ctx.mobile && imageOrder) return [msg("order.guide.desktop"), "actions"];
          return [imageOrder ? msg("order.guide.image") : msg("order.guide.model"), buyer ? "actions" : "usage"];
        }
      }
      return [msg("order.guide.delivery"), supplier || operator ? "actions" : "history"];
    }
    if (state === "DELIVERED") return [msg("order.guide.acceptance"), buyer ? "actions" : "history"];
    if (state === "ACCEPTED") return [msg("order.guide.completion"), operator ? "actions" : "history"];
    return [msg("order.guide.latest"), "history"];
  };

  markup(panel, `<div class="stack order-detail">
    <nav class="actions" aria-label="${msg("order.navigation")}">${ctx.role === "finance" ? "" :
      `<a href="#rfqs/${encodeURIComponent(order.rfq_id)}">${msg("order.related")}</a>`}
      ${supplier ? `<a class="secondary inspect-order" href="#monitor/${encodeURIComponent(order.id)}">${msg("monitor.inspect")}</a>` : ""}
      <button type="button" class="secondary" data-order-refresh>${msg("order.refresh")}</button></nav>
    <section class="record order-summary"><h1>${escape(order.snapshot.name)}</h1>
      <p class="order-total">${msg("billing.total")} <strong>${escape(amount(order.amount, order.currency))}</strong></p>
      <p>${sideNames[ctx.role] ? msg("order.role_summary", { role: sideNames[ctx.role], id: short(order.id), state: orderStatus(order) })
        : msg("order.summary", { id: short(order.id), detail: orderStatus(order) })}</p>
      ${order.snapshot.buyer_organization_name ? `<p data-procurement-subject>${msg("rfq.buyer", { name: buyerName(order.snapshot) })}</p>` : ""}
      ${contractFile ? downloadAttachment(contractFile, msg("order.download_contract")) : ""}</section>
    ${orderSteps(order)}
    <div class="order-guide"><p aria-live="polite"></p><button type="button" class="secondary"></button></div>
    ${actions ? `<section class="record stack"><h2 data-step="actions" tabindex="-1">${actionTitle}</h2>${actions}</section>` : ""}
    <section class="record"><h2>${msg("order.info")}</h2><dl>${details.map(([key, value]) => pair(key, value, escape)).join("")}</dl>
      ${quoteBreakdown(order.snapshot, order.quote_id, escape)}</section>
    <section class="record stack"><h2 data-step="bill" tabindex="-1">${supplier ? msg("nav.sales_billing") : msg("billing.statement")}</h2><dl>
      ${bill.buyer_title ? pair(msg("billing.buyer"), buyerName(order.snapshot) ?? bill.buyer_title, escape) : ""}
      ${pair(supplier ? msg("billing.total") : msg("billing.due"), amount(bill.amount, bill.currency), escape)}${pair(msg("resource.verified"), amount(bill.verified_paid, bill.currency), escape)}
      ${pair(msg("fleet.unverified"), amount(bill.pending_verification, bill.currency), escape)}
      ${pair(msg("payment.status.refunded"), amount(bill.verified_refunded, bill.currency), escape)}${pair(msg("billing.payment_status"), status(bill.payment_status), escape)}</dl>
      ${(!ctx.mobile || supplier) && bill.billed_images != null ? `<dl data-image-statement>${imageBillDetails(bill)}</dl>` : ""}
      ${download(ctx.scoped(`${orderPath}/statement.csv`), `aix-statement-${order.id}.csv`, msg("billing.download"))}</section>
    ${attachments.length ? `<section class="record stack"><h2>${msg("order.attachments")}</h2>${attachments.map((item) => `<div class="attachment-row">
      <div><strong>${escape(labelRef(item.kind))}</strong><span>${escape(item.filename)}</span></div>
      ${downloadAttachment(item, provision?.opening_attachment_id === item.id ? msg("order.download_proof") : msg("order.download_file", { name: labelRef(item.kind) }))}</div>`).join("")}</section>` : ""}
    ${tokenOrder ? `<section class="record stack"><h2 data-step="usage" tabindex="-1">${msg("usage.title")}</h2>
      <p class="muted">${msg("usage.per_request", { note: imageOrder && !ctx.mobile ? msg("usage.image_summary") : msg("usage.summary") })}</p>
      <ul data-model-usage>${usageRows(usage, escape, operator)}</ul>${reconcile}</section>` : ""}
    ${afterSale.length ? `<details class="record"><summary data-step="support">${msg("order.after_sales")}</summary><div class="stack">${afterSale.join("")}</div></details>` : ""}
    <details class="record"><summary data-step="history">${msg("order.progress")}</summary>
      <ol class="event-timeline">${timeline.map((event, index) => {
        const note = event.action === "order.delivered" ? event.details?.summary :
          event.action === "COMPUTE_CAPACITY_REVIEW" ? capacityReviewReasons[event.details?.reason] : null;
        const org = event.details?.organization_id;
        const party = event.action === "contract.confirmed" && org && (
          org === order.buyer_organization_id ? msg("event.buyer_confirmed")
            : org === order.supplier_organization_id ? msg("event.supplier_confirmed") : null);
        return `<li><div class="event-heading"><strong>${escape(party || timelineLabels[event.action] || event.action)}</strong>
          ${index === timeline.length - 1 && timeline.length < 100 ? `<small>${msg("progress.latest")}</small>` : ""}</div>
          <time datetime="${escape(event.created_at)}">${date(event.created_at)}</time>
          ${note ? `<p>${escape(note)}</p>` : ""}</li>`;
      }).join("")}</ol>
    </details>
  </div>`);
  function updateGuide() {
    const [message, step] = nextStep();
    const target = panel.querySelector(`[data-step="${step}"]`);
    const button = panel.querySelector(".order-guide button");
    setText(panel.querySelector(".order-guide p"), message);
    setText(button, { actions: msg("order.actions"), bill: msg("order.bill"), history: msg("order.history"), usage: msg("order.usage"), support: msg("order.support") }[step]);
    button.onclick = () => {
      if (target.matches("summary")) target.parentElement.open = true;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    };
  }
  updateGuide();
  panel.querySelector("[data-order-refresh]").onclick = () => {
    ctx.notify("");
    void ctx.refresh();
  };
  const renewalWindow = panel.querySelector("[data-renewal-window]");
  panel.querySelector("[data-blocked-renewal]")?.addEventListener("click", () =>
    ctx.showPurchaseIssue(ctx.purchaseBlocked, msg("renewal.unavailable")));
  if (renewalWindow) {
    const startsAt = renewalWindow.closest("form").elements.starts_at;
    startsAt.addEventListener("input", () => {
      const start = new Date(startsAt.value);
      const end = new Date(start.getTime() + order.snapshot.compute_schedule.duration_hours * 3600000);
      setText(renewalWindow, Number.isFinite(end.getTime()) ? msg("renewal.new_period", { start: date(start), end: date(end) }) : "");
    });
  }
  for (const el of panel.querySelectorAll("[data-order-action]")) {
    const previous = el.elements?.prompt && ctx.modelAttempts.get(order.id);
    if (previous) {
      el.elements.prompt.value = previous.prompt;
      if (el.elements.stream) el.elements.stream.checked = Boolean(previous.streamed);
    }
    ctx.bind(el, actionHandlers[Number(el.dataset.orderAction)]);
    const clearAttachment = el.querySelector("[data-clear-attachment]");
    if (clearAttachment) {
      const fileInput = el.elements.file;
      const onSelection = () => { clearAttachment.hidden = !fileInput.files.length; };
      fileInput.addEventListener("change", onSelection);
      clearAttachment.onclick = () => {
        fileInput.value = "";
        staged.delete(el);
        fileInput.dispatchEvent(new Event("change"));
        fileInput.focus();
      };
    }
  }
  for (const el of panel.querySelectorAll("[data-order-download]")) {
    el.addEventListener("click", async () => {
      el.disabled = true;
      try {
        await downloadButtons[Number(el.dataset.orderDownload)]();
      } catch (error) {
        ctx.notify(errorText(error));
      } finally {
        el.disabled = false;
      }
    });
  }
}
