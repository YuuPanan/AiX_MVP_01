import { msg, amount, decimal, markup, setText, errorText, dateText } from "./i18n.js";
import { usageUnits } from "./orders.js";
import { showCover, price, productSpecs } from "./mobile-trade.js";
import { rates, industries, listingFacts, availableText, rateText, estimateArgs, marketPath } from "./listing.js";
import { markets, options, searchForm } from "./market-search.js";
import { glyph } from "./icons.js";

const groupIcons = {
  games: "gamepad-2", marketing: "megaphone", design: "pencil-ruler", mobility: "car-front",
  ai: "code-xml", training: "layers", other: "layout-grid",
};
const guides = {
  games: msg("guide.games"), marketing: msg("guide.marketing"), design: msg("guide.design"),
  mobility: msg("guide.mobility"), ai: msg("guide.ai"), training: msg("guide.training"), other: msg("guide.other"),
};
const tabs = {
  popular: msg("store.popular"), low: msg("store.low"), performance: msg("store.performance"), latest: msg("store.latest"),
};
const ranking = {
  popular: msg("store.by_requests"), low: msg("store.by_price"), performance: msg("store.by_specs"), latest: msg("store.by_date"),
};
const arrow = glyph("arrow-right");
const productLink = p => "#product/" + encodeURIComponent(p.id);
const basePrice = p => `<strong class="catalog-amount">${amount(price(p.unit_price), p.currency)}</strong> / ${usageUnits[p.unit]}`;
const icon = kind => `<span class="market-symbol ${kind === "COMPUTE" ? "rack" : "layers"}" aria-hidden="true"><i></i><i></i><i></i><b></b></span>`;
const empty = label => `<p class="empty-state" role="status">${label}</p>`;
const limit = 25;

function failure(node, error, retry) {
  markup(node, `<p class="form-error" role="alert">${errorText(error)}</p>
    <button type="button" class="secondary" data-retry>${msg("workspace.retry")}</button>`);
  node.querySelector("[data-retry]").onclick = retry;
}

function dialog(panel, title, content) {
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

function cards(ctx, items) {
  const h = ctx.escape;
  return items.map(p => {
    const model = p.specification.gpu_model ?? p.specification.model;
    return `<a class="featured-offer" data-product-item href="${productLink(p)}">
      <span class="offer-title"><span class="offer-picture">${icon(p.market)}</span>
        <span><strong>${h(p.name)}</strong><small>${h([model, p.supplier_name].filter(Boolean).join(" · "))}</small></span></span>
      <span class="offer-foot"><span>${basePrice(p)}</span>${arrow}</span>
    </a>`;
  }).join("");
}

function covers(node, items) {
  node.querySelectorAll("[data-product-item]").forEach((row, i) => {
    const placeholder = row.querySelector(".offer-picture > :first-child");
    if (placeholder) showCover(placeholder, items[i]);
  });
}

function home(ctx, panel, directory, state) {
  const h = ctx.escape;
  const tab = state.tab ?? "popular";
  const vendors = directory.suppliers;
  const groups = Object.keys(industries);
  const solutions = ["games", "marketing", "design", "ai", "mobility", "training", "other"];
  const button = (market, detail) => `<a href="#${marketPath(market)}" data-market="${market}">
    ${icon(market)}<span><strong>${markets[market]}</strong><span>${detail}</span></span>${arrow}</a>`;
  markup(panel, `<section class="store-hero">
    <h1>${msg("store.hero")}</h1><p>${msg("store.hero_sub")}</p>
    <button type="button" data-start>${msg("store.start")} ${glyph("arrow-up-right")}</button>
  </section>
  <form data-search></form>
  <section class="market-gates" aria-label="${msg("market.selector")}">
    ${button("TOKEN_API", msg("store.api_hint"))}${button("COMPUTE", msg("store.gpu_hint"))}
  </section>
  <section class="industry-bar" aria-label="${msg("listing.industry")}">
    ${groups.map(key => `<button type="button" data-industry="${key}">${glyph(groupIcons[key])}${industries[key]}</button>`).join("")}
  </section>
  <section class="store-block">
    <div class="store-heading">
      <h2>${msg("store.featured")}</h2>
      <div class="store-tabs">${Object.entries(tabs).map(([key, name]) =>
        `<button type="button" data-tab="${key}" aria-pressed="${tab === key}">${name}</button>`).join("")}</div>
      <button type="button" data-all>${msg("store.all")} ${arrow}</button>
    </div>
    <div data-featured aria-live="polite"></div>
    <p class="filter-hint" data-ranked></p>
  </section>
  <section class="store-block" data-vendors>
    <div class="store-heading"><h2>${msg("store.vendors")}</h2>
      ${vendors.length > 5 ? `<button type="button" data-expand>${msg("store.all_vendors")} ${arrow}</button>` : ""}</div>
    ${vendors.length ? `<div class="store-vendors">${vendors.map((v, i) => `<button type="button" data-vendor="${i}" ${i >= 5 ? "hidden" : ""}>
      <span class="vendor-badge" aria-hidden="true">${h(Array.from(v.name)[0])}</span><span>${h(v.name)}<small>${markets[v.market]}</small></span></button>`).join("")}</div>` : empty(msg("store.no_vendors"))}
  </section>
  <section class="store-block" data-solutions>
    <div class="store-heading"><h2>${msg("store.solutions")}</h2>
      <button type="button" data-expand>${msg("store.all_guides")} ${arrow}</button></div>
    <div class="solution-grid">${solutions.map((key, i) => `<button type="button" data-industry="${key}" ${i >= 4 ? "hidden" : ""}>
      <span class="solution-art">${glyph(groupIcons[key])}</span><strong>${industries[key]}${arrow}</strong></button>`).join("")}</div>
  </section>`);
  const form = panel.querySelector("form");
  searchForm(ctx, form, directory, state.market ?? "COMPUTE", state);
  panel.querySelector("[data-start]").onclick = () => form.elements.q.focus();
  panel.querySelectorAll("[data-expand]").forEach(b => b.onclick = () => {
    b.closest("section").querySelectorAll("button[hidden]").forEach(item => item.hidden = false);
    b.remove();
  });
  function open(kind, query) {
    ctx.marketSearch[kind] = {query, selected:ctx.marketSearch[kind]?.selected};
    ctx.route(marketPath(kind));
  }
  panel.querySelectorAll("[data-vendor]").forEach(b => b.onclick = () => {
    const v = vendors[b.dataset.vendor];
    open(v.market, {supplier_id:v.id});
  });
  function choose(key) {
    const modal = dialog(panel, industries[key] ?? msg("market.selector"),
      `${key ? `<p>${guides[key]}</p>` : ""}<div class="guide-links">${Object.entries(markets).map(([kind, name]) =>
        `<button class="secondary" type="button" data-kind="${kind}">${name} ${arrow}</button>`).join("")}</div>`);
    modal.querySelectorAll("[data-kind]").forEach(b => b.onclick = () => {
      modal.close();
      open(b.dataset.kind, key ? {industry:key} : {});
    });
  }
  panel.querySelectorAll("[data-industry]").forEach(b => b.onclick = () => choose(b.dataset.industry));
  panel.querySelector("[data-all]").onclick = () => choose();
  const featured = panel.querySelector("[data-featured]");
  const buttons = panel.querySelectorAll("[data-tab]");
  let next = 0;
  async function recommend(key) {
    const seq = ++next;
    state.tab = key;
    buttons.forEach(b => b.setAttribute("aria-pressed", String(b.dataset.tab === key)));
    setText(panel.querySelector("[data-ranked]"), ranking[key]);
    featured.setAttribute("aria-busy", "true");
    try {
      const items = await ctx.api("/market/featured?tab=" + key);
      if (!ctx.current() || seq !== next) return;
      markup(featured, items.length ? cards(ctx, items) : empty(msg("store.no_featured")));
      covers(featured, items);
    } catch (error) {
      if (ctx.current() && seq === next) failure(featured, error, () => recommend(key));
    } finally {
      if (seq === next) featured.setAttribute("aria-busy", "false");
    }
  }
  buttons.forEach(b => b.onclick = () => recommend(b.dataset.tab));
  return recommend(tab);
}

function estimate(item, query) {
  if (item.market_info?.input_price == null || item.market_info?.output_price == null) return msg("listing.cannot");
  if (query.monthly_input == null) return msg("store.enter_volumes");
  return item.monthly_estimate == null ? msg("listing.cannot") :
    `<strong class="catalog-amount">${amount(item.monthly_estimate, item.currency)}</strong>`;
}

function scenario(query) {
  if (query.starts_at) return msg("store.rental", {start: dateText(query.starts_at), hours: query.duration_hours});
  if (query.monthly_input != null) return msg("listing.volumes", {incoming:decimal(query.monthly_input), outgoing:decimal(query.monthly_output)});
  return "";
}

async function comparison(ctx, panel, market, selected, query, sync) {
  const h = ctx.escape;
  const args = estimateArgs(query);
  const modal = dialog(panel, msg("store.compare"), `<div data-compare>${empty(msg("market.searching"))}</div>`);
  const body = modal.querySelector("[data-compare]");
  async function load() {
    try {
      const ids = [...selected];
      const result = await ctx.api("/market/offers?" + new URLSearchParams({market, ids: ids.join(","), ...args}));
      if (!modal.open) return;
      const columns = ids.map(id => {
        const p = result.items.find(item => item.id === id);
        return `<article>${!p ? `<strong>${msg("error.listing_unavailable")}</strong><p>${h(id)}</p>` : `
          <h3>${h(p.name)}</h3><p>${h(p.supplier_name)}</p><small>${h(p.id)}</small>
          <dl>
            <div><dt>${msg("product.specifications")}</dt><dd>${h(productSpecs(p).join(" · ")) || msg("common.not_provided")}</dd></div>
            <div><dt>${msg("product.region")}</dt><dd>${h(p.service_region)}</dd></div>
            <div><dt>${msg("store.billing")}</dt><dd>${basePrice(p)}</dd></div>
            <div><dt>${msg("store.status")}</dt><dd>${p.available_gpus === 0 ? msg("store.full_window") : ctx.purchaseBlocked ? msg("store.restricted") : msg("store.listed")}</dd></div>
            ${listingFacts(p, h, true)}
            ${market === "TOKEN_API" ? `<div><dt>${msg("listing.monthly")}</dt><dd>${estimate(p, args)}</dd></div>` : ""}
          </dl>
          <a href="${productLink(p)}">${msg("market.details")} ${glyph("arrow-up-right")}</a>`}
          <button type="button" class="secondary" data-remove="${h(id)}">${msg("market.remove")}</button></article>`;
      });
      const hint = market === "TOKEN_API" ? msg("listing.nonbinding") : msg("listing.capacity_hint");
      markup(body, `<p class="filter-hint">${[scenario(args), hint].filter(Boolean).join(" · ")}</p>
        <div class="compare-columns">${columns.join("")}</div>`);
      body.querySelectorAll("[data-remove]").forEach(b => b.onclick = () => {
        selected.delete(b.dataset.remove);
        sync();
        b.closest("article").remove();
        if (selected.size < 2) modal.close();
      });
    } catch (error) {
      if (modal.open) failure(body, error, load);
    }
  }
  await load();
}

function resultsTable(ctx, gpu, state, items) {
  const h = ctx.escape;
  const columns = [
    msg("store.vendor"), gpu ? msg("store.model") : msg("product.model"),
    ...(gpu ? [msg("market.location"), msg("store.cards"), msg("product.price")] :
      [msg("store.context"), msg("listing.input"), msg("listing.output"), msg("listing.monthly")]),
    msg("store.action"),
  ];
  const rows = items.map((p, index) => {
    const s = p.specification;
    const m = p.market_info ?? {};
    const rate = m.rate_unit ? `<small>/ ${rates[m.rate_unit]}</small>` : "";
    const thumb = `<span class="offer-picture"><img src="/mobile/assets/${gpu ? "list" : "product"}.jpg" alt="${msg("market.illustration")}"></span>`;
    const vendor = `<div class="result-vendor">${thumb}<span><strong>${h(p.supplier_name)}</strong><small>${h(p.name)}</small></span></div>`;
    const values = gpu ? [
      `${h(s.gpu_model ?? p.name)}${s.vram_gb ? " · " + decimal(s.vram_gb) + " GB" : ""}`,
      `${state.map ? `<b class="location-id">${index + 1}</b> ` : ""}${h(s.physical_region) || msg("common.not_provided")}`,
      `<strong>${availableText(p)}</strong><small>${msg("store.stock", {count:decimal(p.registered_gpus)})}</small>`,
      basePrice(p),
    ] : [
      `${h(s.model ?? p.name)}<small>${h(m.deployment_region)}</small>`,
      m.context_window ? decimal(m.context_window) : msg("common.not_provided"),
      rateText(m.input_price, p.currency) + rate, rateText(m.output_price, p.currency) + rate,
      `${estimate(p, state.query)}${m.rate_unit ? "" : `<small>${basePrice(p)}</small>`}`,
    ];
    const cells = [vendor, ...values, `<a href="${productLink(p)}" aria-label="${msg("market.product_link", {name:p.name})}">${msg("market.details")} ${glyph("arrow-up-right")}</a>`];
    return `<tr data-product-item>
      <td><input type="checkbox" data-compare-id="${h(p.id)}" aria-label="${msg("store.select", {name:p.name, id:p.id.slice(-6)})}"></td>
      ${cells.map((value, i) => `<td><span class="cell-key" aria-hidden="true">${columns[i]}</span><span>${value}</span></td>`).join("")}
    </tr>`;
  });
  return `<table class="offers-table ${gpu ? "is-gpu" : "is-api"}">
    <thead><tr><th scope="col"><span class="sr-only">${msg("market.compare")}</span></th>
    ${columns.map(label => `<th scope="col">${label}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
}

async function plot(ctx, holder, items) {
  // Natural Earth 1:110m outlines. Supplier coordinates describe public regions only.
  const canvas = holder.querySelector("canvas");
  const draw = canvas.getContext("2d");
  try {
    const res = await fetch("/source/app/land.json", { signal:ctx.viewSignal });
    if (!res.ok) throw new Error(msg("store.map_error"));
    const rings = await res.json();
    if (!canvas.isConnected) return;
    draw.fillStyle = "#d5dadd";
    for (const ring of rings) {
      draw.beginPath();
      ring.forEach(([lon, lat]) => draw.lineTo((lon + 180) * 4, (90 - lat) * 4));
      draw.fill();
    }
    const rows = holder.querySelectorAll("[data-product-item]");
    const region = canvas.parentElement;
    const layout = new ResizeObserver(() => {
      if (!canvas.isConnected) return layout.disconnect();
      region.querySelectorAll("button").forEach(b => b.remove());
      const markers = [];
      items.forEach(({market_info:m}, i) => {
        const x = (m.map_longitude + 180) * canvas.clientWidth / 360;
        const y = (90 - m.map_latitude) * canvas.clientHeight / 180;
        const near = markers.find(p => Math.hypot(p.x - x, p.y - y) < 40);
        if (near) near.indices.push(i);
        else markers.push({x, y, indices:[i]});
      });
      for (const {x,y,indices} of markers) {
        const marker = document.createElement("button");
        marker.type = "button";
        marker.className = "geo-marker";
        marker.style.left = x + "px";
        marker.style.top = y + "px";
        const names = indices.map(i => items[i].name).join(" · ");
        marker.textContent = indices.length === 1 ? indices[0] + 1 : "×" + indices.length;
        marker.title = names;
        marker.setAttribute("aria-label", names);
        marker.onclick = () => {
          rows.forEach((row, i) => row.classList.toggle("mapped", indices.includes(i)));
          if (indices.length === 1) rows[indices[0]].querySelector("a").focus();
          else {
            const box = dialog(holder, msg("store.nearby"), `<div class="guide-links">${indices.map(i =>
              `<button class="secondary" type="button" data-index="${i}">${i + 1} · ${ctx.escape(items[i].name)} ${arrow}</button>`).join("")}</div>`);
            box.querySelectorAll("[data-index]").forEach(b => b.onclick = () => {
              box.close();
              rows[b.dataset.index].querySelector("a").focus();
            });
          }
        };
        region.append(marker);
      }
    });
    layout.observe(canvas);
    ctx.viewSignal.addEventListener("abort", () => layout.disconnect(), {once:true});
  } catch {
    if (canvas.isConnected) failure(canvas.parentElement, new Error(msg("store.map_error")), ctx.refresh);
  }
}

function sortOptions(q) {
  if (q.currency && q.rate_unit && q.monthly_input != null) {
    return {estimate_asc:msg("store.estimate_up"), estimate_desc:msg("store.estimate_down")};
  }
  return q.currency && q.unit ? {price_asc:msg("market.asc"), price_desc:msg("market.desc")} : {};
}

async function browse(ctx, panel, directory, market, state) {
  const gpu = market === "COMPUTE";
  const other = gpu ? "TOKEN_API" : "COMPUTE";
  const selected = state.selected ??= new Set();
  markup(panel, `<div class="market-title">
      <a href="#market" aria-label="${msg("workspace.back_market")}">${icon(market)}</a>
      <h1>${markets[market]}</h1>
      <a href="#${marketPath(other)}">${markets[other]} ${glyph("arrow-up-right")}</a>
    </div>
    <form data-search></form>
    <section class="offer-results" aria-label="${msg("market.search_results")}">
      <div class="store-heading">
        <h2 aria-live="polite"></h2>
        <select name="sort" aria-label="${msg("market.sort")}"></select>
        ${gpu ? `<div class="store-tabs">
          <button type="button" data-view="list">${glyph("list")}${msg("store.list")}</button>
          <button type="button" data-view="map">${glyph("map-pin")}${msg("store.map")}</button>
        </div>` : ""}
      </div>
      <p class="filter-hint" data-scenario></p>
      <div data-products></div>
      <div class="selection-bar">
        <strong aria-live="polite"></strong>
        <button type="button" data-clear>${msg("market.clear_comparison")}</button>
        <button type="button" class="primary" data-open-compare>${msg("store.compare")} ${arrow}</button>
      </div>
    </section>`);
  const area = panel.querySelector(".offer-results");
  const holder = area.querySelector("[data-products]");
  const sorter = area.querySelector("select");
  const clear = area.querySelector("[data-clear]");
  const compare = area.querySelector("[data-open-compare]");
  const views = area.querySelectorAll("[data-view]");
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
  compare.onclick = () => comparison(ctx, panel, market, selected, state.query, sync);
  holder.onchange = event => {
    const box = event.target;
    const id = box.dataset.compareId;
    if (!id) return;
    if (box.checked) selected.add(id);
    else selected.delete(id);
    sync();
  };
  state.query ??= {};
  state.offset ??= 0;
  let last = 0;
  async function reload(focus = false) {
    const seq = ++last;
    const { query, offset, map, sort } = state;
    const sorts = sortOptions(query);
    const params = new URLSearchParams({ market, ...query, limit, offset });
    if (sort) params.set("sort", sort);
    if (map) params.set("mapped_only", "true");
    markup(sorter, options({name:msg("market.default"), ...sorts}, sort, false));
    sorter.disabled = !Object.keys(sorts).length;
    views.forEach(b => b.setAttribute("aria-pressed", String((b.dataset.view === "map") === !!map)));
    setText(area.querySelector("[data-scenario]"), [scenario(query), gpu ? "" : msg("listing.nonbinding")].filter(Boolean).join(" · "));
    const count = area.querySelector("h2");
    setText(count, msg("market.searching"));
    holder.setAttribute("aria-busy", "true");
    holder.inert = true;
    sync();
    try {
      const { items, total, unmapped } = await ctx.api("/market/offers?" + params);
      if (!ctx.current() || last !== seq) return;
      if (offset && offset >= total) {
        state.offset = 0;
        return reload(focus);
      }
      setText(count, msg("store.count", {count:total}));
      markup(holder, `${map ? `<p class="filter-hint">${msg("store.map_hint", {count:unmapped})}</p>
        ${items.length ? `<div class="geo"><canvas width="1440" height="720" role="img" aria-label="${msg("store.map")}"></canvas></div>` : ""}` : ""}
        ${items.length ? resultsTable(ctx, gpu, state, items) : empty(map && unmapped ? msg("store.no_positions") : msg("market.empty"))}
        ${total > limit ? `<div class="store-pager">
          <button class="secondary" data-prev ${offset ? "" : "disabled"}>${msg("common.previous")}</button>
          <span>${offset + 1}–${offset + items.length} / ${total}</span>
          <button class="secondary" data-next ${offset + items.length >= total ? "disabled" : ""}>${msg("common.next")}</button>
        </div>` : ""}`);
      covers(holder, items);
      sync();
      if (items.length && map) void plot(ctx, holder, items);
      holder.querySelector("[data-prev]")?.addEventListener("click", () => { state.offset -= limit; reload(true); });
      holder.querySelector("[data-next]")?.addEventListener("click", () => { state.offset += limit; reload(true); });
      if (focus) area.scrollIntoView({block:"start"});
    } catch (error) {
      if (!ctx.current() || last !== seq) return;
      setText(count, msg("market.search_results"));
      failure(holder, error, () => reload(focus));
    } finally {
      if (last === seq) {
        holder.removeAttribute("aria-busy");
        holder.inert = false;
      }
    }
  }
  sorter.onchange = () => { state.sort = sorter.value; state.offset = 0; reload(); };
  views.forEach(b => b.onclick = () => {
    state.map = b.dataset.view === "map";
    state.offset = 0;
    reload();
  });
  searchForm(ctx, panel.querySelector("form"), directory, market, state, query => {
    const sorts = sortOptions(query);
    state.sort = Object.hasOwn(sorts, state.sort) ? state.sort : Object.keys(sorts)[0];
    state.query = query;
    state.offset = 0;
    return reload(true);
  });
  return reload();
}

export async function renderMarket(ctx, id) {
  const {panel, header} = ctx.mount();
  header.remove();
  panel.classList.add("store");
  const market = id === "api" ? "TOKEN_API" : id === "gpu" ? "COMPUTE" : null;
  const state = ctx.marketSearch[market ?? "home"] ??= {};
  ctx.marketSearch.returnTo = market ? marketPath(market) : "market";
  const scroll = panel.closest(".board-scroll");
  panel.addEventListener("click", event => {
    if (event.target.closest('a[href^="#product/"]')) state.scrollTop = scroll.scrollTop;
  });
  markup(panel, empty(msg("market.searching")));
  try {
    const directory = await ctx.api("/market/directory" + (market ? "?market=" + market : ""));
    if (!ctx.current()) return;
    if (!market) await home(ctx, panel, directory, state);
    else {
      if (state.query?.starts_at && Date.parse(state.query.starts_at) <= Date.now()) {
        delete state.query.starts_at;
        delete state.query.duration_hours;
        ctx.notify(msg("store.rental_expired"));
      }
      if (state.sort === undefined) state.sort = Object.keys(sortOptions(state.query ?? {}))[0];
      await browse(ctx, panel, directory, market, state);
    }
    if (id === "suppliers" || id === "solutions") {
      const section = panel.querySelector(id === "suppliers" ? "[data-vendors]" : "[data-solutions]");
      section.querySelector("[data-expand]")?.click();
      section.scrollIntoView({block:"start"});
    } else if (state.scrollTop) {
      scroll.scrollTop = state.scrollTop;
      delete state.scrollTop;
    }
  } catch (error) {
    if (ctx.current()) failure(panel, error, ctx.refresh);
  }
}
