import { amount, decimal, errorText, markup, msg, setText } from "./i18n.js";
import { usageUnits } from "./pricing.js";
import { trend } from "./supplier-ui.js";

const metrics = { revenue: msg("analytics.revenue"), orders: msg("analytics.orders"), usage: msg("analytics.usage") };
const measures = {
  orders: { orders:msg("analytics.count_label"), order_amount:msg("analytics.amount") },
  usage: { usage:msg("analytics.measured"), reserved_hours:msg("analytics.booked") },
};
const ranges = { "7D": msg("analytics.week"), "30D": msg("analytics.month"), "90D": msg("analytics.quarter"), "1Y": msg("analytics.year") };
const kinds = {
  order_amount: msg("analytics.amount"), reserved_hours:msg("analytics.booked"),
  orders: msg("analytics.created"), verified_paid: msg("analytics.receipts"),
  verified_refunded: msg("analytics.refunds"), usage: msg("monitor.confirmed"),
};
const definitions = {
  order_amount: msg("analytics.amount_basis"), reserved_hours: msg("analytics.booked_basis"),
  orders: msg("analytics.order_basis"), revenue: msg("analytics.cash_basis"), usage: msg("analytics.usage_basis"),
};
const empty = {
  order_amount: msg("analytics.no_orders"), reserved_hours: msg("analytics.no_bookings"),
  orders: msg("analytics.no_orders"), revenue: msg("analytics.no_payments"), usage: msg("analytics.no_usage"),
};

function valueLabel(series, value) {
  if (series.kind === "orders") return msg("analytics.count", { count: decimal(value) });
  if (series.kind === "usage" || series.kind === "reserved_hours") return `${decimal(value)} ${usageUnits[series.unit] ?? series.unit}`;
  return amount(value, series.unit);
}

function breakdown(ctx, series) {
  const largest = Number(series.products[0]?.value);
  return `<div class="analysis-products"><h3>${msg("analytics.products")}</h3>
    ${series.products.map(item => `<div class="analysis-product">
      <div class="row between"><span>${ctx.escape(item.name)} <small>· ${ctx.escape(item.id.slice(0, 8))}</small></span>
        <strong>${ctx.escape(valueLabel(series, item.value))}</strong></div>
      <progress aria-label="${ctx.escape(item.name)}" max="${largest || 1}" value="${Number(item.value)}"></progress>
    </div>`).join("")}
    <details><summary>${msg("analytics.daily")}</summary>
      ${[...series.days].reverse().map(row => `<div class="row between"><time>${row.day}</time>
        <strong>${ctx.escape(valueLabel(series, row.value))}</strong></div>`).join("")}
    </details>
  </div>`;
}

export function renderAnalytics(ctx, root, detail = false) {
  const state = ctx.supplierView.analysis ??= { metric: "orders", period: "30D", group: "" };
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-analytics`;
  markup(root, `<div class="analysis-controls">
    <div class="analysis-tabs" role="group" aria-label="${msg("analytics.metric")}">
      ${Object.entries(metrics).map(([key, label]) => `<button type="button" data-metric="${key}">${label}</button>`).join("")}
    </div>
    ${detail ? "" : `<select data-period aria-label="${msg("analytics.period")}">
      ${Object.entries(ranges).map(([key, label]) => `<option value="${key}">${label}</option>`).join("")}
    </select>`}
  </div>
  <div class="analysis-measures"></div>
  <div class="analysis-body">
    ${detail ? "" : `<a class="analysis-link" href="#supply/analytics" aria-label="${msg("analytics.open")}" title="${msg("analytics.open")}">
      <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M4 12H20M13 5L20 12L13 19" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></a>`}
    <div data-analysis-results aria-live="polite"></div>
  </div>
  ${detail ? `<a class="secondary" href="#orders">${msg("nav.supplier_orders")}</a>` : ""}`);
  const period = root.querySelector("[data-period]");
  const result = root.querySelector("[data-analysis-results]");
  const tabs = root.querySelectorAll("[data-metric]");
  const summary = root.closest(".supplier-dashboard")?.querySelector("[data-summary-trend]");
  function periodTabs() {
    return `<div class="period-tabs" role="group" aria-label="${msg("analytics.period")}">
      ${Object.entries(ranges).map(([key, label]) =>
        `<button type="button" data-range="${key}" aria-label="${label}" aria-pressed="${key === state.period}">${key}</button>`).join("")}
    </div>`;
  }
  function changePeriod(value) {
    if (value === state.period) return;
    state.period = value;
    void load();
  }
  if (period) {
    period.value = state.period;
    period.onchange = () => changePeriod(period.value);
  } else {
    root.addEventListener("click", event => {
      const option = event.target.closest("[data-range]");
      if (option) changePeriod(option.dataset.range);
    });
  }
  let sequence = 0;

  function show({ start, as_of, series }) {
    const end = new Date(as_of).toISOString().slice(0, 10);
    const key = s => s.kind + "/" + s.unit;
    const current = series.find(s => key(s) === state.group) ?? series[0];
    if (summary) markup(summary, current ? `<div><span>${kinds[current.kind]} · ${ranges[state.period]}${current.kind === "usage" ? "" : " · " + msg("supplier_ui.cumulative")}</span>
      <b>${ctx.escape(valueLabel(current, current.total))}</b></div>${trend(current, start, end, true)}`
      : `<span>${empty[state.metric]}</span>`);
    const totals = series.map(s => {
      const label = `<span>${kinds[s.kind]}</span><strong>${ctx.escape(valueLabel(s, s.total))}</strong>`;
      return series.length === 1 ? `<div>${label}</div>` :
        `<button type="button" data-series="${ctx.escape(key(s))}" aria-pressed="${s === current}">${label}</button>`;
    }).join("");
    markup(result, `<div class="analysis-totals">${totals || `<p>${empty[state.metric]}</p>`}</div>
      ${current ? trend(current, start, end) : ""}
      ${detail ? periodTabs() : ""}
      <p class="analysis-note">${definitions[state.metric]}${detail ? " " + msg("analytics.comparison") : ""}</p>
      ${current && detail ? breakdown(ctx, current) : ""}`);
    for (const button of result.querySelectorAll("[data-series]")) button.onclick = () => {
      state.group = button.dataset.series;
      show({ start, as_of, series });
    };
  }

  async function load() {
    const request = ++sequence;
    const section = Object.keys(measures).find(k => Object.hasOwn(measures[k], state.metric)) ?? state.metric;
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.metric === section));
    const sub = root.querySelector(".analysis-measures");
    sub.hidden = !measures[section];
    if (!sub.hidden) {
      markup(sub, Object.entries(measures[section]).map(([key,label]) =>
        `<button type="button" data-measure="${key}" aria-pressed="${key === state.metric}">${label}</button>`).join(""));
      sub.querySelectorAll("button").forEach(b => b.onclick = () => {
        state.metric = b.dataset.measure;
        state.group = "";
        void load();
        sub.querySelector('[aria-pressed=true]').focus({preventScroll:true});
      });
    }
    result.setAttribute("aria-busy", "true");
    setText(result, msg("common.loading"));
    if (summary) setText(summary, msg("common.loading"));
    try {
      const params = new URLSearchParams({ metric: state.metric, period: state.period });
      const data = await ctx.api(`${path}?${params}`);
      if (ctx.current() && request === sequence) show(data);
    } catch (error) {
      if (!ctx.current() || request !== sequence) return;
      if (summary) setText(summary, msg("analytics.open"));
      markup(result, `${detail ? periodTabs() : ""}<p role="alert">${ctx.escape(errorText(error))}</p>
        <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
      result.querySelector("[data-retry]").onclick = load;
    } finally {
      if (request === sequence) result.removeAttribute("aria-busy");
    }
  }
  for (const tab of tabs) tab.onclick = () => {
    state.metric = tab.dataset.metric;
    state.group = "";
    void load();
  };
  return load();
}
