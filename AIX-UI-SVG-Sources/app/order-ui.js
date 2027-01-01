import { msg, errorText, markup, setText, dateText, dateRange, decimal, amount } from "./i18n.js";
import { price, usageUnits } from "./pricing.js";

export const capacityReviewReasons = {
  RESERVATION_EXPIRED: msg("reservation.expired"),
  RESERVATION_MISSING: msg("reservation.missing"),
  AUTHORIZATION_UNAVAILABLE: msg("reservation.authorization"),
  RESOURCE_UNAVAILABLE: msg("reservation.resource"),
  CAPACITY_UNAVAILABLE: msg("reservation.insufficient"),
};

const orderLabels = {
  CONTRACT_PENDING: msg("order.status.contract_pending"), PAYMENT_PENDING: msg("order.payment_stage"), PAID: msg("event.payment_verified"),
  FULFILLING: msg("order.status.fulfilling"), DELIVERED: msg("order.status.delivered"), ACCEPTED: msg("order.status.accepted"), COMPLETED: msg("order.status.completed"),
  CANCELLED: msg("order.status.cancelled"), DISPUTED: msg("order.status.disputed"),
};
const orderStates = Object.keys(orderLabels);
const statusLabels = {
  ...orderLabels,
  UNPAID: msg("payment.status.unpaid"),
  REFUND_REQUESTED: msg("payment.status.refund_requested"), REFUND_APPROVED: msg("payment.status.refund_approved"),
  PARTIALLY_REFUNDED: msg("payment.status.partial"), REFUNDED: msg("payment.status.refunded"),
  PENDING_VERIFICATION: msg("payment.status.pending_verification"),
};
const reservationLabels = {
  HELD: msg("fleet.held"), CONFIRMED: msg("quote.status.accepted"), EXPIRED: msg("event.expired_reservation"), RELEASED: msg("reservation.released"), PROVISIONED: msg("fleet.provisioned"),
};

const timelineLabels = {
  "order.created": msg("event.order_created"), "contract.archived": msg("event.contract_archived"), "contract.confirmed": msg("event.contract_confirmed"),
  "payment_receipt.submitted": msg("purchase.receipt_sent"),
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
const pageSize = 30;
const latestListRequest = new WeakMap();
const status = (key) => statusLabels[key] ?? key;
// Reschedule when a page, order list or conversation changes. Only the next deadline needs a timer.
export function watchDeadlines(ctx) {
  const signal = ctx.viewSignal;
  let timer, resume;
  signal.addEventListener("abort", () => {
    resume = null;
    clearTimeout(timer);
  }, { once: true });
  // A suspended tab may become visible before its next timeout runs.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) resume?.();
  }, { signal });
  return (deadlines = [], onDue) => {
    clearTimeout(timer);
    resume = null;
    if (!deadlines.length || signal.aborted) return;
    const pending = deadlines.slice();
    function check() {
      if (!ctx.current() || resume !== check) return;
      clearTimeout(timer);
      let next = Infinity;
      const now = Date.now();
      for (const [index, deadline] of pending.entries()) {
        if (deadline <= now) {
          pending[index] = NaN;
          onDue(index);
          if (resume !== check) return; // The callback replaced this order or page.
        } else if (deadline < next) next = deadline;
      }
      if (Number.isFinite(next)) timer = setTimeout(check, Math.min(next - now, 2_147_483_647));
      else resume = null;
    }
    resume = check;
    check();
  };
}

function pendingHold(order) {
  if (!["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(order.state ?? order.order_state)) return;
  return order.compute_reservation ?? order.reservation;
}

export function holdDeadline(order) {
  const hold = pendingHold(order);
  return hold?.status === "HELD" ? Date.parse(hold.expires_at) : NaN;
}

export function hasExpiredHold(order, now = Date.now()) {
  return pendingHold(order)?.status === "EXPIRED" || holdDeadline(order) <= now;
}

export function reservationWarning(order) {
  const expired = hasExpiredHold(order);
  if (!expired && !Number.isFinite(holdDeadline(order))) return "";
  const verification = pendingVerification(order) ? ` ${status("PENDING_VERIFICATION")}` : "";
  return `<p class="notice" aria-live="polite" data-reservation-warning${expired ? "" : " hidden"}>${msg("order.guide.expired")}${verification}</p>`;
}

// Only the next distinct boundary needs a timer, even when many orders share a period.
export function orderDeadlines(orders) {
  const now = Date.now();
  const times = orders.flatMap(order => {
    if (order.state !== "FULFILLING") return [holdDeadline(order)];
    const period = serviceTimes(order);
    if (period?.activeFrom == null) return [];
    const telemetry = (order.service_window ?? order.provisioning)?.telemetry;
    return [period.activeFrom, period.end, Date.parse(telemetry?.valid_until)];
  });
  return [...new Set(times.filter(time => time > now))];
}

export function refreshOrderCard(card, order, escape) {
  const warning = card.querySelector("[data-reservation-warning]");
  if (warning) warning.hidden = !hasExpiredHold(order);
  const badge = card.querySelector("[data-order-status]");
  badge.dataset.state = hasExpiredHold(order) ? "EXPIRED" : order.state;
  setText(badge, orderLabel(order));
  const usage = card.querySelector("[data-order-usage]");
  if (usage) markup(usage, usageContent(order, escape));
}

export function watchOrderCards(ctx, panel) {
  const watch = watchDeadlines(ctx);
  return items => watch(orderDeadlines(items ?? []), () => {
    for (const item of items) {
      const card = panel.querySelector(`[data-order-id="${CSS.escape(item.id)}"]`);
      if (card) refreshOrderCard(card, item, ctx.escape);
    }
  });
}

export function pendingVerification(order) {
  return order.payment_pending_verification || (order.statement ?? order).payment_status === "PENDING_VERIFICATION";
}

export function orderStatus(order) {
  const state = order.state ?? order.order_state;
  if (hasExpiredHold(order)) return msg("event.expired_reservation");
  if (state !== "PAYMENT_PENDING") return status(state);
  return pendingVerification(order) ? status("PENDING_VERIFICATION") : msg("order.status.pending_payment");
}

// Update only the status text so open receipts, filters and disclosure controls stay in place.
export function watchPaymentLabels(ctx, root) {
  const watch = watchDeadlines(ctx);
  return (items = [], label = orderStatus) => {
    const nodes = root.querySelectorAll("[data-payment-label]");
    const refresh = () => nodes.forEach((node, index) => {
      const item = items[index];
      const expired = hasExpiredHold(item);
      node.toggleAttribute("data-payment-stop", expired);
      const note = pendingVerification(item) ? ` ${status("PENDING_VERIFICATION")}` : "";
      setText(node, expired ? msg("order.guide.expired") + note : label(item));
    });
    refresh();
    watch(items.map(holdDeadline), refresh);
  };
}

export const buyerName = (record) => record.buyer_account_type === "PERSONAL"
  ? msg("workspace.personal_buyer") : record.buyer_organization_name ?? record.buyer_name ?? record.buyer_title;
const date = value => value != null && Number.isFinite(new Date(value).getTime()) ? dateText(value) : "—";
const short = (value) => value.slice(0, 8).toUpperCase();
export { orderStates, status, reservationLabels, timelineLabels, date, short };

export const input = (name, title, attrs = "required") => `<label>${title}<input name="${name}" ${attrs}></label>`;
export const currencyField = (label) => `<label>${label}<select name="currency" required><option value="">${msg("common.select")}</option><option>USD</option><option>CNY</option></select></label>`;
export const amountAttrs = 'type="text" inputmode="decimal" maxlength="24" required';

export const pair = (key, value, escape) => `<dt>${key}</dt><dd>${escape(value ?? "—")}</dd>`;

export const usageLabels = { RECORDED: msg("usage.recorded"), PENDING: msg("usage.running"), REVIEW_REQUIRED: msg("usage.review"), NO_CHARGE: msg("usage.no_charge") };

export function checkOrderStatement(order) {
  const bill = order.statement;
  if (!orderStates.includes(order.state) || bill?.order_id !== order.id || bill.order_state !== order.state ||
      bill.currency !== order.currency || bill.amount !== order.amount) {
    throw new Error(msg("order.inconsistent"));
  }
}

export function statementFields(bill, escape, supplier) {
  return pair(supplier ? msg("billing.total") : msg("billing.due"), amount(bill.amount, bill.currency), escape) +
    pair(supplier ? msg("billing.verified_payments") : msg("resource.verified"), amount(bill.verified_paid, bill.currency), escape) +
    pair(msg("fleet.unverified"), amount(bill.pending_verification, bill.currency), escape) +
    pair(supplier ? msg("billing.verified_refunds") : msg("payment.status.refunded"), amount(bill.verified_refunded, bill.currency), escape) +
    pair(msg("billing.payment_status"), status(bill.payment_status), escape);
}

export function quoteBreakdown(snapshot, id, escape) {
  const { currency, fee_items: items, tax_and_fees: fees, subtotal } = snapshot;
  const reference = id ? `<small>${msg("quote.version")} <code>${escape(id)}</code></small>` : "";
  if (!Array.isArray(items)) {
    return `<div class="fee-breakdown" data-legacy-quote>${reference}
      <p class="muted">${msg("quote.legacy")}${fees != null ? " · " + msg("quote.taxes", { fees: amount(fees, currency) }) : ""}</p></div>`;
  }
  return `<div class="fee-breakdown" data-fee-snapshot>
    <strong>${msg("supplier_ui.breakdown")}</strong>${reference}
    <div>${escape(snapshot.name)}
      <small>${amount(price(snapshot.unit_price), currency)} × ${decimal(price(snapshot.quantity))} ${escape(usageUnits[snapshot.unit] ?? snapshot.unit)}</small>
    </div>
    <div class="row between"><span>${msg("quote.subtotal")}</span><strong>${amount(subtotal, currency)}</strong></div>
    ${items.length ? `<ul>${items.map((item) => `<li>
      <div><strong>${escape(item.name)}</strong><small>${escape(item.purpose)}</small></div>
      <span>${amount(item.amount, currency)}</span></li>`).join("")}</ul>` : `<small>${msg("quote.no_fees")}</small>`}
    <div class="row between"><span>${msg("quote.fee_sum")}</span><strong>${amount(fees, currency)}</strong></div>
  </div>`;
}

export const reviewReasons = {
  TIMEOUT: msg("usage.timeout"), INVALID_RESPONSE: msg("usage.invalid_response"), UPSTREAM_ERROR: msg("usage.request_failed"), INTERRUPTED: msg("usage.interrupted"),
  CLIENT_DISCONNECT: msg("usage.disconnect"),
};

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

export const pager = `<div class="actions" data-pager hidden><button type="button" class="secondary" data-prev>${msg("common.previous")}</button><button type="button" class="secondary" data-next>${msg("common.next")}</button></div>`;

export async function records(ctx, panel, path, query, row, empty, onPage, background = false) {
  const results = panel.querySelector("[data-results]");
  const error = panel.querySelector("[data-error]");
  const previous = latestListRequest.get(panel);
  const current = {};
  const reload = () => records(ctx, panel, path, query, row, empty, onPage);
  latestListRequest.set(panel, current);
  results.setAttribute("aria-busy", "true");
  if (!background) markup(results, `<p role="status" class="muted">${msg("common.loading")}</p>`);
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

export const sideNames = { buyer: msg("role.buyer"), supplier: msg("role.supplier") };
export const personalSides = { buyer: msg("workspace.personal_buyer"), supplier: msg("workspace.personal_supplier") };

// Elapsed time begins at provisioning, with the contracted duration as denominator.
export function serviceTimes(order, provision = order.service_window ?? order.provisioning) {
  const period = order.snapshot?.compute_schedule ?? order.compute_schedule ?? provision;
  if (!period) return null;
  const start = Date.parse(period.starts_at);
  const end = Date.parse(period.ends_at);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  const opened = Date.parse(provision?.opened_at);
  return { start, end, activeFrom: Number.isFinite(opened) ? Math.max(start, opened) : null };
}

// The service window is not a delivery, acceptance or settlement event.
export function servicePhase(order, times = serviceTimes(order), now = Date.now()) {
  if (order.state !== "FULFILLING") return "inactive";
  if (order.market === "TOKEN_API") return "running";
  if (times?.activeFrom == null) return "unopened";
  if (now >= times.end) return "ended";
  return now < times.activeFrom ? "scheduled" : "running";
}

export function orderLabel(order, now = Date.now()) {
  if (hasExpiredHold(order, now)) return msg("event.expired_reservation");
  if (servicePhase(order, serviceTimes(order), now) === "running") return msg("purchase.live");
  return orderStatus(order);
}

export function orderBadge(order, escape, now = Date.now()) {
  const expired = hasExpiredHold(order, now);
  const label = orderLabel(order, now);
  return `<span class="purchase-badge" data-order-status data-state="${expired ? "EXPIRED" : escape(order.state)}">${escape(label)}</span>`;
}

export function orderSteps(order, compact = false) {
  const active = order.state === "FULFILLING";
  const compute = order.market === "COMPUTE";
  let position = { CONTRACT_PENDING: 0, PAYMENT_PENDING: 1, PAID: 2, FULFILLING: 2, DELIVERED: 3, ACCEPTED: 4, COMPLETED: 4 }[order.state];
  if (position == null) return "";
  const labels = [msg(position === 0 ? "attachment.contract" : "purchase.contract_step"), msg("order.verify"), msg("order.deliver"), msg("order.accept"), msg("order.close")];
  if (active) {
    const phase = servicePhase(order);
    position = { unopened: 2, scheduled: 2, running: 3, ended: 4 }[phase];
    labels[0] = msg("purchase.quoted");
    labels[1] = msg("purchase.paid");
    labels[2] = phase === "scheduled" ? msg("fleet.waiting_start") : compute ? msg("purchase.open") : msg("event.started");
    labels[3] = compute ? msg("purchase.live") : msg("order.status.fulfilling");
    labels[4] = phase === "ended" ? msg("purchase.period_ended") : msg("purchase.ended");
  }
  return `<ol class="${compact ? "figma-order-steps" : "purchase-stages"}" aria-label="${msg("order.stage")}">${labels.map((label, i) => {
    const done = i < position || order.state === "COMPLETED";
    const marker = done ? "✓" : i + 1;
    return `<li data-marker="${marker}"${i === position ? ' aria-current="step"' : ""}${done ? ' data-done="true"' : ""}>${compact ? "" : `<span>${marker}</span>`}${label}</li>`;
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
  return `<div class="order-usage" data-order-usage>${usageContent(order, escape)}</div>`;
}

function usageContent(order, escape) {
  const { usage } = order;
  const pending = ["CONTRACT_PENDING", "PAYMENT_PENDING", "PAID"].includes(order.state);
  const waiting = order.market === "COMPUTE" && !order.provisioned;
  const phase = servicePhase(order);
  const stage = pending ? msg("monitor.not_started") : order.state !== "FULFILLING" ? orderStatus(order)
    : waiting ? msg("monitor.waiting") : phase === "scheduled" ? msg("fleet.waiting_start")
    : phase === "ended" ? msg("purchase.period_ended") : order.provisioned ? msg("monitor.opened") : orderLabel(order);
  const measured = !pending && !waiting && usage?.used != null && usage.unit && usage.updated_at;
  const unit = measured ? escape(usageUnits[usage.unit] ?? usage.unit) : "";
  const value = number => decimal(String(number).replace(/\.0+$/, ""));
  const percent = measured && Number(usage.quota) > 0 ? Number(usage.used) * 100 / Number(usage.quota) : null;
  return `${orderSteps(order, true)}
    ${percent != null ? `<div class="row between">
      <span>${msg("monitor.usage_progress")}</span><strong>${decimal(Number(percent.toFixed(2)))}%</strong></div>
      <progress max="100" value="${Math.min(100, percent)}" aria-label="${msg("monitor.usage_progress")}"></progress>
      <div>${value(usage.used)} / ${value(usage.quota)} ${unit}
        ${percent > 100 ? `<strong class="over-quota">${msg("monitor.over")}</strong>` : ""}</div>`
      : `<div class="row between"><span>${msg("monitor.stage")}</span><strong>${escape(stage)}</strong></div>
         ${measured ? `<div>${msg("monitor.confirmed")} · ${value(usage.used)} ${unit} · ${msg("monitor.no_quota")}</div>`
           : pending ? "" : `<small>${msg("analytics.no_usage")}</small>`}`}
    ${measured ? `<small>${msg("monitor.usage_updated", { time: date(usage.updated_at) })}</small>` : ""}`;
}

export function orderWindow(times) {
  return times ? `<p data-service-period>${dateRange(times.start, times.end)}</p>` : "";
}

export function supplierOrderCard(order, escape, monitor = false) {
  const id = encodeURIComponent(order.id);
  return `<article class="record supplier-order" data-order-id="${escape(order.id)}">
    <div class="row between">
      <h2>${msg("order.reference", { id: short(order.id) })}</h2>
      ${orderBadge(order, escape)}
    </div>
    ${reservationWarning(order)}
    <p>${escape(order.product_name)} · ${escape(buyerName(order))}</p>
    <p class="row between"><strong>${escape(amount(order.amount, order.currency))}</strong><small>${date(order.created_at)}</small></p>
    ${orderWindow(serviceTimes(order))}
    ${orderUsage(order, escape)}
    <div class="actions">
      <a class="secondary" href="#orders/${id}">${monitor && order.state === "FULFILLING" ? msg("monitor.manage") : msg("quote.order")}</a>
      <a class="secondary inspect-order" title="${msg("monitor.view")}" href="#monitor/${id}">${msg("monitor.inspect")}</a>
    </div>
  </article>`;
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
