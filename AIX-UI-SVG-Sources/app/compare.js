import { amount, decimal, errorText, locale, markup, msg, setLanguage, setText, dateText } from "./i18n.js";
import { rates, availableText, estimateArgs, rateText } from "./listing.js";
import { discrete, price, usageUnits, readUsage, rentalCost, usageFields } from "./pricing.js";
import { showCover } from "./product-ui.js";
import { eligibilityNote, region, requiredRegion, restriction } from "./regions.js";

const noData = msg("buyer.nodata");
const inquire = msg("listing.inquire");

function column(ctx, p, id, trust, values) {
  const h = ctx.escape;
  const remove = `<button type="button" class="secondary compare-remove" data-remove="${h(id)}" aria-label="${msg("market.remove")} ${h(p?.name ?? id)}">×</button>`;
  if (!p) return `<article><div>${remove}${msg("error.listing_unavailable")}<small>${h(id)}</small></div></article>`;
  const s = p.specification;
  const info = p.market_info ?? {};
  const gpu = p.market === "COMPUTE";
  const observed = key => {
    const m = trust?.metrics.find(item => item.key === key);
    if (m?.value == null || !m.sample_count) return noData;
    return msg("trust.metric_sample", {value:m.value + (key.endsWith("rate") ? "%" : ""), count:m.sample_count});
  };
  const cost = gpu ? rentalCost(p,values) : p.monthly_estimate;
  const specs = gpu ? [
    [msg("store.model"),h(s.gpu_model) + " · " + decimal(s.vram_gb) + " GB"],
    [msg("listing.available"),availableText(p)],
    [msg("market.location"),h(s.physical_region) || msg("buyer.confirm_region")],
    [msg("plan.period"),cost == null ? inquire : amount(cost,p.currency)],
    [msg("compare.latency"),noData], [msg("compare.uptime"),noData], [msg("compare.minimum"),inquire],
    ["SLA",inquire], [msg("compare.support"),inquire],
    [msg("trust.metric.compute_sla_breaches"),observed("compute_sla_breaches")],
  ] : [
    [msg("product.model"),h(s.model) + " · " + h(s.model_version)],
    [msg("listing.window"),info.context_window ? decimal(info.context_window) : noData],
    [msg("market.location"),h(info.deployment_region) || msg("buyer.confirm_region")],
    [msg("listing.monthly"),cost == null ? inquire : amount(cost,p.currency)],
    [msg("listing.basis"),rates[info.rate_unit] || inquire],
    [msg("listing.input"),rateText(info.input_price,p.currency)],
    [msg("listing.output"),rateText(info.output_price,p.currency)],
    [msg("trust.metric.token_success_rate"),observed("token_success_rate")],
    [msg("trust.metric.token_success_p95_ms"),observed("token_success_p95_ms")],
    [msg("trust.metric.token_stream_first_content_p95_ms"),observed("token_stream_first_content_p95_ms")],
  ];
  const evidence = trust?.evidence.filter(item => item.status === "ACTIVE") ?? [];
  const labels = {TOKEN_AUTHORIZATION:msg("trust.authorization"),COMPUTE_RIGHTS:msg("trust.ownership"),
    GPU_POOL_OWNERSHIP:msg("trust.pool_ownership"), GPU_POOL_BENCHMARK:msg("trust.pool_benchmark"), BENCHMARK:msg("trust.benchmark")};
  const status = restriction(p) || (ctx.purchaseBlocked && msg("store.restricted")) || (p.available_gpus === 0 ? msg("store.full_window") :
    p.available_gpus != null && p.available_gpus < Number(values.gpu_count) ? msg("plan.insufficient") : msg("store.listed"));
  specs.push([msg("region.confirmed"),region(p.eligibility?.deployment_country)],
    [msg("product.region"),h(p.service_region)], [msg("trust.evidence"),[...new Set(evidence.map(e=>labels[e.kind]))].join(" · ") || noData],
    [msg("store.status"),status], [msg("listing.rule"),p.unit === "GPU_HOUR" ? msg("listing.gpu_rule") : msg("listing.unit_rule")]);
  return `<article data-compare-product="${h(id)}">
    <div class="compare-photo"><span>${msg("buyer.missing_cover")}</span>${remove}</div>
    <header><h3>${h(p.supplier_name)}</h3><p>${h(p.name)}</p><small class="compare-id">${h(id)}</small>${eligibilityNote(p)}</header>
    <div><small>${msg("store.billing")}</small><br><strong class="catalog-amount">${amount(price(p.unit_price), p.currency)}</strong><br>/ ${usageUnits[p.unit]}</div>
    <a class="secondary" href="#product/${encodeURIComponent(id)}">${msg("market.details")}</a>
    ${specs.map(([key,value])=>`<div class="compare-fact"><small>${key}</small><strong>${value}</strong></div>`).join("")}
  </article>`;
}

function batchForm(ctx, holder, products, values) {
  const h = ctx.escape;
  const count = products.length;
  const scheduled = p => p.unit === "GPU_HOUR";
  const blocked = products.some(p => !p || restriction(p) ||
    (scheduled(p) && (p.available_gpus == null || p.available_gpus < Number(values.gpu_count))));
  if (blocked || ctx.purchaseBlocked) {
    markup(holder,`<p class="muted">${ctx.purchaseBlocked || msg("compare.blocked")}</p>`);
    return;
  }
  markup(holder, `<button type="button" class="primary" data-batch>${msg("compare.batch",{count})}</button>
    <p class="muted">${msg("compare.separate",{count})}</p>
    <form data-batch-form hidden>
      <strong>${msg("rfq.buyer",{name:ctx.organizationName})}</strong>
      ${requiredRegion(values.required_deployment_country)}
      ${products.map(p=>`<label>${h(p.supplier_name)} · ${h(p.name)}
        ${scheduled(p) ? `<span>${msg("unit.gpu_count",{count:values.gpu_count})} · ${msg("store.rental",{start:dateText(values.starts_at),hours:values.duration_hours})}</span>` :
          `${msg("rfq.quantity_label",{unit:usageUnits[p.unit]})}<input name="${h(p.id)}" type="number" min="${discrete.has(p.unit) ? 1 : 0.001}" max="999999999.999" step="${discrete.has(p.unit) ? 1 : 0.001}" required>`}</label>`).join("")}
      <label>${msg("rfq.requirements")}<textarea name="requirements" maxlength="3000" required></textarea></label>
      <button type="submit" class="primary">${msg("compare.confirm",{count})}</button>
    </form>
    <div data-outcomes aria-live="polite"></div>`);
  const form = holder.querySelector("form");
  holder.querySelector("[data-batch]").onclick = e => {
    e.target.hidden = true;
    form.hidden = false;
    form.querySelector("input,textarea").focus();
  };
  ctx.bind(form, async fields => {
    const requirements = fields.requirements.trim();
    if (!requirements) throw new Error(msg("error.required"));
    const results = holder.querySelector("[data-outcomes]");
    const dialog = holder.closest("dialog");
    const stop = e => e.preventDefault();
    dialog.addEventListener("cancel",stop);
    dialog.querySelector(".store-heading").inert = true;
    const body = holder.closest("[data-compare]");
    body.querySelector("[data-clear-all]").disabled = true;
    body.querySelector("[data-usage]").inert = body.querySelector(".compare-columns").inert = true;
    form.hidden = true;
    setText(results,msg("compare.sending"));
    const lines = [];
    for (const p of products) {
      if (!ctx.current()) break;
      const request = {organization_id:ctx.organizationId, product_id:p.id, requirements};
      if (values.required_deployment_country) request.required_deployment_country = values.required_deployment_country;
      if (scheduled(p)) request.compute_schedule = {gpu_count:Number(values.gpu_count),
        starts_at:values.starts_at,duration_hours:Number(values.duration_hours)};
      else request.quantity = fields[p.id];
      try {
        const rfq = await ctx.api("/rfqs",{method:"POST",body:request});
        lines.push(`<a href="#rfqs/${encodeURIComponent(rfq.id)}">${h(p.name)} · ${msg("rfq.view")} →</a>`);
      } catch (error) {
        lines.push(`<p role="alert">${h(p.name)} · ${errorText(error)}</p>`);
      }
    }
    markup(results, lines.join(""));
    dialog.removeEventListener("cancel",stop);
    dialog.querySelector(".store-heading").inert = false;
    body.querySelector("[data-clear-all]").disabled = false;
    body.querySelector("[data-usage]").inert = body.querySelector(".compare-columns").inert = false;
  });
}

export async function comparison(ctx, modal, market, selected, query, sync) {
  const body = modal.querySelector("[data-compare]");
  const gpu = market === "COMPUTE";
  const initial = {...estimateArgs(query),gpu_count:query.gpu_count ?? 1};
  if (gpu && !initial.duration_hours) initial.duration_hours = 24;
  markup(body, `<div class="compare-controls">
    <button class="secondary" type="button" data-clear-all>${msg("market.clear_comparison")}</button>
    <select data-language aria-label="${msg("account.language")}"><option value="zh-CN">简体中文</option><option value="en">English</option></select>
    </div>
    <details class="compare-tune">
      <summary>${msg("plan.adjust")}</summary>
      <form data-usage>${usageFields(initial,market)}</form>
    </details>
    <div data-compare-status role="status"></div>
    <div class="compare-columns" tabindex="0" role="region" aria-label="${msg("market.compare")}"></div>
    <div class="batch-rfq"></div>
    <p class="muted">${gpu ? msg("plan.disclaimer") : msg("listing.nonbinding")} ${msg("compare.observed")}</p>`);
  const form = body.querySelector("form");
  const language = body.querySelector("[data-language]");
  language.value = locale;
  language.onchange = () => setLanguage(language.value);
  const columns = body.querySelector(".compare-columns");
  const batch = body.querySelector(".batch-rfq");
  const status = body.querySelector("[data-compare-status]");
  const observations = new Map();
  let seq = 0, timer;
  body.querySelector("[data-clear-all]").onclick = () => {
    selected.clear();
    sync();
    modal.close();
  };
  async function load(current) {
    const ids = [...selected];
    try {
      const values = readUsage(form);
      const params = new URLSearchParams({market, ids:ids.join(","), ...estimateArgs(values)});
      if (query.required_deployment_country) {
        values.required_deployment_country = query.required_deployment_country;
        params.set("required_deployment_country",query.required_deployment_country);
      }
      const {items} = await ctx.api("/market/offers?" + params);
      const products = ids.map(id => items.find(item => item.id === id));
      await Promise.all(items.map(async p => {
        if (!observations.has(p.id)) {
          const trust = await ctx.api("/products/" + encodeURIComponent(p.id) + "/trust").catch(() => null);
          observations.set(p.id,trust);
        }
      }));
      if (!modal.open || current !== seq) return;
      markup(columns,ids.map((id,i)=>column(ctx,products[i],id,observations.get(id),values)).join(""));
      columns.querySelectorAll("article").forEach((el,i) => {
        if (products[i]) showCover(ctx, el.querySelector(".compare-photo span"),products[i]);
        el.querySelector("[data-remove]").onclick = () => {
          selected.delete(ids[i]);
          sync();
          if (selected.size < 2) modal.close();
          else refresh();
        };
      });
      columns.onclick = e => {
        if (e.target.closest("a")) ctx.marketSearch.conditions = {ids,query:values};
      };
      setText(status,gpu ? msg("unit.gpu_count",{count:values.gpu_count})+" · "+
        msg("store.rental",{start:dateText(values.starts_at),hours:values.duration_hours}) :
        msg("listing.volumes",{incoming:decimal(values.monthly_input),outgoing:decimal(values.monthly_output)}));
      batchForm(ctx,batch,products,values);
      setText(modal.querySelector("h2"),msg("store.compare")+" ("+selected.size+")");
    } catch (error) {
      if (modal.open && current === seq) {
        columns.replaceChildren();
        setText(status,errorText(error));
      }
    } finally {
      if (current === seq) columns.inert = false;
    }
  }
  function refresh() {
    const current = ++seq;
    clearTimeout(timer);
    columns.inert = true;
    batch.replaceChildren();
    setText(status,msg("market.searching"));
    timer = setTimeout(()=>load(current),160);
  }
  form.onsubmit = e => e.preventDefault();
  form.oninput = refresh;
  modal.addEventListener("close",()=>clearTimeout(timer),{once:true});
  await load(++seq);
}
