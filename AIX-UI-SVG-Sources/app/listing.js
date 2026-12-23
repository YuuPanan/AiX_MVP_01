import { msg, decimal, amount, markup, dateText } from "./i18n.js";

export const rates = {
  MILLION_TOKEN: msg("listing.million"), THOUSAND_TOKEN: msg("listing.thousand"), SINGLE_TOKEN: msg("listing.single"),
};
export const industries = {
  games: msg("industry.games"), marketing: msg("industry.marketing"), design: msg("industry.design"),
  mobility: msg("industry.mobility"), ai: msg("industry.ai"), training: msg("industry.training"), other: msg("industry.other"),
};
export const marketPath = market => market === "TOKEN_API" ? "market/api" : "market/gpu";

function choices(options, selected) {
  return `<option value="">${msg("common.not_provided")}</option>` + Object.entries(options).map(([code, label]) =>
    `<option value="${code}" ${code === selected ? "selected" : ""}>${label}</option>`).join("");
}

export function listingFields(compute, escape, info = {}) {
  const field = (key, label, attrs) => `<label>${label}<input name="${key}" value="${escape(info[key] ?? "")}" ${attrs}></label>`;
  return `<div class="listing-fields">
    <label>${msg("listing.industry")}<select name="industry">${choices(industries, info.industry)}</select></label>
    ${compute ? `<p class="muted">${msg("listing.public_hint")}</p>
      ${field("map_latitude", msg("listing.latitude"), 'type="number" min="-90" max="90" step="1"')}
      ${field("map_longitude", msg("listing.longitude"), 'type="number" min="-180" max="180" step="1"')}` : `
      ${field("deployment_region", msg("market.location"), 'maxlength="80"')}
      <div data-text-fields>${field("context_window", msg("listing.window"), 'type="number" min="1" max="1000000000"')}</div>
      <fieldset data-rates>
        <legend>${msg("listing.estimate_prices")}</legend>
        <p class="muted">${msg("listing.rate_hint")}</p>
        <label>${msg("listing.basis")}<select name="rate_unit">${choices(rates, info.rate_unit)}</select></label>
        ${field("input_price", msg("listing.input"), 'type="number" min="0" step="0.000000000001"')}
        ${field("output_price", msg("listing.output"), 'type="number" min="0" step="0.000000000001"')}
      </fieldset>`}
  </div>`;
}

export function bindListing(form, product) {
  if (!form || !form.elements.rate_unit) return;
  const f = form.elements;
  function update() {
    const text = (product?.specification.api_type ?? f.api_type?.value ?? "TEXT") === "TEXT";
    const tokens = text && ["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN"].includes(product?.unit ?? f.unit.value);
    form.querySelector("[data-text-fields]").hidden = f.context_window.disabled = !text;
    const basis = form.querySelector("[data-rates]");
    basis.hidden = basis.disabled = !tokens;
  }
  form.addEventListener("change", update);
  update();
}

export function listingData(fields, previous) {
  const data = {};
  for (const name of ["industry", "deployment_region", "rate_unit", "input_price", "output_price"]) {
    if (fields[name]?.trim()) data[name] = fields[name].trim();
  }
  for (const name of ["context_window", "map_latitude", "map_longitude"]) {
    if (fields[name]) data[name] = Number(fields[name]);
  }
  if (Boolean(data.rate_unit) !== Boolean(data.input_price || data.output_price)) throw new Error(msg("error.listing_basis"));
  if (Boolean(fields.map_latitude) !== Boolean(fields.map_longitude)) throw new Error(msg("error.listing_location"));
  if (!previous) return data;
  const changes = {};
  for (const key of new Set([...Object.keys(previous), ...Object.keys(data)])) {
    if (key in fields && (data[key] ?? null) !== (previous[key] ?? null)) changes[key] = data[key] ?? null;
  }
  return changes;
}

export function rateText(value, currency) {
  return value == null ? msg("common.not_provided") : amount(value, currency);
}

export function listingFacts(p, escape, compare = false) {
  const info = p.market_info ?? {};
  const facts = [];
  if (p.market === "TOKEN_API") {
    facts.push([msg("market.location"), info.deployment_region && escape(info.deployment_region)]);
    const text = p.specification.api_type === "TEXT";
    if (compare) facts.push([msg("product.model_type"), text ? msg("product.text") : msg("product.image")]);
    if (text || compare) facts.push([msg("listing.window"), info.context_window && decimal(info.context_window)]);
    if (info.rate_unit || compare) {
      facts.push([msg("listing.basis"), rates[info.rate_unit]],
        [msg("listing.input"), rateText(info.input_price, p.currency)],
        [msg("listing.output"), rateText(info.output_price, p.currency)]);
    }
  } else {
    facts.push([msg("market.location"), escape(p.specification.physical_region ?? "")]);
    if (p.registered_gpus != null) facts.push([msg("listing.registered"), decimal(p.registered_gpus)]);
    facts.push([msg("listing.available"), availableText(p)]);
  }
  if (info.industry || compare) facts.push([msg("listing.industry"), industries[info.industry]]);
  facts.push([msg("listing.rule"), p.unit === "GPU_HOUR" ? msg("listing.gpu_rule") : msg("listing.unit_rule")]);
  return facts.map(([name, value]) => `<div><dt>${name}</dt><dd>${value || msg("common.not_provided")}</dd></div>`).join("");
}

export function availableText(p) {
  if (p.unit !== "GPU_HOUR") return msg("listing.inquire");
  return p.available_gpus == null ? msg("listing.pick_time") : msg("unit.gpu_count", { count: p.available_gpus });
}

export function estimateArgs(query) {
  const { monthly_input, monthly_output, starts_at, duration_hours } = query ?? {};
  if (monthly_input != null && monthly_output != null) return { monthly_input, monthly_output };
  if (starts_at && duration_hours && Date.parse(starts_at) > Date.now()) return { starts_at, duration_hours };
  return {};
}

export async function detailFacts(ctx, product, panel) {
  const query = ctx.marketSearch[product.market]?.query;
  const args = estimateArgs(query);
  const facts = panel.querySelector("[data-listing-facts]");
  let p = product;
  if (product.market === "COMPUTE" || args.monthly_input != null) {
    try {
      const res = await ctx.api("/market/offers?" + new URLSearchParams({market: product.market, ids: product.id, ...args}));
      p = res.items.find(item => item.id === product.id) ?? product;
    } catch {
      if (!ctx.current()) return;
      markup(facts, `<p class="muted">${msg("listing.details_error")}</p>`);
      return;
    }
  }
  if (!ctx.current()) return;
  const estimate = args.monthly_input != null ? `<p class="muted">${msg("listing.volumes", { incoming: decimal(args.monthly_input), outgoing: decimal(args.monthly_output) })}</p>
    <strong>${msg("listing.monthly")} · ${p.monthly_estimate == null ? msg("listing.cannot") : amount(p.monthly_estimate, p.currency)}</strong>` : "";
  const rental = args.starts_at && p.unit === "GPU_HOUR"
    ? `<p>${msg("store.rental", {start: dateText(args.starts_at), hours: args.duration_hours})}</p>` : "";
  markup(facts, `${rental}<dl>${listingFacts(p, ctx.escape)}</dl>${estimate}
    <p class="muted">${p.market === "COMPUTE" ? msg("listing.capacity_hint") : msg("listing.nonbinding")}</p>`);
}

export function useRentalWindow(ctx, form) {
  const { starts_at, duration_hours } = estimateArgs(ctx.marketSearch.COMPUTE?.query);
  if (!starts_at || !form?.elements.starts_at) return;
  const start = new Date(starts_at);
  form.elements.starts_at.value = new Date(start.getTime() - start.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  form.elements.duration_hours.value = duration_hours;
}
