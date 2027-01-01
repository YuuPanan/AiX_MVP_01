import { msg, decimal, amount, markup, dateText, errorText, setText } from "./i18n.js";

import { region, restriction, reviewLink, selectedConditions } from "./regions.js";
import { rememberRental } from "./navigation.js";
import { bindEstimate } from "./pricing.js";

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

function tabs(panel) {
  const buttons = [...panel.querySelectorAll("[data-product-tab]")];
  const sections = panel.querySelectorAll("[data-fact-panel]");
  function show(index) {
    buttons.forEach((button,i) => {
      button.tabIndex = i === index ? 0 : -1;
      button.setAttribute("aria-selected",String(i === index));
      sections[i].hidden = i !== index;
    });
  }
  buttons.forEach((button,i) => {
    button.onclick = () => show(i);
    button.onkeydown = event => {
      const next = {Home:0,End:buttons.length-1,ArrowLeft:(i+buttons.length-1)%buttons.length,ArrowRight:(i+1)%buttons.length}[event.key];
      if (next == null) return;
      event.preventDefault();
      show(next);
      buttons[next].focus();
    };
  });
  show(0);
}

function productPanels(ctx, p, args, unit, blocked) {
  const h = ctx.escape;
  const gpu = p.market === "COMPUTE";
  const info = p.market_info ?? {};
  const spec = p.specification;
  const deployed = (gpu ? spec.physical_region : info.deployment_region);
  const time = args.starts_at ? msg("store.rental",{start:dateText(args.starts_at),hours:args.duration_hours}) : "";
  const service = p.eligibility?.service_countries;
  const location = [
    [msg("region.registered"),region(p.eligibility?.supplier_country)],
    [msg("vendor.services"),service == null ? msg("buyer.confirm_region") : service.map(region).join(" · ") || msg("region.no_service")],
    [msg("market.location"),h(deployed) || msg("buyer.confirm_region")],
    [msg("region.confirmed"),region(p.eligibility?.deployment_country)],
  ];
  const specRows = gpu ? [
    [msg("product.gpu_model"),h(spec.gpu_model)],
    [msg("product.count"),decimal(spec.gpu_count)],
    [msg("product.memory"),spec.vram_gb != null ? decimal(spec.vram_gb)+" GB" : null],
    [msg("product.physical_region"),h(spec.physical_region) || msg("buyer.confirm_region")],
  ] : [
    [msg("product.model"),h(spec.model)], [msg("product.version"),h(spec.model_version)],
    [msg("product.model_type"),spec.api_type === "IMAGE" ? msg("product.image") : msg("product.text")],
    [msg("listing.window"),info.context_window && decimal(info.context_window)],
  ];
  const overview = gpu ? [
    [msg("product.gpu_model"),h(spec.gpu_model)],
    [msg("product.gpu_specs"),msg("product.gpu_summary",{count:spec.gpu_count,memory:spec.vram_gb})],
    [msg("listing.available"),availableText(p)],
  ] : [specRows[0],specRows[1],specRows[3]];
  if (info.industry) overview.push([msg("listing.industry"),industries[info.industry]]);
  const pricing = [
    [msg("product.price"),amount(p.unit_price,p.currency)+" / "+h(unit)],
    [msg("listing.rule"),p.unit === "GPU_HOUR" ? msg("listing.gpu_rule") : msg("listing.unit_rule")],
  ];
  if (!gpu && spec.api_type === "TEXT") pricing.push(
    [msg("listing.basis"),rates[info.rate_unit] || msg("listing.inquire")],
    [msg("listing.input"),rateText(info.input_price,p.currency)],
    [msg("listing.output"),rateText(info.output_price,p.currency)]);
  const estimate = args.monthly_input != null ? `<p>${msg("listing.volumes",{incoming:decimal(args.monthly_input),outgoing:decimal(args.monthly_output)})}</p>
    <strong>${msg("listing.monthly")} · ${p.monthly_estimate == null ? msg("listing.cannot") : amount(p.monthly_estimate,p.currency)}</strong>` : "";
  const facts = rows => `<dl>${rows.map(([key,value]) => `<div><dt>${key}</dt><dd>${value || msg("common.not_provided")}</dd></div>`).join("")}</dl>`;
  const stock = gpu ? [[msg("listing.registered"),p.registered_gpus == null ? null : decimal(p.registered_gpus)],
    [msg("listing.available"),availableText(p)]] : [];
  const check = p.unit === "GPU_HOUR" ? `<form data-check-time>
    <label>${msg("rfq.local_start")}<input type="datetime-local" name="check_start" required></label>
    <label>${msg("rfq.hours")}<input type="number" name="check_hours" value="${args.duration_hours || 24}" required min="1" max="2160"></label>
    <button class="secondary" type="submit">${msg("vendor.check")}</button>
    <output role="status"></output>
  </form>` : "";
  const groups = [
    ["overview",msg("vendor.overview"),`<h3>${msg("product.specifications")}</h3>${facts(overview)}${estimate}`],
    ["spec",msg("vendor.spec"),facts(specRows)],
    ["pricing",msg("vendor.price"),`${facts(pricing)}${estimate}<small>${msg("listing.nonbinding")}</small>`],
    ["availability",msg("vendor.availability"),`${facts([...location,...stock])}<p>${time}</p>
      ${gpu ? `<small>${msg("listing.capacity_hint")}</small>` : ""}${check}`],
    ["reviews",msg("vendor.reviews"),`<h3>${msg("vendor.reviews_empty")}</h3><p class="muted">${msg("vendor.no_rating")}</p>`],
  ];
  return `<div class="product-locations"><span>${msg("market.service_region",{region:p.service_region})}</span>
    <span>${msg("market.location")} · ${h(deployed) || msg("buyer.confirm_region")}</span>
    ${blocked ? "" : `<strong>${gpu ? availableText(p) : msg("store.listed")}</strong>`}</div>
    <div role="tablist" class="product-tabs" aria-label="${msg("product.details")}">
    ${groups.map(([id,label])=>`<button type="button" role="tab" id="tab-${id}" aria-controls="fact-${id}" data-product-tab="${id}">${label}</button>`).join("")}
    </div>${groups.map(([id,,body])=>`<section role="tabpanel" tabindex="0" id="fact-${id}" aria-labelledby="tab-${id}" data-fact-panel="${id}">${body}</section>`).join("")}`;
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

async function offerFor(ctx, product, params, signal = ctx.viewSignal) {
  const query = new URLSearchParams({market:product.market,ids:product.id,...params});
  const required = selectedConditions(ctx, product.id).required_deployment_country;
  if (required) query.set("required_deployment_country",required);
  const {items} = await ctx.api("/market/offers?" + query, {
    signal: AbortSignal.any?.([ctx.viewSignal, signal, AbortSignal.timeout(10000)]) ?? signal,
  });
  return items.find(p => p.id === product.id);
}

export function capacityText(available, requested) {
  if (available == null) return msg("capacity.unknown");
  const key = available < requested ? "capacity.short" : "capacity.enough";
  return msg(key, { available: decimal(available), requested: decimal(requested) });
}

function watchCapacity(ctx, form, product) {
  const { starts_at, duration_hours, gpu_count } = form.elements;
  const estimate = form.querySelector(".figma-estimate");
  markup(estimate, '<p data-capacity-preview role="status"></p>', "beforeend");
  const output = estimate.querySelector("[data-capacity-preview]");
  const group = form.closest("details");
  let request, timer;
  function cancel() {
    clearTimeout(timer);
    request?.abort();
  }
  function update() {
    cancel();
    output.textContent = "";
    if (group && !group.open) return;
    if (![starts_at, duration_hours, gpu_count].every(field => field.validity.valid)) return;
    const start = new Date(starts_at.value);
    if (!(start > Date.now())) return setText(output, msg("store.rental_future"));
    const count = gpu_count.valueAsNumber;
    const params = { starts_at: start.toISOString(), duration_hours: duration_hours.value };
    setText(output, msg("common.loading"));
    request = new AbortController();
    const {signal} = request;
    timer = setTimeout(async () => {
      const offer = await offerFor(ctx, product, params, signal).catch(() => null);
      if (!ctx.current() || signal.aborted) return;
      const stock = offer?.available_gpus;
      output.classList.toggle("notice", stock == null || stock < count);
      setText(output, capacityText(stock, count));
    }, 240);
  }
  for (const field of [starts_at, duration_hours, gpu_count]) field.addEventListener("input", update);
  group?.addEventListener("toggle", update);
  ctx.viewSignal.addEventListener("abort", cancel, { once: true });
  update();
}

export async function detailFacts(ctx, product, panel, unit, offerForWindow) {
  const query = selectedConditions(ctx, product.id);
  const args = estimateArgs(query);
  const facts = panel.querySelector("[data-listing-facts]");
  const offer = params => offerFor(ctx, product, params);
  let item = offerForWindow, failed = false;
  if (!item && (product.market === "COMPUTE" || args.monthly_input != null)) {
    markup(facts, `<p class="loading" role="status">${msg("common.loading")}</p>`);
    try { item = await offer(args); }
    catch { failed = true; }
  }
  if (!ctx.current()) return;
  const p = item ?? product;
  const blocked = restriction(p) || ctx.purchaseBlocked;
  markup(facts,(failed ? `<p role="alert">${msg("listing.details_error")}</p>` : "") + productPanels(ctx,p,args,unit,blocked));
  tabs(facts);
  const form = facts.querySelector("[data-check-time]");
  if (!form) return;
  const start = args.starts_at ? new Date(args.starts_at) : new Date(Date.now()+48*3600000);
  form.elements.check_start.value = new Date(+start - start.getTimezoneOffset()*60000).toISOString().slice(0,16);
  ctx.bind(form,async fields => {
    if (!(Date.parse(fields.check_start) > Date.now())) throw new Error(msg("store.rental_future"));
    const window = {starts_at:new Date(fields.check_start).toISOString(),duration_hours:fields.check_hours};
    const latest = await offer(window);
    if (!ctx.current()) return;
    if (!latest) throw new Error(msg("error.listing_unavailable"));
    ctx.marketSearch.conditions = {ids:[product.id],query:{...query,...window}};
    rememberRental(ctx.marketSearch.conditions.query);
    const rfq = panel.querySelector("[data-rfq]");
    if (rfq) {
      useRentalWindow(ctx,rfq);
      rfq.elements.duration_hours.dispatchEvent(new Event("input", { bubbles: true }));
    }
    await detailFacts(ctx,product,panel,unit,latest);
    facts.querySelector("[data-product-tab=availability]").click();
    setText(facts.querySelector("output"),msg("vendor.checked",{stock:availableText(latest)}));
  });
}

export function inquiryBlock(ctx, product) {
  if (product.paused_at || product.status === "DRAFT") return msg("error.listing_unavailable");
  const draft = selectedConditions(ctx, product.id).renewal;
  if (draft && ctx.productBack.back.startsWith("#orders/") && (
    product.market !== "COMPUTE" || draft.unit !== product.unit || draft.supplier !== product.supplier_id ||
    (draft.gpu_model && draft.gpu_model !== product.specification?.gpu_model)
  )) return msg("error.product_changed");
  return ctx.purchaseBlocked || restriction(product);
}

export function bindBlockedInquiry(ctx, panel, blocked, product) {
  if (!blocked) return;
  const button = panel.querySelector("[data-blocked-inquiry]");
  const review = blocked === restriction(product) && reviewLink(product);
  const origin = () => { ctx.marketSearch.regionReturn = "product/" + encodeURIComponent(product.id); };
  markup(button.parentElement, `<p class="muted" data-first-contact-hint>${msg("vendor.contact_rule")} ${review || ""}</p>`, "beforebegin");
  panel.querySelector("[data-review-path]")?.addEventListener("click", origin);
  const explain = (contact = false) => {
    const title = contact ? msg("vendor.contact") : msg("workspace.inquiry_failed");
    const message = contact ? `${msg("vendor.first_item")} ${blocked}` : blocked;
    if (!review || ctx.productBack.back.startsWith("#orders/")) {
      return ctx.showPurchaseIssue(blocked, title);
    }
    ctx.showNotice(title, message, msg("region.next"), () => {
      origin();
      ctx.route("profile/regions");
    });
  };
  button.addEventListener("click", () => explain());
  if (location.hash.endsWith("/quote")) explain();
  return explain;
}

export function bindInquiry(ctx, form, product, scheduled) {
  const query = selectedConditions(ctx, product.id);
  const draft = query.renewal;
  if (draft && ctx.productBack?.back.startsWith("#orders/")) {
    const previous = ctx.productBack.back.split("/")[1];
    markup(form, `<p class="notice" data-renewal-draft>${msg("renewal.draft", { id: previous.slice(0,8).toUpperCase() })}</p>`, "afterbegin");
    if (scheduled) {
      form.elements.starts_at.value = "";
      form.elements.gpu_count.value = query.gpu_count ?? "";
      form.elements.duration_hours.value = query.duration_hours ?? "";
    } else form.elements.quantity.value = draft.quantity;
  }
  if (scheduled && query.reschedule) {
    markup(form, `<p class="notice" data-reschedule-draft>${msg("capacity.draft")}</p>`, "afterbegin");
    form.elements.gpu_count.value = query.gpu_count;
    form.elements.duration_hours.value = query.duration_hours;
    form.elements.starts_at.value = "";
  }
  if (scheduled) useRentalWindow(ctx, form);
  bindEstimate(form, product, scheduled);
  if (scheduled) watchCapacity(ctx, form, product);
  ctx.bind(form, async fields => {
    const body = { organization_id: ctx.organizationId, product_id: product.id, requirements: fields.requirements.trim() };
    if (scheduled) {
      const start = new Date(fields.starts_at);
      if (!Number.isFinite(start.getTime())) throw new Error(msg("rfq.invalid_start"));
      if (start <= Date.now()) throw new Error(msg("store.rental_future"));
      body.compute_schedule = {
        gpu_count: Number(fields.gpu_count), starts_at: start.toISOString(), duration_hours: Number(fields.duration_hours),
      };
    } else body.quantity = fields.quantity;
    await ctx.submitInquiry(body);
  });
}

function useRentalWindow(ctx, form) {
  const query = selectedConditions(ctx, location.hash.split("/")[1]);
  const { starts_at, duration_hours } = estimateArgs(query);
  if (!starts_at || !form?.elements.starts_at) return;
  const start = new Date(starts_at);
  form.elements.starts_at.value = new Date(start.getTime() - start.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  form.elements.duration_hours.value = duration_hours;
  if (query.gpu_count) form.elements.gpu_count.value = query.gpu_count;
}

export function bindContact(ctx, panel, supplierId, productId, firstContact) {
  panel.querySelector("[data-seller]")?.addEventListener("click", () => {
    ctx.marketSearch.portfolio = {supplierId, query:selectedConditions(ctx,productId)};
  });
  const button = panel.querySelector("[data-contact]");
  button.onclick = async () => {
    button.disabled = true;
    try {
      const [thread] = await ctx.api(ctx.scoped("/rfqs",{supplier_id:supplierId, product_id:productId, limit:1}));
      if (!ctx.current()) return;
      if (thread && thread.buyer_organization_id === ctx.organizationId && (!productId || thread.product_id === productId)) {
        ctx.route("messages/" + encodeURIComponent(thread.id));
      } else firstContact();
    } catch (error) {
      if (ctx.current()) ctx.notify(errorText(error));
    } finally {
      button.disabled = false;
    }
  };
}
