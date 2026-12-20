import { bindEstimate, marketComparison, mobileMarket, mobileProduct, price, productSpecs, quoteCents, searchMarket, showCover } from "./mobile-trade.js";

const marketplace = "aix_buyer_region_filtered_marketplace.svg";
const productScreen = "aix_product_details_reviews_unified.svg";
const rfqListScreen = "prototype_screens/prototype_quote_01_phone_01_quote_requests.svg";
const rfqDetailScreen = "prototype_screens/prototype_quote_02_phone_02_review_quote.svg";
const threadListScreen = "aix_supplier_messages_unified.svg";
const threadScreen = "aix_supplier_buyer_chat_unified.svg";
const rfqStates = { SUBMITTED: "待报价", QUOTED: "已报价", ACCEPTED: "已生成订单", REJECTED: "已拒绝" };
const quoteStates = { SENT: "待确认", ACCEPTED: "已确认", DECLINED: "已关闭", EXPIRED: "已过期" };
const units = {
  GPU_HOUR: "GPU 小时", INSTANCE: "实例", RESERVATION: "预留周期", SERVICE: "服务",
  INPUT_TOKEN: "输入 Token", OUTPUT_TOKEN: "输出 Token", TOKEN: "Token", REQUEST: "次调用",
  IMAGE: "张图片", SECOND: "秒",
};
const discrete = new Set(["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN", "IMAGE", "REQUEST", "INSTANCE"]);
const displayTime = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const trustTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "UTC", year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", timeZoneName: "short",
});
const trustMetricLabels = {
  token_attempts: "调用尝试", token_successes: "成功调用", token_errors: "调用错误",
  token_timeouts: "调用超时", token_unknown: "未决调用", token_success_rate: "调用成功率",
  token_success_p95_ms: "成功调用 P95 耗时（毫秒）",
  token_interruptions: "流式中断", token_stream_headers_p95_ms: "流式响应头 P95（毫秒）",
  token_stream_first_content_p95_ms: "流式首段文本 P95（毫秒）",
  compute_opening_orders: "纳入开通统计的订单", compute_opened_orders: "已登记开通订单",
  compute_opening_rate: "开通登记率", compute_accepted_orders: "已验收订单", compute_capacity_reviews: "容量复核",
  compute_outages: "服务中断", compute_sla_breaches: "SLA 未达标", compute_recoveries: "服务恢复",
};
const trustEvidenceKinds = {
  TOKEN_AUTHORIZATION: "模型调用与分销授权", COMPUTE_RIGHTS: "算力资源权属", BENCHMARK: "算力基准",
  GPU_POOL_OWNERSHIP: "GPU 资源池权属", GPU_POOL_BENCHMARK: "GPU 资源池基准",
};
const trustEvidenceStates = { ACTIVE: "有效", EXPIRED: "已过期", REVOKED: "已撤销" };
const trustSampleUnits = { gateway_attempt: "次网关尝试", order_and_event: "条订单或事件" };
const pageSize = 25;
const itemId = encodeURIComponent;
const time = (value) => displayTime.format(new Date(value));
const money = (value, currency) => `${price(value)} ${currency}`;
const post = (ctx, path, body) => ctx.api(path, { method: "POST", body });

function localTime(hoursAhead) {
  const date = new Date(Date.now() + hoursAhead * 3_600_000);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function isoTime(value) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error("请选择有效的日期和时间。");
  return date.toISOString();
}

async function optionalProduct(ctx, id) {
  try {
    return await ctx.api(`/products/${itemId(id)}`);
  } catch (error) {
    if (error.status !== 404) throw error;
    return null;
  }
}

function pager(offset, count) {
  if (!offset && count <= pageSize) return "";
  return `<form class="row" aria-label="分页" data-pager>
    <button type="submit" class="secondary" name="offset" value="${offset - pageSize}" ${offset ? "" : "disabled"}>上一页</button>
    <span>第 ${1 + offset / pageSize} 页</span>
    <button type="submit" class="secondary" name="offset" value="${offset + pageSize}" ${count <= pageSize ? "disabled" : ""}>下一页</button>
  </form>`;
}

function bindPager(ctx, panel, handler) {
  const form = panel.querySelector("[data-pager]");
  if (!form) return;
  // The submitting button is excluded by FormData(form).
  form.addEventListener("submit", (event) => {
    form.dataset.offset = event.submitter?.value ?? "";
  });
  ctx.bind(form, async (_, current) => {
    if (!current.dataset.offset) return;
    await handler(Number(current.dataset.offset));
    panel.scrollIntoView({ block: "start" });
  });
}

function marketArtwork(svg) {
  const group = svg.querySelector('[id="Product_China_Telecom"]');
  const art = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  art.setAttribute("viewBox", "40 306 100 96");
  art.setAttribute("width", "72");
  art.setAttribute("height", "70");
  art.setAttribute("aria-hidden", "true");
  if (group) {
    art.append(...Array.from(group.children).slice(1, 4).map((node) => node.cloneNode(true)));
    group.remove();
  }
  return art;
}

function boardLabel(svg, original, label) {
  const node = Array.from(svg.querySelectorAll("text")).find((text) => text.textContent === original);
  if (node) node.textContent = label;
}

async function renderMarket(ctx) {
  const escape = ctx.escape;
  const { header, panel, svg } = await ctx.mount(marketplace, {
    title: "采购市场", top: 101,
    remove: ["Search_Field", "Region_Context", "Product_US_Compute_Hub"],
  });
  boardLabel(svg, "Compute Marketplace", "采购市场");
  const illustration = marketArtwork(svg);
  panel.insertAdjacentHTML("beforeend", `<form data-search class="stack">
    <div class="market-search">
      <label><span class="sr-only">搜索商品、型号或供应商</span><input type="search" name="q" maxlength="120" enterkeyhint="search" placeholder="搜索商品、型号或供应商"></label>
      <button class="primary" type="submit">搜索</button>
    </div>
    <label><span class="sr-only">商品市场</span><select name="market"><option value="COMPUTE">GPU 算力</option><option value="TOKEN_API">模型 API</option></select></label>
    <details><summary><span>地区和规格</span> · 价格筛选</summary></details>
  </form>
  <section aria-label="商品比较" data-compare hidden></section>
  <section data-products class="stack" aria-label="搜索结果"></section>`);
  const comparison = marketComparison(ctx, panel);
  const search = panel.querySelector("[data-search]");
  const results = panel.querySelector("[data-products]");
  const filters = search.querySelector("details");
  filters.id = "market-filters";
  const expand = document.createElement("button");
  expand.type = "button";
  expand.className = "secondary";
  expand.setAttribute("aria-label", "地区和规格筛选");
  expand.innerHTML = '<svg viewBox="339 61 24 24" width="24" height="24" aria-hidden="true"></svg>';
  expand.firstElementChild.append(svg.querySelector('[id="Header"] g'));
  expand.setAttribute("aria-expanded", "false");
  expand.setAttribute("aria-controls", filters.id);
  filters.addEventListener("toggle", () => expand.setAttribute("aria-expanded", String(filters.open)));
  expand.addEventListener("click", () => {
    filters.open = !filters.open;
    if (filters.open) filters.querySelector("input").focus();
  });
  header.append(expand);
  return searchMarket(ctx, search, results, (items, offset, changePage) => {
    results.innerHTML = `<p role="status" class="muted">${items.length ? `本页 ${Math.min(items.length, pageSize)} 件商品` : "暂无匹配商品。"}</p>
      ${items.slice(0, pageSize).map((product) => `<article class="record product-card">
        <div class="row" data-product-item>
          <div><h3>${escape(product.name)}</h3>
            <p class="product-cost"><strong>${escape(money(product.unit_price, product.currency))}</strong> / ${escape(units[product.unit] ?? product.unit)}</p>
          </div>
        </div>
        <div class="product-specs">${productSpecs(product).map(text => `<span>${escape(text)}</span>`).join("")}</div>
        <p class="muted">${escape(product.service_region)} · ${escape(product.supplier_name)}</p>
        <div class="actions">
          <button type="button" class="secondary" data-compare-id="${escape(product.id)}"></button>
          <a class="primary" href="#product/${itemId(product.id)}" aria-label="查看详情：${escape(product.name)}">查看详情</a>
        </div>
      </article>`).join("")}${pager(offset, items.length)}`;
    results.querySelectorAll("[data-product-item]").forEach((card, i) => {
      const placeholder = illustration.cloneNode(true);
      card.prepend(placeholder);
      showCover(placeholder, items[i]);
    });
    comparison.bind(items.slice(0, pageSize));
    bindPager(ctx, results, changePage);
  }, comparison.clear);
}

function productSpec(product) {
  const spec = product.specification;
  return product.market === "COMPUTE" ? [
    ["GPU 型号", spec.gpu_model], ["GPU 规格", `${spec.gpu_count} 卡 · ${spec.vram_gb} GB / 卡`],
    ["物理部署地区", spec.physical_region],
  ] : [[spec.api_type === "IMAGE" ? "图片模型" : "模型", spec.model], ["模型版本", spec.model_version]];
}

async function renderTrust(ctx, panel, productId) {
  const body = panel.querySelector("[data-trust-content]");
  try {
    const trust = await ctx.api(`/products/${itemId(productId)}/trust`);
    const escape = ctx.escape;
    const stamp = (value) => value ? trustTime.format(new Date(value)) : "—";
    body.innerHTML = `
      <p><strong>${trust.status === "Observed" ? "已有观测记录" : "Insufficient Data"}</strong> · 样本 ${escape(trust.sample_count)} ${escape(trustSampleUnits[trust.sample_unit] ?? "")}</p>
      <p class="muted">商品版本 ${escape(trust.product_version)} · 近 ${escape(trust.window.days)} 天<br>
        ${escape(stamp(trust.window.start))} 至 ${escape(stamp(trust.window.end))}</p>
      <p class="muted">最近记录更新 ${escape(stamp(trust.updated_at))}</p>
      <section><h3>核验证据</h3>
        ${trust.evidence.map((item) => `<p>${escape(trustEvidenceKinds[item.kind] ?? item.kind)} · ${escape(trustEvidenceStates[item.status])}<br>
          <small>核验 ${escape(stamp(item.reviewed_at))} · 有效至 ${escape(stamp(item.valid_until))}</small></p>`).join("") || '<p class="muted">暂无可公开的核验证据。</p>'}
      </section>
      <section><h3>服务指标</h3><dl>${trust.metrics.map((metric) => {
        const unit = metric.key.endsWith("_rate") ? "%" : "";
        const value = metric.value == null ? "Insufficient Data" : `${metric.value}${unit}`;
        return `<div><dt>${escape(trustMetricLabels[metric.key] ?? metric.key)}</dt>
          <dd>${escape(value)} · 样本 ${escape(metric.sample_count)}<br><small>${escape(metric.definition)}</small></dd></div>`;
      }).join("")}</dl></section>`;
  } catch {
    body.innerHTML = '<p role="alert">暂时无法读取服务指标，请刷新商品详情后重试。</p>';
  }
}

async function renderProduct(ctx, id) {
  const escape = ctx.escape;
  const { panel, svg } = await ctx.mount(productScreen, {
    title: "商品详情", top: 258, back: "#market", backLabel: "返回采购市场",
    remove: ["Product Summary", "Service Facts", "Tabs", "Reviews Summary", "Buyer Review", "Sticky Actions"],
  });
  svg.setAttribute("viewBox", "24 108 342 142");
  svg.setAttribute("width", "342");
  svg.setAttribute("height", "142");
  const product = await ctx.api(`/products/${itemId(id)}`);
  const profile = await ctx.api(`/suppliers/${itemId(product.supplier_id)}/public-profile`);
  const spec = [...productSpec(product), ["服务地区", product.service_region]];
  const scheduled = product.market === "COMPUTE" && product.unit === "GPU_HOUR";
  const step = discrete.has(product.unit) ? "1" : "0.001";
  const blocked = product.paused_at || product.status === "DRAFT"
    ? "商品当前不可交易，请返回市场刷新目录。" : ctx.purchaseBlocked;
  panel.insertAdjacentHTML("beforeend", `<section class="stack product-detail">
    <figure class="product-hero"><img src="/mobile/assets/product.jpg" alt="商品示意图"></figure>
    <h2>${escape(product.name)}</h2>
    <p class="product-cost"><strong>${escape(money(product.unit_price, product.currency))}</strong> / ${escape(units[product.unit] ?? product.unit)}</p>
    <p>${escape(profile.name)}${profile.verified ? " · 授权已核验" : ""}</p>
    <dl>${spec.map(([label, value]) => `<div><dt>${label}</dt><dd>${escape(value ?? "—")}</dd></div>`).join("")}</dl>
    ${!blocked ? `<details class="inquiry-details"><summary>发起询价</summary><form class="stack" data-rfq>
      <p data-procurement-subject>采购主体：${escape(ctx.organizationName)}</p>
      ${scheduled ? `
        <label>GPU 数量<input type="number" name="gpu_count" min="1" max="10000" value="${escape(product.specification.gpu_count)}" required></label>
        <label>租用时长（小时）<input type="number" name="duration_hours" min="1" max="2160" value="24" required></label>
        <label>开始时间（本地）<input type="datetime-local" name="starts_at" value="${localTime(48)}" required></label>
      ` : `<label>采购数量（${escape(units[product.unit] ?? product.unit)}）<input type="number" name="quantity" min="${step}" step="${step}" required></label>`}
      <aside class="figma-estimate"><div><strong>预计费用</strong><output data-quote-estimate>待填写</output></div>
        <p>目录价未含税费，以确认的报价为准。</p></aside>
      <label>采购要求<textarea name="requirements" maxlength="3000" ${scheduled ? "" : "required"}></textarea></label>
      <button type="submit" class="primary">提交询价</button>
    </form></details>` : '<button type="button" class="primary" data-blocked-inquiry>发起询价</button>'}
    <details class="record" data-trust><summary>服务指标与 Trust 档案</summary>
      <div class="stack" data-trust-content><p role="status">正在读取服务档案…</p></div>
    </details>
  </section>`);

  const hero = panel.querySelector(".product-hero");
  hero.prepend(svg);
  showCover(hero.querySelector("img"), product);
  panel.querySelector("[data-blocked-inquiry]")?.addEventListener("click", () => ctx.showPurchaseIssue(blocked));
  const form = panel.querySelector("[data-rfq]");
  if (form) bindEstimate(form, product, scheduled);
  if (form) ctx.bind(form, async (fields) => {
    const body = {
      organization_id: ctx.organizationId, product_id: product.id, requirements: fields.requirements.trim(),
    };
    if (scheduled) body.compute_schedule = {
      gpu_count: Number(fields.gpu_count), starts_at: isoTime(fields.starts_at), duration_hours: Number(fields.duration_hours),
    };
    else body.quantity = fields.quantity;
    await ctx.submitInquiry(body);
  });
  await renderTrust(ctx, panel, product.id);
}

async function renderRfqList(ctx, messages) {
  const escape = ctx.escape;
  const route = messages ? "messages" : "rfqs";
  const { panel, svg, header } = await ctx.mount(messages ? threadListScreen : rfqListScreen, {
    title: messages ? "询价沟通" : "询价列表", top: messages ? 134 : 114, crop: messages ? 76 : 55,
    back: !messages && ctx.role === "supplier" ? "#supply" : undefined, backLabel: "返回供给",
    remove: messages ? [
      "Message Filters", "Conversation Nova AI", "Conversation Pixel Lab",
      "Conversation Sora Compute", "Conversation Global Media", "Conversation Beijing Robotics",
    ] : ["Quote Card Pending", "Quote Card Approved", "Quote Card Declined"],
  });
  boardLabel(svg, messages ? "Messages" : "Quote Requests", messages ? "询价沟通" : "询价列表");
  if (messages) svg.querySelector('[id="Header"] text:first-child')?.remove();
  else svg.querySelector('path[d="M128 268 L118 278 L128 288"]')?.remove();
  panel.insertAdjacentHTML("beforeend", `
    ${messages ? "" : `<form data-state-filter class="stack">
      <label>询价状态<select name="state"><option value="">全部</option>${Object.entries(rfqStates).map(([value, label]) =>
        `<option value="${value}">${label}</option>`).join("")}</select></label>
      <button class="secondary" type="submit">筛选</button>
    </form>
    <dialog class="panel rfq-query" id="rfq-query" aria-labelledby="rfq-query-title">
      <h2 id="rfq-query-title">按编号查询</h2>
      <form>
        <label>询价编号<input type="text" role="searchbox" name="rfq_id" maxlength="80" placeholder="输入完整询价编号" autocomplete="off" enterkeyhint="search" required autofocus></label>
        <div class="actions rfq-query-actions">
          <button class="secondary" type="button" data-cancel-query>取消</button>
          <button class="primary" type="submit">查询</button>
        </div>
      </form>
    </dialog>`}
    <section class="stack" data-inquiries aria-label="${messages ? "询价对话列表" : "询价记录"}"></section>`);
  const results = panel.querySelector("[data-inquiries]");
  let activeState = "";
  let activeRfqId = "";
  let loadVersion = 0;
  async function load(state, offset = 0, rfqId = "") {
    const version = ++loadVersion;
    let items;
    if (rfqId) {
      const rfq = await ctx.api(ctx.scoped(`/rfqs/${itemId(rfqId)}`)).catch((error) => {
        if (error.status === 404) return null;
        throw error;
      });
      items = rfq && (!state || rfq.state === state) ? [rfq] : [];
    } else {
      const params = { limit: pageSize + 1, offset, ...(state && { state }) };
      items = await ctx.api(ctx.scoped("/rfqs", params));
    }
    const count = items.length;
    items = items.slice(0, pageSize);
    const products = await Promise.all([...new Set(items.map((rfq) => rfq.product_id))].map(async (id) => [id, await optionalProduct(ctx, id)]));
    if (!ctx.current() || version !== loadVersion) return;
    const byId = new Map(products);
    activeState = state;
    activeRfqId = rfqId;
    results.innerHTML = `${items.map((rfq) => {
      const product = byId.get(rfq.product_id);
      const side = ctx.organizationId === rfq.buyer_organization_id ? "我方采购"
        : ctx.organizationId === rfq.supplier_organization_id ? "我方供应" : "";
      return `<article class="record stack">
        ${ctx.actorRole === "OWNER" && side ? `<span class="trade-side">${side}</span>` : ""}
        <h2>${escape(product?.name ?? `询价 ${rfq.id.slice(0, 8)}`)}</h2>
        <p>${escape(rfqStates[rfq.state] ?? rfq.state)} · ${escape(time(rfq.created_at))}</p>
        ${messages ? "" : `<p class="muted">${escape(rfq.quantity)} ${escape(units[product?.unit] ?? (rfq.compute_schedule ? "GPU 小时" : ""))}</p>`}
        <a class="secondary" href="#${route}/${itemId(rfq.id)}">${messages ? "查看对话" : "查看询价"}</a>
      </article>`;
    }).join("") || `<p>${messages ? "暂无询价对话。" : "暂无符合条件的询价。"}</p>`}
    ${rfqId ? "" : pager(offset, count)}`;
    if (!rfqId) bindPager(ctx, results, (next) => load(activeState, next));
  }
  const form = panel.querySelector("[data-state-filter]");
  if (form) {
    const dialog = panel.querySelector("#rfq-query");
    const query = dialog.querySelector("form");
    const cancel = dialog.querySelector("[data-cancel-query]");
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "secondary rfq-filter-trigger";
    trigger.setAttribute("aria-label", "精确筛选询价");
    trigger.setAttribute("aria-controls", dialog.id);
    trigger.setAttribute("aria-haspopup", "dialog");
    trigger.innerHTML = '<img src="/mobile/assets/search.svg" width="18" height="18" alt="">';
    header.append(trigger);
    trigger.addEventListener("click", () => {
      query.elements.rfq_id.value = activeRfqId;
      query.querySelector(".form-error").hidden = true;
      dialog.showModal();
    });
    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", (event) => {
      if (cancel.disabled) event.preventDefault();
    });
    dialog.addEventListener("close", () => trigger.focus());
    ctx.bind(form, ({ state }) => load(state));
    ctx.bind(query, async ({ rfq_id }) => {
      const id = rfq_id.trim();
      if (!id) throw new Error("请输入完整询价编号。");
      cancel.disabled = true;
      try {
        await load(form.elements.state.value, 0, id);
        dialog.close();
      } finally {
        cancel.disabled = false;
      }
    });
  }
  await load("");
}

function rfqSummary(ctx, rfq, product, quotes) {
  const escape = ctx.escape;
  const name = product?.name ?? quotes[0]?.snapshot.name ?? `询价 ${rfq.id.slice(0, 8)}`;
  const schedule = rfq.compute_schedule;
  return `<section class="record stack">
    <h2>${escape(name)}</h2><p>${escape(rfqStates[rfq.state] ?? rfq.state)}</p>
    <p class="muted">询价编号 <code>${escape(rfq.id)}</code></p>
    <p>采购数量 ${escape(rfq.quantity)} ${escape(units[product?.unit ?? quotes[0]?.snapshot.unit] ?? (schedule ? "GPU 小时" : ""))}</p>
    ${schedule ? `<p>${escape(schedule.gpu_count)} 张 GPU · ${escape(schedule.duration_hours)} 小时<br>
      ${escape(time(schedule.starts_at))} 至 ${escape(time(schedule.ends_at))}</p>` : ""}
    ${rfq.requirements ? `<p>${escape(rfq.requirements)}</p>` : ""}
  </section>`;
}

async function renderRfq(ctx, id) {
  const escape = ctx.escape;
  const path = `/rfqs/${itemId(id)}`;
  const { panel, svg } = await ctx.mount(rfqDetailScreen, {
    title: "询价与报价", top: 114, crop: 55, back: "#rfqs", backLabel: "返回询价",
  });
  svg.querySelector('path[d="M656 268 L646 278 L656 288"]')?.remove();
  boardLabel(svg, "Review Quote Request", "询价与报价");
  const rfq = await ctx.api(ctx.scoped(path));
  const [quotes, product] = await Promise.all([ctx.api(ctx.scoped(`${path}/quotes`)), optionalProduct(ctx, rfq.product_id)]);
  const canQuote = ctx.role === "operator" || (ctx.role === "supplier" && ctx.organizationId === rfq.supplier_organization_id);
  const canAccept = ctx.role === "buyer" && ctx.organizationId === rfq.buyer_organization_id && rfq.state === "QUOTED";
  let matchingOrder;
  if (rfq.state === "ACCEPTED") {
    const related = await ctx.api(ctx.scoped("/orders", { rfq_id: rfq.id, limit: 1 }));
    matchingOrder = related.find((order) => order.rfq_id === rfq.id);
  }
  const opposite = ctx.actorRole === "OWNER" && (
    (ctx.role === "buyer" && ctx.organizationId === rfq.supplier_organization_id) ||
    (ctx.role === "supplier" && ctx.organizationId === rfq.buyer_organization_id));
  panel.insertAdjacentHTML("beforeend", `<div class="stack">
    ${opposite ? `<p class="notice">此询价属于${ctx.role === "buyer" ? "供应" : "采购"}业务，请<a href="#profile">前往个人切换工作模式</a>后处理。</p>` : ""}
    <div class="row"><a href="#messages/${itemId(id)}">进入询价对话</a>
      <button type="button" class="secondary" data-refresh-quotes>刷新报价</button></div>
    ${rfqSummary(ctx, rfq, product, quotes)}
    <section class="stack" aria-label="供应商报价">
      <h2>供应商报价</h2>
      ${quotes.map((quote) => {
        let unavailable = "";
        if (rfq.state === "QUOTED" && quote.state === "SENT") {
          if (!product) unavailable = "商品当前不可交易，这份报价无法接受。";
          else if (product.version !== quote.snapshot.product_version) unavailable = "商品版本已变更，请联系供应商重新报价。";
          else if (Date.parse(quote.expires_at) <= Date.now()) unavailable = "报价已过期，请联系供应商重新报价。";
        }
        return `<article class="record stack">
        <h3>${escape(money(quote.amount, quote.snapshot.currency))}</h3>
        <p>${escape(money(quote.snapshot.unit_price, quote.snapshot.currency))} / ${escape(units[quote.snapshot.unit] ?? quote.snapshot.unit)}</p>
        ${quote.snapshot.tax_and_fees != null ? `<p class="muted">总价含税费及其他费用 ${escape(money(quote.snapshot.tax_and_fees, quote.snapshot.currency))}</p>` : ""}
        <p>${escape(quote.snapshot.terms)}</p>
        <p>${escape(quoteStates[quote.state] ?? quote.state)} · ${escape(time(quote.expires_at))} 到期</p>
        ${unavailable ? `<p class="muted">${escape(unavailable)}</p>` : ""}
        ${canAccept && quote.state === "SENT" && !unavailable ? `<form data-accept-quote="${escape(quote.id)}">
          ${quote.snapshot.buyer_organization_name ? `<p data-procurement-subject>采购主体：${escape(quote.snapshot.buyer_organization_name)}</p>` : ""}
          <button type="submit" class="primary">确认报价并生成订单</button>
        </form>` : ""}
      </article>`;
      }).join("") || "<p>暂未收到供应商报价。</p>"}
      ${rfq.state === "ACCEPTED" ? `<a href="#orders${matchingOrder ? "/" + itemId(matchingOrder.id) : ""}" class="secondary">查看订单</a>` : ""}
    </section>
    ${canQuote && product && ["SUBMITTED", "QUOTED"].includes(rfq.state) ? `<section class="record stack"><h2>回复报价</h2>
      <form class="stack" data-quote>
        <label>单价（${escape(product.currency)}）<input name="unit_price" type="number" min="0.00000001" step="any" value="${escape(product.unit_price)}" required></label>
        <label>税费及其他费用<input name="tax_and_fees" type="number" min="0" step="0.01" value="0.00" required></label>
        <aside class="figma-estimate"><div><strong>本次报价总额</strong><output data-quote-total></output></div>
          <p>单价 × ${escape(rfq.quantity)} ${escape(units[product.unit] ?? product.unit)}，小计四舍五入到分后加上税费及其他费用。</p></aside>
        <label>报价有效期（本地）<input name="expires_at" type="datetime-local" value="${localTime(24)}" required></label>
        <label>交付条款<textarea name="terms" maxlength="3000" required></textarea></label>
        <button type="submit" class="primary">发送报价</button>
      </form></section>` : ""}
    ${canQuote && rfq.state === "SUBMITTED" ? `<details><summary>无法承接</summary><form data-decline class="stack">
      <label>拒绝原因<textarea name="reason" maxlength="3000" required></textarea></label>
      <button type="submit" class="secondary">拒绝询价</button>
    </form></details>` : ""}
  </div>`);
  const refreshQuotes = () => {
    ctx.notify("");
    return ctx.refresh();
  };
  panel.querySelector("[data-refresh-quotes]").addEventListener("click", refreshQuotes);
  const quote = panel.querySelector("[data-quote]");
  if (quote) {
    const total = quote.querySelector("[data-quote-total]");
    const preview = () => {
      const unit = quote.elements.unit_price.value;
      const fees = quote.elements.tax_and_fees.value;
      if (!/^\d{1,12}(\.\d{1,8})?$/.test(unit) || !/^\d{1,21}(\.\d{1,2})?$/.test(fees)) {
        total.value = "请核对单价与税费";
        return false;
      }
      const cents = quoteCents(unit, rfq.quantity, fees);
      if (cents <= 0n || cents >= 10n ** 23n) {
        total.value = "总额超出有效范围";
        return false;
      }
      total.value = `${(cents / 100n).toLocaleString("zh-CN")}.${String(cents % 100n).padStart(2, "0")} ${product.currency}`;
      return true;
    };
    quote.addEventListener("input", preview);
    preview();
    ctx.bind(quote, async ({unit_price, tax_and_fees, expires_at, terms}) => {
      if (!preview()) throw new Error("请核对总额。单价最多 8 位小数，税费最多 2 位小数。");
      await post(ctx, `${path}/quotes`, { unit_price, tax_and_fees, expires_at: isoTime(expires_at), terms: terms.trim() });
      ctx.notify("报价已发送。");
      await ctx.refresh();
    });
  }
  const decline = panel.querySelector("[data-decline]");
  if (decline) ctx.bind(decline, async (fields) => {
    await post(ctx, `${path}/decline`, { reason: fields.reason.trim() });
    ctx.notify("询价已拒绝。");
    await ctx.refresh();
  });
  for (const form of panel.querySelectorAll("[data-accept-quote]")) {
    ctx.bind(form, async () => {
      if (ctx.purchaseBlocked) return ctx.showPurchaseIssue(ctx.purchaseBlocked, "暂无法确认报价");
      let order;
      try {
        order = await post(ctx, `/quotes/${itemId(form.dataset.acceptQuote)}/accept`);
      } catch (error) {
        if (![403, 404, 409, 503].includes(error.status)) throw error;
        ctx.showNotice("暂无法确认报价", error.message, "刷新报价", refreshQuotes);
        return;
      }
      ctx.notify("报价已确认，等待运营归档合同。");
      ctx.route(`orders/${itemId(order.id)}`);
    });
  }
}

async function renderThread(ctx, id) {
  const escape = ctx.escape;
  const rfqPath = `/rfqs/${itemId(id)}`;
  const path = `${rfqPath}/messages`;
  const { panel, svg, header } = await ctx.mount(threadScreen, {
    title: "询价对话", top: 99, crop: 36, back: "#messages", backLabel: "返回沟通",
    remove: ["Order Context", "Messages", "Quick Actions", "Message Composer"],
  });
  const artwork = svg.getElementById("Chat Header");
  if (artwork) {
    const title = artwork.querySelector("text");
    title.textContent = "询价对话";
    title.setAttribute("x", "54");
    title.setAttribute("y", "72");
    title.setAttribute("font-size", "19");
    artwork.replaceChildren(title);
  }
  header.classList.add("thread-header");
  header.insertAdjacentHTML("beforeend", `<a class="secondary" href="#rfqs/${itemId(id)}">查看询价</a>`);
  const [thread, rfq] = await Promise.all([ctx.api(ctx.scoped(path)), ctx.api(ctx.scoped(rfqPath))]);
  const side = ctx.role === "operator" ? "OPERATOR" : rfq.buyer_organization_id === ctx.organizationId ? "BUYER"
    : rfq.supplier_organization_id === ctx.organizationId ? "SUPPLIER" : null;
  const partyNames = { BUYER: "采购方", SUPPLIER: "供应方", OPERATOR: "运营" };
  let { messages, next_before_id: before, can_send: canSend } = thread;
  panel.insertAdjacentHTML("beforeend", `<div class="stack conversation">
    <p class="muted">询价 ${escape(rfq.id.slice(0, 8).toUpperCase())} · ${escape(rfqStates[rfq.state] ?? rfq.state)}</p>
    <form data-older hidden><button type="submit" class="secondary">加载较早消息</button></form>
    <section data-transcript class="stack" aria-label="对话记录"></section>
    <form class="stack" data-message>
      <label>消息<textarea name="body" maxlength="2000" placeholder="输入询价相关问题或交付要求" required></textarea></label>
      <button type="submit" class="primary">发送消息</button>
    </form>
    <p class="muted" data-read-only>此账号可查看对话。</p>
    <form data-refresh-thread><button type="submit" class="secondary">刷新对话</button></form>
  </div>`);
  const transcript = panel.querySelector("[data-transcript]");
  const paginate = panel.querySelector("[data-older]");
  const form = panel.querySelector("[data-message]");
  const refresh = panel.querySelector("[data-refresh-thread]");
  // A slow refresh must not replace messages sent or paged in the meantime.
  function bindThread(control, action) {
    ctx.bind(control, async (fields) => {
      const others = [paginate, form, refresh].filter((other) => other !== control);
      for (const other of others) other.querySelector("button").disabled = true;
      try {
        await action(fields);
      } finally {
        for (const other of others) other.querySelector("button").disabled = false;
      }
    });
  }
  function show() {
    transcript.innerHTML = messages.map((message) => `<article class="record${side && side === message.sender_side ? " from-current-party" : ""}">
      <div class="row"><h2>${escape(message.sender_name)}</h2><span>${escape(partyNames[message.sender_side])}</span>
        <time>${escape(time(message.created_at))}</time></div>
      <p>${escape(message.body).replace(/\r?\n/g, "<br>")}</p>
    </article>`).join("") || "<p>暂无消息。</p>";
    paginate.hidden = !before;
    form.hidden = !canSend;
    panel.querySelector("[data-read-only]").hidden = canSend;
  }
  show();
  if (messages.length) refresh.scrollIntoView({ block: "nearest" });
  bindThread(paginate, async () => {
    const older = await ctx.api(ctx.scoped(path, { before_id: before }));
    messages = [...older.messages, ...messages];
    before = older.next_before_id;
    canSend = older.can_send;
    show();
  });
  bindThread(form, async (fields) => {
    if (!fields.body.trim()) throw new Error("请输入消息内容。");
    if (!fields.body.trim()) throw new Error("请输入消息内容。");
    const message = await post(ctx, ctx.scoped(path), { body: fields.body.trim() });
    messages.push(message);
    if (form.elements.body.value === fields.body) form.reset();
    show();
    ctx.notify("询价消息已发送。");
    form.scrollIntoView({ block: "nearest" });
  });
  bindThread(refresh, async () => {
    const latest = await ctx.api(ctx.scoped(path));
    const overlap = messages.findIndex((message) => message.id === latest.messages[0]?.id);
    if (overlap === -1) before = latest.next_before_id;
    messages = overlap === -1 ? latest.messages : [...messages.slice(0, overlap), ...latest.messages];
    canSend = latest.can_send;
    show();
    refresh.scrollIntoView({ block: "nearest" });
  });
}

export function renderTrade(ctx, page, id) {
  if (ctx.mobile) {
    if (page === "market") return mobileMarket(ctx);
    if (page === "product" && id) return mobileProduct(ctx, id, location.hash.split("/")[2] === "quote", renderTrust);
  }
  if (page === "market") return renderMarket(ctx);
  if (page === "product") return renderProduct(ctx, id);
  if (page === "messages" && id) return renderThread(ctx, id);
  if (page === "rfqs" && id) return renderRfq(ctx, id);
  return renderRfqList(ctx, page === "messages");
}
