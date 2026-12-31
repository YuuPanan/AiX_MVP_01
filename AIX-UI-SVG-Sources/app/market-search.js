import { msg, markup, setLabel, setText, errorText } from "./i18n.js";
import { rates, industries, marketPath } from "./listing.js";
import { fixedDigits, price, usageUnits, localTime } from "./pricing.js";
import { regionOption } from "./regions.js";
import { glyph } from "./icons.js";
import { loadModule } from "./network.js";
import { pageUnavailable } from "./navigation.js";

export const markets = { TOKEN_API: msg("store.api"), COMPUTE: msg("store.gpu") };
export const groupIcons = {
  games: "gamepad-2", marketing: "megaphone", design: "pencil-ruler", mobility: "car-front",
  ai: "code-xml", training: "layers", other: "layout-grid",
};
export const industryBar = `<section class="industry-bar" aria-label="${msg("listing.industry")}">
  ${Object.keys(industries).map(key => `<button type="button" data-industry="${key}">${glyph(groupIcons[key])}${industries[key]}</button>`).join("")}
</section>`;
export const guides = {
  games: msg("guide.games"), marketing: msg("guide.marketing"), design: msg("guide.design"),
  mobility: msg("guide.mobility"), ai: msg("guide.ai"), training: msg("guide.training"), other: msg("guide.other"),
};

export function dialog(panel, title, content) {
  const modal = document.createElement("dialog");
  modal.className = "market-dialog";
  modal.setAttribute("aria-labelledby", "market-dialog-title");
  markup(modal, `<div class="store-heading"><h2 id="market-dialog-title">${title}</h2>
    <button type="button" class="secondary" autofocus>${msg("common.close")}</button></div>${content}`);
  modal.querySelector("button").onclick = () => modal.close();
  modal.onclose = () => modal.remove();
  panel.append(modal);
  modal.showModal();
  return modal;
}

export function compareBox(p, h) {
  return `<input type="checkbox" data-compare-id="${h(p.id)}" aria-label="${msg("store.select", {name:p.name, id:p.id.slice(-6)})}">`;
}

export const selectionBar = `<div class="selection-bar">
  <strong aria-live="polite"></strong>
  <button type="button" data-clear>${msg("market.clear_comparison")}</button>
  <button type="button" class="primary" data-open-compare>${msg("store.compare")} ${glyph("arrow-right")}</button>
</div>`;

export function bindComparison(ctx, panel, holder, market, state, getQuery) {
  const selected = state.selected ??= new Set();
  const area = holder.parentElement;
  const clear = area.querySelector("[data-clear]");
  const compare = area.querySelector("[data-open-compare]");
  function sync() {
    setText(area.querySelector(".selection-bar strong"), msg("store.selected", {count:selected.size}));
    clear.disabled = !selected.size;
    compare.disabled = selected.size < 2;
    holder.querySelectorAll("[data-compare-id]").forEach(box => {
      box.checked = selected.has(box.dataset.compareId);
      box.disabled = !box.checked && selected.size >= 3;
    });
  }
  clear.onclick = () => { selected.clear(); sync(); };
  compare.onclick = async () => {
    const modal = dialog(panel, msg("store.compare"), '<div data-compare></div>');
    const feature = await loadModule(import("./compare.js"));
    if (!ctx.current() || !modal.open) return;
    if (!feature) return pageUnavailable(modal.querySelector("[data-compare]"));
    await feature.comparison(ctx, modal, market, selected, getQuery(), sync);
  };
  holder.onchange = event => {
    const box = event.target;
    const id = box.dataset.compareId;
    if (!id) return;
    if (!box.checked) selected.delete(id);
    else if (selected.size < 3) selected.add(id);
    sync();
  };
  return sync;
}

export function failure(node, error, retry) {
  markup(node, `<p class="form-error" role="alert">${errorText(error)}</p>
    <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
  node.querySelector("[data-retry]").onclick = retry;
}

export function marketPage(render) {
  return async (ctx, id) => {
    const {panel, header} = ctx.mount();
    panel.classList.add("store");
    const scroll = panel.closest(".board-scroll");
    const previous = ctx.marketSearch.productReturn;
    delete ctx.marketSearch.productReturn;
    panel.addEventListener("click", event => {
      if (event.target.closest('a[href^="#product/"]')) {
        ctx.marketSearch.productReturn = {from:location.hash, top:scroll.scrollTop};
      }
    });
    markup(panel, `<p class="empty-state" role="status">${msg("market.searching")}</p>`);
    panel.prepend(header);
    try {
      await render(ctx, panel, id);
      if (ctx.current() && previous?.from === location.hash) scroll.scrollTop = previous.top;
    } catch (error) {
      if (!ctx.current()) return;
      failure(panel, error, ctx.refresh);
      panel.prepend(header);
    }
  };
}

const tokenUnits = ["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN", "IMAGE", "REQUEST", "SECOND"];
const gpuUnits = ["GPU_HOUR", "INSTANCE", "RESERVATION", "SERVICE"];
const validPrice = /^\d{1,12}(?:\.\d{1,8})?$/;

export function options(items, current, any = true) {
  const all = any ? { "": msg("market.any"), ...items } : items;
  return Object.entries(all).map(([key, label]) =>
    `<option value="${key}"${key === current ? " selected" : ""}>${label}</option>`).join("");
}

function numberField(key, label, placeholder) {
  return `<label>${label}<input inputmode="numeric" maxlength="19" autocomplete="off" name="${key}" placeholder="${placeholder}"></label>`;
}

function advanced(escape, market, directory, query) {
  const gpu = market === "COMPUTE";
  const units = Object.fromEntries((gpu ? gpuUnits : tokenUnits).map(key => [key, usageUnits[key]]));
  const select = (name, label, items, value = query[name]) =>
    `<label>${label}<select name="${name}">${options(items, value)}</select></label>`;
  const regions = (name, label, values, max = 80) => `<label>${label}
    <input name="${name}" maxlength="${max}" list="${name}-choices" placeholder="${msg("market.any")}" autocomplete="off">
    <datalist id="${name}-choices">${values.map(v => `<option value="${escape(v)}"></option>`).join("")}</datalist></label>`;
  const vendors = Object.fromEntries(directory.suppliers.filter(v => v.market === market).map(v => [escape(v.id), escape(v.name)]));
  return `<div class="filter-grid">
    ${regions("service_region", msg("product.region"), directory.service_regions)}
    ${regions("physical_region", msg("market.location"), directory.physical_regions)}
    ${gpu ? regions("gpu_model", msg("product.gpu_model"), directory.gpu_models, 120)
          : select("api_type", msg("product.model_type"), {TEXT: msg("product.text"), IMAGE: msg("product.image")})}
    ${select("currency", msg("product.currency"), {USD:"USD", CNY:"CNY"})}
    ${select("unit", msg("market.pricing_unit"), gpu ? units : {...rates, ...units}, query.rate_unit ?? query.unit)}
  </div>
  <div class="filter-row">
    ${gpu ? "" : `<div class="filter-pair">
      ${numberField("monthly_input", msg("store.monthly_in"), msg("store.token_placeholder"))}
      ${numberField("monthly_output", msg("store.monthly_out"), msg("store.token_placeholder"))}
    </div>`}
    <fieldset class="filter-prices" data-price-filters>
      <legend>${msg("store.price_range")}</legend>
      <div class="filter-price-values">
        <input name="min_price" inputmode="decimal" maxlength="21" aria-label="${msg("market.min")}" placeholder="${msg("market.min")}">
        <span aria-hidden="true">—</span>
        <input name="max_price" inputmode="decimal" maxlength="21" aria-label="${msg("market.max")}" placeholder="${msg("market.max")}">
        ${gpu ? `<div class="price-track">
          <i></i>
          <input type="range" data-low aria-label="${msg("store.low_slider")}" min="0" max="1000" value="0">
          <input type="range" data-high aria-label="${msg("store.high_slider")}" min="0" max="1000" value="1000">
        </div>` : ""}
      </div>
    </fieldset>
    <div class="filter-actions">
      <button type="button" data-reset>${msg("market.reset")}</button>
      <button type="submit" class="primary">${msg("market.apply")}</button>
    </div>
  </div>
  <p class="filter-hint" data-price-note>${gpu ? msg("market.sort_hint") : msg("store.monthly_hint")}</p>
  <details class="filter-more" ${query.starts_at || query.supplier_id || query.industry || query.required_deployment_country ? "open" : ""}>
    <summary>${gpu ? msg("store.rental_more") : msg("store.more")}</summary>
    <div class="filter-extra">
      ${gpu ? `<label>${msg("rfq.local_start")}<input name="starts_at" type="datetime-local"></label>
        <label>${msg("rfq.hours")}<input name="duration_hours" type="number" min="1" max="2160" step="1"></label>` : ""}
      ${select("required_deployment_country", msg("region.required"), Object.fromEntries(
        [...new Set([...(directory.deployment_countries ?? []), query.required_deployment_country].filter(Boolean))].map(code => [code,regionOption(code)])))}
      ${select("supplier_id", msg("store.vendor"), vendors)}
      ${select("industry", msg("listing.industry"), industries)}
    </div>
    ${gpu ? `<p class="filter-hint" data-time-zone>${msg("common.zone", {zone:Intl.DateTimeFormat().resolvedOptions().timeZone})} · ${msg("listing.capacity_hint")}</p>` : ""}
  </details>`;
}

function priceInputs(form, directory, gpu) {
  const f = form.elements;
  const group = form.querySelector("[data-price-filters]");
  const track = group.querySelector(".price-track");
  const low = track?.querySelector("[data-low]");
  const high = track?.querySelector("[data-high]");
  const { min_price: min, max_price: max } = f;
  const units = s => validPrice.test(s) ? fixedDigits(s, 8) : 0n;
  const display = n => price(`${n / 100000000n}.${String(n % 100000000n).padStart(8, "0")}`);
  let ceiling;
  function sync(keepScale = false) {
    const key = f.currency.value + "/" + f.unit.value;
    const native = f.unit.value && !Object.hasOwn(rates, f.unit.value);
    group.hidden = !gpu && !native;
    group.disabled = !(native && f.currency.value);
    if (!track) return;
    const bounds = directory.prices[key];
    track.hidden = !bounds;
    if (!bounds) return;
    if (!keepScale) ceiling = [units(bounds[1]), units(min.value), units(max.value)].reduce((a, b) => a > b ? a : b);
    const position = value => Number((value * 1000n + ceiling / 2n) / ceiling);
    low.value = position(units(min.value));
    high.value = max.value ? position(units(max.value)) : 1000;
    low.style.zIndex = low.value === "1000" ? "2" : "";
    const bar = track.querySelector("i");
    bar.style.left = low.value / 10 + "%";
    bar.style.right = (1000 - high.value) / 10 + "%";
    setLabel(low, "aria-valuetext", min.value || "0");
    setLabel(high, "aria-valuetext", max.value || display(ceiling));
  }
  f.unit.onchange = f.currency.onchange = () => {
    min.value = max.value = "";
    sync();
  };
  min.oninput = max.oninput = () => sync();
  if (track) track.oninput = event => {
    const moving = event.target;
    if (+low.value > +high.value) moving.value = moving === low ? high.value : low.value;
    const field = moving === low ? min : max;
    field.value = display((ceiling * BigInt(moving.value) + 500n) / 1000n);
    sync(true);
  };
  sync();
}

function values(fields) {
  const params = {};
  for (const [key, val] of Object.entries(fields)) {
    if (key !== "market" && val.trim()) params[key] = val.trim();
  }
  if (Object.hasOwn(rates, params.unit)) {
    params.rate_unit = params.unit;
    delete params.unit;
  }
  const {min_price: min, max_price: max, starts_at: start, duration_hours: hours} = params;
  if ((min && !validPrice.test(min)) || (max && !validPrice.test(max))) throw new Error(msg("market.invalid_price"));
  if (min && max && fixedDigits(min, 8) > fixedDigits(max, 8)) throw new Error(msg("error.price_range"));
  if (Boolean(start) !== Boolean(hours)) throw new Error(msg("error.rental_pair"));
  if (start) {
    if (!(Date.parse(start) > Date.now())) throw new Error(msg("store.rental_future"));
    params.starts_at = new Date(start).toISOString();
  }
  if (params.monthly_input || params.monthly_output) {
    for (const name of ["monthly_input", "monthly_output"]) {
      const v = params[name] ?? "";
      if (!/^(?:\d{1,15}|\d{1,3}(?:,\d{3}){1,4})$/.test(v)) throw new Error(msg("error.monthly_volume"));
      params[name] = v.replaceAll(",", "");
    }
  }
  return params;
}

export function searchForm(ctx, form, directory, market, state, apply, changeMarket) {
  const home = !apply;
  markup(form, `<div class="search-bar">
    <select name="market" aria-label="${msg("market.selector")}">${options({COMPUTE:msg("market.gpu"), TOKEN_API:msg("market.model_api")}, market, false)}</select>
    <label class="search-key">${glyph("search")}<input type="search" name="q" aria-label="${msg("market.search_label")}" maxlength="120" placeholder="${msg("market.search_hint")}"></label>
    <button type="button" data-advanced aria-controls="market-filters">${glyph("sliders-horizontal")}${msg("store.advanced")}${glyph("chevron-down")}</button>
    <button type="submit" class="primary">${msg("market.search")}</button>
  </div>
  <div id="market-filters" data-market-filters></div>`);
  const f = form.elements;
  const toggle = form.querySelector("[data-advanced]");
  const box = form.querySelector("[data-market-filters]");
  function expand(open) {
    state.expanded = open;
    toggle.setAttribute("aria-expanded", String(open));
    box.hidden = !open;
  }
  function fill(query) {
    markup(box, advanced(ctx.escape, market, directory, query));
    for (const [key, value] of Object.entries(query)) {
      if (f[key] && f[key].tagName === "INPUT") f[key].value = key === "starts_at" ? localTime(value) : value;
    }
    priceInputs(form, directory, market === "COMPUTE");
    for (const key of ["monthly_input", "monthly_output"]) {
      const input = f[key];
      if (!input) continue;
      let formatted;
      input.oninput = event => {
        if (formatted && !event.isComposing && (event.data?.length ?? 0) <= 1 && input.value.includes(",")) {
          const offset = input.value.slice(0, input.selectionStart).replaceAll(",", "").length;
          input.value = input.value.replaceAll(",", "");
          input.setSelectionRange(offset, offset);
        }
        formatted = false;
      };
      input.onblur = () => {
        if (/^\d{1,15}$/.test(input.value)) input.value = BigInt(input.value).toLocaleString("en-US");
        formatted = /^\d{1,3}(,\d{3})+$/.test(input.value);
      };
      input.onblur();
    }
    box.querySelector("[data-reset]").onclick = () => {
      f.q.value = "";
      fill({});
      form.querySelector(".form-error").hidden = true;
      if (apply) apply({});
    };
  }
  toggle.onclick = () => {
    expand(box.hidden);
    if (!box.hidden) f.service_region.focus({preventScroll:true});
  };
  f.market.onchange = () => {
    if (changeMarket) return changeMarket(f.market.value);
    if (!home) return ctx.route(marketPath(f.market.value));
    state.market = market = f.market.value;
    state.query = {};
    fill({});
  };
  form.addEventListener("invalid", () => expand(true), true);
  expand(state.expanded ?? !home);
  fill(state.query ?? {});
  ctx.bind(form, fields => {
    let query;
    try { query = values(fields); }
    catch (error) { expand(true); throw error; }
    if (!home) return apply(query);
    state.query = query;
    ctx.marketSearch[market] = { selected: ctx.marketSearch[market]?.selected, query };
    return ctx.route(marketPath(market));
  });
}
