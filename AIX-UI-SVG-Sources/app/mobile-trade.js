import { msg, markup, setLabel, setText, amount } from "./i18n.js";
import { detailFacts, useRentalWindow } from "./listing.js";

const art = (name) => '/mobile/assets/' + name;
export const price = (value) => String(value).replace(/(\.\d*?[1-9])0+$/, '$1').replace(/\.0+$/, '');
const units = { GPU_HOUR: msg("unit.gpu_per_hour"), INPUT_TOKEN: msg("unit.input_token"), OUTPUT_TOKEN: msg("unit.output_token"), TOKEN: 'Token', REQUEST: msg("unit.per_request"), IMAGE: msg("unit.per_image"), SECOND: msg("unit.second"), INSTANCE: msg("unit.instance"), RESERVATION: msg("unit.reservation"), SERVICE: msg("unit.service") };
const discrete = new Set(['TOKEN','INPUT_TOKEN','OUTPUT_TOKEN','IMAGE','REQUEST','INSTANCE']);
const idPart = encodeURIComponent;
const firstDate = () => {
  const date = new Date(Date.now() + 48 * 3600000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0,16);
};
const quoteLink = (id) => '#product/' + idPart(id) + '/quote';
const productLink = (id) => '#product/' + idPart(id);
const icon = (name) => '<img class="figma-icon" src="' + art(name + '.svg') + '" alt="">';

export function productSpecs(p) {
  const s = p.specification;
  const specs = p.market === 'COMPUTE'
    ? [s.gpu_model, s.gpu_count && msg("unit.gpu_count", { count: s.gpu_count }), s.vram_gb && s.vram_gb + ` ${msg("unit.memory_per_gpu")}`]
    : [s.model, s.model_version];
  return specs.filter(Boolean);
}

export function coverButton(image, label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'cover-open';
  setLabel(button, 'aria-label', label || msg("cover.view"));
  button.setAttribute('aria-haspopup', 'dialog');
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6"/></svg>';
  button.prepend(image);
  button.onclick = () => {
    const dialog = document.createElement('dialog');
    dialog.className = 'cover-viewer';
    setLabel(dialog, 'aria-label', msg("cover.full"));
    markup(dialog, `<button type="button" class="secondary" autofocus>${msg("common.close")}</button><canvas role="img" aria-label="${msg("cover.label")}"></canvas>`);
    const canvas = dialog.querySelector('canvas');
    canvas.width = image.naturalWidth || image.width;
    canvas.height = image.naturalHeight || image.height;
    canvas.getContext('2d').drawImage(image, 0, 0);
    dialog.querySelector('button').onclick = () => dialog.close();
    dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
    dialog.onclose = () => {
      dialog.remove();
      button.focus({ preventScroll: true });
    };
    button.closest('.view').append(dialog);
    dialog.showModal();
  };
  return button;
}

export function showCover(placeholder, product) {
  if (!product.has_cover) return;
  // Reserve the same space before the image arrives so inquiry controls stay put.
  placeholder.closest('.product-hero, .figma-hero')?.classList.add('cover-slot');
  const image = new Image();
  image.className = 'cover-image';
  setLabel(image, "alt", msg("cover.label"));
  image.onload = () => {
    // Mobile results already link the whole card to the product.
    const label = placeholder.closest('[data-product-item]') ? msg("cover.for_product", { name: product.name }) : msg("cover.view");
    placeholder.replaceWith(placeholder.closest('a') ? image : coverButton(image, label));
  };
  // Browsers can reuse a decoded image within the same document even with no-store.
  image.src = '/api/v1/products/' + idPart(product.id) + '/cover?t=' + Date.now();
}

const navigationGlyphs = {
  company: '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 7h2m4 0h2M8 11h2m4 0h2M10 21v-6h4v6"/>',
  team: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 21v-2a6.5 6.5 0 0 1 13 0v2M16 5a3 3 0 1 1 0 6m2 3c2 .5 3.5 2 3.5 5v2"/>',
  security: '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M7 10V7a5 5 0 0 1 10 0v3m-5 4v3"/>',
  supply: '<rect x="3" y="3" width="18" height="8" rx="2"/><rect x="3" y="13" width="18" height="8" rx="2"/><path d="M7 7h.01M7 17h.01M11 7h6m-6 10h6"/>',
  market: '<path d="M4 10v11h16V10M3 10l2-6h14l2 6M3 10a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M9 21v-5h6v5"/>',
  rfqs: '<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M8 12h8m-8 4h5"/>',
  quotes: '<path d="M3 3h9l10 10-9 9L3 12Z"/><circle cx="8" cy="8" r="1.5"/>',
  orders: '<path d="M6 3h8l5 5v13H6zM14 3v5h5M9 12h7m-7 4h7"/>',
  monitor: '<rect x="2" y="3" width="20" height="15" rx="3"/><path d="m5 12 4-4 3 3 5-5 2 2M9 22h6m-3-4v4"/>',
  messages: '<path d="M20.5 11.5a8.5 8.5 0 0 1-12.3 7.6L4 20l.9-4.2a8.5 8.5 0 1 1 15.6-4.3ZM8 11.5h8m-8 3h5"/>',
  notifications: '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9m-8 12a2 2 0 0 0 4 0"/>',
  wallet: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M21 10h-5a2 2 0 0 0 0 4h5m-4-2h.01"/>',
  profile: '<circle cx="12" cy="7.5" r="3.5"/><path d="M4.5 21v-1.5a7.5 7.5 0 0 1 15 0V21"/>',
  ops: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="m7 12 3 3 7-7"/>',
};

export function navigationIcon(tab) {
  return '<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
    navigationGlyphs[tab === 'supply/products' ? 'supply' : tab] + '</svg>';
}

export function mountMobile(root, {title, back, backLabel = msg("common.back"), backIcon, nav, active = 'market', hideNav = false}) {
  markup(root, '<section class="figma-screen">' +
    '<header class="figma-header">' +
    (back ? `<a class="figma-icon-link" aria-label="${backLabel}" href="${back}">` + (backIcon ?? icon('back')) + '</a>' : '') +
    '<h1></h1></header><div class="figma-body" data-figma-content></div>' +
    (hideNav ? '' : `<nav class="figma-nav" aria-label="${msg("nav.main")}">` + nav.map(([key, label]) =>
      '<a href="#' + key + '"' + (key === active ? ' aria-current="page"' : '') + '>' + navigationIcon(key) + label + '</a>'
    ).join('') + '</nav>') + '</section>');
  setText(root.querySelector('.figma-header h1'), title);
  return root.querySelector('[data-figma-content]');
}

// Match the server's eight-place catalog price and three-place quantity, rounding before fees.
export function fixedDigits(value, places) {
  const [whole, fraction = ''] = String(value).split('.');
  return BigInt(whole + fraction.padEnd(places, '0'));
}

export function quoteCents(unitPrice, quantity) {
  const subtotal = fixedDigits(unitPrice, 8) * fixedDigits(quantity, 3);
  return (subtotal + 500000000n) / 1000000000n;
}

export function bindEstimate(form, product, scheduled) {
  const fields = form.elements;
  const quantity = scheduled ? [fields.gpu_count, fields.duration_hours] : [fields.quantity];
  if (!scheduled) fields.quantity.max = '999999999.999';
  const estimate = form.querySelector('[data-quote-estimate]');
  function update() {
    if (quantity.some(input => !input.validity.valid || !input.value)) {
      setText(estimate, msg("estimate.incomplete"));
      return;
    }
    const count = quantity.reduce((n, input) => n * input.valueAsNumber, 1);
    const cents = quoteCents(product.unit_price, count.toFixed(3));
    const decimals = String(cents % 100n).padStart(2, '0').replace(/0+$/, '');
    const value = String(cents / 100n) + (decimals ? '.' + decimals : '');
    setText(estimate, cents ? amount(value, product.currency) : msg("estimate.below_minimum", { currency: product.currency }));
  }
  for (const b of form.querySelectorAll('[data-step]')) b.addEventListener('click', () => {
    const el = fields.gpu_count;
    const current = el.valueAsNumber;
    el.value = String(Math.max(1, Math.min(10000, (Number.isFinite(current) ? current : 1) + Number(b.dataset.step))));
    update();
  });
  form.addEventListener('input', update);
  update();
}

export async function mobileProduct(ctx,id,quote,renderTrust) {
  const h = ctx.escape;
  const p = await ctx.api('/products/' + idPart(id));
  const vendor = await ctx.api('/suppliers/' + idPart(p.supplier_id) + '/public-profile');
  const blocked = p.paused_at || p.status === 'DRAFT'
    ? msg("error.listing_unavailable") : ctx.purchaseBlocked;
  const canQuote = !blocked;
  const scheduled = p.market === 'COMPUTE' && p.unit === 'GPU_HOUR';
  const unit = units[p.unit] ?? p.unit;
  const cost = amount(price(p.unit_price), p.currency) + ' / ' + h(unit);
  const panel = ctx.mountMobile({
    title:quote && canQuote ? msg("rfq.create") : msg("product.details"),
    back:quote && canQuote ? productLink(id) : '#' + (ctx.marketSearch.returnTo ?? 'market'), hideNav:true,
  });
  const verified = vendor.verified ? `<span class="figma-verified">${msg("product.verified")}</span>` : '';
  if (!quote || !canQuote) {
    const s = p.specification;
    const rows = p.market === 'COMPUTE' ? [
      [msg("product.gpu_model"),s.gpu_model,'cpu'], [msg("product.count"),s.gpu_count,'memory'],
      [msg("product.memory"),s.vram_gb == null ? null : s.vram_gb + ' GB','server'],
      [msg("market.location"),s.physical_region,'pin'],
    ] : [[msg("product.model"),s.model,'cpu'], [msg("product.version"),s.model_version,'server']];
    markup(panel, `<figure class="figma-hero"><img src="${art('product.jpg')}" alt="${msg("product.illustration")}" width="342" height="160"></figure>` +
      '<h2 class="figma-product-name">' + h(p.name) + '</h2><p class="figma-price">' + cost + '</p>' +
      '<p class="figma-muted">' + h(vendor.name) + ' ' + verified + '</p>' +
      '<p class="figma-region">' + icon('pin') + ` ${msg("market.service_region", { region: p.service_region })}` + '</p>' +
      `<h3 class="figma-spec-title">${msg("product.specifications")}</h3><dl class="figma-specs">` +
      rows.map(([label,value,graphic]) => '<div>' + icon(graphic) + '<dt>' + label + '</dt><dd>' + h(value ?? msg("common.not_provided")) + '</dd></div>').join('') + '</dl>' +
      `<section data-listing-facts></section><details class="figma-trust" data-trust><summary>${msg("product.trust")}</summary><div data-trust-content></div></details>` +
      (canQuote ? `<div class="figma-actions"><a class="figma-quiet" href="#messages">${msg("product.messages")}</a><a class="figma-cta" href="${quoteLink(id)}">${msg("rfq.create")}</a></div>`
        : `<button type="button" class="figma-cta" data-blocked-inquiry>${msg("rfq.create")}</button>`));
    showCover(panel.querySelector('.figma-hero img'), p);
    void detailFacts(ctx, p, panel);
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
    `<form class="figma-quote-form"><p data-procurement-subject>${msg("rfq.buyer", { name: ctx.organizationName })}</p>` +
    (scheduled ? `<div class="figma-counter"><label for="aix-mobile-gpu">${msg("product.count")}</label><div><button type="button" class="figma-quiet" aria-label="${msg("rfq.gpu_minus")}" data-step="-1">` + icon('minus') + `</button><input id="aix-mobile-gpu" type="number" name="gpu_count" min="1" max="10000" value="1" required><button type="button" class="figma-quiet" aria-label="${msg("rfq.gpu_plus")}" data-step="1">` + icon('plus') + `</button></div></div><label>${msg("rfq.local_start")}<input type="datetime-local" name="starts_at" value="${firstDate()}" required></label><label>${msg("rfq.hours")}<input type="number" name="duration_hours" min="1" max="2160" value="24" required></label>` :
      `<label>${msg("rfq.quantity_label", { unit })}<input type="number" name="quantity" min="${step}" step="${step}" required></label>`) +
    `<aside class="figma-estimate"><div><strong>${msg("rfq.estimate")}</strong><output data-quote-estimate>${msg("estimate.incomplete")}</output></div><p>${msg("rfq.tax_hint")}</p></aside>` +
    `<label>${msg("rfq.additional")}<textarea name="requirements" maxlength="3000" ${scheduled ? '' : 'required'}></textarea></label>` +
    `<button type="submit" class="figma-cta">${msg("rfq.send")}</button></form>`);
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

