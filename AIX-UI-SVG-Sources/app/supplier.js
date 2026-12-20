import { coverButton, navigationIcon, price, productSpecs } from "./mobile-trade.js";
import { short, status } from "./orders.js";

const supplierHome = "prototype_screens/prototype_supplier_01_01_supplier_home.svg";
const supplierProducts = "prototype_screens/prototype_supplier_06_06_my_products.svg";
const markets = { COMPUTE: "算力", TOKEN_API: "模型 API" };
const shortcuts = [
  ["supply/products", "商品与资质"], ["rfqs", "收到的询价"], ["quotes", "报价"],
  ["orders", "供应订单"], ["monitor", "履约"], ["wallet", "供应账单"],
];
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

const allocation = { rented: "出租中", reserved: "待开通", idle: "空闲", unavailable: "暂不可租" };
const resourceStatus = { UNVERIFIED: "待核验", EXPIRED: "权属到期", OFFLINE: "商品未上架" };
const monthDay = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric" });
const rentalTime = new Intl.DateTimeFormat("zh-CN", {
  month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
});

function usageRing(resources) {
  const sum = (key) => resources.reduce((total, item) => total + item[key], 0);
  const total = sum("gpu_count");
  let offset = 0;
  const arcs = Object.keys(allocation).map((key) => {
    const size = sum(key) / total * 100;
    const arc = `<circle class="${key}" cx="60" cy="60" r="52" pathLength="100"
      stroke-dasharray="${size} ${100 - size}" stroke-dashoffset="${-offset}"/>`;
    offset += size;
    return arc;
  }).join("");
  return `<section class="gpu-overview" aria-label="GPU 出租情况">
    <div class="dashboard-caption"><h2>GPU 出租情况</h2><span>共 ${total} 张</span></div>
    <div class="gpu-allocation">
      <div class="gpu-ring">
        <svg viewBox="0 0 120 120" aria-hidden="true">${arcs}</svg>
        <strong>${Number((100 * sum("rented") / total).toFixed(1))}%</strong><span>出租率</span>
      </div>
      <dl>${Object.entries(allocation).map(([key, label]) =>
        `<div><dt><i class="${key}"></i>${label}</dt><dd>${sum(key)} 张</dd></div>`).join("")}</dl>
    </div>
  </section>`;
}

function rentalLinks(ctx, periods, now) {
  return periods.map((item) => {
    const label = item.status === "HELD" ? "待付款预留" : item.status === "CONFIRMED" ? "已确认待开通" :
      Date.parse(item.starts_at) <= now ? "出租中" : "已开通待起租";
    return `<a class="rental-link" href="#monitor/${encodeURIComponent(item.order_id)}">
      <strong>${ctx.escape(item.gpu_model)} · ${item.gpu_count} 张</strong>
      <span>${rentalTime.format(new Date(item.starts_at))} – ${rentalTime.format(new Date(item.ends_at))}</span>
      <span>${label} ›</span>
    </a>`;
  }).join("");
}

function schedule(ctx, panel, periods, now) {
  const days = [];
  const boundary = new Date(now);
  let start = now;
  for (let i = 0; i < 7; i++) {
    boundary.setHours(24, 0, 0, 0);
    const end = boundary.getTime();
    const items = periods.filter((p) => Date.parse(p.starts_at) < end && Date.parse(p.ends_at) > start);
    let booked = 0;
    let opened = 0;
    for (const item of items) {
      const overlap = Math.min(end, Date.parse(item.ends_at)) - Math.max(start, Date.parse(item.starts_at));
      const hours = overlap * item.gpu_count / 3600000;
      if (item.status === "PROVISIONED") opened += hours;
      else booked += hours;
    }
    days.push({ label: i === 0 ? "今天" : monthDay.format(start), booked, opened, items });
    start = end;
  }
  const scale = 100 / Math.max(1, ...days.map((day) => day.booked + day.opened));
  const hours = (value) => value > 0 && value < 0.1 ? "&lt;0.1" : Number(value.toFixed(1));
  const compact = new Intl.NumberFormat("zh-CN", { notation: "compact", maximumFractionDigits: 0 });
  panel.innerHTML = `<div class="dashboard-caption"><h2>未来 7 天租赁排期</h2><span>GPU·小时</span></div>
    <div class="schedule-key"><span><i class="rented"></i>已开通</span><span><i class="reserved"></i>预订及预留</span></div>
    <div class="gpu-days">${days.map(({ label, booked, opened }, index) => {
      const total = opened + booked;
      const top = 100 - scale * total;
      return `<button type="button" aria-expanded="false" data-day="${index}"
        aria-label="${label}，已开通 ${hours(opened)}，预订及预留 ${hours(booked)} GPU·小时">
        <b>${total < 1 ? hours(total) : compact.format(total)}</b>
        <svg viewBox="0 0 32 100" preserveAspectRatio="none" aria-hidden="true">
          <rect class="reserved" width="32" y="${top}" height="${scale * booked}"/>
          <rect class="rented" width="32" y="${100 - scale * opened}" height="${scale * opened}"/>
        </svg><span>${label}</span></button>`;
    }).join("")}</div>
    <p class="schedule-note">今天仅计剩余时段，选择日期查看租约。</p>`;
  const records = panel.parentElement.querySelector("[data-day-orders]");
  for (const button of panel.querySelectorAll("[data-day]")) {
    button.addEventListener("click", () => {
      const open = button.getAttribute("aria-expanded") !== "true";
      panel.querySelector('[aria-expanded="true"]')?.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-expanded", String(open));
      records.hidden = !open;
      const day = days[button.dataset.day];
      records.innerHTML = open ? `<div class="dashboard-caption">
        <h2>${day.label} · ${day.items.length} 笔租约</h2>
        <span>已开通 ${hours(day.opened)} · 预订及预留 ${hours(day.booked)} GPU·小时</span>
      </div>${rentalLinks(ctx, day.items, now)}` : "";
    });
  }
}

function equipment(ctx, resource, periods, now) {
  let x = 0;
  const segments = Object.keys(allocation).map((key) => {
    const width = resource[key] / resource.gpu_count * 100;
    const rect = `<rect class="${key}" x="${x}" width="${width}" height="8"/>`;
    x += width;
    return rect;
  }).join("");
  const breakdown = Object.entries(allocation).filter(([key]) => resource[key])
    .map(([key, label]) => `${label} ${resource[key]}`).join(" · ");
  const change = Math.min(...periods.map((item) =>
    Date.parse(item.starts_at) <= now ? Date.parse(item.ends_at) : Date.parse(item.starts_at)));
  return `<details class="equipment">
    <summary>
      <span><strong>${ctx.escape(resource.gpu_model)} · ${resource.vram_gb} GB</strong>
        <small>${ctx.escape(resource.physical_region)} · ${ctx.escape(short(resource.id))}</small></span>
      <span class="equipment-bar"><strong>${resource.rented} / ${resource.gpu_count} 张出租</strong>
        <svg viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">${segments}</svg></span>
      <span>${breakdown}<small>${resourceStatus[resource.status] ||
        (Number.isFinite(change) ? "下次变动 " + rentalTime.format(change) : "未来 7 天无排期")}</small></span>
    </summary>
    <div class="resource-leases"><strong>${ctx.escape(resource.product_name)}</strong>
      ${rentalLinks(ctx, periods, now) || "<p>当前及未来 7 天暂无租约。</p>"}</div>
  </details>`;
}

function renderFleet(ctx, panel, resources, now) {
  const rows = resources.map((resource) => resource.periods.map((item) => ({ ...item, gpu_model: resource.gpu_model })));
  panel.innerHTML = `<div class="fleet-charts">${usageRing(resources)}<section class="fleet-schedule"></section>
      <section data-day-orders hidden></section></div>
    <section class="fleet-inventory"><div class="dashboard-caption"><h2>设备明细</h2><span>${resources.length} 个资源池</span></div>
      ${resources.map((item, index) => equipment(ctx, item, rows[index], now)).join("")}
    </section>`;
  schedule(ctx, panel.querySelector(".fleet-schedule"), rows.flat().sort((a, b) =>
    Date.parse(a.starts_at) - Date.parse(b.starts_at)), now);
}

async function dashboard(ctx) {
  const title = ctx.isPersonal ? "个人供应工作台" : "供应工作台";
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

  panel.insertAdjacentHTML("beforeend", `<section class="stack supplier-dashboard" aria-label="供应概览">
    <div class="dashboard-caption dashboard-meta">
      <strong>${ctx.escape(ctx.organizationName ?? "供应团队")}</strong>
      <span><time></time><button type="button" class="secondary" data-reload>刷新</button></span>
    </div>
    <div class="supplier-dashboard-grid supplier-metrics">
      <div><span>在架商品</span><strong data-products-count>…</strong></div>
      <div><span>待报价询价</span><strong data-pending-quotes>…</strong></div>
      <div><span>进行中订单</span><strong data-active-orders>…</strong></div>
      <div><span>已完成订单</span><strong data-completed>…</strong></div>
    </div>
    <div class="fleet" hidden></div>
    ${ctx.needsSupplierProfile ? `<section class="record stack">
      <h2>开始供应</h2>
      <p class="muted">先登记供应商名称和市场，再提交资质。通过审核后，商品才可上架。</p>
      <a class="primary" href="#supply/products">登记供应档案</a>
    </section>` : ""}
    <h2>工作入口</h2>
    <div class="supplier-dashboard-grid supplier-shortcuts">${shortcuts.map(([path, label]) =>
      `<a class="secondary" href="#${path}">${navigationIcon(path)}<span>${label}</span></a>`
    ).join("")}</div>
  </section>`);
  const fleet = panel.querySelector(".fleet");
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}`;
  panel.querySelector("[data-reload]").addEventListener("click", ctx.refresh);
  try {
    const data = await ctx.api(path + "/supplier-overview");
    if (!ctx.current()) return;
    panel.querySelector("[data-products-count]").textContent = data.published_products;
    panel.querySelector("[data-pending-quotes]").textContent = data.pending_quotes;
    panel.querySelector("[data-active-orders]").textContent = data.active_orders;
    panel.querySelector("[data-completed]").textContent = data.completed_orders;
    const now = Date.parse(data.as_of);
    panel.querySelector("time").textContent = new Date(now).toLocaleTimeString("zh-CN") + " 更新";
    if (ctx.needsSupplierProfile) return;
    fleet.hidden = false;
    if (data.resources.length) {
      renderFleet(ctx, fleet, data.resources, now);
    } else {
      fleet.innerHTML = `<section class="fleet-empty"><h2>算力设备</h2>
        <p>当前没有登记 GPU 资源池。登记设备后，这里会显示出租率、空闲卡数和租赁排期。</p>
        <a href="#supply/products">查看商品与资质 ›</a></section>`;
      if (data.active_orders + data.completed_orders) {
        const recent = await ctx.api(path + "/supplier-orders?limit=3");
        if (!ctx.current()) return;
        fleet.insertAdjacentHTML("afterbegin", `<section class="fleet-inventory"><h2>近期订单</h2>
          ${recent.map((item) => `<a class="rental-link" href="#monitor/${encodeURIComponent(item.id)}">
            <strong>${ctx.escape(item.product_name)}</strong><span>${ctx.escape(status(item.state))}</span>
            <span>查看履约 ›</span></a>`).join("")}</section>`);
      }
    }
  } catch (error) {
    if (!ctx.current()) return;
    panel.querySelectorAll(".supplier-metrics strong").forEach((item) => { if (item.textContent === "…") item.textContent = "—"; });
    ctx.notify(`暂时无法读取完整的供应概览，请刷新重试。${error.message}`);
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
    title: operator ? "供应审核" : ctx.isPersonal ? "个人供应申请与资质" : "商品与资质",
    back: operator ? undefined : "#supply", backLabel: "返回供应工作台",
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
