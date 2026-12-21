import { amount, errorText, markup, msg, setText } from "./i18n.js";

// A shared tangent on both sides of each sample keeps the curve within adjacent values.
function smoothPath(points) {
  const slopes = points.map((p, i) => {
    if (!i || i === points.length - 1) return 0;
    const left = p.y - points[i - 1].y;
    const right = points[i + 1].y - p.y;
    return left * right > 0 ? Math.sign(left) * Math.min(Math.abs(left), Math.abs(right)) : 0;
  });
  return points.map(({ x, y }, i) => {
    if (!i) return `M${x} ${y}`;
    const prev = points[i - 1];
    const dx = (x - prev.x) / 2;
    return `C${prev.x + dx} ${prev.y + slopes[i - 1] / 2} ${x - dx} ${y - slopes[i] / 2} ${x} ${y}`;
  }).join(" ");
}

export function trend(series, start, end, compact = false) {
  // Use only chart coordinates as floats. Display the original decimal values throughout.
  const first = Date.parse(start);
  const length = Math.round((Date.parse(end) - first) / 86400000) + 1;
  const days = new Map(series.days.map(row => [Math.round((Date.parse(row.day) - first) / 86400000), row.value]));
  const measured = series.kind === "usage";
  // The small summary shows the running total. The full chart keeps every daily sample.
  const cumulative = compact && !measured;
  const peak = cumulative ? Number(series.total) : Math.max(...days.values());
  let running = 0;
  const points = Array.from({ length }, (_, i) => {
    const x = 5 + 470 * i / (length - 1);
    const value = Number(days.get(i) ?? 0);
    running += value;
    const y = 92 - 84 * (cumulative ? running : value) / (peak || 1);
    return { x, y };
  });
  const runs = [];
  for (const [index, point] of points.entries()) {
    if (measured && !days.has(index)) continue;
    if (!index || (measured && !days.has(index - 1))) runs.push([]);
    runs.at(-1).push(point);
  }
  const chart = `<svg viewBox="0 0 480 100" preserveAspectRatio="none" aria-hidden="true">
    ${runs.map(run => {
      const path = smoothPath(run);
      return `${compact || measured ? "" : `<path d="${path} L475 92 H5 Z" fill="#ff641a" opacity=".09"/>`}
        <path d="${path}" stroke="currentColor" fill="none" stroke-width="${compact ? 3 : 2.5}" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`;
    }).join("")}
    ${(measured ? [...days.keys()] : [length - 1]).map(i => `<circle cx="${points[i].x}" cy="${points[i].y}" r="${compact ? 5 : 3}" fill="currentColor"/>`).join("")}
  </svg>`;
  return compact ? chart : `<div class="analysis-trend">${chart}
    <div class="row between"><span>${start}</span><span>UTC</span><span>${end}</span></div>
  </div>`;
}

export async function receiptSummary(ctx, root) {
  setText(root, msg("common.loading"));
  try {
    const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-analytics?metric=revenue&period=30D`;
    const { series, start, as_of } = await ctx.api(path);
    if (!ctx.current()) return;
    const paid = series.filter(row => row.kind === "verified_paid");
    if (!paid.length) {
      setText(root, msg("supplier_ui.no_receipts"));
      return;
    }
    const end = new Date(as_of).toISOString().slice(0, 10);
    function show(current) {
      markup(root, `<div class="row between"><span>${msg("analytics.receipts")} · ${msg("analytics.month")} · ${msg("supplier_ui.cumulative")}</span>
        ${paid.length > 1 ? `<div class="row">${paid.map(row => `<button type="button" aria-pressed="${current === row}">${ctx.escape(row.unit)}</button>`).join("")}</div>` : ""}
      </div><strong>${amount(current.total, current.unit)}</strong>${trend(current, start, end, true)}`);
      root.querySelectorAll("button").forEach((button, i) => { button.onclick = () => show(paid[i]); });
    }
    show(paid[0]);
  } catch (error) {
    if (!ctx.current()) return;
    markup(root, `<p role="alert">${ctx.escape(errorText(error))}</p>
      <button type="button" class="secondary">${msg("workspace.retry")}</button>`);
    root.querySelector("button").onclick = () => receiptSummary(ctx, root);
  }
}

// Native vector paths from the supplier and shared navigation components.
export function supplierIcon(name) {
  return `<svg class="nav-icon" aria-hidden="true" focusable="false"><use href="/source/design/aix_supplier_icons.svg#${name}"/></svg>`;
}

export function statusFilters(label, states, quick) {
  return `<div class="supplier-filters" role="group" aria-label="${label}">
    ${quick.map(key => `<button type="button" data-quick-state="${key}">${states[key]}</button>`).join("")}
    <label class="status-picker" title="${label}">${supplierIcon("sort")}
      <select name="state" aria-label="${label}">${Object.entries(states).map(([key, value]) =>
        `<option value="${key}">${value}</option>`).join("")}</select>
    </label>
  </div>`;
}

export function bindStatusFilters(root, change) {
  const select = root.querySelector("select[name=state]");
  const buttons = root.querySelectorAll("[data-quick-state]");
  const mark = () => buttons.forEach(button =>
    button.setAttribute("aria-pressed", String(button.dataset.quickState === select.value)));
  select.onchange = () => { mark(); change(select.value); };
  for (const button of buttons) button.onclick = () => {
    select.value = button.dataset.quickState;
    select.onchange();
  };
  mark();
}

export function supplierNavigation(bar, logo, language, page, id) {
  const profile = page === "profile";
  const links = profile ? [
    ["supply", "home-small", msg("supplier_ui.home")], ["orders", "orders", msg("nav.orders")],
    ["supply/products", "catalog", msg("supplier_ui.products")], ["wallet", "wallet", msg("supplier_ui.wallet")],
    ["profile", "personal", msg("nav.profile")],
  ] : [
    ["supply", "home", msg("supplier_ui.home")], ["monitor", "monitor", msg("supplier_ui.monitor")],
    ["notifications", "notifications", msg("nav.notifications")], ["messages", "messages", msg("nav.messages")],
    ["profile", "profile", msg("nav.profile")],
  ];
  const active = page === "orders" ? "monitor" : links.some(([key]) => key === page) ? page : "supply";
  markup(bar, `<div class="supplier-tools"></div>
    <nav class="figma-nav" aria-label="${msg("nav.main")}">${links.map(([key, icon, label]) =>
      `<a href="#${key}"${key === active ? ' aria-current="page"' : ""}>${supplierIcon(icon)}${label}</a>`).join("")}</nav>`);
  if (page === "messages" && id) bar.querySelector("nav").remove();
  const tools = bar.querySelector(".supplier-tools");
  if (!id && (page === "supply" || page === "messages")) tools.append(logo);
  tools.append(language);
  if (page === "supply" && !id) markup(tools,
    `<a href="#notifications" aria-label="${msg("nav.notifications")}">${supplierIcon("dashboard-bell")}</a>`, "beforeend");
}
