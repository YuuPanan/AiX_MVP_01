import { dateText, decimal, errorText, markup, msg, setText, amount } from "./i18n.js";
import { glyph } from "./icons.js";
import { supplierIcon, receiptSummary } from "./supplier-ui.js";
import { usageUnits } from "./pricing.js";
import {
  status, date, short, orderStatus, buyerName, pair, pager, records, sideNames, personalSides,
  input, currencyField, amountAttrs, watchPaymentLabels
} from "./order-ui.js";

const pageSize = 20;
const states = {
  PENDING: msg("wallet.pending"), VERIFYING: msg("payment.status.pending_verification"),
  PAID: msg("wallet.paid"), REFUNDED: msg("payment.status.refunded"),
};
const markets = { COMPUTE: msg("wallet.compute"), TOKEN_API: msg("wallet.api") };
const money = (value, currency) => (value.startsWith("-") ? "−" : "") +
  (currency === "USD" ? "$" : "¥") + decimal(value.replace(/^-/,""));

function trend(report) {
  if (!report.trend.length) return `<span>${msg("wallet.no_trend")}</span>`;
  // Only SVG coordinates use floating point. All visible amounts retain the ledger's decimal precision.
  const days = new Date(Date.parse(report.month + "-28T00:00:00Z") + 4 * 86400000);
  days.setUTCDate(0);
  const today = new Date().toISOString();
  const end = today.startsWith(report.month) ? Number(today.slice(8,10)) : days.getUTCDate();
  const points = report.trend.map(row => ({day:Number(row.day.slice(-2)), net:Number(row.net)}));
  const low = Math.min(0,...points.map(p=>p.net));
  const high = Math.max(0,...points.map(p=>p.net));
  const y = value => 98 - 92 * (value-low) / (high-low || 1);
  const path = `M 4 ${y(0)} ` + points.map(p=>`H ${4 + 288*(p.day-.5)/end} V ${y(p.net)}`).join(" ") + " H 292";
  return `<figure class="spend-trend">
    <svg viewBox="0 0 300 108" role="img" aria-label="${msg("wallet.trend")}">
      <defs><linearGradient id="wallet-fill" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#ff691c" stop-opacity=".42"/><stop offset="100%" stop-color="#ff691c" stop-opacity=".02"/>
      </linearGradient></defs>
      <path d="${path} V 104 H 4 Z" fill="url(#wallet-fill)"/>
      <path d="${path}" stroke="#ff691c" stroke-width="2.5" fill="none"/>
      <circle cx="292" cy="${y(Number(report.net))}" r="3.5" fill="#ff691c"/>
    </svg>
    <figcaption><span>${report.month.slice(5)}.01</span>${msg("wallet.trend")}<span>${report.month.slice(5)}.${String(end).padStart(2,"0")}</span></figcaption>
    <details><summary>${msg("wallet.daily")}</summary>${report.trend.map(row=>`<p>${row.day} · ${money(row.net, report.currency)}</p>`).join("")}</details>
  </figure>`;
}

function summary(report) {
  const sum = value => money(value,report.currency);
  const {COMPUTE:gpu,TOKEN_API:api} = report.composition;
  const shares = Number(report.net) > 0 && Number(gpu) >= 0 && Number(api) >= 0;
  const percent = shares ? Math.round(Number(gpu)/Number(report.net)*1000) : 0;
  return `<div class="wallet-summary">
    <section class="spending">
      <header><h2>${supplierIcon("payment")} AiX Wallet</h2><strong>${report.month} · ${report.currency}</strong></header>
      <div>
        <span>${msg("wallet.net")}</span><strong data-net>${sum(report.net)}</strong>
        <p data-paid>${msg("wallet.paid")} · ${sum(report.paid)}</p>
        <p data-refunded>${msg("payment.status.refunded")} · ${sum(report.refunded)}</p>
        ${Number(report.by_confirmation) > 0 ? `<p data-legacy>${msg("wallet.legacy",{amount:sum(report.by_confirmation)})}</p>` : ""}
      </div>
      ${trend(report)}
    </section>
    <section class="composition">
      <header><h2>${msg("wallet.composition")}</h2><small>${msg("wallet.after")}</small></header>
      ${shares ? `<progress max="1000" value="${percent}" aria-label="${msg("wallet.gpu_share")}"></progress>` : ""}
      <dl>
        ${[gpu,api].map((v,i)=>`<div><dt>${i ? markets.TOKEN_API : markets.COMPUTE}</dt>
          <dd>${shares ? `<small>${(i ? 1000-percent : percent)/10}%</small>` : ""}${sum(v)}</dd></div>`).join("")}
        <div data-pending><dt>${msg("wallet.unpaid_total")}</dt><dd>${sum(report.pending)}</dd></div>
        <div><dt>${states.VERIFYING}</dt><dd>${sum(report.verifying)}</dd></div>
      </dl>
    </section>
  </div>`;
}

function entries(ctx, report, offset) {
  if (!report.items.length) return `<p class="muted">${msg("wallet.empty")}</p>`;
  const labels = [msg("wallet.date"),msg("wallet.order"),msg("wallet.item"),msg("wallet.state"),
    msg("wallet.amount",{currency:report.currency}),msg("wallet.proof")];
  const render = (item,i) => {
    const refunded = item.kind === "REFUNDED";
    const doc = item.document;
    const cells = [dateText(item.occurred_at,"utc"),
      `<a href="#orders/${encodeURIComponent(item.order_id)}/bill" title="${ctx.escape(item.order_id)}">${ctx.escape(item.order_id.slice(0,8).toUpperCase())} ${glyph("arrow-up-right")}</a>`,
      `${ctx.escape(item.product_name)}<small>${markets[item.market]}</small>`,
      '<span data-payment-label></span>' + (item.by_confirmation ? `<small>${msg("refund.by_confirmation")}</small>` : ""),
      `<strong>${item.by_confirmation ? "" : refunded ? "+ " : item.kind === "PAID" ? "− " : ""}${money(item.amount,report.currency)}</strong>`,
      doc ? `<button type="button" data-document="${i}">${refunded ? msg("attachment.refund") : msg("attachment.receipt")}</button>` : "—"];
    return `<tr data-entry="${item.kind}">${cells.map((cell,i)=>`<td><span>${labels[i]}</span><div>${cell}</div></td>`).join("")}</tr>`;
  };
  return `<table class="wallet-table"><thead><tr>${labels.map(label=>`<th scope="col">${label}</th>`).join("")}</tr></thead>
    <tbody>${report.items.map(render).join("")}</tbody></table>
    <div class="actions">
      ${offset ? `<button class="secondary" type="button" data-shift="-1">${msg("common.previous")}</button>` : ""}
      ${offset + pageSize < report.total ? `<button class="secondary" type="button" data-shift="1">${msg("common.next")}</button>` : ""}
    </div>`;
}

function mountWallet(ctx, root) {
  const state = ctx.supplierView.wallet ??= {month:new Date().toISOString().slice(0,7),currency:"USD",offset:0};
  markup(root, `<form class="wallet-filters">
    <label>${msg("wallet.period")}<input type="text" name="wallet_month" maxlength="7" placeholder="YYYY-MM" required pattern="[0-9]{4}-[0-9]{2}" value="${ctx.escape(state.month)}"></label>
    <label>${msg("product.currency")}<select name="wallet_currency"><option>USD</option><option>CNY</option></select></label>
    <button type="submit" class="secondary">${msg("wallet.query")}</button>
    <a class="primary" href="#orders">${msg("nav.purchases")} ${glyph("arrow-up-right")}</a>
  </form>
  <div data-summary></div><p class="muted wallet-basis">${msg("wallet.basis")}</p>
  <div class="wallet-heading"><h2>${msg("wallet.details")}</h2><span data-count></span></div>
  <div data-ledger></div><p data-wallet-error role="alert"></p>`);
  const form = root.querySelector("form");
  form.elements.wallet_currency.value = state.currency;
  const ledger = root.querySelector("[data-ledger]");
  const totals = root.querySelector("[data-summary]");
  const count = root.querySelector("[data-count]");
  const error = root.querySelector("[data-wallet-error]");
  const labels = watchPaymentLabels(ctx, ledger);
  let sequence = 0;
  async function load(params, paging = false) {
    const id = ++sequence;
    root.setAttribute("aria-busy","true");
    setText(error,"");
    setText(count,"");
    totals.replaceChildren();
    setText(ledger,msg("market.searching"));
    try {
      const query = new URLSearchParams({...params,limit:pageSize});
      const report = await ctx.api(`/organizations/${encodeURIComponent(ctx.organizationId)}/wallet?${query}`);
      if (!ctx.current() || id !== sequence) return;
      Object.assign(state,params);
      markup(totals,summary(report));
      setText(count,msg("wallet.count",{count:report.total}));
      markup(ledger,entries(ctx,report,state.offset));
      labels(report.items.map(item => ({
        ...item, order_state: ["VERIFYING", "PENDING"].includes(item.kind) ? "PAYMENT_PENDING" : null,
        payment_pending_verification: item.kind === "VERIFYING",
      })), item => states[item.kind]);
      ledger.querySelectorAll("[data-shift]").forEach(b => b.onclick = () =>
        load({...state,offset:state.offset+pageSize*Number(b.dataset.shift)},true));
      ledger.querySelectorAll("[data-document]").forEach(b => b.onclick = async () => {
        const item = report.items[Number(b.dataset.document)];
        const doc = item.document;
        b.disabled = true;
        try {
          await ctx.download(ctx.scoped(`/orders/${encodeURIComponent(item.order_id)}/attachments/${encodeURIComponent(doc.id)}`),doc.filename);
        } catch (e) {
          if (id === sequence) setText(error,errorText(e));
        } finally {
          b.disabled = false;
        }
      });
      if (paging) ledger.scrollIntoView({block:"start"});
    } catch (e) {
      if (id === sequence && ctx.current()) setText(ledger,errorText(e));
    } finally {
      if (id === sequence) root.removeAttribute("aria-busy");
    }
  }
  ctx.bind(form,fields => load({month:fields.wallet_month,currency:fields.wallet_currency,offset:0}));
  void load(state);
}

function bindProcurement(ctx, panel) {
  const { escape } = ctx;
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/procurement`;
  const maySetBudget = !ctx.isPersonal && ["OWNER", "FINANCE"].includes(ctx.actorRole);
  const pageSize = 20;
  markup(panel, `<div class="stack">
    <form class="stack" data-procurement-month>
      <label>${msg("procurement.month")}<input name="month" type="month" value="${new Date().toISOString().slice(0, 7)}" required></label>
      <button type="submit" class="secondary">${msg("procurement.query")}</button>
    </form><div class="stack" data-procurement-results></div>
  </div>`, "beforeend");
  const filter = panel.querySelector("[data-procurement-month]");
  const results = panel.querySelector("[data-procurement-results]");
  const money = (value, currency) => value == null ? "—" : amount(value, currency);
  const totals = row => `
    ${pair(msg("procurement.field.orders"), decimal(row.order_count), escape)}
    ${row.completed_count != null ? pair(msg("dashboard.completed"), decimal(row.completed_count), escape) : ""}
    ${pair(msg("billing.due"), money(row.ordered_amount, row.currency), escape)}
    ${pair(msg("billing.field.verified"), money(row.verified_paid, row.currency), escape)}
    ${pair(msg("payment.status.refunded"), money(row.verified_refunded, row.currency), escape)}
    ${pair(msg("procurement.field.spent"), money(row.net_spent, row.currency), escape)}`;
  const unit = (row) => usageUnits[row.unit] ?? (row.unit === "GPU_HOUR" ? msg("unit.gpu_hour") : row.unit) ?? "—";
  const labels = watchPaymentLabels(ctx, results);
  let requestNumber = 0;

  async function load(month, offset = 0, paging = false) {
    const request = ++requestNumber;
    markup(results, `<p class="muted" role="status">${msg("procurement.loading")}</p>`);
    let report;
    try {
      report = await ctx.api(ctx.scoped(path, { month, offset, limit: pageSize }));
    } catch (error) {
      if (ctx.current() && request === requestNumber) {
        markup(results, `<p role="alert">${escape(errorText(error))}</p>`);
        results.scrollIntoView({ block: "nearest" });
      }
      return;
    }
    if (!ctx.current() || request !== requestNumber) return;
    markup(results, `<section class="stack"><h2>${escape(report.month)} ${ctx.isPersonal ? msg("procurement.personal") : msg("procurement.budget")}</h2>
      <p class="muted">${msg("procurement.month_hint", { note: ctx.isPersonal ? "" : msg("procurement.balance_hint") })}</p>
      ${report.currencies.map((row) => `<div class="record"><h3>${escape(row.currency)}</h3>
        <dl class="field-list">
          ${ctx.isPersonal ? "" : pair(msg("procurement.field.budget"), row.budget == null ? msg("procurement.unset") : money(row.budget, row.currency), escape)
            + pair(msg("procurement.field.remaining"), money(row.remaining_budget, row.currency), escape)}
          ${totals(row)}
        </dl></div>`).join("") || `<p class="muted">${ctx.isPersonal ? msg("procurement.empty_personal") : msg("procurement.empty_company")}</p>`}
      ${maySetBudget ? `<form class="stack" data-set-budget>${currencyField(msg("procurement.currency"))}${input("amount", msg("procurement.limit"), amountAttrs)}
        <button type="submit" class="secondary">${msg("procurement.save")}</button></form>` : ""}</section>
    <section class="stack"><h2>${msg("procurement.analysis")}</h2>
      ${report.suppliers.map((row) => `<div class="record"><h3>${escape(row.supplier_name ?? msg("procurement.suppliers"))} · ${escape(row.currency)}</h3>
        <dl class="field-list">${totals(row)}</dl></div>`).join("") || `<p class="muted">${msg("procurement.empty_suppliers")}</p>`}</section>
    <section class="stack" data-history><h2>${msg("procurement.prices")}</h2>
      <div><button type="button" class="secondary" data-procurement-export>${msg("procurement.download")}</button></div>
      ${report.history.map((row) => `<article class="record"><h3>${escape(row.product_name ?? msg("procurement.products"))}</h3>
        <p>${escape(row.supplier_name ?? msg("procurement.suppliers"))}${row.product_version == null ? "" : ` ${msg("procurement.version", { version: row.product_version })}`} · <span data-payment-label></span></p>
        <dl class="field-list">
          ${pair(msg("procurement.field.price"), `${money(row.unit_price, row.currency)} / ${unit(row)}`, escape)}
          ${pair(msg("procurement.field.quantity"), row.quantity, escape)}
          ${pair(msg("billing.due"), money(row.amount, row.currency), escape)}
          ${pair(msg("order.created"), date(row.created_at), escape)}
        </dl>
        <a class="secondary" href="#orders/${encodeURIComponent(row.order_id)}">${msg("procurement.view_order")}</a></article>`).join("") || `<p class="muted">${msg("procurement.empty_orders")}</p>`}
      <div class="actions"><button type="button" class="secondary" data-history-prev ${offset ? "" : "disabled"}>${msg("procurement.previous")}</button>
        <button type="button" class="secondary" data-history-next ${report.next_offset == null ? "disabled" : ""}>${msg("procurement.next")}</button></div></section>`);
    labels(report.history);
    if (paging) results.querySelector("[data-history]").scrollIntoView({ block: "start" });
    results.querySelector("[data-history-prev]").onclick = () => load(report.month, Math.max(0, offset - pageSize), true);
    results.querySelector("[data-history-next]").onclick = () => load(report.month, report.next_offset, true);
    results.querySelector("[data-procurement-export]").onclick = async () => {
      try {
        await ctx.download(ctx.scoped(`${path}.csv`, { month: report.month }), `aix-procurement-${report.month}.csv`);
      } catch (error) {
        ctx.notify(errorText(error));
      }
    };
    const budget = results.querySelector("[data-set-budget]");
    if (budget) ctx.bind(budget, async (fields) => {
      await ctx.api(`${path}/budgets`, {
        method: "PATCH", body: { month: report.month, currency: fields.currency, amount: fields.amount.trim() },
      });
      ctx.notify(msg("procurement.saved", { month: report.month, currency: fields.currency }));
      if (request === requestNumber) await load(report.month, offset);
    });
  }

  ctx.bind(filter, ({ month }) => load(month));
  panel.addEventListener("toggle", () => {
    if (panel.open && !requestNumber) void load(filter.elements.month.value);
  });
}

export async function renderWallet(ctx) {
  const side = (ctx.isPersonal ? personalSides : sideNames)[ctx.role];
  const buyer = ctx.role === "buyer";
  const title = buyer ? msg("nav.purchase_billing") : side ? msg("billing.heading", { side }) : msg("billing.statement");
  const { panel } = ctx.mount({ title });
  const procurement = ctx.organizationId && ["buyer", "finance"].includes(ctx.role);
  const supplier = ctx.role === "supplier";
  markup(panel, `<div class="stack${supplier ? " supplier-wallet" : ""}">
    ${supplier ? '<section class="wallet-receipts"></section>' : ""}
    ${buyer ? `<section data-wallet></section><h2>${msg("wallet.statements")}</h2>` : ""}
    <div class="record wallet-overview"><span>${supplier ? supplierIcon("orders") : ""}${msg("billing.page_count")}<strong data-page-count>—</strong></span>
      <span>${supplier ? supplierIcon("history") : ""}${msg("billing.pending_receipts")}<strong data-page-pending>—</strong></span></div>
    ${supplier ? `<h2>${msg("billing.statements")}</h2>` : ""}
    ${procurement ? `<details class="record" data-procurement><summary>${ctx.isPersonal ? msg("billing.personal") : msg("billing.history")}</summary></details>` : ""}
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`, "beforeend");
  if (buyer) mountWallet(ctx,panel.querySelector("[data-wallet]"));
  if (supplier) void receiptSummary(ctx, panel.querySelector(".wallet-receipts"));
  if (procurement) bindProcurement(ctx, panel.querySelector("[data-procurement]"));
  const { escape } = ctx;
  const labels = watchPaymentLabels(ctx, panel.querySelector("[data-results]"));
  const updateSummary = (items) => {
    labels(items ?? [], item => {
      const stage = orderStatus(item);
      const payment = status(item.payment_status);
      return stage === payment ? stage : `${stage} · ${payment}`;
    });
    const count = items?.length ?? "—";
    const pending = items?.filter((item) => item.payment_status === "PENDING_VERIFICATION").length ?? "—";
    panel.querySelector("[data-page-count]").textContent = count;
    panel.querySelector("[data-page-pending]").textContent = pending;
  };
  const paymentDetails = item => `<dl class="field-list">
    ${supplier ? "" : pair(ctx.role === "buyer" ? msg("billing.due") : msg("billing.total"), amount(item.amount, item.currency), escape)}
    ${pair(msg("fleet.unverified"), amount(item.pending_verification, item.currency), escape)}
    ${pair(msg("billing.field.verified"), amount(item.verified_paid, item.currency), escape)}
    ${pair(msg("payment.status.refunded"), amount(item.verified_refunded, item.currency), escape)}
    ${(!ctx.mobile || supplier) && item.billed_images != null
      ? pair(msg("order.image_count"), msg("fleet.count", { count: item.billed_images }), escape)
        + pair(msg("order.image_charges"), amount(item.image_usage_amount, item.currency), escape) : ""}
  </dl>`;
  await records(ctx, panel, "/billing/statements", { offset: 0, with_buyer_type: true, with_reservation: true }, (item) => supplier ?
    `<article class="statement-line">
      <a href="#orders/${encodeURIComponent(item.order_id)}">
        <div><h3>${msg("order.reference", { id: short(item.order_id) })}</h3>
          ${item.buyer_title ? `<small>${escape(buyerName(item))}</small>` : ""}</div>
        <div><strong>${escape(amount(item.amount, item.currency))}</strong>
          <small data-payment-label></small></div>
        ${supplierIcon("next")}
      </a>
      <details><summary>${msg("supplier_ui.payments")}</summary>
        ${paymentDetails(item)}
      </details>
    </article>` :
    `<article class="record"><h2>${msg("order.reference", { id: short(item.order_id) })}</h2>
      <p data-payment-label></p>
      ${item.buyer_title ? `<p class="muted">${msg("rfq.buyer", { name: buyerName(item) })}</p>` : ""}
      ${paymentDetails(item)}
      <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">${msg("billing.details")}</a></article>`,
    ctx.isPersonal ? msg("billing.no_personal") : msg("billing.no_company"), updateSummary);
}
