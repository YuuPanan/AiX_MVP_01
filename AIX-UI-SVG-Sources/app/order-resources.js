import { msg, decimal, markup } from "./i18n.js";
import { date, orderStatus, pair, servicePhase, serviceTimes } from "./order-ui.js";

export const hourMs = 3_600_000;

export function serviceProgress(order, times, compact = false, now = Date.now()) {
  if (order.market !== "COMPUTE" || order.state !== "FULFILLING") return "";
  if (times?.activeFrom == null) {
    const missingDates = !times && (order.snapshot?.compute_schedule || order.service_window);
    return `<p class="muted">${missingDates ? msg("buyerorder.period_unavailable") : msg("buyerorder.wait")}</p>`;
  }
  const { start, end, activeFrom } = times;
  if (now < activeFrom) return `<p class="muted">${msg("buyerorder.notstarted")}</p>`;
  const total = end - start;
  return `<div class="service-progress" data-window="${activeFrom}" data-end="${end}" data-total="${total}"${compact ? " data-compact" : ""}>
    ${progressContent(activeFrom, end, total, compact, now)}
  </div>`;
}

function progressContent(activeFrom, end, total, compact, now) {
  const elapsed = Math.max(0, Math.min(now, end) - activeFrom);
  const hours = ms => decimal(Math.floor(ms * 100 / hourMs) / 100);
  const percent = Math.round(1000 * elapsed / total) / 10;
  const duration = { elapsed: hours(elapsed), total: hours(total) };
  return `<span>${compact ? msg("buyerorder.ran", duration) : msg("buyerorder.elapsed")}</span>
    <strong>${compact ? "" : msg("buyerorder.run", duration) + " · "}${decimal(percent)}%</strong>
    <progress value="${percent}" max="100" aria-label="${msg("buyerorder.elapsed")}"></progress>`;
}

// One clock per view, including when cards change. Never re-render the order or its forms on a tick.
export function watchServiceProgress(ctx, panel) {
  const signal = ctx.viewSignal;
  if (signal.aborted) return;
  function update() {
    if (document.hidden || !ctx.current()) return;
    const now = Date.now();
    for (const field of panel.querySelectorAll(".service-progress[data-window]")) {
      const { window: from, end, total } = field.dataset;
      markup(field, progressContent(Number(from), Number(end), Number(total), field.hasAttribute("data-compact"), now));
    }
  }
  const timer = setInterval(update, 60_000);
  document.addEventListener("visibilitychange", update, { signal });
  signal.addEventListener("abort", () => clearInterval(timer), { once: true });
}

function readingText(value, suffix = "") {
  return Number.isFinite(value) && value >= 0 ? `${decimal(value)}${suffix}` : msg("buyer.nodata");
}

// Plot the trailing 24 hours in fixed buckets. Do not connect readings across a gap.
function metricLine(points, key, label, suffix, limit) {
  const values = points.filter(p => Number.isFinite(p.row[key]));
  if (!values.length) return "";
  const scale = limit ?? Math.max(...values.map(p => p.row[key]));
  const path = [], dots = [];
  let last;
  for (const { row, index } of values) {
    const x = 3 + index * 5;
    const y = scale ? 37 - 34 * (row[key] / scale) : 37;
    path.push(`${last + 1 === index ? "L" : "M"}${x} ${y}`);
    last = index;
    dots.push(`<circle data-sample="${key}" cx="${x}" cy="${y}" r="1.8">
      <title>${date(row.observed_at)} · ${readingText(row[key], suffix)}</title></circle>`);
  }
  return `<svg viewBox="0 0 121 40" role="img" aria-label="${label} · ${msg("resource.last_day")}">
    ${values.length > 1 ? `<path d="${path.join(" ")}"/>` : ""}${dots.join("")}</svg>`;
}

function usageChart(points, end, empty, icon) {
  const usage = points.filter(({ row }) => Number.isFinite(row.gpu_hours));
  if (!usage.length) return `<div class="device-empty">${icon}<strong>${empty}</strong><small>${msg("resource.day_usage")}</small></div>`;
  const scale = Math.max(...usage.map(p => p.row.gpu_hours));
  const bars = usage.map(({ row, index }) => {
    const height = scale ? row.gpu_hours / scale * 82 : 0;
    return `<rect data-sample="gpu_hours" x="${index * 20 + 3}" y="${84 - height}" width="14" height="${height || 2}" rx="2">
      <title>${date(row.observed_at)} · ${readingText(row.gpu_hours, " GPU·h")}</title></rect>`;
  }).join("");
  const ticks = Array.from({ length: 8 }, (_, i) => {
    const hour = new Date(end - (23 - i * 3) * hourMs);
    return `<small>${hour.toTimeString().slice(0, 5)}</small>`;
  }).join("");
  // A partial series must never look like a full day's total or a billing estimate.
  const total = usage.length === 24
    ? msg("purchase.gpu_hours", { count: decimal(Number(usage.reduce((sum, p) => sum + p.row.gpu_hours, 0).toPrecision(12))) })
    : msg("resource.partial", { hours: decimal(usage.length) });
  return `<figure data-day-usage><figcaption>${msg("resource.day_usage")}<strong>${total}</strong></figcaption>
    <svg viewBox="0 0 480 86" role="img" aria-label="${msg("resource.consumption")} · ${total}">${bars}</svg>
    <div>${ticks}</div></figure>`;
}

function deviceTrends(ctx, reading, empty) {
  const hours = reading?.hourly ?? [];
  const end = Date.parse(reading?.observed_at);
  const points = hours.map(row => ({ row, index: 23 - Math.floor((end - Date.parse(row.observed_at)) / hourMs) }));
  const metrics = [
    ["gpu_percent", msg("resource.gpu"), "%", 100],
    ["cpu_percent", msg("resource.cpu"), "%", 100],
    ["network_mbps", msg("buyerorder.network"), " Mbps"],
  ];
  const tiles = metrics.map(([key, label, suffix, limit]) => {
    const value = reading?.[key];
    const text = key === "network_mbps" && value >= 1000
      ? readingText(value / 1000, " Gbps") : readingText(value, suffix);
    return `<figure class="device-metric"><figcaption><dl data-telemetry>${pair(label, text, ctx.escape)}</dl></figcaption>
      ${metricLine(points, key, label, suffix, limit)}</figure>`;
  }).join("");
  const series = [...metrics, ["gpu_hours", msg("resource.consumption"), " GPU·h"]];
  return `<div class="device-trends">${tiles}${usageChart(points, end, empty, ctx.navigationIcon("monitor"))}</div>
    ${hours.length ? `<details class="device-values"><summary>${msg("resource.readings")}</summary>
      ${hours.map(row => `<h4>${date(row.observed_at)}</h4><dl>${series.map(([key,label,suffix]) =>
        `<dt>${label}</dt><dd>${readingText(row[key],suffix)}</dd>`).join("")}</dl>`).join("")}</details>` : ""}`;
}

export function computeResources(ctx, order, provision, contact = "") {
  const { escape } = ctx;
  const times = serviceTimes(order, provision);
  const phase = servicePhase(order, times);
  const live = phase === "running";
  const sample = provision?.telemetry;
  const observed = Date.parse(sample?.observed_at);
  const reading = live && sample?.order_id === order.id && sample.resource_id === provision.resource_id &&
    times.activeFrom <= observed && observed <= Date.now() && Date.parse(sample.valid_until) > Date.now() ? sample : null;
  const available = msg("purchase.no_monitor");
  const empty = !provision?.opened_at ? msg("purchase.not_open")
    : phase === "scheduled" ? msg("fleet.waiting_start")
    : phase === "ended" ? msg("purchase.period_ended")
    : phase === "inactive" ? orderStatus(order)
    : reading ? msg("resource.no_history") : available;
  const cardCount = provision?.gpu_count ?? order.snapshot?.compute_schedule?.gpu_count ?? order.compute_schedule?.gpu_count;
  const online = reading?.online_gpus == null ? "—" : decimal(reading.online_gpus);
  const renew = live && ctx.role === "buyer" && order.snapshot?.product_id;
  const source = reading?.sample ? msg("resource.example_note") : reading ? msg("resource.observed", { time: date(observed) })
    : phase === "running" ? msg("resource.none") : empty;
  return `<div class="purchase-columns" data-resources data-phase="${phase}">
    <section class="purchase-box order-trend">
      <div class="purchase-heading"><h3>${msg("resource.monitor")}</h3>
        ${reading?.sample ? `<span data-sample-notice>${msg("resource.example")}</span>` : ""}
        <small${reading ? " data-observed" : ""}>${source}</small></div>
      ${deviceTrends(ctx, reading, empty)}
    </section>
    <section class="purchase-box purchase-monitor"><h3>${msg("purchase.resources")}</h3>
      <dl>${pair(msg("buyerorder.online"), cardCount ? `${online} / ${decimal(cardCount)}` : msg("buyer.nodata"), escape)}</dl>
      ${serviceProgress(order, times)}
      <dl data-telemetry>${pair(msg("buyerorder.hours"), readingText(reading?.gpu_hours), escape)}</dl>
      ${provision?.instance_reference ? `<dl>${pair(msg("order.instance"),provision.instance_reference,escape)}</dl>` : ""}
      <small title="${msg("buyerorder.note")}">${msg("resource.service_note")}</small>
      ${renew || contact ? `<div class="resource-actions">
        ${renew ? `<button type="button" class="secondary" data-renew-order>${msg("renewal.apply")}</button>` : ""}
        ${contact}</div>` : ""}
    </section>
  </div>`;
}
