const statusLabels = {
  CONTRACT_PENDING: "待确认合同", PAYMENT_PENDING: "待核验付款", PAID: "付款已核验",
  FULFILLING: "履约中", DELIVERED: "待验收", ACCEPTED: "已验收", COMPLETED: "已完成",
  CANCELLED: "已取消", DISPUTED: "争议中", UNPAID: "未付款",
  REFUND_REQUESTED: "退款待审批", REFUND_APPROVED: "已批准 · 待核验实退",
  PARTIALLY_REFUNDED: "部分退款", REFUNDED: "已退款",
  PENDING_VERIFICATION: "回单待核验",
};
const reservationLabels = {
  HELD: "待付款预留", CONFIRMED: "已确认", EXPIRED: "预留已过期", RELEASED: "已释放", PROVISIONED: "已开通",
};
const capacityReviewReasons = {
  RESERVATION_EXPIRED: "原预留已过期",
  RESERVATION_MISSING: "原预订缺少有效预留",
  AUTHORIZATION_UNAVAILABLE: "商品已暂停或授权无法覆盖原时段",
  RESOURCE_UNAVAILABLE: "资源权属或基准核验无法覆盖原时段",
  CAPACITY_UNAVAILABLE: "原时段剩余容量不足",
};
const waiting = {
  PENDING_CONTRACT: "待归档合同", PENDING_START: "待开始履约",
  PENDING_PROVISION: "待登记开通", PENDING_COMPLETION: "待完成订单",
  PENDING_RECEIPT: "待核验到账", EXPIRED_RESERVATION: "待更新预留", OPEN_DISPUTE: "待处理争议",
  PENDING_REFUND: "待处理退款", TOKEN_REVIEW: "待对账用量", FULFILLMENT_OVERDUE: "待记录开通",
  AUTHORIZATION_REVIEW: "商品授权待复核", COMPUTE_CAPACITY_REVIEW: "已到账 · 算力容量待复核",
  GPU_REFUND_REVIEW: "已实退 · GPU 容量待人工复核",
};
const opsActions = {
  PENDING_CONTRACT: "归档合同", PENDING_START: "开始履约",
  PENDING_PROVISION: "登记开通", PENDING_COMPLETION: "完成订单",
  AUTHORIZATION_REVIEW: "查看待复核订单", COMPUTE_CAPACITY_REVIEW: "查看容量复核订单",
  TOKEN_REVIEW: "查看用量复核",
  GPU_REFUND_REVIEW: "查看实退与容量复核",
};
const timelineLabels = {
  "order.created": "订单已生成", "contract.archived": "合同已归档", "contract.confirmed": "交易方已确认合同",
  "payment.awaiting_verification": "等待付款核验", "payment.verified": "运营已核验付款",
  "fulfillment.started": "履约开始", "order.delivered": "已提交交付证据", "delivery.accepted": "买家已验收",
  "order.completed": "运营已结单", "dispute.opened": "争议已发起", "dispute.evidence_added": "已补充争议凭证", "dispute.resolved": "争议已处理",
  "refund.requested": "退款已申请", "refund.reviewed": "退款已审批", "refund.verified": "实退已核验",
  GPU_REFUND_REVIEW: "已实退 · GPU 容量待人工复核", GPU_REFUND_REVIEW_RESOLVED: "GPU 处置凭证已核验",
  COMPUTE_RESERVATION_HELD: "已预留算力容量", COMPUTE_RESERVATION_CONFIRMED: "算力预留已确认",
  COMPUTE_RESERVATION_RELEASED: "算力预留已释放", COMPUTE_PROVISIONED: "算力开通已登记",
  COMPUTE_CAPACITY_REVIEW: "到账已核验 · 容量待复核", COMPUTE_CAPACITY_REVIEW_RESOLVED: "原时段容量已复核",
  TOKEN_CALL_RESERVED: "模型调用已受理", TOKEN_CALL_REVIEW_REQUIRED: "模型用量待复核",
  TOKEN_USAGE_RECORDED: "模型用量已记录",
  TOKEN_CALL_RECONCILED: "用量已对账",
};
const orderStates = Object.keys(statusLabels).slice(0, 9);
const pageSize = 30;
const latestListRequest = new WeakMap();
const status = (key) => statusLabels[key] ?? key;
const date = (value) => value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
const amount = (value, currency) => `${value} ${currency}`;
const short = (value) => value.slice(0, 8).toUpperCase();
export { orderStates, status, reservationLabels, timelineLabels, date, amount, short };
const labelRef = (kind) => ({
  CONTRACT: "合同", PAYMENT: "付款回单", BANK_CREDIT: "收款方到账凭证",
  DELIVERY: "交付凭证", REFUND: "退款凭证", DISPUTE: "争议凭证",
})[kind] ?? kind;
const art = {
  orders: "prototype_screens/prototype_supplier_04_04_my_orders.svg",
  ops: "prototype_screens/prototype_supplier_09_09_notifications.svg",
  wallet: "aix_wallet_v2_01_home.svg",
  contract: "aix_wallet_v2_03_contract_protection.svg",
  payment: "aix_wallet_v2_04_protected_payment.svg",
  fulfillment: "aix_wallet_v2_05_order_control.svg",
  acceptance: "aix_wallet_v2_06_acceptance_settlement.svg",
};

function texts(svg, group, values) {
  const el = svg.getElementById(group);
  if (!el) return;
  const entries = [...el.children].filter((child) => child.localName === "text");
  values.forEach((value, i) => {
    if (value !== undefined && entries[i]) entries[i].textContent = value;
  });
}

function listPager(panel, hasNext, query, load) {
  panel.querySelector("[data-pager]").hidden = !query.offset && !hasNext;
  panel.querySelector("[data-prev]").disabled = !query.offset;
  panel.querySelector("[data-next]").disabled = !hasNext;
  for (const [selector, shift] of [["[data-prev]", -pageSize], ["[data-next]", pageSize]]) {
    panel.querySelector(selector).onclick = () => {
      query.offset += shift;
      void load();
    };
  }
}

const pager = '<div class="actions" data-pager hidden><button type="button" class="secondary" data-prev>上一页</button><button type="button" class="secondary" data-next>下一页</button></div>';

async function records(ctx, panel, path, query, row, empty, onPage) {
  const results = panel.querySelector("[data-results]");
  const error = panel.querySelector("[data-error]");
  const current = {};
  const reload = () => records(ctx, panel, path, query, row, empty, onPage);
  latestListRequest.set(panel, current);
  results.setAttribute("aria-busy", "true");
  panel.querySelector("[data-prev]").disabled = true;
  panel.querySelector("[data-next]").disabled = true;
  try {
    error.hidden = true;
    const result = await ctx.api(ctx.scoped(path, { limit: pageSize + 1, ...query }));
    if (latestListRequest.get(panel) !== current) return;
    const rows = Array.isArray(result) ? result : result.items;
    const items = rows.slice(0, pageSize);
    results.innerHTML = items.length ? items.map(row).join("") : `<p class="muted">${empty}</p>`;
    onPage?.(items, result);
    listPager(panel, rows.length > pageSize, query, reload);
    if (results.getBoundingClientRect().top < Math.max(0, panel.getBoundingClientRect().top)) {
      results.scrollIntoView({ block: "start" });
    }
  } catch (e) {
    if (latestListRequest.get(panel) === current) {
      results.replaceChildren();
      panel.querySelector("[data-pager]").hidden = true;
      onPage?.(null);
      error.innerHTML = `${ctx.escape(e.message)} <button type="button" class="secondary" data-retry>重试</button>`;
      error.querySelector("[data-retry]").onclick = reload;
      error.hidden = false;
      error.scrollIntoView({ block: "nearest" });
    }
  } finally {
    if (latestListRequest.get(panel) === current) results.removeAttribute("aria-busy");
  }
}

function currentOrder(ctx, order) {
  if (ctx.role === "operator") return true;
  const buyer = ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.organizationId === order.supplier_organization_id;
  return ctx.role === "buyer" ? buyer : ctx.role === "supplier" ? supplier : ctx.role === "finance" && (buyer || supplier);
}

const sideNames = { buyer: "采购", supplier: "供应" };

export async function renderOrders(ctx, id) {
  if (id) return renderOrder(ctx, id);
  const title = `${ctx.isPersonal ? "个人" : ""}${sideNames[ctx.role] ?? ""}订单`;
  const { svg, panel } = await ctx.mount(art.orders, {
    title, top: 123,
    remove: ["Bottom Navigation", "Order 01", "Order 02", "Order 03"],
  });
  texts(svg, "04 My Orders Content", ["", title]);
  const query = { offset: 0 };
  panel.insertAdjacentHTML("beforeend", `<div class="stack"><label>订单状态
    <select name="state"><option value="">全部状态</option>${orderStates.map((state) => `<option value="${state}">${status(state)}</option>`).join("")}</select></label>
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`);
  const load = () => records(ctx, panel, "/orders", query, (order) =>
    !currentOrder(ctx, order) ? "" : `<article class="record"><h2>${ctx.escape(order.snapshot.name)}</h2><p>${ctx.escape(status(order.state))} · ${ctx.escape(amount(order.amount, order.currency))}</p>
      ${order.snapshot.buyer_organization_name ? `<p class="muted">采购主体：${ctx.escape(order.snapshot.buyer_organization_name)}</p>` : ""}
      <p class="muted">${short(order.id)} · ${date(order.created_at)}</p><a class="secondary" href="#orders/${encodeURIComponent(order.id)}">查看订单</a></article>`,
    ctx.isPersonal ? "暂无个人订单。" : "当前企业暂无订单。");
  panel.querySelector("select").onchange = (event) => {
    query.offset = 0;
    query.state = event.target.value || undefined;
    void load();
  };
  await load();
}

function bindProcurement(ctx, panel) {
  const { escape } = ctx;
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/procurement`;
  const maySetBudget = !ctx.isPersonal && ["OWNER", "FINANCE"].includes(ctx.actorRole);
  const pageSize = 20;
  panel.insertAdjacentHTML("beforeend", `<div class="stack">
    <form class="stack" data-procurement-month>
      <label>下单月份（UTC）<input name="month" type="month" value="${new Date().toISOString().slice(0, 7)}" required></label>
      <button type="submit" class="secondary">查询采购记录</button>
    </form><div class="stack" data-procurement-results></div>
  </div>`);
  const filter = panel.querySelector("[data-procurement-month]");
  const results = panel.querySelector("[data-procurement-results]");
  const money = (value, currency) => value == null ? "—" : escape(amount(value, currency));
  const unit = (row) => escape(usageUnits[row.unit] ?? (row.unit === "GPU_HOUR" ? "GPU 小时" : row.unit) ?? "—");
  let requestNumber = 0;

  async function load(month, offset = 0, paging = false) {
    const request = ++requestNumber;
    results.innerHTML = '<p class="muted" role="status">正在读取采购记录…</p>';
    let report;
    try {
      report = await ctx.api(ctx.scoped(path, { month, offset, limit: pageSize }));
    } catch (error) {
      if (ctx.current() && request === requestNumber) {
        results.innerHTML = `<p role="alert">${escape(error.message)}</p>`;
        results.scrollIntoView({ block: "nearest" });
      }
      return;
    }
    if (!ctx.current() || request !== requestNumber) return;
    results.innerHTML = `<section class="stack"><h2>${escape(report.month)} ${ctx.isPersonal ? "个人采购统计" : "采购预算"}</h2>
      <p class="muted">按 UTC 下单月份与原币种统计。${ctx.isPersonal ? "" : "预算余额等于预算减去净支出。"}</p>
      ${report.currencies.map((row) => `<div class="record"><h3>${escape(row.currency)}</h3>
        ${ctx.isPersonal ? "" : `<p>预算 ${row.budget == null ? "未设置" : money(row.budget, row.currency)} · 余额 ${money(row.remaining_budget, row.currency)}</p>`}
        <p>订单 ${escape(row.order_count)} 笔 · 应付 ${money(row.ordered_amount, row.currency)}<br>
          已核验 ${money(row.verified_paid, row.currency)} · 已退款 ${money(row.verified_refunded, row.currency)}<br>
          净支出 ${money(row.net_spent, row.currency)}</p></div>`).join("") || `<p class="muted">${ctx.isPersonal ? "本月暂无个人订单。" : "本月暂无订单或预算。"}</p>`}
      ${maySetBudget ? `<form class="stack" data-set-budget>${currencyField("预算币种")}${input("amount", "预算金额", amountAttrs)}
        <button type="submit" class="secondary">保存采购预算</button></form>` : ""}</section>
    <section class="stack"><h2>供应商分析</h2>
      ${report.suppliers.map((row) => `<div class="record"><h3>${escape(row.supplier_name ?? "历史供应商")} · ${escape(row.currency)}</h3>
        <p>订单 ${escape(row.order_count)} 笔 · 完成 ${escape(row.completed_count)} 笔<br>
          应付 ${money(row.ordered_amount, row.currency)} · 净支出 ${money(row.net_spent, row.currency)}<br>
          已核验 ${money(row.verified_paid, row.currency)} · 已退款 ${money(row.verified_refunded, row.currency)}</p></div>`).join("") || '<p class="muted">本月暂无供应商记录。</p>'}</section>
    <section class="stack" data-history><h2>历史成交价</h2>
      <div><button type="button" class="secondary" data-procurement-export>下载月度采购明细 CSV</button></div>
      ${report.history.map((row) => `<article class="record"><h3>${escape(row.product_name ?? "历史商品")}</h3>
        <p>${escape(row.supplier_name ?? "历史供应商")}${row.product_version == null ? "" : ` · 版本 ${escape(row.product_version)}`} · ${escape(status(row.order_state))}<br>
          下单单价 ${money(row.unit_price, row.currency)} / ${unit(row)} · 数量 ${escape(row.quantity ?? "—")}<br>
          应付 ${money(row.amount, row.currency)} · ${escape(date(row.created_at))}</p>
        <a class="secondary" href="#orders/${encodeURIComponent(row.order_id)}">查看历史订单</a></article>`).join("") || '<p class="muted">本月暂无历史订单。</p>'}
      <div class="actions"><button type="button" class="secondary" data-history-prev ${offset ? "" : "disabled"}>上一页历史价格</button>
        <button type="button" class="secondary" data-history-next ${report.next_offset == null ? "disabled" : ""}>下一页历史价格</button></div></section>`;
    if (paging) results.querySelector("[data-history]").scrollIntoView({ block: "start" });
    results.querySelector("[data-history-prev]").onclick = () => load(report.month, Math.max(0, offset - pageSize), true);
    results.querySelector("[data-history-next]").onclick = () => load(report.month, report.next_offset, true);
    results.querySelector("[data-procurement-export]").onclick = async () => {
      try {
        await ctx.download(ctx.scoped(`${path}.csv`, { month: report.month }), `aix-procurement-${report.month}.csv`);
      } catch (error) {
        ctx.notify(error.message);
      }
    };
    const budget = results.querySelector("[data-set-budget]");
    if (budget) ctx.bind(budget, async (fields) => {
      await ctx.api(`${path}/budgets`, {
        method: "PATCH", body: { month: report.month, currency: fields.currency, amount: fields.amount.trim() },
      });
      ctx.notify(`已保存 ${report.month} ${fields.currency} 采购预算。`);
      if (request === requestNumber) await load(report.month, offset);
    });
  }

  ctx.bind(filter, ({ month }) => load(month));
  panel.addEventListener("toggle", () => {
    if (panel.open && !requestNumber) void load(filter.elements.month.value);
  });
}

export async function renderWallet(ctx) {
  const title = `${ctx.isPersonal ? "个人" : ""}${sideNames[ctx.role] ?? "交易"}账单`;
  const { svg, panel } = await ctx.mount(art.wallet, {
    title, top: 275, remove: [
      "Status_Bar", "Lifecycle_Status", "Quick_Actions", "Active_Order", "Bottom_Navigation",
    ],
  });
  texts(svg, "Header", [title]);
  texts(svg, "Wallet_Summary", ["AIX 交易记录", "订单账单", "金额按原币种列示", "本页订单", "—", "待核验回单", "—"]);
  const procurement = ctx.organizationId && ["buyer", "finance"].includes(ctx.role);
  panel.insertAdjacentHTML("beforeend", `<div class="stack">
    <div class="record wallet-overview"><span>本页订单<strong data-page-count>—</strong></span>
      <span>待核验回单<strong data-page-pending>—</strong></span></div>
    ${procurement ? `<details class="record" data-procurement><summary>${ctx.isPersonal ? "个人采购历史与供应商分析" : "采购历史、预算与供应商分析"}</summary></details>` : ""}
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`);
  if (procurement) bindProcurement(ctx, panel.querySelector("[data-procurement]"));
  const { escape } = ctx;
  const updateSummary = (items) => {
    const count = items?.length ?? "—";
    const pending = items?.filter((item) => item.payment_status === "PENDING_VERIFICATION").length ?? "—";
    texts(svg, "Wallet_Summary", [undefined, undefined, undefined, undefined, count, undefined, pending]);
    panel.querySelector("[data-page-count]").textContent = count;
    panel.querySelector("[data-page-pending]").textContent = pending;
  };
  await records(ctx, panel, "/billing/statements", { offset: 0 }, (item) =>
    `<article class="record"><h2>订单 ${short(item.order_id)}</h2>
      <p>${escape(status(item.order_state))} · ${escape(status(item.payment_status))}</p>
      ${item.buyer_title ? `<p class="muted">采购主体：${escape(item.buyer_title)}</p>` : ""}
      <p>${ctx.role === "buyer" ? "应付" : "订单金额"} ${escape(amount(item.amount, item.currency))}<br>待核验 ${escape(amount(item.pending_verification, item.currency))}<br>已核验 ${escape(amount(item.verified_paid, item.currency))}<br>已退款 ${escape(amount(item.verified_refunded, item.currency))}</p>
      ${!ctx.mobile && item.billed_images != null ? `<p>图片计费张数 ${escape(item.billed_images)} 张<br>
      图片用量金额 ${escape(amount(item.image_usage_amount, item.currency))}</p>` : ""}
      <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">查看账单和订单</a></article>`,
    ctx.isPersonal ? "暂无个人交易账单。" : "当前企业暂无交易账单。", updateSummary);
}

export async function renderOps(ctx) {
  const { svg, panel } = await ctx.mount(art.ops, {
    title: "运营待办", top: 123,
    remove: ["Bottom Navigation", "Notice 01", "Notice 02", "Notice 03", "Notice 04"],
  });
  texts(svg, "09 Notifications Content", ["", "运营待办"]);
  panel.innerHTML = `<h1 class="sr-only">运营待办</h1><div class="stack">
    ${ctx.role === "operator" ? '<section class="record" data-intake aria-label="试点接单"><p class="muted" role="status">正在读取接单状态…</p></section>' : ""}
    <label>待办类型<select name="kind"><option value="">全部待办</option>${
    Object.entries(waiting).map(([key, text]) => `<option value="${key}">${text}</option>`).join("")
  }</select></label><div class="row between"><p data-total class="muted" role="status"></p>
    <button type="button" class="secondary" data-refresh-ops>刷新待办</button></div>
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`;
  const query = { offset: 0 };
  const guidance = {
    EXPIRED_RESERVATION: "先核对是否已到账。已付款请走原回单核验，不要求买方重复付款。",
    OPEN_DISPUTE: "核对交付时间与双方凭证，记录处理结论及重新交付或退款安排。",
    FULFILLMENT_OVERDUE: "保留异常证据，联系供需双方确认重交付时间或进入争议处理。",
    TOKEN_REVIEW: "查原调用和上游账单，确认实际用量或未收费后再批准退款。",
    GPU_REFUND_REVIEW: "与供应商核实已开通实例的处置并提交凭证。原时间窗容量继续保留。",
  };
  const load = () => records(ctx, panel, "/admin/orders/exception-list", query, (item) =>
      `<article class="record"><h2>${ctx.escape(item.product_name)}</h2><p>${ctx.escape(waiting[item.kind] ?? item.kind)} · ${ctx.escape(status(item.order_state))}</p>
        <p class="muted">订单 ${short(item.order_id)} · ${date(item.opened_at)}</p>
        ${item.kind === "PENDING_RECEIPT" ? `<p>待核验金额 ${ctx.escape(amount(item.pending_verification, item.currency))}</p>` : ""}
        ${item.kind === "AUTHORIZATION_REVIEW" ? '<p>商品已暂停或授权已失效或变更。请核对凭证，与交易双方确认后续处理。</p>' : ""}
        ${item.kind === "COMPUTE_CAPACITY_REVIEW" ? `<p>${ctx.escape(capacityReviewReasons[item.reason] ?? "原时段容量待复核")}。请重新检查原时段，与交易双方确认处理方式。</p>` : ""}
        ${item.kind === "PENDING_REFUND" ? `<p>${item.reason === "APPROVED"
          ? "退款已批准。请核对外部实退金额、币种和流水，并上传凭证后核验。"
          : "先审核退款理由、剩余实收和未决用量。"}</p>` : ""}
        ${guidance[item.kind] ? `<p>${ctx.escape(guidance[item.kind])}</p>` : ""}
        <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">${opsActions[item.kind] ?? "处理订单"}</a></article>`, "当前没有待办。",
      (_, result) => { panel.querySelector("[data-total]").textContent = result ? `共 ${result.total} 项` : ""; });
  panel.querySelector("select").onchange = (event) => {
    query.offset = 0;
    query.kind = event.target.value || undefined;
    void load();
  };
  panel.querySelector("[data-refresh-ops]").onclick = () => { void load(); };
  const loadIntake = async () => {
    const card = panel.querySelector("[data-intake]");
    if (!card) return;
    let setting;
    try {
      setting = await ctx.api("/admin/intake");
    } catch (error) {
      card.innerHTML = `<p role="alert">无法读取接单状态。${ctx.escape(error.message)}</p>`;
      return;
    }
    const action = setting.paused ? "恢复" : "暂停";
    card.innerHTML = `<details><summary>试点接单 · ${setting.paused ? "已暂停" : "已开放"}</summary>
      ${setting.reason ? `<p class="muted">${ctx.escape(setting.reason)}</p>` : ""}
      <p>暂停接单后无法下新单、发起模型调用或提交新交付。</p>
      <form class="stack">${textarea("reason", `${action}原因`, 'required maxlength="500"')}
        <button type="submit" class="secondary">${action}接单</button>
      </form></details>`;
    ctx.bind(panel.querySelector("[data-intake] form"), async (fields) => {
      await ctx.api("/admin/intake", { method: "PATCH", body: { paused: !setting.paused, reason: fields.reason.trim() } });
      ctx.notify(`已${action}试点接单。`);
      await ctx.refresh();
    });
  };
  await Promise.all([load(), loadIntake()]);
}

const input = (name, title, attrs = "required") => `<label>${title}<input name="${name}" ${attrs}></label>`;
const textarea = (name, title, attrs = "required maxlength=\"3000\"") => `<label>${title}<textarea name="${name}" ${attrs}></textarea></label>`;
const fileField = (title, required = true) => input("file", title,
  `type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" ${required ? "required" : ""}`) +
  '<button type="button" class="secondary" data-clear-attachment hidden>清除已选附件</button>';
const currencyField = (label) => `<label>${label}<select name="currency" required><option value="">请选择</option><option>USD</option><option>CNY</option></select></label>`;
const timeAttrs = 'type="datetime-local" step="1" required';
const amountAttrs = 'type="text" inputmode="decimal" maxlength="24" required';
const pair = (key, value, escape) => `<dt>${key}</dt><dd>${escape(value ?? "—")}</dd>`;
const confirmation = (value) => value ? `已确认 · ${date(value)}` : "待确认";

function creditText(credit) {
  return `${amount(credit.amount, credit.currency)} · ${credit.channel} · ${credit.external_reference}`;
}

const usageLabels = { RECORDED: "已记录", PENDING: "执行中", REVIEW_REQUIRED: "待运营复核", NO_CHARGE: "未收费" };
const usageUnits = { INPUT_TOKEN: "输入 Token", OUTPUT_TOKEN: "输出 Token", TOKEN: "Token", REQUEST: "次调用", IMAGE: "张图片" };
const reviewReasons = {
  TIMEOUT: "上游超时", INVALID_RESPONSE: "上游响应无法核验", UPSTREAM_ERROR: "上游请求异常", INTERRUPTED: "流式传输中断",
  CLIENT_DISCONNECT: "接收连接已断开",
};
const settledUsage = (entry) => entry?.status === "RECORDED" || entry?.status === "NO_CHARGE";

function generatedPng(image) {
  const maxBytes = 4 * 1024 * 1024;
  if (image?.content_type !== "image/png" || typeof image.b64_json !== "string" ||
      image.b64_json.length > 4 * Math.ceil(maxBytes / 3)) {
    throw new Error("图片内容不可用。");
  }
  const bytes = Uint8Array.from(atob(image.b64_json), (character) => character.charCodeAt(0));
  if (bytes.length < 33 || bytes.length > maxBytes ||
      ![137, 80, 78, 71, 13, 10, 26, 10].every((value, index) => bytes[index] === value)) {
    throw new Error("图片内容不可用。");
  }
  const header = new DataView(bytes.buffer);
  const width = header.getUint32(16), height = header.getUint32(20);
  if (header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452 ||
      !width || !height || width > 2048 || height > 2048) {
    throw new Error("图片内容不可用。");
  }
  return new Blob([bytes], { type: "image/png" });
}

function downloadGeneratedPng(blob) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "aix-generated.png";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function readModelStream(response, append) {
  const usageId = response.headers.get("X-AIX-Usage-ID");
  const interrupted = () => Object.assign(new Error("流式响应未收到终态，请刷新或重试原请求查看用量。"), { usageId });
  if (response.headers.get("content-type")?.split(";")[0] !== "text/event-stream" || !response.body || !usageId) {
    throw interrupted();
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw interrupted();
      pending += decoder.decode(value, { stream: true });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(pending))) {
        const lines = pending.slice(0, boundary.index).split(/\r?\n/);
        pending = pending.slice(boundary.index + boundary[0].length);
        const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        if (!["delta", "done", "review"].includes(event)) continue;
        const data = JSON.parse(lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n"));
        if (event === "delta") {
          if (typeof data?.content !== "string") throw interrupted();
          append(data.content);
        } else {
          if (data?.usage?.id !== usageId || data.usage.status !== (event === "done" ? "RECORDED" : "REVIEW_REQUIRED")) {
            throw interrupted();
          }
          return { event, usage: data.usage };
        }
      }
    }
  } catch {
    throw interrupted();
  } finally {
    await reader.cancel().catch(() => {});
  }
}

function usageRows(usage, escape, operator = false) {
  if (!usage.length) return '<li class="muted">暂无模型用量记录。</li>';
  return usage.map((entry) => {
    const details = [date(entry.created_at), usageLabels[entry.status] ?? entry.status];
    const unit = usageUnits[entry.unit] ?? entry.unit;
    const profile = entry.gateway_profile;
    if (entry.id) details.push(`用量编号 ${entry.id}`);
    if (entry.provider_request_id) details.push(`上游响应编号 ${entry.provider_request_id}`);
    if (entry.review_reason) details.push(reviewReasons[entry.review_reason] ?? entry.review_reason);
    if (profile?.provider_id) details.push(`上游服务商 ${profile.provider_id}`);
    if (profile?.upstream_model || entry.provider_model) {
      details.push(`上游模型 ${profile?.upstream_model ?? entry.provider_model}${profile?.model_version ? ` · ${profile.model_version}` : ""}`);
    }
    if (profile?.processing_region) details.push(`处理区域 ${profile.processing_region}`);
    if (profile?.rate_version) details.push(`费率版本 ${profile.rate_version}`);
    if (profile?.unit_price != null) details.push(`成交单价 ${amount(profile.unit_price, entry.currency)} / ${unit}`);
    if (entry.input_tokens != null && entry.output_tokens != null) {
      details.push(`输入 ${entry.input_tokens} Token，输出 ${entry.output_tokens} Token`);
    }
    if (entry.unit === "IMAGE" && entry.units != null) details.push(`图片用量 ${entry.units} 张`);
    if (entry.billable_units != null) details.push(`计费 ${entry.billable_units} ${unit}`);
    if (entry.amount != null) details.push(`用量金额 ${amount(entry.amount, entry.currency)}`);
    if (entry.streamed) {
      details.push("流式调用");
      if (entry.upstream_headers_ms != null) details.push(`上游响应头 ${entry.upstream_headers_ms} ms`);
      if (entry.first_content_ms != null) details.push(`上游首段内容 ${entry.first_content_ms} ms`);
      if (entry.elapsed_ms != null) details.push(`网关上游耗时 ${entry.elapsed_ms} ms`);
    }
    if (operator && entry.provider_cost != null) details.push(`上游成本 ${amount(entry.provider_cost, entry.provider_currency)}`);
    if (operator && entry.unit === "IMAGE" && entry.provider_rate_per_image != null) {
      details.push(`上游费率 ${entry.provider_rate_per_image} ${entry.provider_currency} / 张`);
    }
    if (operator && entry.unit !== "IMAGE" && entry.provider_input_rate != null && entry.provider_output_rate != null) {
      details.push(`上游费率每百万 Token · 输入 ${entry.provider_input_rate} · 输出 ${entry.provider_output_rate} ${entry.provider_currency}`);
    }
    return `<li>${escape(details.join(" · "))}</li>`;
  }).join("");
}

async function mountOrder(ctx, order) {
  const ref = `订单 ${short(order.id)}`;
  const money = amount(order.amount, order.currency);
  const mount = async (artwork, options) => {
    const stage = await ctx.mount(artwork, { ...options, back: "#orders", backLabel: "返回订单" });
    stage.svg.getElementById("Header").querySelector("path")?.remove();
    return stage;
  };
  const fitAmount = (label, space) => {
    const width = label.getComputedTextLength();
    if (width > space) label.setAttribute("font-size", Math.floor(label.getAttribute("font-size") * space / width));
  };
  if (order.state === "CONTRACT_PENDING") {
    const stage = await mount(art.contract, { title: "合同与确认", top: 215, crop: 60,
      remove: ["Status_Bar", "Protection_Terms", "Release_Schedule", "Contract_Document", "Acknowledgement", "CTA_Sign_Continue"] });
    texts(stage.svg, "Header", ["合同与确认", "02 · 合同"]);
    texts(stage.svg, "Order_Summary", [ref, status(order.state), "", money]);
    fitAmount(stage.svg.getElementById("Order_Summary").querySelector('text[y="178"]'), 210);
    return stage;
  }
  if (order.state === "PAYMENT_PENDING") {
    const stage = await mount(art.payment, { title: "付款核验", top: 284, crop: 60,
      remove: ["Status_Bar", "Partner_Notice", "Payment_Methods", "Coverage", "CTA_Authorize_Payment"] });
    texts(stage.svg, "Header", ["付款核验", "03 · 付款"]);
    texts(stage.svg, "Amount_Summary", [ctx.role === "supplier" ? "订单金额" : "订单应付金额", money, "订单编号", short(order.id), "付款状态", status(order.state)]);
    fitAmount(stage.svg.getElementById("Amount_Summary").querySelector('text[y="190"]'), 306);
    return stage;
  }
  if (["DELIVERED", "ACCEPTED", "COMPLETED", "CANCELLED", "DISPUTED"].includes(order.state)) {
    const stage = await mount(art.acceptance, { title: "验收与交易记录", top: 209,
      remove: ["Status_Bar", "Contract_Actual", "Evidence", "Settlement", "Decision_Options", "CTA_Accept_Settle"] });
    texts(stage.svg, "Header", ["验收与交易记录", "05 · 验收"]);
    texts(stage.svg, "Acceptance_Window", ["当前订单状态", status(order.state), short(order.id)]);
    return stage;
  }
  const stage = await mount(art.fulfillment, { title: "履约与交付", top: 310,
    remove: ["Status_Bar", "Milestones", "Delivery_Intelligence", "CTA_Review_Acceptance"] });
  texts(stage.svg, "Header", ["履约与交付", "04 · 履约"]);
  texts(stage.svg, "Running_Order", [ref, "", status(order.state), "", "订单金额", money, "", ""]);
  const card = stage.svg.getElementById("Running_Order");
  fitAmount(card.querySelector('text[x="43"][y="250"]'), 285);
  for (const element of card?.querySelectorAll('circle, rect[y="117"], rect[y="266"]') ?? []) element.remove();
  return stage;
}

async function maybe(ctx, path) {
  try {
    return await ctx.api(path);
  } catch (e) {
    if (e.status !== 404) throw e;
    return null;
  }
}

async function renderOrder(ctx, id) {
  const orderPath = `/orders/${encodeURIComponent(id)}`;
  const computePath = `/compute/orders/${encodeURIComponent(id)}`;
  const order = await ctx.api(ctx.scoped(orderPath));
  if (!currentOrder(ctx, order)) throw Object.assign(new Error("当前身份无法查看此订单。"), { status: 404 });
  const { panel } = await mountOrder(ctx, order);
  const { escape } = ctx;
  const operator = ctx.role === "operator";
  const buyer = ctx.role === "buyer" && ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.role === "supplier" && ctx.organizationId === order.supplier_organization_id;
  const finance = ctx.role === "finance" && ctx.organizationId === order.buyer_organization_id;
  const compute = order.market === "COMPUTE";
  const scheduledCompute = compute && Boolean(order.snapshot.compute_schedule || order.compute_reservation);
  const capacityReview = order.compute_capacity_review;
  const tokenOrder = order.market === "TOKEN_API";
  const modelSpec = order.snapshot.specification ?? {};
  const imageOrder = tokenOrder && modelSpec.api_type === "IMAGE" && order.snapshot.unit === "IMAGE";
  const contract = order.contract;
  const pendingSigners = contract ? [!contract.buyer_confirmed_at && "采购方", !contract.supplier_confirmed_at && "供应方"].filter(Boolean) : [];
  const contractConfirmed = contract && !pendingSigners.length;
  const canConfirm = contract && ((buyer && !contract.buyer_confirmed_at) || (supplier && !contract.supplier_confirmed_at));
  const usagePath = operator ? "/admin/token/usage" : "/usage/records";
  const usePath = ctx.scoped(usagePath, { order_id: order.id, limit: 200 });
  const mayReadPayment = operator || buyer || finance;
  const [files, timeline, reservation, provision, receipts, usage] = await Promise.all([
    ctx.api(ctx.scoped(`${orderPath}/attachments`, { limit: 100 })),
    ctx.api(ctx.scoped(`${orderPath}/timeline`, { limit: 100 })),
    compute && order.compute_reservation ? maybe(ctx, `${computePath}/reservation`) : null,
    compute && !["CONTRACT_PENDING", "PAYMENT_PENDING", "PAID"].includes(order.state)
      ? maybe(ctx, `${computePath}/provisioning`) : null,
    mayReadPayment ? ctx.api(ctx.scoped(`${orderPath}/payment-receipts`, { limit: 50 })) : [],
    tokenOrder ? ctx.api(usePath) : [],
  ]);
  const attachments = files.filter(({kind}) => operator || (kind !== "BANK_CREDIT" &&
    (mayReadPayment || !["PAYMENT", "REFUND"].includes(kind))));
  const activeReceipt = receipts.find((receipt) => receipt.state === "PENDING");
  // Suppliers can read the statement but not the buyer's payment receipts.
  const awaitingCredit = Boolean(activeReceipt) || order.statement.payment_status === "PENDING_VERIFICATION";
  const imageBillDetails = (bill) => pair("图片计费张数", `${bill.billed_images} 张`, escape) +
    pair("图片用量金额", amount(bill.image_usage_amount, bill.currency), escape);
  const refreshImageBill = async () => {
    const details = panel.querySelector("[data-image-statement]");
    if (!details) return;
    const fresh = await ctx.api(ctx.scoped(orderPath)).catch(() => null);
    if (ctx.current() && fresh?.statement?.billed_images != null) details.innerHTML = imageBillDetails(fresh.statement);
  };
  const updateUsage = (entry) => {
    const index = usage.findIndex((item) => item.id === entry.id);
    if (index === -1) usage.push(entry);
    else usage[index] = entry;
    panel.querySelector("[data-model-usage]").innerHTML = usageRows(usage, escape, operator);
    updateGuide();
  };
  const approvedRefund = order.refunds.some((refund) => refund.state === "APPROVED");
  const pendingRefund = approvedRefund || order.refunds.some((refund) => refund.state === "REQUESTED");
  const active = ["PAID", "FULFILLING", "DELIVERED", "ACCEPTED"].includes(order.state);
  const missingCredit = active && !order.payment?.bank_credited_at;
  const unsettledUsage = usage.some((entry) => ["REVIEW_REQUIRED", "PENDING"].includes(entry.status));
  const rejectedReceipt = receipts.find((receipt) => receipt.state === "REJECTED");
  const reservationExpired = reservation?.status === "EXPIRED";
  const paymentInstructions = mayReadPayment && contractConfirmed && !capacityReview && (!scheduledCompute ||
    (reservation && !["EXPIRED", "RELEASED"].includes(reservation.status))) ? contract.payment_instructions : null;
  const contractFile = contract && attachments.find((attachment) => attachment.reference === contract.evidence_ref);
  const actionHandlers = [];
  const form = (fields, label, handler, variant = "primary") => {
    const index = actionHandlers.push(handler) - 1;
    return `<form class="stack" data-order-action="${index}">${fields}<button type="submit" class="${variant}">${label}</button></form>`;
  };
  const post = (path, body, options = {}) => ctx.api(path, { method: "POST", body, ...options });
  const change = (path, body, message) => async (fields, el) => {
    const value = typeof body === "function" ? await body(fields, el) : body;
    await post(path, value);
    ctx.notify(message);
    return ctx.refresh();
  };
  const staged = new WeakMap();
  const upload = async (fields, el, kind) => {
    if (!fields.file?.size) throw new Error("请选择非空附件。");
    const saved = staged.get(el);
    if (saved?.file === fields.file) return saved.attachment;
    const attachment = await ctx.upload(`${orderPath}/attachments`, fields.file, kind);
    staged.set(el, { file: fields.file, attachment });
    return attachment;
  };
  const downloadButtons = [];
  const download = (path, name, label) => {
    const index = downloadButtons.push(() => ctx.download(path, name)) - 1;
    return `<button type="button" class="secondary" data-order-download="${index}">${escape(label)}</button>`;
  };
  const downloadAttachment = (attachment, label) => download(ctx.scoped(`${orderPath}/attachments/${encodeURIComponent(attachment.id)}`), attachment.filename, label);

  let actions = "";
  if (order.state === "CONTRACT_PENDING") {
    if (!contract && operator) {
      actions = '<p class="muted">归档后由采购方与供应方分别确认合同。</p>';
      actions += form(input("version", "合同版本", "required maxlength=160") + textarea("payment_instructions", "付款指引") + fileField("合同附件"),
        "上传并归档合同", change(`${orderPath}/contract`, async (fields, el) => {
          const attachment = await upload(fields, el, "CONTRACT");
          return { version: fields.version, payment_instructions: fields.payment_instructions,
            evidence_ref: attachment.reference, sha256: attachment.sha256 };
        }, "合同附件已归档"));
    } else if (!contract) {
      actions = '<p class="muted">等待运营归档合同。归档后由采购方与供应方分别确认。</p>';
    } else {
      actions = `<dl>${pair("采购方确认", confirmation(contract.buyer_confirmed_at), escape)}
        ${pair("供应方确认", confirmation(contract.supplier_confirmed_at), escape)}</dl>
        <p class="muted">${pendingSigners.length ? `等待${pendingSigners.join("与")}确认合同。` : ""}双方确认后，采购方或财务可在此提交付款回单。</p>`;
      if (canConfirm) {
        actions += form("", "确认合同",
          change(`${orderPath}/contract/confirm`, { organization_id: ctx.organizationId }, "合同已确认"));
      }
    }
  }
  if (reservationExpired && ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(order.state)) {
    actions += `<p class="notice">算力预留已过期，请勿继续付款。${contractConfirmed ? "已付款可提交回单，由运营核验到账并复核容量。" : "请等待运营检查原时段。"}</p>`;
    if (operator) actions += form("", "更新算力预留", change(`${computePath}/reservation`, undefined, "算力预留已更新"));
  }
  if (order.state === "PAYMENT_PENDING") {
    if (rejectedReceipt && !awaitingCredit) {
      actions += `<p class="muted">上一笔回单已退回。原因：${escape(rejectedReceipt.review_note)}</p>`;
    }
    if (activeReceipt && operator) {
      const reviewPath = `${orderPath}/payment-receipts/${encodeURIComponent(activeReceipt.id)}/review`;
      const attachment = attachments.find((item) => item.id === activeReceipt.attachment_id);
      actions += `<p>待核验回单 ${escape(creditText(activeReceipt))}。</p>${attachment ? downloadAttachment(attachment, "下载买方回单") : ""}`;
      actions += '<p class="muted">请以收款方到账记录为准，核对渠道、流水、金额和币种，并上传收款方凭证。</p>';
      actions += form(input("channel", "到账渠道", "required maxlength=160") + input("external_reference", "到账流水号", "required maxlength=160") +
        input("amount", "到账金额", amountAttrs) + currencyField("到账币种") + input("credited_at", "入账时间（本地）", timeAttrs) +
        fileField("收款方到账凭证") + textarea("note", "核验说明"), reservationExpired ? "核验已到账" : "确认到账",
        change(reviewPath, async (fields, el) => {
          const creditedAt = new Date(fields.credited_at).toISOString();
          const proof = await upload(fields, el, "BANK_CREDIT");
          return { decision: "APPROVE", note: fields.note, bank_credit: { channel: fields.channel,
            external_reference: fields.external_reference, amount: fields.amount.trim(), currency: fields.currency,
            credited_at: creditedAt, evidence_ref: proof.reference } };
        }, "付款已核验"));
      actions += form(textarea("note", "退回原因"), "退回回单", change(reviewPath,
        (fields) => ({ decision: "REJECT", note: fields.note }), "回单已退回"), "secondary");
    } else if (awaitingCredit) {
      actions += `<p class="muted">${reservationExpired ? "付款凭证已提交，等待运营核验到账和复核容量。" : "付款凭证已提交，等待运营核验。"}</p>`;
    } else if ((buyer || finance) && contractConfirmed && (paymentInstructions || scheduledCompute)) {
      actions += paymentInstructions ? `<p>双方已确认合同。请按付款指引完成外部付款，再提交回单供运营核验。</p>
        <dl>${pair("应付金额", amount(order.amount, order.currency), escape)}
        ${pair("付款指引", paymentInstructions, escape)}</dl>` :
        '<p class="muted">当前付款指引已关闭。此入口仅用于提交已经支付的款项回单。</p>';
      actions += form(input("channel", "付款渠道", "required maxlength=160") + input("external_reference", "外部流水号", "required maxlength=160") + fileField("付款回单"),
        paymentInstructions ? "提交付款凭证" : "提交已付款回单", change(`${orderPath}/payment-receipts`, async (fields, el) => ({
          channel: fields.channel, external_reference: fields.external_reference, amount: order.amount,
          currency: order.currency, evidence_ref: (await upload(fields, el, "PAYMENT")).reference,
        }), "付款凭证已提交，等待运营核验。"));
    } else if (!reservationExpired) {
      if (buyer || finance) {
        actions += '<p class="muted">付款指引暂未开放。请联系运营核对订单，再刷新查看。</p>';
      } else {
        actions += '<p class="muted">双方已确认合同，等待采购方或财务提交付款回单。</p>';
      }
    }
  }
  const canProceed = !missingCredit && !capacityReview && !approvedRefund;
  if (order.state === "PAID" && canProceed) {
    actions = operator ? form("", "开始履约", change(`${orderPath}/start-fulfillment`, undefined, "履约已开始"))
      : '<p class="muted">到账已核验，等待运营开始履约。</p>';
  }
  if (order.state === "FULFILLING" && canProceed) {
    if (compute && !provision && operator && (!reservation || reservation.status === "CONFIRMED")) {
      let schedule = "";
      if (!reservation) {
        const resources = await ctx.api(`/compute/resources?product_id=${encodeURIComponent(order.snapshot.product_id)}`);
        schedule = `<label>已验证资源<select name="resource_id" required><option value="">请选择</option>${resources
          .filter((item) => item.verified_at && Date.parse(item.rights_valid_until) > Date.now())
          .map((item) => `<option value="${escape(item.id)}">${escape(item.gpu_model)} · ${short(item.id)}</option>`).join("")}</select></label>` +
          input("starts_at", "服务开始时间（本地）", timeAttrs) + input("ends_at", "服务结束时间（本地）", timeAttrs);
      }
      actions = form(schedule + input("instance_reference", "实例引用", "required maxlength=200") + input("opened_at", "实际开通时间（本地）", timeAttrs) +
        input("delivery_owner", "交付负责人", "required maxlength=200") + fileField("开通凭证"),
        "登记算力开通", change(`${computePath}/provisioning`, async (fields, el) => {
          const openedAt = new Date(fields.opened_at).toISOString();
          const proof = await upload(fields, el, "DELIVERY");
          return { resource_id: reservation?.resource_id ?? fields.resource_id,
            starts_at: reservation?.starts_at ?? new Date(fields.starts_at).toISOString(),
            ends_at: reservation?.ends_at ?? new Date(fields.ends_at).toISOString(),
            opened_at: openedAt, instance_reference: fields.instance_reference,
            delivery_owner: fields.delivery_owner, opening_attachment_id: proof.id };
        }, "已登记算力开通"));
    }
    if (imageOrder && buyer && !ctx.mobile) {
      actions += form(textarea("prompt", "图片提示词", "required maxlength=2000") +
        '<p class="muted">每次生成 1 张。请在离开订单前下载生成的图片。</p>' +
        '<p data-image-status role="status" class="muted" hidden></p>' +
        '<figure data-image-preview class="stack" hidden><figcaption>最近生成的图片</figcaption>' +
        '<canvas role="img" aria-label="生成的图片" hidden></canvas>' +
        '<button type="button" class="secondary" data-image-download>下载图片 PNG</button></figure>', "生成图片",
      async ({ prompt }, el) => {
        const previous = ctx.modelAttempts.get(order.id);
        if (previous && previous.prompt !== prompt &&
            !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
          throw new Error("上一条生成结果待确认，请用原提示词重试或刷新查看用量。");
        }
        const attempt = previous?.prompt === prompt ? previous : { prompt, key: crypto.randomUUID() };
        ctx.modelAttempts.set(order.id, attempt);
        const status = el.querySelector("[data-image-status]");
        const showStatus = (message) => {
          status.textContent = message;
          status.hidden = !message;
        };
        const finish = () => {
          if (ctx.modelAttempts.get(order.id) !== attempt) return;
          ctx.modelAttempts.delete(order.id);
          if (el.elements.prompt.value === prompt) el.elements.prompt.value = "";
        };
        ctx.notify("");
        showStatus("正在生成图片…");
        let result;
        try {
          result = await post(`/model-gateway/${encodeURIComponent(modelSpec.model)}/images/generations`,
            { order_id: order.id, prompt }, {
              headers: { "Idempotency-Key": attempt.key }, signal: ctx.viewSignal,
            });
          if (!ctx.current()) return;
          if (result?.usage?.order_id !== order.id || result.usage.idempotency_key !== attempt.key
              || result.usage.unit !== "IMAGE" || result.usage.status !== "RECORDED") {
            throw new Error("图片用量结果无法核验。");
          }
        } catch (error) {
          if (!ctx.current()) return;
          if (error.usageId) {
            const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
            const records = await ctx.api(recordPath).catch(() => []);
            if (!ctx.current()) return;
            const original = records.find((entry) => entry.idempotency_key === attempt.key);
            if (original) {
              updateUsage(original);
              if (settledUsage(original)) {
                showStatus(original.status === "RECORDED"
                  ? "原请求用量已记录。本次重试未生成新图片。"
                  : "原请求已确认未收费。");
                finish();
                if (original.status === "RECORDED") await refreshImageBill();
                return;
              }
            }
          }
          showStatus("");
          if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt &&
              ctx.modelAttempts.get(order.id) === attempt) ctx.modelAttempts.delete(order.id);
          if (!error.status) throw new Error("生成结果待确认，请保留原提示词重试或刷新查看用量。");
          throw error;
        }
        updateUsage(result.usage);
        finish();
        const billRefresh = refreshImageBill();
        const preview = el.querySelector("[data-image-preview]");
        const canvas = preview.querySelector("canvas");
        let png;
        try {
          png = generatedPng(result.image);
        } catch {
          showStatus("用量已记录，图片未能显示。");
          return billRefresh;
        }
        preview.querySelector("[data-image-download]").onclick = () => downloadGeneratedPng(png);
        preview.hidden = false;
        canvas.hidden = true;
        showStatus("图片已生成，用量已记录。");
        try {
          const bitmap = await createImageBitmap(png);
          try {
            if (!ctx.current()) return;
            canvas.width = bitmap.width;
            canvas.height = bitmap.height;
            canvas.getContext("2d").drawImage(bitmap, 0, 0);
            canvas.hidden = false;
          } finally {
            bitmap.close();
          }
        } catch {
          if (ctx.current()) showStatus("用量已记录，请下载查看图片。");
        }
        await billRefresh;
      });
    }
    if (tokenOrder && buyer && modelSpec.api_type !== "IMAGE") {
      const streamControls = `<label class="row" data-model-mode><input type="checkbox" name="stream">流式接收</label>
        <button type="button" class="secondary" data-model-stop hidden>停止接收</button>`;
      actions += form(textarea("prompt", "提示词", "required maxlength=8000") + streamControls +
        '<p data-model-status role="status" class="muted" hidden></p><p data-model-output aria-live="polite"></p>', "调用模型",
        async (fields, el) => {
          const previous = ctx.modelAttempts.get(order.id);
          if (previous && previous.prompt !== fields.prompt
              && !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
            throw new Error("上一条调用结果待确认，请用原提示词重试或刷新查看用量。");
          }
          const attempt = previous?.prompt === fields.prompt ? previous : {
            prompt: fields.prompt, key: crypto.randomUUID(), streamed: fields.stream === "on",
          };
          ctx.modelAttempts.set(order.id, attempt);
          if (el.elements.stream) el.elements.stream.checked = Boolean(attempt.streamed);
          const output = el.querySelector("[data-model-output]");
          const status = el.querySelector("[data-model-status]");
          const stop = el.querySelector("[data-model-stop]");
          const controller = attempt.streamed ? new AbortController() : null;
          const stopReceiving = () => controller.abort();
          const showStatus = (message) => {
            status.textContent = message;
            status.hidden = !message;
          };
          showStatus("");
          const finish = () => {
            if (ctx.modelAttempts.get(order.id) !== attempt) return;
            ctx.modelAttempts.delete(order.id);
            if (el.elements.prompt.value === fields.prompt) el.elements.prompt.value = "";
          };
          try {
            const path = `/model-gateway/${encodeURIComponent(modelSpec.model)}/chat/completions`;
            const body = { order_id: order.id, messages: [{ role: "user", content: fields.prompt }], max_output_tokens: 128 };
            const headers = { "Idempotency-Key": attempt.key };
            if (controller) {
              output.textContent = "";
              output.setAttribute("aria-busy", "true");
              ctx.notify("");
              showStatus("正在接收流式回复…");
              stop.hidden = false;
              stop.onclick = stopReceiving;
              ctx.viewSignal.addEventListener("abort", stopReceiving, { once: true });
              const response = await post(path, { ...body, stream: true }, {
                stream: true, headers: { ...headers, Accept: "text/event-stream" },
                signal: controller.signal,
              });
              const terminal = await readModelStream(response, (content) => { if (ctx.current()) output.append(content); });
              if (!ctx.current()) return;
              updateUsage(terminal.usage);
              if (terminal.event === "review") {
                showStatus(`${reviewReasons[terminal.usage.review_reason] ?? "流式响应未完成"}，用量待运营复核。`);
                return;
              }
              showStatus("流式回复已完成，用量已记录。");
            } else {
              const result = await post(path, body, { headers, signal: ctx.viewSignal });
              if (!ctx.current()) return;
              output.textContent = result.output.content;
              updateUsage(result.usage);
            }
            finish();
            if (!controller) ctx.notify("模型已回复，用量已记录");
          } catch (error) {
            if (!ctx.current()) return;
            let original;
            if (error.usageId || controller?.signal.aborted) {
              const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
              const records = await ctx.api(recordPath, { signal: ctx.viewSignal }).catch(() => []);
              if (!ctx.current()) return;
              original = records.find((entry) => entry.idempotency_key === attempt.key);
              if (original) updateUsage(original);
              if (settledUsage(original)) {
                showStatus(`已查到原请求的用量记录：${original.id} · ${usageLabels[original.status]}`);
                finish();
                return;
              }
            }
            if (controller?.signal.aborted) {
              showStatus(original?.status === "REVIEW_REQUIRED" ? "已停止接收，用量待运营复核。"
                : "已停止接收。请刷新订单查看原请求的用量状态。");
              return;
            }
            showStatus(controller && original?.status === "REVIEW_REQUIRED" ? "用量待运营复核。" : "");
            if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt
                && ctx.modelAttempts.get(order.id) === attempt) {
              ctx.modelAttempts.delete(order.id);
            }
            if (!error.status) throw new Error(controller
              ? "流式响应未收到终态，请保留原提示词重试或刷新查看用量。"
              : "调用结果暂未收到，请保留原提示词重试或刷新查看用量。");
            throw error;
          } finally {
            output.removeAttribute("aria-busy");
            if (controller) {
              ctx.viewSignal.removeEventListener("abort", stopReceiving);
              stop.hidden = true;
              stop.onclick = null;
            }
          }
        });
    }
    if ((supplier || operator) && (compute ? provision : !unsettledUsage && usage.some((event) => event.status === "RECORDED"))) {
      actions += form(textarea("summary", "交付说明") + fileField("交付附件（选填）", false) + input("evidence_ref", "外部交付凭证引用（无附件时必填）", "maxlength=500"),
        "提交交付凭证", change(`${orderPath}/delivery-evidences`, async (fields, el) => {
          const evidence = fields.file?.size ? (await upload(fields, el, "DELIVERY")).reference : fields.evidence_ref.trim();
          if (!evidence) throw new Error("请上传附件或填写外部交付凭证引用。");
          return { summary: fields.summary, evidence_ref: evidence };
        }, "交付凭证已提交"));
    }
    if (!actions && compute) {
      actions = provision ? '<p class="muted">算力已开通，等待供应方提交交付凭证。</p>'
        : '<p class="muted">等待运营登记算力开通。</p>';
    } else if (!actions && tokenOrder && unsettledUsage) {
      actions = '<p class="muted">模型用量尚未结清，请等待处理完成后再交付。</p>';
    } else if (imageOrder && buyer && ctx.mobile) {
      actions = '<p>登录主站后，在「订单」中找到本单，生成并下载图片。</p>' +
        '<div class="actions"><a class="primary" href="/" target="_blank" rel="noopener noreferrer">打开主站</a></div>';
    } else if (!actions && tokenOrder) {
      actions = `<p class="muted">等待采购方在本订单${imageOrder ? "生成图片" : "调用模型"}。记录用量后可提交交付凭证。</p>`;
    }
  }
  if (capacityReview && ["PAID", "FULFILLING"].includes(order.state)) {
    actions = `<p class="notice">到账已核验，算力容量待运营复核。${escape(capacityReviewReasons[capacityReview] ?? "请核对原时段容量")}。请勿重复付款。</p>`;
    if (operator && !approvedRefund) actions += form("", "复核并重查原时段容量",
      change(`${computePath}/reservation`, undefined, "原时段容量已重新确认"));
  }
  if (order.state === "DELIVERED" && canProceed) {
    actions = buyer ? form(textarea("note", "验收说明（选填）", "maxlength=3000"), "确认验收", change(`${orderPath}/acceptance`,
      (fields) => fields.note.trim() ? { note: fields.note } : {}, "验收已确认"))
      : '<p class="muted">交付凭证已提交，等待采购方确认验收。</p>';
  }
  if (order.state === "ACCEPTED" && canProceed && !pendingRefund) {
    actions = operator ? form("", "完成订单", change(`${orderPath}/complete`, undefined, "订单已完成"))
      : '<p class="muted">采购方已验收，等待运营完成订单。</p>';
  }
  if (buyer && order.state === "COMPLETED") {
    const schedule = order.snapshot.compute_schedule;
    if (ctx.purchaseBlocked) {
      actions = '<button type="button" class="secondary" data-blocked-renewal>按原规格续单</button>';
    } else if (compute && !schedule) {
      actions = '<p class="muted">此历史算力订单没有可复用的时长，请重新选择算力规格和时间窗。</p>';
      if (order.snapshot.product_id) actions +=
        `<a href="#product/${encodeURIComponent(order.snapshot.product_id)}">打开原商品详情</a>`;
    } else {
      const specs = compute ? `${schedule.gpu_count} 张 GPU · ${schedule.duration_hours} 小时`
        : `${order.snapshot.quantity} ${usageUnits[order.snapshot.unit] ?? order.snapshot.unit}`;
      const timeZone = compute ? Intl.DateTimeFormat().resolvedOptions().timeZone : "";
      const windowFields = compute
        ? `<p>原服务时段 ${escape(date(schedule.starts_at))} 至 ${escape(date(schedule.ends_at))}</p>
          <p class="muted">设备时区 ${escape(timeZone)}。续单沿用原时长，请选择新开始时间。</p>
          ${input("starts_at", "续单开始时间（本地）", timeAttrs)}<p data-renewal-window class="muted" role="status"></p>`
        : "";
      actions = `<p>按原规格 ${escape(specs)} 发起新询价，由供应商重新报价。</p>` +
        form(windowFields, "按原规格续单", async (fields) => {
          const body = { organization_id: ctx.organizationId };
          if (compute) body.starts_at = new Date(fields.starts_at).toISOString();
          let rfq;
          try {
            rfq = await post(`${orderPath}/reorder`, body);
          } catch (error) {
            if (![403, 404, 409, 503].includes(error.status)) throw error;
            ctx.showPurchaseIssue(error.message, "暂无法续单");
            return;
          }
          ctx.notify("已发起续单询价，请等待供应商重新报价。");
          return ctx.route(`rfqs/${encodeURIComponent(rfq.id)}`);
        });
    }
  }

  if (approvedRefund && active) {
    actions += '<p class="notice">退款已批准，等待外部实退核验，交付流程暂停。</p>';
  }
  const afterSale = [];
  if (buyer && active) {
    afterSale.push(form(textarea("reason", "争议原因") + '<p class="muted">交付失败时请记录发生时间、订单或实例编号和异常表现。发起后可补充凭证。</p>', "发起争议",
      change(`${orderPath}/disputes`, (fields) => ({ reason: fields.reason }), "争议已发起"), "secondary"));
  }
  if ((buyer || finance) && order.payment && order.state !== "CANCELLED" && !pendingRefund) {
    afterSale.push(form(input("amount", "退款金额", amountAttrs) + textarea("reason", "退款原因"), "申请退款",
      change(`${orderPath}/refund-requests`, (fields) => ({ amount: fields.amount.trim(), reason: fields.reason }), "退款已申请"), "secondary"));
  }
  for (const item of order.disputes) {
    const path = `${orderPath}/disputes/${encodeURIComponent(item.id)}`;
    afterSale.push(`<p>争议 · ${escape(item.reason)}${item.resolved_at ? ` · ${escape(item.decision)}` : " · 待处理"}</p>`);
    if (!item.resolved_at) {
      afterSale.push(form(textarea("summary", "补充说明") + fileField("争议凭证"), "补充争议凭证",
        change(`${path}/evidences`, async (fields, el) => ({ summary: fields.summary,
          evidence_ref: (await upload(fields, el, "DISPUTE")).reference }), "争议凭证已补充"), "secondary"));
      const canRedeliver = order.state === "DISPUTED" && !approvedRefund && !capacityReview &&
        !(tokenOrder && order.refunds.some((refund) => refund.state === "PROCESSED"));
      if (operator) afterSale.push(form(textarea("decision", "处理决定") +
        (canRedeliver ? '<label><input type="checkbox" name="redeliver">需要重新交付</label>' : ""),
        "处理争议", change(`${path}/resolve`, (fields) => ({ decision: fields.decision, redeliver: fields.redeliver === "on" }), "争议已处理")));
    }
  }
  for (const item of order.refunds) {
    const path = `${orderPath}/refund-requests/${encodeURIComponent(item.id)}`;
    const states = { REQUESTED: "待审批", APPROVED: "已批准 · 待核验实退", REJECTED: "已驳回", PROCESSED: "实退已核验" };
    afterSale.push(`<p>退款 ${escape(amount(item.amount, order.currency))} · ${escape(states[item.state] ?? item.state)} · ${escape(item.reason)}${item.confirmed_at ? ` · ${escape(date(item.confirmed_at))}` : ""}</p>`);
    if (operator && item.state === "REQUESTED") {
      if (tokenOrder && unsettledUsage) afterSale.push('<p class="notice">请先处理模型未决用量，再批准退款。</p>');
      const disabled = tokenOrder && unsettledUsage ? " disabled" : "";
      afterSale.push(form(`<label>审批决定<select name="decision" required><option value="">请选择</option><option value="APPROVE"${disabled}>通过</option><option value="REJECT">驳回</option></select></label>` +
        textarea("note", "审批说明"), "审批退款", change(`${path}/review`, ({ decision, note }) => ({ decision, note }), "退款审批已记录")));
    } else if (operator && item.state === "APPROVED") {
      afterSale.push(form(input("external_reference", "外部退款流水号", "required maxlength=160") +
        input("amount", "实际退款金额", amountAttrs) + currencyField("实退币种") + fileField("已实退凭证"),
        "核验实退", change(`${path}/confirm`, async (fields, el) => ({ external_reference: fields.external_reference.trim(),
          amount: fields.amount.trim(), currency: fields.currency, evidence_ref: (await upload(fields, el, "REFUND")).reference }), "实际退款已核验")));
    }
    if (item.capacity_review === "PENDING") {
      afterSale.push('<p class="notice">实退已核验。已开通 GPU 待人工核对处置结果，容量保留至原时段结束。</p>');
      if (operator) afterSale.push(form(textarea("note", "容量处置结论") + fileField("容量处置凭证"),
        "确认容量复核结论", change(`${path}/capacity-review`, async (fields, el) => ({
          note: fields.note, evidence_ref: (await upload(fields, el, "DELIVERY")).reference,
        }), "容量处置结论已记录"), "secondary"));
    } else if (item.capacity_review === "RESOLVED") {
      afterSale.push('<p class="muted">GPU 容量处置结论已记录。容量按原时段核算。</p>');
    }
  }

  const reconcile = operator ? usage.filter((item) => item.status === "REVIEW_REQUIRED" ||
    (item.status === "PENDING" && Date.now() - Date.parse(item.created_at) > 120000)).map((item) => {
      const path = `/admin/token/usage/${encodeURIComponent(item.id)}/reconciliation`;
      const evidence = input("evidence_ref", "用量对账凭证引用", "required maxlength=500");
      const numberAttrs = 'type="number" min="0" step="1" required';
      const image = item.unit === "IMAGE";
      const billable = input("provider_request_id", "服务商请求编号", "required maxlength=500") +
        input("provider_model", "服务商模型", "required maxlength=500") +
        (image ? '<p class="muted">按凭证核验此请求生成 1 张图片后登记。</p>' :
          input("prompt_tokens", "输入 Token", numberAttrs) + input("completion_tokens", "输出 Token", numberAttrs));
      return `<details><summary>对账 · ${short(item.id)}</summary><div class="stack">
        ${form(evidence + billable, "登记账单用量", change(path, (fields) => ({
          outcome: "RECORDED", evidence_ref: fields.evidence_ref, provider_request_id: fields.provider_request_id,
          provider_model: fields.provider_model, usage: image ? { images: 1 } : {
            prompt_tokens: Number(fields.prompt_tokens), completion_tokens: Number(fields.completion_tokens),
          },
        }), "用量已登记"))}
        ${form(evidence, "登记未收费", change(path, (fields) => ({ outcome: "NO_CHARGE", evidence_ref: fields.evidence_ref }),
          "未收费核验已登记"), "secondary")}</div></details>`;
    }).join("") : "";

  const bill = order.statement;
  const details = [
    ["采购方", order.snapshot.buyer_organization_name],
    ["供应方", order.snapshot.supplier_organization_name], ["下单时间", date(order.created_at)],
  ];
  if (tokenOrder) {
    details.push(["订单编号", order.id], [imageOrder ? "图片模型" : "文本模型", modelSpec.model], ["模型版本", modelSpec.model_version],
      ["服务区域", order.snapshot.service_region], ["订单计量单位", usageUnits[order.snapshot.unit] ?? order.snapshot.unit]);
  }
  if (compute) {
    details.push(["GPU 型号", modelSpec.gpu_model], ["物理部署地区", modelSpec.physical_region],
      ["服务地区", order.snapshot.service_region]);
  }
  if (order.snapshot.terms) details.push(["报价条款", order.snapshot.terms]);
  if (reservation) {
    details.push(["预留状态", reservationLabels[reservation.status]],
      ["预订资源", `${reservation.gpu_count} 卡 · ${date(reservation.starts_at)} 至 ${date(reservation.ends_at)}`]);
    if (["HELD", "EXPIRED"].includes(reservation.status)) details.push(["预留到期", date(reservation.expires_at)]);
  }
  if (provision) details.push(["开通实例", provision.instance_reference], ["开通时间", date(provision.opened_at)], ["交付负责人", provision.delivery_owner]);
  if (contract) {
    details.push(["合同版本", contract.version]);
    if (order.state !== "CONTRACT_PENDING") details.push(["采购方确认", confirmation(contract.buyer_confirmed_at)], ["供应方确认", confirmation(contract.supplier_confirmed_at)]);
    if (paymentInstructions && (operator || ((buyer || finance) && (activeReceipt || order.payment)))) {
      details.push(["付款指引", paymentInstructions]);
    }
  }
  if (order.payment) details.push(["付款核验时间", date(order.payment.verified_at)], ["收款账户入账时间", date(order.payment.bank_credited_at)]);
  const actionTitle = order.state === "PAYMENT_PENDING" ? mayReadPayment ? "付款与回单" : "付款进度" : "当前操作";
  const nextStep = () => {
    const state = order.state;
    const issues = [];
    if (order.disputes.some((item) => !item.resolved_at)) issues.push("争议待运营处理，双方可补充凭证。");
    if (approvedRefund) issues.push("本次退款已批准，待运营核验实退。");
    else if (pendingRefund) issues.push("退款申请待运营审批。");
    if (order.refunds.some((item) => item.capacity_review === "PENDING")) issues.push("实退已核验，GPU 容量待运营复核。");
    if (issues.length) return [issues.join(""), "support"];
    if (state === "CANCELLED" || state === "COMPLETED") {
      return [bill.payment_status === "PARTIALLY_REFUNDED" ? "已部分退款，请核对账单。" : "交易已结束，可查看或下载账单。", "bill"];
    }
    if (reservationExpired && ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(state)) {
      return ["预留已过期，请勿付款。等待运营核对容量。", "actions"];
    }
    if (state === "CONTRACT_PENDING") {
      if (!contract) return ["运营归档合同后，双方分别确认。", operator ? "actions" : "history"];
      if (canConfirm) return ["请核对合同条款并确认。", "actions"];
      return [pendingSigners.length ? `合同待${pendingSigners.join("与")}确认。` : "双方已确认，请刷新订单。", "history"];
    }
    if (state === "PAYMENT_PENDING") {
      if (awaitingCredit) return ["回单已提交，待运营核验到账。", operator && activeReceipt ? "actions" : "history"];
      if (buyer || finance) {
        if (!paymentInstructions) return ["付款指引已关闭，请勿继续付款。", "actions"];
        return [rejectedReceipt ? "回单已退回，请核对原因后重新提交。" : "请核对付款指引，完成付款后提交回单。", "actions"];
      }
      return ["待采购方或财务提交付款回单。", "history"];
    }
    if (capacityReview && ["PAID", "FULFILLING"].includes(state)) return ["算力容量待运营复核，请勿重复付款。", "actions"];
    if (missingCredit) return ["缺少到账时间，请联系运营核对。", "bill"];
    if (state === "PAID") return ["到账已核验，待运营启动履约。", operator ? "actions" : "history"];
    if (state === "FULFILLING") {
      if (compute && !provision) return ["待运营登记算力开通。", operator ? "actions" : "history"];
      if (tokenOrder) {
        if (usage.some((item) => item.status === "REVIEW_REQUIRED")) return ["模型用量待运营复核。", "usage"];
        if (usage.some((item) => item.status === "PENDING")) return ["模型调用正在处理，请勿重复提交。", "usage"];
        if (!usage.some((item) => item.status === "RECORDED")) {
          if (buyer && ctx.mobile && imageOrder) return ["请在主站打开此订单生成图片。", "actions"];
          return [imageOrder ? "待采购方生成图片。" : "待采购方调用模型。", buyer ? "actions" : "usage"];
        }
      }
      return ["待供应方提交交付凭证。", supplier || operator ? "actions" : "history"];
    }
    if (state === "DELIVERED") return ["采购方核对交付记录后即可验收。", buyer ? "actions" : "history"];
    if (state === "ACCEPTED") return ["已验收，待运营结单。", operator ? "actions" : "history"];
    return ["请核对最近的订单记录。", "history"];
  };
  const phase = { CONTRACT_PENDING: 0, PAYMENT_PENDING: 1, PAID: 2, FULFILLING: 2, DELIVERED: 3, ACCEPTED: 4, COMPLETED: 4 }[order.state];
  const progress = phase != null ? `<ol class="figma-order-steps" aria-label="订单当前阶段">${
    ["合同", "回单核验", "履约交付", "验收", "结单"].map((item, index) =>
      `<li${index === phase ? ' aria-current="step"' : ""}${index < phase || (index === 4 && order.state === "COMPLETED") ? ' data-done="true"' : ""}>${item}</li>`).join("")}</ol>` : "";
  panel.innerHTML = `<div class="stack">
    <nav class="actions" aria-label="订单导航">${ctx.role === "finance" ? "" :
      `<a href="#rfqs/${encodeURIComponent(order.rfq_id)}">查看关联询价</a>`}
      <button type="button" class="secondary" data-order-refresh>刷新订单</button></nav>
    <section class="record order-summary"><h1>${escape(order.snapshot.name)}</h1>
      <p class="order-total">订单金额 <strong>${escape(amount(order.amount, order.currency))}</strong></p>
      <p>${sideNames[ctx.role] ?? ""}订单 ${short(order.id)} · ${escape(status(order.state))}</p>
      ${order.snapshot.buyer_organization_name ? `<p data-procurement-subject>采购主体：${escape(order.snapshot.buyer_organization_name)}</p>` : ""}
      ${contractFile ? downloadAttachment(contractFile, "下载当前合同") : ""}</section>
    ${progress}
    <div class="order-guide"><p aria-live="polite"></p><button type="button" class="secondary"></button></div>
    ${actions ? `<section class="record stack"><h2 data-step="actions" tabindex="-1">${actionTitle}</h2>${actions}</section>` : ""}
    <section class="record"><h2>订单信息</h2><dl>${details.map(([key, value]) => pair(key, value, escape)).join("")}</dl></section>
    <section class="record stack"><h2 data-step="bill" tabindex="-1">${supplier ? "供应账单" : "交易账单"}</h2><dl>
      ${bill.buyer_title ? pair("采购主体", bill.buyer_title, escape) : ""}
      ${pair(supplier ? "订单金额" : "应付", amount(bill.amount, bill.currency), escape)}${pair("已核验", amount(bill.verified_paid, bill.currency), escape)}
      ${pair("待核验", amount(bill.pending_verification, bill.currency), escape)}
      ${pair("已退款", amount(bill.verified_refunded, bill.currency), escape)}${pair("付款状态", status(bill.payment_status), escape)}</dl>
      ${!ctx.mobile && bill.billed_images != null ? `<dl data-image-statement>${imageBillDetails(bill)}</dl>` : ""}
      ${download(ctx.scoped(`${orderPath}/statement.csv`), `aix-statement-${order.id}.csv`, "下载交易账单 CSV")}</section>
    ${attachments.length ? `<section class="record stack"><h2>订单附件</h2>${attachments.map((item) => `<p>${escape(labelRef(item.kind))} · ${escape(item.filename)}</p>
      ${downloadAttachment(item, provision?.opening_attachment_id === item.id ? "下载开通凭证" : `下载${labelRef(item.kind)}`)}`).join("")}</section>` : ""}
    ${tokenOrder ? `<section class="record stack"><h2 data-step="usage" tabindex="-1">模型用量</h2>
      <p class="muted">这里显示每次调用的用量金额。${imageOrder && !ctx.mobile ? "交易账单汇总图片用量。" : "交易账单显示订单金额和已核验收款。"}</p>
      <ul data-model-usage>${usageRows(usage, escape, operator)}</ul>${reconcile}</section>` : ""}
    ${afterSale.length ? `<details class="record"><summary data-step="support">争议与退款</summary><div class="stack">${afterSale.join("")}</div></details>` : ""}
    <details class="record"><summary data-step="history">订单进度</summary><ol>${timeline.map((event) => `<li>${escape(timelineLabels[event.action] ?? event.action)} · ${date(event.created_at)}${
      event.action === "order.delivered" && event.details?.summary ? `<p>${escape(event.details.summary)}</p>` :
        event.action === "COMPUTE_CAPACITY_REVIEW" && capacityReviewReasons[event.details?.reason]
          ? `<p>${escape(capacityReviewReasons[event.details.reason])}</p>` : ""}</li>`).join("")}</ol></details>
  </div>`;
  function updateGuide() {
    const [message, step] = nextStep();
    const target = panel.querySelector(`[data-step="${step}"]`);
    const button = panel.querySelector(".order-guide button");
    panel.querySelector(".order-guide p").textContent = message;
    button.textContent = { actions: "查看操作", bill: "查看账单", history: "查看进度", usage: "查看用量", support: "查看售后" }[step];
    button.onclick = () => {
      if (target.matches("summary")) target.parentElement.open = true;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    };
  }
  updateGuide();
  panel.querySelector("[data-order-refresh]").onclick = () => {
    ctx.notify("");
    void ctx.refresh();
  };
  const renewalWindow = panel.querySelector("[data-renewal-window]");
  panel.querySelector("[data-blocked-renewal]")?.addEventListener("click", () =>
    ctx.showPurchaseIssue(ctx.purchaseBlocked, "暂无法续单"));
  if (renewalWindow) {
    const startsAt = renewalWindow.closest("form").elements.starts_at;
    startsAt.addEventListener("input", () => {
      const start = new Date(startsAt.value);
      const end = new Date(start.getTime() + order.snapshot.compute_schedule.duration_hours * 3600000);
      renewalWindow.textContent = Number.isFinite(end.getTime()) ? `新服务时段 ${date(start)} 至 ${date(end)}` : "";
    });
  }
  for (const el of panel.querySelectorAll("[data-order-action]")) {
    const previous = el.elements?.prompt && ctx.modelAttempts.get(order.id);
    if (previous) {
      el.elements.prompt.value = previous.prompt;
      if (el.elements.stream) el.elements.stream.checked = Boolean(previous.streamed);
    }
    ctx.bind(el, actionHandlers[Number(el.dataset.orderAction)]);
    const clearAttachment = el.querySelector("[data-clear-attachment]");
    if (clearAttachment) {
      const fileInput = el.elements.file;
      const onSelection = () => { clearAttachment.hidden = !fileInput.files.length; };
      fileInput.addEventListener("change", onSelection);
      clearAttachment.onclick = () => {
        fileInput.value = "";
        staged.delete(el);
        onSelection();
        fileInput.focus();
      };
    }
  }
  for (const el of panel.querySelectorAll("[data-order-download]")) {
    el.addEventListener("click", async () => {
      el.disabled = true;
      try {
        await downloadButtons[Number(el.dataset.orderDownload)]();
      } catch (error) {
        ctx.notify(error.message);
      } finally {
        el.disabled = false;
      }
    });
  }
}
