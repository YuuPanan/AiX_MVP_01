import { coverButton, navigationIcon, price, productSpecs } from "./mobile-trade.js";

const supplierHome = "prototype_screens/prototype_supplier_01_01_supplier_home.svg";
const supplierProducts = "prototype_screens/prototype_supplier_06_06_my_products.svg";
const markets = { COMPUTE: "算力", TOKEN_API: "模型 API" };
const statuses = {
  DRAFT: "草稿", SUBMITTED: "待审核", APPROVED: "已批准",
  REJECTED: "已退回", SUSPENDED: "已暂停", PUBLISHED: "已发布",
};
const evidenceKinds = {
  COMPUTE_RIGHTS: "算力权属", TOKEN_AUTHORIZATION: "模型授权", BENCHMARK: "基准测试",
};
const units = {
  GPU_HOUR: "GPU 小时", INSTANCE: "实例", RESERVATION: "预留", SERVICE: "服务",
  TOKEN: "Token", INPUT_TOKEN: "输入 Token", OUTPUT_TOKEN: "输出 Token", REQUEST: "请求", IMAGE: "张图片",
};
const textUnits = ["TOKEN", "INPUT_TOKEN", "OUTPUT_TOKEN", "REQUEST"];
const attachmentAccept = "application/pdf,image/png,image/jpeg";
const post = (ctx, path, body) => ctx.api(path, { method: "POST", body });

function expiry(value) {
  const date = new Date(value);
  if (!(date.getTime() > Date.now())) throw new Error("请选择将来的有效期。");
  return date.toISOString();
}

function labelTime(value) {
  return value ? new Date(value).toLocaleString("zh-CN") : "无截止日期";
}

function options(entries, escape) {
  return entries.map(([value, text]) => `<option value="${escape(value)}">${escape(text)}</option>`).join("");
}

async function dashboard(ctx) {
  const title = ctx.isPersonal ? "个人供应工作台" : "供应商工作台";
  let panel;
  if (ctx.mobile) {
    panel = ctx.mountMobile({ title, active: "supply" });
  } else {
    const { svg, panel: desktopPanel } = await ctx.mount(supplierHome, {
      title, top: 170, crop: 113, remove: ["Home Overview", "Home Shortcuts", "Bottom Navigation"],
    });
    const header = svg.getElementById("01 Supplier Home Content");
    header.querySelector('text[x="24"][y="132"]')?.remove();
    header.querySelector('circle[cx="285"][cy="123"]')?.remove();
    header.querySelector('path[d="M280 134 H290"]')?.remove();
    header.querySelector('text[x="24"][y="176"]').textContent = title;
    panel = desktopPanel;
  }

  const shortcuts = [
    ["rfqs", "rfqs", "处理询价"], ["orders", "orders", "查看订单"],
    ["supply/products", "supply", "管理商品"], ["wallet", "wallet", "订单账单"],
  ];
  panel.insertAdjacentHTML("beforeend", `<section class="stack">
    <section class="record stack supplier-summary" aria-label="供给概览">
      <p class="muted">${ctx.isPersonal ? "当前身份" : "当前企业"}</p>
      <h2>${ctx.escape(ctx.organizationName ?? "供应团队")}</h2>
      <div class="supplier-dashboard-grid">
        <div class="supplier-metric"><span class="muted">进行中订单</span><strong data-active-orders>…</strong></div>
        <div class="supplier-metric"><span class="muted">待报价询价</span><strong data-pending-quotes>…</strong></div>
      </div>
    </section>
    <h2>工作入口</h2>
    <div class="supplier-dashboard-grid supplier-shortcuts">${shortcuts.map(([path, icon, label]) =>
      `<a class="secondary" href="#${path}">${navigationIcon(icon)}<span>${label}</span></a>`
    ).join("")}</div>
    ${ctx.mobile ? `<div class="actions supplier-secondary-actions">
      <a class="secondary" href="#monitor">订单监控</a><a class="secondary" href="#notifications">通知</a>
    </div>` : ""}
  </section>`);
  const orders = panel.querySelector("[data-active-orders]");
  const quotes = panel.querySelector("[data-pending-quotes]");
  try {
    const counts = await ctx.api(`/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-overview`);
    orders.textContent = String(counts.active_orders);
    quotes.textContent = String(counts.pending_quotes);
  } catch (error) {
    orders.textContent = quotes.textContent = "—";
    ctx.notify(error.message);
  }
}

async function productPanel(ctx, { title, back, backLabel }) {
  const { svg, panel } = await ctx.mount(supplierProducts, {
    title, back, backLabel, top: 126,
    remove: ["Bottom Navigation", "Product H100", "Product 4090", "Product A100", "Product API"],
  });
  const content = svg.querySelector('[id="06 My Products Content"]');
  content.querySelector('text[x="24"][y="84"]')?.remove();
  content.querySelector('text[x="22"][y="134"]')?.remove();
  content.querySelector('text[x="160"][y="132"]').textContent = title;
  for (const node of content.querySelectorAll('rect[y="158"], text[y="183"], rect[y="552"], text[y="578"]')) {
    node.remove();
  }
  return panel;
}

async function listSuppliers(ctx, operator) {
  const panel = await productPanel(ctx, {
    title: operator ? "供应审核" : ctx.isPersonal ? "个人供应申请与资质" : "供应商品与资质",
    back: operator ? undefined : "#supply", backLabel: "返回供应商工作台",
  });
  const e = ctx.escape;
  let suppliers;
  if (operator) {
    const queues = await Promise.all(["SUBMITTED", "APPROVED", "SUSPENDED"].map(
      (status) => ctx.api(`/admin/suppliers?status=${status}&limit=100`)
    ));
    suppliers = queues.flat();
  } else {
    suppliers = await ctx.api(ctx.scoped("/suppliers"));
  }
  const availableMarkets = Object.entries(markets).filter(([market]) => !suppliers.some((item) => item.market === market));
  const canApply = !operator && (!ctx.isPersonal || !ctx.hasCompanies);
  const hasApproved = suppliers.some((item) => item.status === "APPROVED");
  panel.insertAdjacentHTML("beforeend", `
    <div class="stack">
      ${ctx.isPersonal ? `<h2>个人供应申请</h2>
        ${ctx.hasCompanies ? '<p class="muted">此处保留个人供应记录。新申请请使用具备供应权限的企业身份。</p>' : ""}
      ` : ""}
      ${!operator && (!hasApproved || (ctx.isPersonal && ctx.hasCompanies))
        ? '<button type="button" class="secondary" data-supplier-listing>上架商品</button>' : ""}
      <section class="stack" aria-label="供应档案">
        ${suppliers.length ? suppliers.map((item) => `
          <article class="record stack">
            <strong>${e(item.name)}</strong>
            <span class="muted">${e(markets[item.market])} · ${e(statuses[item.status])}</span>
            <a class="secondary" href="#supply/${encodeURIComponent(item.id)}">${operator ? "查看审核资料" : "管理资质和商品"}</a>
          </article>
        `).join("") : '<p class="muted">当前没有供应档案。</p>'}
      </section>
      ${canApply && availableMarkets.length ? `
        <form data-register-supplier class="record stack">
          <h2>${ctx.isPersonal ? "登记个人供应档案" : "登记供应档案"}</h2>
          <label>${ctx.isPersonal ? "公开供应商名称" : "供应商名称"}<input name="name" maxlength="120" required></label>
          <label>市场<select name="market">${options(availableMarkets, e)}</select></label>
          <button class="primary" type="submit">登记供应档案</button>
        </form>` : ""}
    </div>`);
  const form = panel.querySelector("[data-register-supplier]");
  panel.querySelector("[data-supplier-listing]")?.addEventListener("click", () => {
    if (ctx.isPersonal && ctx.hasCompanies) {
      ctx.showNotice("暂无法上架商品", "个人供应记录仍可查看。请切换至具有供应权限的企业，再提交新的供应申请。",
        ctx.openCompanySupply ? "切换至企业供应" : "返回个人页", ctx.openCompanySupply || (() => ctx.route("profile")));
    } else if (suppliers.length) {
      const progress = suppliers.map((item) => `${markets[item.market]}：${statuses[item.status]}`).join("，");
      ctx.showNotice("暂无法上架商品", `供应商通过审核并核验资质后才可上架商品。当前进度：${progress}。`,
        "查看审核资料", () => ctx.route(`supply/${encodeURIComponent(suppliers[0].id)}`));
    } else {
      ctx.showNotice("暂无法上架商品", `请先登记${ctx.isPersonal ? "个人" : ""}供应档案并提交资质审核。`,
        ctx.isPersonal ? "申请个人供应" : "登记企业供应档案", () => form?.elements.name.focus());
    }
  });
  if (form) ctx.bind(form, async (fields) => {
    const supplier = await post(ctx, "/suppliers", {
      organization_id: ctx.organizationId, name: fields.name.trim(), market: fields.market,
    });
    ctx.notify("供应档案已登记。");
    await ctx.route(`supply/${supplier.id}`);
  });
}

function productForm(compute, e, allowImages) {
  const marketUnits = compute ? ["GPU_HOUR", "INSTANCE", "RESERVATION", "SERVICE"] : textUnits;
  return `<form class="record stack" data-product>
    <h2>新建商品</h2>
    <label>商品名称<input name="name" maxlength="120" required></label>
    ${compute ? `
      <label>GPU 型号<input name="gpu_model" maxlength="120" required></label>
      <label>每份 GPU 张数<input name="gpu_count" type="number" min="1" max="10000" required></label>
      <label>显存（GB）<input name="vram_gb" type="number" min="1" max="1024" required></label>
      <label>物理机房地区<input name="physical_region" maxlength="80" placeholder="例如 us-east-1" required></label>
    ` : `
      ${allowImages ? '<label>模型类型<select name="api_type"><option value="TEXT">文本</option><option value="IMAGE">图片生成</option></select></label>' : ""}
      <label>模型名称<input name="model" maxlength="120" required></label>
      <label>模型版本<input name="model_version" maxlength="120" required></label>
    `}
    <label>服务地区<input name="service_region" maxlength="80" placeholder="例如 US" required></label>
    <label>计费单位<select name="unit">${options(marketUnits.map((unit) => [unit, units[unit]]), e)}</select></label>
    <label>币种<select name="currency"><option>USD</option><option>CNY</option></select></label>
    <label>单价<input name="unit_price" type="number" min="0.00000001" step="0.00000001" required></label>
    <p class="muted">保存草稿后，可在商品卡上传封面。</p>
    <button class="primary" type="submit">创建草稿</button>
  </form>`;
}

async function coverCanvas(file, label) {
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", label);
    const context = canvas.getContext("2d");
    // Match the white background used when the server converts transparent PNGs to JPEG.
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas;
  } finally {
    bitmap.close();
  }
}

function bindCover(ctx, card, path, product) {
  const endpoint = `${path}/products/${encodeURIComponent(product.id)}/cover`;
  const current = card.querySelector("[data-current-cover]");
  let loadId = 0;
  async function loadSaved() {
    const id = ++loadId;
    try {
      const blob = await ctx.api(endpoint, { download: true });
      const image = await coverCanvas(blob, "当前商品封面");
      if (ctx.current() && id === loadId) current.replaceChildren(coverButton(image));
    } catch {
      if (ctx.current() && id === loadId) current.textContent = "封面加载失败";
    }
  }
  if (product.has_cover) void loadSaved();
  const form = card.querySelector("[data-cover]");
  if (!form) return;
  const input = form.elements.file;
  const pick = form.querySelector("[data-pick]");
  const preview = form.querySelector("[data-preview]");
  const cancel = form.querySelector("[data-cancel]");
  const message = form.querySelector("[role=status]");
  function reset() {
    input.value = "";
    preview.hidden = true;
    preview.querySelector(".cover-open")?.remove();
    form.querySelector("[role=alert]").hidden = true;
    message.textContent = "";
  }
  pick.onclick = () => input.click();
  cancel.onclick = () => { reset(); pick.focus(); };
  input.onchange = async () => {
    const file = input.files[0];
    preview.hidden = true;
    form.querySelector("[role=alert]").hidden = true;
    if (!file) return reset();
    if (!["image/jpeg", "image/png"].includes(file.type) || !file.size) {
      message.textContent = "请选择 JPG 或 PNG 图片。";
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      message.textContent = "图片不能超过 5 MiB。";
      return;
    }
    message.textContent = "正在预览…";
    try {
      const image = await coverCanvas(file, "待上传图片预览");
      if (!ctx.current() || input.files[0] !== file) return;
      preview.querySelector(".cover-open")?.remove();
      preview.prepend(coverButton(image));
      preview.hidden = false;
      message.textContent = "待上传 · " + file.name;
      preview.scrollIntoView({ block: "nearest" });
    } catch {
      if (input.files[0] === file) message.textContent = "无法预览，请选择完整的 JPG 或 PNG 图片。";
    }
  };
  ctx.bind(form, async () => {
    if (preview.hidden) return;
    pick.disabled = cancel.disabled = true;
    message.textContent = "正在扫描并保存…";
    try {
      await ctx.upload(endpoint, input.files[0]);
      if (!ctx.current()) return;
      reset();
      pick.textContent = "更换商品图片";
      await loadSaved();
      message.textContent = "商品图片已保存。";
    } catch (error) {
      message.textContent = "";
      if (error.status === 503) throw new Error("安全扫描不可用，图片未保存。请稍后重试。");
      throw error;
    } finally {
      pick.disabled = cancel.disabled = false;
    }
    pick.focus();
  });
}

const reviewOptions = {
  SUBMITTED: [["APPROVED", "批准"], ["REJECTED", "退回"]],
  APPROVED: [["SUSPENDED", "暂停"]],
  SUSPENDED: [["APPROVED", "恢复"]],
};

async function supplierDetails(ctx, id, operator) {
  const e = ctx.escape;
  const path = `/suppliers/${encodeURIComponent(id)}`;
  const supplier = await ctx.api(path);
  if (!operator && supplier.organization_id !== ctx.organizationId) throw new Error("当前主体无法访问此供应档案。");
  const compute = supplier.market === "COMPUTE";
  const rightKind = compute ? "COMPUTE_RIGHTS" : "TOKEN_AUTHORIZATION";
  const panel = await productPanel(ctx, {
    title: operator ? "供应审核" : ctx.isPersonal ? "个人供应资质" : "供应商品与资质",
    back: "#supply/products", backLabel: "返回供应档案",
  });
  const [evidence, products, attachments] = await Promise.all([
    ctx.api(`${path}/evidences`), ctx.api(`${path}/products`), ctx.api(`${path}/attachments?limit=100`),
  ]);
  const activeRights = evidence.filter((item) =>
    item.kind === rightKind && !item.revoked_at && Date.parse(item.valid_until) > Date.now());
  const currentReviewed = activeRights.filter((item) => item.reviewed_at);
  const fileByRef = new Map(attachments.map((item) => [item.reference, item]));
  const canManageApplication = !operator && (!ctx.isPersonal || !ctx.hasCompanies);
  const canEditEvidence = canManageApplication && supplier.status !== "SUBMITTED";
  const canSubmit = canManageApplication && activeRights.length && ["DRAFT", "REJECTED", "APPROVED"].includes(supplier.status);
  const canCreateProduct = canManageApplication && supplier.status === "APPROVED" && currentReviewed.length > 0;
  const review = reviewOptions[supplier.status];
  const supplierAction = review?.length === 1 ? review[0][1] : null;
  panel.insertAdjacentHTML("beforeend", `<div class="stack">
    <div class="record stack">
      <h2>${e(supplier.name)}</h2>
      <span class="muted">${e(markets[supplier.market])} · ${e(statuses[supplier.status])}</span>
      ${supplier.review_reason ? `<p>${e(supplier.review_reason)}</p>` : ""}
    </div>
    <details class="record" aria-label="供应商凭证" ${operator || !canCreateProduct ? "open" : ""}>
      <summary>供应商凭证（${evidence.length}）</summary>
      <div class="stack">
      ${evidence.length ? evidence.map((item) => {
        const file = fileByRef.get(item.reference);
        return `<div class="stack">
          <strong>${e(evidenceKinds[item.kind])} · ${item.revoked_at ? "已撤销" : item.reviewed_at ? "已审" : "待审"}</strong>
          <span class="muted">${e(labelTime(item.valid_until))}</span>
          ${file ? `<button class="secondary" type="button" data-file="${e(file.id)}">下载 ${e(file.filename)}</button>` : `<span class="muted">${e(item.reference)}</span>`}
        </div>`;
      }).join("") : '<p class="muted">暂无凭证。</p>'}
      ${canEditEvidence ? `<form class="stack" data-evidence>
        <label>凭证类型<select name="kind">${options((compute ? [rightKind, "BENCHMARK"] : [rightKind]).map(
          (kind) => [kind, evidenceKinds[kind]]
        ), e)}</select></label>
        <label>有效期<input name="valid_until" type="datetime-local" required></label>
        <label>凭证文件<input name="file" type="file" accept="${attachmentAccept}" required></label>
        <button type="submit" class="secondary">上传并登记凭证</button>
      </form>` : ""}
      ${canSubmit ? '<form data-submit><button type="submit" class="primary">提交供应审核</button></form>' : ""}
      ${operator && review ? `<form data-review class="stack">
        <label>审核决定<select name="decision">${options(review, e)}</select></label>
        <label>${supplierAction ? `${supplierAction}原因` : "审核说明"}<textarea name="reason" maxlength="500" required></textarea></label>
        <button type="submit" class="primary">${supplierAction ? `${supplierAction}供应商` : "保存审核决定"}</button>
      </form>` : ""}
      </div>
    </details>
    <section class="stack supplier-catalog" aria-label="供应商品">
      <h2>供应商品</h2>
      ${canManageApplication ? '<p class="muted">每件 1 张封面 · JPG / PNG · 最多 5 MiB</p>' : ""}
      <div class="stack supplier-cards">
      ${products.length ? products.map((item) => `
        <article class="record stack" id="sku-${e(item.id)}">
          <div class="supplier-product">
            ${!operator ? `<div data-current-cover>${item.has_cover ? "读取中…" : "暂无封面"}</div>` : ""}
            <div><h3>${e(item.name)}</h3>
              <p class="product-cost"><strong>${e(price(item.unit_price))} ${e(item.currency)}</strong> / ${e(units[item.unit] ?? item.unit)}</p>
            </div>
          </div>
          <p>${e([...productSpecs(item), item.service_region].join(" · "))}</p>
          <strong class="trade-side">${e(statuses[item.status])}${item.paused_at ? " · 已暂停" : ""}</strong>
          ${canManageApplication ? `<form data-cover>
            <input type="file" name="file" accept="image/jpeg,image/png" aria-label="商品图片" hidden>
            <button type="button" class="secondary" data-pick>${item.has_cover ? "更换商品图片" : "上传商品图片"}</button>
            <p role="status" class="muted"></p>
            <div class="stack" data-preview hidden>
              <div class="actions"><button type="button" class="secondary" data-cancel>取消</button>
                <button type="submit" class="primary">确认上传</button></div>
            </div>
          </form>` : ""}
          ${compute ? `
            <details data-resources="${e(item.id)}"><summary>算力资源</summary><div class="stack" data-resources-body></div></details>
          ` : ""}
          ${operator && item.status === "PUBLISHED" ? `<details>
            <summary>商品交易 · ${item.paused_at ? "已暂停" : "已开放"}</summary>
            <form data-pause-product="${e(item.id)}" data-paused="${Boolean(item.paused_at)}" class="stack">
              <label>${item.paused_at ? "恢复" : "暂停"}原因<textarea name="reason" maxlength="500" required></textarea></label>
              <button type="submit" class="secondary">${item.paused_at ? "恢复" : "暂停"}商品交易</button>
            </form>
          </details>` : ""}
          ${operator && supplier.status === "APPROVED" && item.status === "DRAFT" && currentReviewed.length ? `
            <form data-publish="${e(item.id)}" class="stack">
              <label>发布凭证<select name="evidence_id">${options(currentReviewed.map(
                (entry) => [entry.id, `${fileByRef.get(entry.reference)?.filename ?? entry.reference} · ${labelTime(entry.valid_until)}`]
              ), e)}</select></label>
              <button type="submit" class="primary">发布商品</button>
            </form>
          ` : ""}
        </article>`).join("") : '<p class="muted">暂无商品。</p>'}
      </div>
    </section>
    ${canCreateProduct ? productForm(compute, e, !ctx.mobile) : !operator
      ? '<button type="button" class="secondary" data-supplier-listing>上架商品</button>' : ""}
  </div>`);

  if (!operator) panel.querySelectorAll(".supplier-cards > article").forEach((card, i) => bindCover(ctx, card, path, products[i]));
  const save = (form, action, text) => {
    if (form) ctx.bind(form, async (fields) => {
      let result;
      try {
        result = await action(fields);
      } catch (error) {
        if (!form.matches("[data-product]") || ![403, 404, 409, 503].includes(error.status)) throw error;
        ctx.showNotice("暂无法上架商品", error.message, "刷新供应档案", () => ctx.refresh());
        return;
      }
      ctx.notify(text);
      await ctx.refresh();
      if (form.matches("[data-product]")) document.getElementById("sku-" + result.id)?.scrollIntoView({ block: "center" });
    });
  };
  const evidenceForm = panel.querySelector("[data-evidence]");
  panel.querySelector("[data-supplier-listing]")?.addEventListener("click", () => {
    if (ctx.isPersonal && ctx.hasCompanies) {
      ctx.showNotice("暂无法上架商品", "请使用具备供应权限的企业身份办理新上架。现有个人供应记录仍可查看。",
        ctx.openCompanySupply ? "切换至企业供应" : "返回个人页", ctx.openCompanySupply || (() => ctx.route("profile")));
    } else {
      ctx.showNotice("暂无法上架商品", `当前供应档案：${statuses[supplier.status]}。供应商及商品对应资质审核通过后方可上架。`,
        supplier.status === "SUBMITTED" ? "刷新审核进度" : "查看供应资质", () => {
          if (supplier.status === "SUBMITTED") return ctx.refresh();
          const credentials = panel.querySelector('[aria-label="供应商凭证"]');
          credentials.open = true;
          credentials.scrollIntoView({ block: "start" });
          evidenceForm?.elements.kind.focus();
        });
    }
  });
  if (evidenceForm) {
    const syncValidity = () => {
      evidenceForm.elements.valid_until.required = evidenceForm.elements.kind.value !== "BENCHMARK";
    };
    evidenceForm.elements.kind.addEventListener("change", syncValidity);
    let staged;
    save(evidenceForm, async (fields) => {
      const valid_until = fields.valid_until ? expiry(fields.valid_until) : null;
      if (!staged || staged.file !== fields.file) {
        const uploaded = await ctx.upload(`${path}/attachments`, fields.file);
        staged = { file: fields.file, reference: uploaded.reference };
      }
      await post(ctx, `${path}/evidences`, { kind: fields.kind, reference: staged.reference, valid_until });
    }, "已登记供应凭证。");
  }
  save(panel.querySelector("[data-submit]"), () => post(ctx, `${path}/submit`), "供应档案已提交审核。");
  save(panel.querySelector("[data-review]"), (fields) => post(ctx, `/admin${path}/review`, {
    decision: fields.decision, reason: fields.reason.trim(),
  }), supplierAction ? `已${supplierAction}供应商。` : "已保存审核决定。");
  const productDraft = panel.querySelector("[data-product]");
  productDraft?.elements.api_type?.addEventListener("change", (event) => {
    const available = event.target.value === "IMAGE" ? ["IMAGE"] : textUnits;
    productDraft.elements.unit.innerHTML = options(available.map((unit) => [unit, units[unit]]), e);
  });
  save(productDraft, (fields) => post(ctx, "/products", {
    supplier_id: supplier.id, market: supplier.market,
    name: fields.name.trim(), service_region: fields.service_region.trim(),
    unit: fields.unit, currency: fields.currency, unit_price: fields.unit_price,
    specification: compute ? {
      gpu_model: fields.gpu_model.trim(), gpu_count: Number(fields.gpu_count),
      vram_gb: Number(fields.vram_gb), physical_region: fields.physical_region.trim(),
    } : { model: fields.model.trim(), model_version: fields.model_version.trim(), api_type: fields.api_type ?? "TEXT" },
  }), "已创建草稿，可上传商品图片。");
  for (const form of panel.querySelectorAll("[data-publish]")) {
    save(form, (fields) => post(ctx, `/products/${encodeURIComponent(form.dataset.publish)}/publish`, {
      evidence_id: fields.evidence_id,
    }), "商品已发布。");
  }
  for (const form of panel.querySelectorAll("[data-pause-product]")) {
    const paused = form.dataset.paused !== "true";
    save(form, (fields) => ctx.api(`/admin/products/${encodeURIComponent(form.dataset.pauseProduct)}/pause`, {
      method: "PATCH", body: { paused, reason: fields.reason.trim() },
    }), paused ? "商品交易已暂停。" : "商品交易已恢复。");
  }
  for (const button of panel.querySelectorAll("[data-file]")) {
    button.addEventListener("click", async () => {
      const file = attachments.find((item) => item.id === button.dataset.file);
      try {
        await ctx.download(`${path}/attachments/${encodeURIComponent(file.id)}`, file.filename);
      } catch (error) {
        ctx.notify(error.message);
      }
    });
  }

  for (const details of panel.querySelectorAll("[data-resources]")) {
    const product = products.find((item) => item.id === details.dataset.resources);
    let loaded = false;
    details.addEventListener("toggle", async () => {
      if (!details.open || loaded) return;
      loaded = true;
      const body = details.querySelector("[data-resources-body]");
      try {
        await renderResources(ctx, body, product, activeRights, evidence, fileByRef, operator, save);
      } catch (error) {
        loaded = false;
        body.textContent = error.message;
      }
    });
  }
}

async function renderResources(ctx, body, product, activeRights, evidence, fileByRef, operator, save) {
  const e = ctx.escape;
  const scroll = body.closest(".board-scroll, .figma-body");
  body.textContent = "正在加载算力资源…";
  const openedAt = scroll.scrollTop;
  const resources = await ctx.api(`/compute/resources?product_id=${encodeURIComponent(product.id)}`);
  if (!ctx.current()) return;
  // Keep the next card under the pointer if the user has scrolled past this request.
  const movedOn = scroll.scrollTop > openedAt && body.getBoundingClientRect().bottom <
    scroll.getBoundingClientRect().top + scroll.clientHeight / 2;
  const remaining = scroll.scrollHeight - scroll.scrollTop;
  const benchmarks = evidence.filter((item) => item.kind === "BENCHMARK" && !item.revoked_at && (
    !item.valid_until || Date.parse(item.valid_until) > Date.now()
  ));
  const documentOptions = (docs) => options(docs.map((item) => [
    item.id, fileByRef.get(item.reference)?.filename ?? item.reference,
  ]), e);
  body.innerHTML = `
    ${resources.length ? resources.map((item) => `<div class="record stack">
      <strong>${e(item.gpu_model)} · ${e(item.gpu_count)} 卡 · ${e(item.physical_region)}</strong>
      <span class="muted">${item.verified_at ? "已核验" : "待核验"} · 权属有效至 ${e(labelTime(item.rights_valid_until))}</span>
      <p>权属凭证 ${e(fileByRef.get(item.ownership_reference)?.filename ?? item.ownership_reference)}<br>
        基准报告 ${e(fileByRef.get(item.benchmark_reference)?.filename ?? item.benchmark_reference)}</p>
      ${operator && !item.verified_at ? `<form class="stack" data-check-resource="${e(item.id)}">
        <label>权属、基准与容量核验说明<textarea name="note" maxlength="500" required></textarea></label>
        <button type="submit" class="primary">核验算力资源</button></form>` : ""}
      </div>`).join("") : '<p class="muted">暂无已登记的算力资源。</p>'}
    ${!operator ? activeRights.length && benchmarks.length ? `
      <form class="stack" data-register-resource><label>可用 GPU 张数<input type="number" name="count" required min="${e(product.specification.gpu_count)}" max="10000"></label>
        <label>权属凭证<select name="rights">${documentOptions(activeRights)}</select></label>
        <label>基准报告<select name="benchmark">${documentOptions(benchmarks)}</select></label>
        <button type="submit" class="secondary">登记算力资源</button>
      </form>` : '<p class="muted">登记算力资源需要有效权属凭证和基准测试报告。</p>' : ""}`;
  if (movedOn) scroll.scrollTop = scroll.scrollHeight - remaining;
  save(body.querySelector("[data-register-resource]"), (fields) => {
    const rights = activeRights.find((item) => item.id === fields.rights);
    const benchmark = benchmarks.find((item) => item.id === fields.benchmark);
    return post(ctx, "/compute/resources", {
      product_id: product.id, gpu_model: product.specification.gpu_model, vram_gb: product.specification.vram_gb,
      physical_region: product.specification.physical_region ?? product.service_region,
      gpu_count: Number(fields.count), ownership_reference: rights.reference,
      rights_valid_until: expiry(rights.valid_until), benchmark_reference: benchmark.reference,
    });
  }, "已登记算力资源。");
  for (const form of body.querySelectorAll("[data-check-resource]")) {
    save(form, (fields) => post(ctx, `/compute/resources/${encodeURIComponent(form.dataset.checkResource)}/verification`, {
      note: fields.note.trim(),
    }), "算力资源已核验。");
  }
}

export async function renderSupplier(ctx, id) {
  const operator = ctx.role === "operator";
  if (!operator && (ctx.role !== "supplier" || !ctx.organizationId)) {
    throw new Error("请切换至有供给权限的身份。");
  }
  if (!id && !operator) return dashboard(ctx);
  if (!id || id === "products") return listSuppliers(ctx, operator);
  return supplierDetails(ctx, id, operator);
}
