const art = (name) => '/mobile/assets/' + name;
export const price = (value) => String(value).replace(/(\.\d*?[1-9])0+$/, '$1').replace(/\.0+$/, '');
const units = { GPU_HOUR: 'GPU / 小时', INPUT_TOKEN: '输入 Token', OUTPUT_TOKEN: '输出 Token', TOKEN: 'Token', REQUEST: '次请求', IMAGE: '张图', SECOND: '秒', INSTANCE: '实例', RESERVATION: '预留', SERVICE: '服务' };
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
    ? [s.gpu_model, s.gpu_count && s.gpu_count + ' 卡', s.vram_gb && s.vram_gb + ' GB / 卡']
    : [s.model, s.model_version];
  return specs.filter(Boolean);
}

export function coverButton(image, label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'cover-open';
  button.setAttribute('aria-label', label || '放大' + image.getAttribute('aria-label'));
  button.setAttribute('aria-haspopup', 'dialog');
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6"/></svg>';
  button.prepend(image);
  button.onclick = () => {
    const dialog = document.createElement('dialog');
    dialog.className = 'cover-viewer';
    dialog.setAttribute('aria-label', '商品大图');
    dialog.innerHTML = '<button type="button" class="secondary" autofocus>关闭</button><canvas role="img" aria-label="商品封面"></canvas>';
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
  image.alt = '商品封面';
  image.onload = () => {
    // Mobile results already link the whole card to the product.
    const label = placeholder.closest('[data-product-item]') ? '查看商品大图：' + product.name : '查看商品大图';
    placeholder.replaceWith(placeholder.closest('a') ? image : coverButton(image, label));
  };
  // Browsers can reuse a decoded image within the same document even with no-store.
  image.src = '/api/v1/products/' + idPart(product.id) + '/cover?t=' + Date.now();
}

const navigationGlyphs = {
  supply: '<rect x="3" y="3" width="18" height="8" rx="2"/><rect x="3" y="13" width="18" height="8" rx="2"/><path d="M7 7h.01M7 17h.01M11 7h6m-6 10h6"/>',
  market: '<path d="M4 10v11h16V10M3 10l2-6h14l2 6M3 10a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M9 21v-5h6v5"/>',
  rfqs: '<rect x="8" y="3" width="8" height="4" rx="1"/><path d="M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M8 12h8m-8 4h5"/>',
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
    navigationGlyphs[tab] + '</svg>';
}

export function mountMobile(root, {title, back, backLabel = '返回', role = 'buyer', active = 'market', hideNav = false}) {
  const nav = role === 'supplier' ? [['supply','工作台'],['rfqs','询价'],['orders','订单'],['messages','消息'],['wallet','账单'],['market','市场']]
    : role === 'finance' ? [['orders','订单'],['wallet','账单'],['messages','消息'],['market','市场']]
    : role === 'member' ? [['market','市场']]
    : [['market','市场'],['rfqs','询价'],['orders','订单'],['messages','消息'],['wallet','账单']];
  nav.push(['profile','个人']);
  const selected = role === 'supplier' && ['monitor', 'notifications'].includes(active) ? 'supply' : active;
  root.innerHTML = '<section class="figma-screen">' +
    '<header class="figma-header">' +
    (back ? '<a class="figma-icon-link" aria-label="返回" href="' + back + '">' + icon('back') + '</a>' : '') +
    '<h1></h1></header><div class="figma-body" data-figma-content></div>' +
    (hideNav ? '' : '<nav class="figma-nav" aria-label="主导航">' + nav.map(([key, label]) =>
      '<a href="#' + key + '"' + (key === selected ? ' aria-current="page"' : '') + '>' + navigationIcon(key) + label + '</a>'
    ).join('') + '</nav>') + '</section>';
  root.querySelector('.figma-header h1').textContent = title;
  if (back) root.querySelector('.figma-icon-link').setAttribute('aria-label', backLabel);
  return root.querySelector('[data-figma-content]');
}

export function searchMarket(ctx, form, results, render, clearComparison) {
  const saved = ctx.marketSearch;
  const details = form.querySelector('details');
  details.insertAdjacentHTML('beforeend', `
    <div class="stack" data-market-filters>
      <div class="market-filter-pair">
        <label>服务地区<input name="service_region" maxlength="80" placeholder="如 US"></label>
        <label data-gpu-filter>部署地区<input name="physical_region" maxlength="80" placeholder="如 us-east-1"></label>
      </div>
      <label data-gpu-filter>GPU 型号<input name="gpu_model" maxlength="120" placeholder="如 H100"></label>
      <div class="market-filter-pair">
        <label>币种<select name="currency"><option value="">不限</option><option value="CNY">CNY 人民币</option><option value="USD">USD 美元</option></select></label>
        <label>计价单位<select name="unit"></select></label>
      </div>
      <small data-price-note>选好币种和单位可筛选单价、排序。</small>
      <div class="stack" data-price-filters>
        <div class="market-filter-pair">
          <label>最低单价<input name="min_price" inputmode="decimal" placeholder="不限"></label>
          <label>最高单价<input name="max_price" inputmode="decimal" placeholder="不限"></label>
        </div>
        <label>商品排序<select name="sort"><option value="">默认排序</option><option value="price_asc">单价从低到高</option><option value="price_desc">单价从高到低</option></select></label>
      </div>
      <button class="primary" type="submit">应用筛选</button>
    </div>`);
  form.insertAdjacentHTML('beforeend', `<div class="market-filter-summary row between" hidden>
    <span class="muted"></span><button class="secondary" type="button">清空筛选</button>
  </div>`);
  const summary = form.querySelector('.market-filter-summary');
  const fields = form.elements;
  const chips = form.querySelectorAll('[data-market]');
  let market = saved.filters?.market ?? 'COMPUTE';
  let serial = 0;

  function updatePrice(restore = false) {
    const enabled = Boolean(fields.currency.value && fields.unit.value);
    const prices = form.querySelector('[data-price-filters]');
    prices.hidden = !enabled;
    form.querySelector('[data-price-note]').hidden = enabled;
    for (const control of prices.querySelectorAll('input,select')) {
      control.disabled = !enabled;
      if (!restore) control.value = '';
    }
  }
  function updateMarket(restore) {
    if (fields.market) fields.market.value = market;
    chips.forEach(chip => chip.setAttribute('aria-pressed', String(chip.dataset.market === market)));
    for (const label of form.querySelectorAll('[data-gpu-filter]')) {
      label.hidden = market !== 'COMPUTE';
      const input = label.querySelector('input');
      input.disabled = label.hidden;
      if (label.hidden) input.value = '';
    }
    const options = market === 'COMPUTE' ? ['GPU_HOUR','INSTANCE','RESERVATION','SERVICE']
      : ['INPUT_TOKEN','OUTPUT_TOKEN','TOKEN','IMAGE','REQUEST','SECOND'];
    fields.unit.replaceChildren(new Option('不限', ''), ...options.map(key => new Option(units[key], key)));
    for (const [key, value] of Object.entries(restore ?? {})) {
      if (key !== 'market') fields[key].value = value;
    }
    updatePrice(Boolean(restore));
  }
  function filters() {
    const query = {market};
    for (const [key, value] of new FormData(form)) {
      if (value.trim()) query[key] = value.trim();
    }
    return query;
  }

  async function load(query, offset = 0) {
    const sequence = ++serial;
    const labels = [query.q, query.service_region && '服务 ' + query.service_region,
      query.physical_region && '部署 ' + query.physical_region, query.gpu_model, query.currency,
      units[query.unit], query.min_price && '≥ ' + query.min_price, query.max_price && '≤ ' + query.max_price,
      query.sort && (query.sort === 'price_asc' ? '单价升序' : '单价降序')].filter(Boolean);
    summary.hidden = !labels.length;
    summary.querySelector('span').textContent = labels.join(' · ');
    results.setAttribute('aria-busy', 'true');
    results.innerHTML = '<p class="muted" role="status">正在查找商品…</p>';
    let items;
    try {
      items = await ctx.api('/products?' + new URLSearchParams({...query, limit:26, offset}));
    } catch (error) {
      if (!ctx.current() || sequence !== serial) return;
      results.innerHTML = '<p class="form-error" role="alert">' + ctx.escape(error.message) + '</p><button class="secondary" type="button">重试</button>';
      results.querySelector('button').onclick = () => load(query, offset);
      return;
    } finally {
      if (sequence === serial) results.removeAttribute('aria-busy');
    }
    if (!ctx.current() || sequence !== serial) return;
    Object.assign(saved, {filters: query, offset});
    render(items, offset, next => load(query, next));
  }

  function changeMarket(next) {
    if (market === next) return;
    clearComparison?.();
    market = next;
    updateMarket();
    form.querySelector('[role=alert]').hidden = true;
    load(filters());
  }
  updateMarket(saved.filters);
  fields.currency.addEventListener('change', () => updatePrice());
  fields.unit.addEventListener('change', () => updatePrice());
  fields.market?.addEventListener('change', () => changeMarket(fields.market.value));
  chips.forEach(chip => chip.addEventListener('click', () => changeMarket(chip.dataset.market)));
  summary.querySelector('button').onclick = () => {
    form.reset();
    updateMarket();
    details.open = false;
    form.querySelector('[role=alert]').hidden = true;
    load({market});
  };
  ctx.bind(form, async () => {
    const query = filters();
    for (const value of [query.min_price, query.max_price]) {
      if (value && !/^\d{1,12}(\.\d{1,8})?$/.test(value)) {
        details.open = true;
        throw new Error('单价须为非负数，整数最多 12 位，小数最多 8 位。');
      }
    }
    // Match the catalog's decimal precision without rounding through Number.
    const fixed = value => {
      const [whole, fraction = ''] = value.split('.');
      return whole.padStart(12, '0') + fraction.padEnd(8, '0');
    };
    if (query.min_price && query.max_price && fixed(query.min_price) > fixed(query.max_price)) {
      details.open = true;
      throw new Error('最低单价不能高于最高单价。');
    }
    await load(query);
  });
  return load(filters(), saved.offset);
}

export function marketComparison(ctx, panel) {
  const selected = ctx.marketSearch.compared ??= new Map();
  const h = ctx.escape;
  const results = panel.querySelector('[data-products]');
  const compare = panel.querySelector('[data-compare]');
  function paint() {
    compare.hidden = !selected.size;
    compare.innerHTML = `<div class="row between"><h2>商品比较（${selected.size}/3）</h2>
      <button type="button" class="secondary" data-clear-compare>清空比较</button></div>
      <p class="muted">保留原币种、单位。询价前请核对价格和余量。</p>
      <div class="comparison-items">${[...selected.values()].map(p => {
        return `<article class="record">
          <h3>${h(p.name)}</h3><p class="muted">${h(p.supplier_name)}</p>
          <p>${h(productSpecs(p).join(' · ') || '未提供')}</p><p>服务地区 · ${h(p.service_region)}</p>
          <strong>${h(price(p.unit_price))} ${h(p.currency)} / ${h(units[p.unit] ?? p.unit)}</strong>
          <div class="row between"><a href="${productLink(p.id)}">商品详情</a>
          <button class="secondary" type="button" data-remove="${h(p.id)}">移除</button></div>
        </article>`;
      }).join('')}</div>`;
    compare.querySelector('[data-clear-compare]').onclick = clear;
    for (const b of compare.querySelectorAll('[data-remove]')) {
      b.onclick = () => { selected.delete(b.dataset.remove); paint(); };
    }
    for (const button of results.querySelectorAll('[data-compare-id]')) {
      const added = selected.has(button.dataset.compareId);
      button.textContent = added ? '移出比较' : '加入比较';
      button.setAttribute('aria-pressed', String(added));
      button.disabled = selected.size === 3 && !added;
    }
  }
  function clear() { selected.clear(); paint(); }
  function bind(rows) {
    for (const p of rows) if (selected.has(p.id)) selected.set(p.id, p);
    for (const button of results.querySelectorAll('[data-compare-id]')) {
      const id = button.dataset.compareId;
      button.onclick = () => {
        if (selected.has(id)) selected.delete(id);
        else if (selected.size < 3) selected.set(id, rows.find(p => p.id === id));
        paint();
      };
    }
    paint();
  }
  return {bind, clear};
}

export async function mobileMarket(ctx) {
  const h = ctx.escape;
  const panel = ctx.mountMobile({title:'采购市场'});
  panel.innerHTML =
    '<form class="figma-search" data-search><div class="figma-chips" aria-label="市场"><button type="button" data-market="COMPUTE" aria-pressed="true">GPU</button><button type="button" data-market="TOKEN_API" aria-pressed="false">模型 API</button></div>' +
    '<div class="figma-search-row"><label class="sr-only" for="aix-mobile-search">搜索商品</label><input id="aix-mobile-search" name="q" type="search" maxlength="120" placeholder="搜索商品、型号或供应商"><button class="figma-quiet" type="submit">搜索</button></div>' +
    '<details><summary><span>地区与规格筛选</span> · 价格</summary></details></form>' +
    '<section aria-label="商品比较" data-compare hidden></section><div class="figma-results" data-products></div>';
  const form = panel.querySelector('form');
  const results = panel.querySelector('[data-products]');
  const comparison = marketComparison(ctx, panel);
  return searchMarket(ctx, form, results, (data, offset, changePage) => {
      const rows = data.slice(0,25);
      results.innerHTML = '<p class="figma-count" role="status">' + (rows.length ? '本页 ' + rows.length + ' 件商品' : '暂无符合条件的商品。') + '</p>' +
        rows.map(p => `<article class="figma-result-wrap">
          <a class="figma-result" href="${productLink(p.id)}">
            <img src="${art('list.jpg')}" alt="示意图" width="76" height="76">
            <div><h2>${h(p.name)}</h2>
              <p class="product-cost"><strong>${h(price(p.unit_price))} ${h(p.currency)}</strong> / ${h(units[p.unit] ?? p.unit)}</p>
            </div>
            <p>${h([...productSpecs(p), p.service_region].join(' · '))}</p>
            <p class="figma-muted">${h(p.supplier_name)}</p>
            <span class="figma-cta">查看详情</span>
          </a>
          <button type="button" class="figma-quiet figma-compare-button" data-compare-id="${h(p.id)}"></button>
        </article>`).join('') +
        ((offset || data.length > 25) ? '<div class="figma-page">' +
          (offset ? '<button class="figma-quiet" data-prev type="button">上一页</button>' : '') +
          (data.length > 25 ? '<button class="figma-quiet" data-next type="button">下一页</button>' : '') +
          '</div>' : '');
      results.querySelectorAll('.figma-result img').forEach((img, i) => showCover(img, rows[i]));
      comparison.bind(rows);
      for (const [attr, next] of [['data-prev',offset-25], ['data-next',offset+25]]) {
        results.querySelector('[' + attr + ']')?.addEventListener('click', () =>
          changePage(next).then(() => results.scrollIntoView({block:'start'})));
      }
  }, comparison.clear);
}

// Match the server's eight-place catalog price and three-place quantity, rounding before fees.
export function quoteCents(unitPrice, quantity, fees = '0') {
  function fixed(value, places) {
    const [whole, fraction = ''] = String(value).split('.');
    return BigInt(whole + fraction.padEnd(places, '0'));
  }
  const subtotal = fixed(unitPrice, 8) * fixed(quantity, 3);
  return (subtotal + 500000000n) / 1000000000n + fixed(fees, 2);
}

export function bindEstimate(form, product, scheduled) {
  const fields = form.elements;
  const quantity = scheduled ? [fields.gpu_count, fields.duration_hours] : [fields.quantity];
  if (!scheduled) fields.quantity.max = '999999999.999';
  const estimate = form.querySelector('[data-quote-estimate]');
  function update() {
    if (quantity.some(input => !input.validity.valid || !input.value)) {
      estimate.value = '待填写';
      return;
    }
    const count = quantity.reduce((n, input) => n * input.valueAsNumber, 1);
    const cents = quoteCents(product.unit_price, count.toFixed(3));
    const decimals = String(cents % 100n).padStart(2, '0').replace(/0+$/, '');
    const value = (cents / 100n).toLocaleString('zh-CN') + (decimals ? '.' + decimals : '');
    estimate.value = (cents ? value : '不足 0.01') + ' ' + product.currency;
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
    ? '商品当前不可交易，请返回市场刷新目录。' : ctx.purchaseBlocked;
  const canQuote = !blocked;
  const scheduled = p.market === 'COMPUTE' && p.unit === 'GPU_HOUR';
  const unit = units[p.unit] ?? p.unit;
  const cost = h(price(p.unit_price)) + ' ' + h(p.currency) + ' / ' + h(unit);
  const panel = ctx.mountMobile({
    title:quote && canQuote ? '发起询价' : '商品详情',
    back:quote && canQuote ? productLink(id) : '#market', hideNav:true,
  });
  const verified = vendor.verified ? '<span class="figma-verified">供应商已核验</span>' : '';
  if (!quote || !canQuote) {
    const s = p.specification;
    const rows = p.market === 'COMPUTE' ? [
      ['GPU 型号',s.gpu_model,'cpu'], ['GPU 数量',s.gpu_count,'memory'],
      ['单卡显存',s.vram_gb == null ? null : s.vram_gb + ' GB','server'],
      ['部署地区',s.physical_region,'pin'],
    ] : [['模型',s.model,'cpu'], ['模型版本',s.model_version,'server']];
    panel.innerHTML = '<figure class="figma-hero"><img src="' + art('product.jpg') + '" alt="商品示意图" width="342" height="160"></figure>' +
      '<h2 class="figma-product-name">' + h(p.name) + '</h2><p class="figma-price">' + cost + '</p>' +
      '<p class="figma-muted">' + h(vendor.name) + ' ' + verified + '</p>' +
      '<p class="figma-region">' + icon('pin') + ' 服务地区 · ' + h(p.service_region) + '</p>' +
      '<h3 class="figma-spec-title">关键规格</h3><dl class="figma-specs">' +
      rows.map(([label,value,graphic]) => '<div>' + icon(graphic) + '<dt>' + label + '</dt><dd>' + h(value ?? '未提供') + '</dd></div>').join('') + '</dl>' +
      '<details class="figma-trust" data-trust><summary>供应商核验与履约指标</summary><div data-trust-content></div></details>' +
      (canQuote ? '<div class="figma-actions"><a class="figma-quiet" href="#messages">查看消息</a><a class="figma-cta" href="' + quoteLink(id) + '">发起询价</a></div>'
        : '<button type="button" class="figma-cta" data-blocked-inquiry>发起询价</button>');
    showCover(panel.querySelector('.figma-hero img'), p);
    panel.querySelector('[data-blocked-inquiry]')?.addEventListener('click', () => ctx.showPurchaseIssue(blocked));
    if (quote && blocked) ctx.showPurchaseIssue(blocked);
    const trust = panel.querySelector('[data-trust]');
    trust.addEventListener('toggle', () => {
      if (trust.open) void renderTrust(ctx, panel, id);
    });
    return;
  }
  const step = discrete.has(p.unit) ? '1' : '0.001';
  panel.innerHTML = '<div class="figma-quote-product"><img src="' + art('quote.jpg') + '" alt="示意图" width="80" height="80"><div><h2>' + h(p.name) + '</h2><p class="figma-muted">' + h(vendor.name) + '</p><p class="figma-price">' + cost + '</p>' + verified + '</div></div>' +
    '<form class="figma-quote-form"><p data-procurement-subject>采购主体：' + h(ctx.organizationName) + '</p>' +
    (scheduled ? '<div class="figma-counter"><label for="aix-mobile-gpu">GPU 数量</label><div><button type="button" class="figma-quiet" aria-label="减少 GPU" data-step="-1">' + icon('minus') + '</button><input id="aix-mobile-gpu" type="number" name="gpu_count" min="1" max="10000" value="1" required><button type="button" class="figma-quiet" aria-label="增加 GPU" data-step="1">' + icon('plus') + '</button></div></div><label>开始时间（本地）<input type="datetime-local" name="starts_at" value="' + firstDate() + '" required></label><label>租用时长（小时）<input type="number" name="duration_hours" min="1" max="2160" value="24" required></label>' :
      '<label>采购数量（' + h(unit) + '）<input type="number" name="quantity" min="' + step + '" step="' + step + '" required></label>') +
    '<aside class="figma-estimate"><div><strong>预计费用</strong><output data-quote-estimate>待填写</output></div><p>目录价未含税费，以确认的报价为准。</p></aside>' +
    '<label>补充要求<textarea name="requirements" maxlength="3000" ' + (scheduled ? '' : 'required') + '></textarea></label>' +
    '<button type="submit" class="figma-cta">提交询价</button></form>';
  showCover(panel.querySelector('.figma-quote-product img'), p);
  const form = panel.querySelector('form');
  bindEstimate(form, p, scheduled);
  ctx.bind(form, async fields => {
    const body = {organization_id:ctx.organizationId,product_id:p.id,requirements:fields.requirements.trim()};
    if (scheduled) {
      const starts = new Date(fields.starts_at);
      if (!Number.isFinite(+starts)) throw new Error('请选择有效开始时间。');
      body.compute_schedule = {gpu_count:Number(fields.gpu_count),starts_at:starts.toISOString(),duration_hours:Number(fields.duration_hours)};
    } else body.quantity = fields.quantity;
    await ctx.submitInquiry(body);
  });
}

