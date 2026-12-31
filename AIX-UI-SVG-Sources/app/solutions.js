import { msg, decimal, amount, markup, setText, errorText } from "./i18n.js";
import { industries, rates, availableText, marketPath } from "./listing.js";
import { options, markets, marketPage, industryBar, guides, compareBox, selectionBar, bindComparison } from "./market-search.js";
import { price, usageFields, readUsage, rentalCost } from "./pricing.js";
import { eligibilityNote, regionOption, regionSummary, restriction } from "./regions.js";
import { showCover } from "./product-ui.js";
import { glyph, marketIcon as icon } from "./icons.js";

const tasks = {
  games: msg("plan.games"), marketing: msg("plan.marketing"), design: msg("plan.design"),
  ai: msg("plan.ai"), mobility: msg("plan.mobility"), training: msg("plan.training"), other: msg("plan.other"),
};

const total = (p, value) => value == null ? msg("listing.inquire") :
  (p.currency === "USD" ? "$" : "¥") + decimal(value);
const rate = (p, value) => value == null ? msg("listing.inquire") : amount(price(value), p.currency);

function planCard(h, p, values, api) {
  const info = p?.market_info ?? {};
  const cost = api ? p?.monthly_estimate : rentalCost(p,values);
  const monthly = api || values.duration_hours === "720";
  const basis = cost == null ? msg("listing.inquire") : api ?
    `${rates[info.rate_unit]} · ${msg("listing.input")} ${rate(p,info.input_price)} · ${msg("listing.output")} ${rate(p,info.output_price)}` :
    `${msg("unit.gpu_count",{count:values.gpu_count})} × ${msg("plan.hours",{hours:values.duration_hours})} × ${rate(p,p.unit_price)}`;
  const kind = api ? "TOKEN_API" : "COMPUTE";
  return `<article class="plan-card">
    <header>${icon(kind)}<div><h3>${api ? msg("plan.call") : msg("plan.deploy")}</h3>
      <p class="muted">${p ? h(p.supplier_name + " · " + p.name) : msg("market.empty")}</p></div></header>
    <div class="plan-cost"><small>${monthly ? msg("listing.monthly") : msg("plan.period")} ${p ? h(p.currency) : ""}</small>
      <strong ${api ? "data-api-cost" : "data-gpu-cost"}>${total(p,cost)}</strong>
      ${p ? eligibilityNote(p) : ""}${!api && p ? `<small>${msg("listing.available")} · ${availableText(p)}</small>` : ""}</div>
    <dl>
      <div><dt>${msg("plan.basis")}</dt><dd>${basis}</dd></div>
      <div><dt>${msg("plan.access")}</dt><dd>${api ? msg("plan.api_access") : msg("plan.gpu_access")}</dd></div>
      <div><dt>${msg("plan.ops")}</dt><dd>${api ? msg("plan.api_ops") : msg("plan.gpu_ops")}</dd></div>
    </dl>
    <a href="#${marketPath(kind)}" class="${api ? "primary" : "secondary"}" data-open-market="${kind}">${markets[kind]} ${glyph("arrow-right")}</a>
  </article>`;
}

async function offers(ctx, market, params) {
  const rows = [];
  for (;;) {
    const query = new URLSearchParams({market, ...params, limit:100, offset:rows.length});
    const result = await ctx.api("/market/offers?" + query);
    rows.push(...result.items);
    if (rows.length >= result.total || !result.items.length) return rows;
  }
}

export const renderSolutions = marketPage(async (ctx, panel) => {
  const directory = await ctx.api("/market/directory");
  if (!ctx.current()) return;
  const h = ctx.escape;
  const previous = history.state?.industry;
  if (Object.hasOwn(industries, previous) && ctx.marketSearch.plans?.industry !== previous) {
    ctx.marketSearch.plans = {industry:previous};
  }
  const state = ctx.marketSearch.plans ??= {industry:"ai"};
  const values = state.values ?? {};
  const countries = Object.fromEntries((directory.deployment_countries ?? []).map(c => [c,regionOption(c)]));
  ctx.marketSearch.returnTo = "market/solutions";
  panel.classList.add("plans");
  markup(panel, `<div class="buyer-heading">
    <div><h1>${msg("store.guides")}</h1><p>${msg("plan.hint")}</p></div>
    <label class="plan-search">${glyph("search")}<input type="search" data-plan-search maxlength="120" placeholder="${msg("market.search_hint")}" aria-label="${msg("market.search_label")}" value="${h(state.term)}"></label>
  </div>
  ${industryBar}
  <div class="plan-regions">${glyph("map-pin")}<strong>${msg("plan.regions")}</strong>
    <span>${regionSummary(directory.supplier_regions)}</span>
    <a href="#profile/regions">${msg("plan.edit")} ${glyph("arrow-up-right")}</a></div>
  <div class="store-heading"><h2>${msg("plan.compare")}</h2><button type="button" data-adjust>${glyph("sliders-horizontal")} ${msg("plan.adjust")}</button></div>
  <dl class="plan-summary"></dl>
  <form data-usage hidden>
    <label>${msg("plan.task")}<select name="task">${options(tasks, values.task ?? state.industry, false)}</select></label>
    <div class="plan-choice"><label>${msg("plan.model")}<select name="model" aria-describedby="plan-model"></select></label>
      <small id="plan-model"></small></div>
    <label>${msg("region.required")}<select name="required_deployment_country">${options(countries,values.required_deployment_country)}</select></label>
    <div class="plan-choice"><label>${msg("plan.gpu")}<select name="gpu" aria-describedby="plan-gpu"></select></label>
      <small id="plan-gpu"></small></div>
    ${usageFields(values)}
    <small data-time-zone>${msg("common.zone",{zone:Intl.DateTimeFormat().resolvedOptions().timeZone})}</small>
  </form>
  <div data-plan-status role="status"></div>
  <section class="plan-pair" data-cards></section>
  <aside class="plan-note"><strong data-guide></strong><span>${msg("plan.disclaimer")}</span></aside>
  <div class="store-heading"><h2>${msg("plan.match")} <small data-match-count></small></h2>
    <label class="available-only">${msg("plan.only")}<input type="checkbox" data-available ${state.only ? "checked" : ""}></label></div>
  <div data-matches></div>${selectionBar}`);
  const form = panel.querySelector("[data-usage]");
  const fields = form.elements;
  const cards = panel.querySelector("[data-cards]");
  const note = panel.querySelector("[data-plan-status]");
  const results = panel.querySelector("[data-matches]");
  const bar = panel.querySelector(".selection-bar");
  function rentalTerms() {
    const {starts_at,duration_hours,gpu_count,required_deployment_country} = state.values;
    return {starts_at,duration_hours,gpu_count,required_deployment_country};
  }
  const sync = bindComparison(ctx, panel, results, "COMPUTE", state, rentalTerms);
  const search = panel.querySelector("[data-plan-search]");
  const buttons = panel.querySelectorAll("[data-industry]");
  let seq = 0;
  let timer, models, gpus;
  const ready = p => !ctx.purchaseBlocked && p.eligibility?.code === "eligible" &&
    p.unit === "GPU_HOUR" && p.available_gpus >= Number(state.values.gpu_count);
  function matches() {
    const rows = gpus.filter(p => (!state.only || ready(p)) &&
      [p.name,p.supplier_name,p.specification.gpu_model,p.specification.physical_region].join(" ").toLowerCase().includes(search.value.trim().toLowerCase()));
    setText(panel.querySelector("[data-match-count]"), msg("store.count",{count:rows.length}));
    markup(results, rows.map(p => {
      const approved = ready(p);
      const reason = ctx.purchaseBlocked || restriction(p) || (p.unit !== "GPU_HOUR" ? msg("listing.inquire") :
        p.available_gpus < Number(state.values.gpu_count) ? msg("plan.insufficient") : msg("region.pending"));
      return `<article data-match="${h(p.id)}">
        <div class="result-vendor">${compareBox(p,h)}<span class="offer-picture">${icon(p.market)}</span>
          <div><strong>${h(p.supplier_name)} · ${h(p.specification.gpu_model)}</strong>
            <small>${h(p.specification.physical_region) || msg("buyer.confirm_region")} · ${availableText(p)}</small></div></div>
        <strong class="catalog-amount">${p.unit === "GPU_HOUR" ? rate(p,p.unit_price) + " / " + msg("unit.gpu_hour") : msg("listing.inquire")}</strong>
        <span class="eligibility ${approved ? "eligible" : "blocked"}">${approved ? msg("plan.available") : reason}</span>
        <a class="${approved ? "primary" : "secondary"}" href="#product/${encodeURIComponent(p.id)}${approved ? "/quote" : ""}">${approved ? msg("plan.see") : msg("market.details")} ${glyph("arrow-up-right")}</a>
      </article>`;
    }).join("") || `<p class="empty-state">${msg("market.empty")}</p>`);
    sync();
    results.querySelectorAll("article").forEach((row,i) => showCover(ctx, row.querySelector(".market-symbol"),rows[i]));
  }
  function draw() {
    const values = state.values;
    values.model = fields.model.value;
    values.gpu = fields.gpu.value;
    const api = models.find(p => p.id === values.model);
    const gpu = gpus.find(p => p.id === values.gpu);
    const facts = [
      [msg("plan.task"),tasks[values.task]], [msg("product.model"),api ? h(api.specification.model) : msg("market.empty")],
      [msg("store.monthly_in") + " · Token",decimal(values.monthly_input)],
      [msg("store.monthly_out") + " · Token",decimal(values.monthly_output)],
      [msg("region.required"),countries[values.required_deployment_country] ?? msg("market.any")],
      [msg("plan.rental"),msg("unit.gpu_count",{count:values.gpu_count})+" × "+msg("plan.hours",{hours:values.duration_hours})],
    ];
    markup(summary,facts.map(([key,value]) => `<div><dt>${key}</dt><dd>${value}</dd></div>`).join(""));
    markup(cards, planCard(h,api,values,true) + planCard(h,gpu,values,false));
    setText(panel.querySelector("[data-guide]"), guides[values.task]);
    matches();
  }
  function describeChoice(field) {
    const description = form.querySelector("#plan-" + field.name);
    description.textContent = field.value ? field.selectedOptions[0].textContent : "";
  }
  function select(field, list, current, fallback) {
    const entries = Object.fromEntries(list.map(p => [h(p.id),
      h([p.specification.model ?? p.specification.gpu_model, p.specification.model_version, p.currency, p.supplier_name, p.name].filter(Boolean).join(" · "))]));
    markup(field, list.length ? options(entries, current in entries ? current : fallback?.id, false) : `<option value="">${msg("market.empty")}</option>`);
    describeChoice(field);
  }
  async function update(id) {
    try {
      const next = readUsage(form);
      const common = next.required_deployment_country ? {required_deployment_country:next.required_deployment_country} : {};
      const [api, gpu] = await Promise.all([
        offers(ctx, "TOKEN_API", {...common, monthly_input:next.monthly_input, monthly_output:next.monthly_output}),
        offers(ctx, "COMPUTE", {...common, starts_at:next.starts_at, duration_hours:next.duration_hours}),
      ]);
      if (seq !== id || !ctx.current()) return;
      const relevant = p => !p.market_info?.industry || p.market_info.industry === state.industry;
      models = api.filter(relevant);
      gpus = gpu.filter(relevant);
      state.values = next;
      select(fields.model, models, state.model ?? values.model, models.find(p => !restriction(p) && p.monthly_estimate != null));
      select(fields.gpu, gpus, state.gpu ?? values.gpu, gpus.find(ready));
      setText(note,"");
      draw();
    } catch (error) {
      if (seq !== id || !ctx.current()) return;
      expand(true);
      setText(note,errorText(error));
      cards.replaceChildren();
      results.replaceChildren();
      setText(panel.querySelector("[data-match-count]"),"");
    } finally {
      if (seq === id) cards.inert = results.inert = bar.inert = false;
    }
  }
  function refresh() {
    const id = ++seq;
    cards.inert = results.inert = bar.inert = true;
    setText(note,msg("market.searching"));
    clearTimeout(timer);
    timer = setTimeout(() => update(id),180);
  }
  form.onsubmit = e => e.preventDefault();
  function chooseIndustry(key) {
    const changed = state.industry !== key;
    state.industry = fields.task.value = key;
    history.replaceState({...history.state, industry:key}, "");
    buttons.forEach(button => button.setAttribute("aria-pressed",String(button.dataset.industry === key)));
    if (changed) {
      state.model = state.gpu = "";
      refresh();
    }
  }
  chooseIndustry(state.industry);
  buttons.forEach(button => button.onclick = () => chooseIndustry(button.dataset.industry));
  form.oninput = e => {
    const key = e.target.name;
    if (key === "task") return chooseIndustry(fields.task.value);
    if (["model","gpu"].includes(key)) {
      state[key] = e.target.value;
      describeChoice(e.target);
      if (cards.inert) {
        // The pending estimate will use the latest selection.
        cards.replaceChildren();
        return;
      }
      if (state.values && cards.childElementCount) return draw();
    }
    refresh();
  };
  search.oninput = () => { state.term = search.value; if (gpus && cards.childElementCount) matches(); };
  panel.querySelector("[data-available]").onchange = e => { state.only = e.target.checked; if (gpus && cards.childElementCount) matches(); };
  const summary = panel.querySelector(".plan-summary");
  const adjust = panel.querySelector("[data-adjust]");
  function expand(show) {
    state.expanded = show;
    adjust.setAttribute("aria-expanded",String(show));
    form.hidden = !show;
    summary.hidden = show;
    markup(adjust,glyph("sliders-horizontal") + (show ? msg("plan.close") : msg("plan.adjust")));
  }
  adjust.onclick = () => expand(form.hidden);
  expand(Boolean(state.expanded));
  panel.querySelector(".plan-regions a").onclick = () => { ctx.marketSearch.regionReturn = "market/solutions"; };
  results.onclick = e => {
    const row = e.target.closest("a")?.closest("[data-match]");
    if (row) ctx.marketSearch.conditions = {ids:[row.dataset.match],query:rentalTerms()};
  };
  cards.onclick = e => {
    const kind = e.target.closest("[data-open-market]")?.dataset.openMarket;
    if (!kind) return;
    const {monthly_input,monthly_output,starts_at,duration_hours,required_deployment_country} = state.values;
    const query = kind === "TOKEN_API" ? {monthly_input,monthly_output} : {starts_at,duration_hours};
    if (required_deployment_country) query.required_deployment_country = required_deployment_country;
    const item = kind === "TOKEN_API" ? models.find(p=>p.id === fields.model.value) : gpus.find(p=>p.id === fields.gpu.value);
    query.industry = state.industry;
    if (item?.market_info?.industry === state.industry) query.q = item.specification.model ?? item.specification.gpu_model;
    ctx.marketSearch[kind] = {query, selected:ctx.marketSearch[kind]?.selected};
  };
  ctx.viewSignal.addEventListener("abort",()=>clearTimeout(timer),{once:true});
  setText(note,msg("market.searching"));
  await update(++seq);
});
