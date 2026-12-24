import { msg, markup, amount } from "./i18n.js";
import { restriction, eligibilityNote, productPath, requiredRegion, selectedConditions } from "./regions.js";
import { bindContact, detailFacts, useRentalWindow } from "./listing.js";
import { art, icon } from "./navigation.js";
import { showCover } from "./product-ui.js";
import { discrete, price, bindEstimate } from "./pricing.js";

const units = { GPU_HOUR: msg("unit.gpu_per_hour"), INPUT_TOKEN: msg("unit.input_token"), OUTPUT_TOKEN: msg("unit.output_token"), TOKEN: 'Token', REQUEST: msg("unit.per_request"), IMAGE: msg("unit.per_image"), SECOND: msg("unit.second"), INSTANCE: msg("unit.instance"), RESERVATION: msg("unit.reservation"), SERVICE: msg("unit.service") };
const idPart = encodeURIComponent;
const firstDate = () => {
  const date = new Date(Date.now() + 48 * 3600000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0,16);
};
const quoteLink = (id) => '#product/' + idPart(id) + '/quote';
const productLink = (id) => '#product/' + idPart(id);
export async function mobileProduct(ctx,id,quote,renderTrust) {
  const h = ctx.escape;
  const p = await ctx.api(productPath(ctx,id));
  const vendor = await ctx.api('/suppliers/' + idPart(p.supplier_id) + '/public-profile');
  const blocked = p.paused_at || p.status === 'DRAFT'
    ? msg("error.listing_unavailable") : restriction(p) || ctx.purchaseBlocked;
  const canQuote = !blocked;
  const scheduled = p.market === 'COMPUTE' && p.unit === 'GPU_HOUR';
  const unit = units[p.unit] ?? p.unit;
  const cost = amount(price(p.unit_price), p.currency) + ' / ' + h(unit);
  const panel = ctx.mountMobile({
    title:quote && canQuote ? msg("rfq.create") : msg("product.details"),
    ...(quote && canQuote ? {back:productLink(id)} : ctx.productBack), hideNav:true,
  });
  const verified = vendor.verified ? `<span class="figma-verified">${msg("product.verified")}</span>` : '';
  if (!quote || !canQuote) {
    markup(panel, `<figure class="figma-hero"><img src="${art('product.jpg')}" alt="${msg("product.illustration")}" width="342" height="160"></figure>` +
      '<h2 class="figma-product-name">' + h(p.name) + '</h2><p class="figma-price">' + cost + '</p>' +
      `<p class="figma-muted"><a data-seller href="#market/suppliers/${idPart(p.supplier_id)}">${h(vendor.name)}</a> ${verified}</p>
       ${eligibilityNote(p)}<section data-listing-facts></section>
       <details class="figma-trust" data-trust><summary>${msg("product.trust")}</summary><div data-trust-content></div></details>
       <div class="figma-actions"><button type="button" class="figma-quiet" data-contact>${msg("vendor.contact")}</button>
       ${canQuote ? `<a class="figma-cta" href="${quoteLink(id)}">${msg("rfq.create")}</a>` :
          `<button type="button" class="figma-cta" data-blocked-inquiry>${msg("rfq.create")}</button>`}</div>`);
    bindContact(ctx,panel,p.supplier_id,id,() => {
      if (blocked) return ctx.showPurchaseIssue(blocked);
      ctx.marketSearch.firstContact = id;
      ctx.route("product/" + idPart(id) + "/quote");
    });
    showCover(panel.querySelector('.figma-hero img'), p);
    void detailFacts(ctx, p, panel, unit);
    panel.querySelector('[data-blocked-inquiry]')?.addEventListener('click', () => ctx.showPurchaseIssue(blocked));
    if (quote && blocked) ctx.showPurchaseIssue(blocked);
    const trust = panel.querySelector('[data-trust]');
    trust.addEventListener('toggle', () => {
      if (trust.open) void renderTrust(ctx, panel, id);
    });
    return;
  }
  const step = discrete.has(p.unit) ? '1' : '0.001';
  markup(panel, `<div class="figma-quote-product"><img src="${art('quote.jpg')}" alt="${msg("market.illustration")}" width="80" height="80"><div><h2>` + h(p.name) + '</h2><p class="figma-muted">' + h(vendor.name) + '</p><p class="figma-price">' + cost + '</p>' + verified + '</div></div>' +
    `<form class="figma-quote-form"><p data-procurement-subject>${msg("rfq.buyer", { name: ctx.organizationName })}</p>
      ${requiredRegion(selectedConditions(ctx,id).required_deployment_country)}` +
    (scheduled ? `<div class="figma-counter"><label for="aix-mobile-gpu">${msg("product.count")}</label><div><button type="button" class="figma-quiet" aria-label="${msg("rfq.gpu_minus")}" data-step="-1">` + icon('minus') + `</button><input id="aix-mobile-gpu" type="number" name="gpu_count" min="1" max="10000" value="1" required><button type="button" class="figma-quiet" aria-label="${msg("rfq.gpu_plus")}" data-step="1">` + icon('plus') + `</button></div></div><label>${msg("rfq.local_start")}<input type="datetime-local" name="starts_at" value="${firstDate()}" required></label><label>${msg("rfq.hours")}<input type="number" name="duration_hours" min="1" max="2160" value="24" required></label>` :
      `<label>${msg("rfq.quantity_label", { unit })}<input type="number" name="quantity" min="${step}" step="${step}" required></label>`) +
    `<aside class="figma-estimate"><div><strong>${msg("rfq.estimate")}</strong><output data-quote-estimate>${msg("estimate.incomplete")}</output></div><p>${msg("rfq.tax_hint")}</p></aside>` +
    `<label>${msg("rfq.additional")}<textarea name="requirements" maxlength="3000" ${scheduled ? '' : 'required'}></textarea></label>` +
    `<button type="submit" class="figma-cta">${msg("rfq.send")}</button></form>`);
  if (ctx.marketSearch.firstContact === id) {
    delete ctx.marketSearch.firstContact;
    markup(panel,`<p class="notice">${msg("vendor.first_item")}</p>`,"afterbegin");
  }
  showCover(panel.querySelector('.figma-quote-product img'), p);
  const form = panel.querySelector('form');
  if (scheduled) useRentalWindow(ctx, form);
  bindEstimate(form, p, scheduled);
  ctx.bind(form, async fields => {
    const body = {organization_id:ctx.organizationId,product_id:p.id,requirements:fields.requirements.trim()};
    if (scheduled) {
      const starts = new Date(fields.starts_at);
      if (!Number.isFinite(+starts)) throw new Error(msg("rfq.invalid_start"));
      body.compute_schedule = {gpu_count:Number(fields.gpu_count),starts_at:starts.toISOString(),duration_hours:Number(fields.duration_hours)};
    } else body.quantity = fields.quantity;
    await ctx.submitInquiry(body);
  });
}

