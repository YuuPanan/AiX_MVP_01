import { msg, errorText, markup, setText, decimal, amount } from "./i18n.js";
import { marketIcon } from "./icons.js";
import { showCover } from "./product-ui.js";
import { price, usageUnits } from "./pricing.js";
import { status, orderStatus, short, date, watchDeadlines, holdDeadline, input, pager, pair } from "./order-ui.js";

// The API returns newest orders first. Partition the complete collection, including older active orders.
export async function orderPages(ctx, path, params = {}) {
  const results = [];
  while (ctx.current()) {
    const page = await ctx.api(ctx.scoped(path, { ...params, limit: 100, offset: results.length }));
    results.push(...page);
    if (page.length < 100) break;
  }
  return results;
}

function groupOf(order) {
  if (order.state === "FULFILLING") return "running";
  if (["PAYMENT_PENDING", "CONTRACT_PENDING"].includes(order.state)) return "processing";
  return "other";
}

function historyTable(ctx, root, orders, saved) {
  const { escape } = ctx;
  const size = 8;
  const columns = [msg("order.id"), msg("purchase.contents"), msg("buyerorder.supplier"), msg("order.status_label"),
    msg("billing.total"), msg("purchase.settlement")];
  if (!orders.length) return markup(root, `<p class="empty-state">${msg("purchase.no_other")}</p>`);
  function display(offset) {
    saved.otherOffset = offset;
    const page = orders.slice(offset, offset + size);
    markup(root, `<table><thead><tr>${columns.map(key => `<th scope="col">${key}</th>`).join("")}</tr></thead><tbody>
      ${page.map(order => {
        const info = order.snapshot;
        const link = "#orders/" + encodeURIComponent(order.id);
        const cells = [
          `<a href="${link}" title="${escape(order.id)}">${short(order.id)}</a>`,
          escape(info.name),
          escape(info.supplier_organization_name) || msg("common.not_provided"),
          `<span class="purchase-badge" data-state="${escape(order.state)}">${orderStatus(order)}</span>`,
          amount(order.amount, order.currency),
          `<a href="${link}/bill">${msg("purchase.bill")} <span aria-hidden="true">↗</span></a>`,
        ];
        return `<tr data-order-id="${escape(order.id)}">${cells.map((value,i) =>
          `<td><span class="cell-title">${columns[i]}</span><strong>${value}</strong></td>`).join("")}</tr>`;
      }).join("")}</tbody></table>${pager}`);
    root.querySelector("[data-pager]").hidden = orders.length <= size;
    root.querySelector("[data-prev]").disabled = offset === 0;
    root.querySelector("[data-next]").disabled = offset + size >= orders.length;
    for (const [button, step] of [["prev", -size], ["next", size]]) {
      root.querySelector(`[data-${button}]`).onclick = () => {
        display(offset + step);
        root.querySelector("a").focus();
      };
    }
  }
  display(saved.otherOffset < orders.length ? saved.otherOffset : 0);
}

export async function purchaseBoard(ctx, panel, saved, filter, renderOrder) {
  const { escape } = ctx;
  panel.classList.add("purchase-list", "purchase-work", "order-work");
  markup(panel, `<div class="purchase-intro">
      <p>${msg("purchase.order_intro")}</p>
      <div class="purchase-actions">${filter}
        <a href="#wallet" class="primary">${ctx.navigationIcon("wallet")}${msg("purchase.billing")}</a></div>
    </div><div class="order-groups" data-results aria-busy="true"><p role="status">${msg("common.loading")}</p></div>`, "beforeend");
  panel.querySelector("select[name=state]").onchange = event => {
    saved.state = event.target.value;
    saved.offset = 0;
    void ctx.refresh();
  };
  const groups = panel.querySelector(".order-groups");
  let list;
  try {
    list = await orderPages(ctx, "/orders");
  } catch (error) {
    if (!ctx.current()) return;
    groups.removeAttribute("aria-busy");
    markup(groups, `<div data-error role="alert" class="form-error">${escape(errorText(error))}
      <button type="button" data-retry class="secondary">${msg("workspace.retry")}</button></div>`);
    groups.querySelector("[data-retry]").onclick = () => ctx.refresh();
    return;
  }
  if (!ctx.current()) return;
  const orders = list.filter(item => item.buyer_organization_id === ctx.organizationId);
  if (!orders.length) setText(panel.querySelector(".purchase-intro p"), ctx.isPersonal ? msg("order.empty_personal") : msg("order.empty_company"));
  markup(groups, `<section data-purchase-group="running"></section><section data-purchase-group="processing"></section>
    <section><h2>${msg("purchase.other")}</h2><div class="purchase-table"></div></section>`);
  historyTable(ctx, groups.querySelector(".purchase-table"), orders.filter(o => groupOf(o) === "other"), saved);
  async function group(kind, title, empty) {
    const root = groups.querySelector(`[data-purchase-group="${kind}"]`);
    const items = orders.filter(o => groupOf(o) === kind);
    const preferred = items.find(o => o.id === saved[kind]) ?? items.find(o => o.state === "PAYMENT_PENDING") ?? items[0];
    const choiceText = item => `${orderStatus(item)} · ${amount(item.amount, item.currency)}`;
    markup(root, `<div class="purchase-heading"><h2>${title}</h2>
      ${items.length > 1 ? `<details class="purchase-switch">
        <summary>${msg("purchase.switch", { count: items.length })}</summary>
        <div>${items.map(item => `<button type="button" data-choose-order="${escape(item.id)}">
          <strong>${short(item.id)} · ${escape(item.snapshot.name)}</strong>
          <span>${choiceText(item)}</span>
        </button>`).join("")}</div></details>` : ""}
      ${preferred ? `<nav class="purchase-actions" aria-label="${msg("order.navigation")}"></nav>` : ""}</div>
      <div class="purchase-selection">${!preferred ? `<p class="empty-state">${empty}</p>` : ""}</div>`);
    if (!preferred) return;
    const area = root.querySelector(".purchase-selection");
    const menu = root.querySelector(".purchase-switch");
    const nav = root.querySelector("nav");
    const watch = watchDeadlines(ctx);
    async function choose(item) {
      if (area.querySelector('form[aria-busy=true]')) return;
      if (menu) {
        menu.open = false;
        for (const button of menu.querySelectorAll("button")) {
          button.setAttribute("aria-pressed", String(button.dataset.chooseOrder === item.id));
        }
      }
      if (ctx.mobile) nav.remove();
      markup(nav, `<a href="#orders/${encodeURIComponent(item.id)}">${msg("monitor.details")} <span aria-hidden="true">↗</span></a>
        <a href="#rfqs/${encodeURIComponent(item.rfq_id)}">${msg("order.related")} <span aria-hidden="true">↗</span></a>
        <button type="button" class="secondary" data-order-refresh>${msg("order.refresh")}</button>`);
      nav.querySelector("button").onclick = () => {
        if (area.querySelector('form[aria-busy=true]')) return;
        ctx.notify("");
        if (kind === "running") void choose(item);
        else void ctx.refresh();
      };
      saved[kind] = item.id;
      watch();
      // Detach the previous order immediately. A slow response can only paint its own node.
      markup(area, `<article data-order-id="${escape(item.id)}" aria-busy="true">
        <p role="status" class="muted">${msg("common.loading")}</p></article>`);
      const card = area.firstElementChild;
      const current = () => ctx.current() && area.firstElementChild === card;
      try {
        await renderOrder({ ...ctx, current }, item.id, undefined, { panel: card, kind, item, watch, reload: () => choose(item) });
        if (!current()) return;
        if (ctx.mobile) (card.querySelector("[data-hold-expired]") ?? card.querySelector(".order-overview")).after(nav);
        if (item.has_cover) {
          showCover(card.querySelector(".market-symbol"), { id: item.snapshot.product_id, has_cover: true });
        }
      } catch (error) {
        if (!current()) return;
        markup(card, `<p role="alert" class="form-error">${escape(errorText(error))}</p>
          <button type="button" data-retry class="secondary">${msg("workspace.retry")}</button>`);
        card.querySelector("[data-retry]").onclick = () => error.status === 404 || error.status === 409 ? ctx.refresh() : choose(item);
      } finally {
        card.removeAttribute("aria-busy");
      }
    }
    const choices = menu?.querySelectorAll("button");
    if (choices && kind === "processing") {
      watchDeadlines(ctx)(items.map(holdDeadline), i => setText(choices[i].querySelector("span"), choiceText(items[i])));
    }
    choices?.forEach((button, index) => {
      button.onclick = () => {
        menu.querySelector("summary").focus();
        if (items[index].id !== saved[kind]) void choose(items[index]);
        else menu.open = false;
      };
    });
    await choose(preferred);
  }
  await Promise.all([
    group("running", msg("purchase.running"), msg("purchase.no_running")),
    group("processing", msg("order.payment_title"), msg("purchase.no_processing")),
  ]);
  groups.removeAttribute("aria-busy");
}

function quantity(info) {
  return info.compute_schedule ? msg("unit.gpu_count", { count: decimal(info.compute_schedule.gpu_count) })
    : `${decimal(price(info.quantity))} ${usageUnits[info.unit] ?? info.unit}`;
}

function stages(order, provision) {
  const active = order.state === "FULFILLING";
  const compute = order.market === "COMPUTE";
  // Acceptance follows delivery. A provisioning record is never evidence of buyer acceptance.
  const labels = active ? [msg("purchase.quoted"), msg("purchase.paid"),
    compute ? msg("purchase.open") : msg("event.started"), compute ? msg("purchase.live") : msg("order.status.fulfilling"),
    msg("purchase.ended")] : [msg("purchase.contract"), msg("order.verify"), msg("order.deliver"), msg("order.accept"), msg("order.close")];
  let position = active ? 3 : order.state === "CONTRACT_PENDING" ? 0 : 1;
  if (active && compute) {
    const period = order.snapshot.compute_schedule ?? provision;
    if (!provision?.opened_at) position = 2;
    else if (Date.now() < Math.max(Date.parse(period.starts_at), Date.parse(provision.opened_at))) {
      position = 2;
      labels[position] = msg("fleet.waiting_start");
    } else if (Date.now() >= Date.parse(period.ends_at)) {
      position = 4;
      labels[position] = msg("purchase.period_ended");
    }
  }
  return `<ol class="purchase-stages" aria-label="${msg("order.stage")}">${labels.map((item, i) =>
    `<li${i < position ? ' data-done="true"' : i === position ? ' aria-current="step"' : ""}>
      <span>${i < position ? "✓" : i + 1}</span>${item}</li>`).join("")}</ol>`;
}

export function purchaseSummary(ctx, order, provision, period) {
  const { escape } = ctx;
  const info = order.snapshot;
  const bill = order.statement;
  const region = info.specification?.physical_region || info.service_region;
  const model = info.specification?.gpu_model || info.specification?.model;
  const title = model && !info.name.includes(model) ? `${info.name} · ${model}` : info.name;
  return `<section class="purchase-box order-overview">
      <div class="purchase-picture">${marketIcon(order.market)}</div>
      <div class="purchase-title"><h3>${escape(title)} × ${escape(quantity(info))}</h3>
        <span class="purchase-badge" data-order-status data-state="${escape(order.state)}">${orderStatus(order)}</span></div>
      <p><strong title="${escape(order.id)}">${short(order.id)}</strong> / ${escape(info.supplier_organization_name) || msg("common.not_provided")}
        ${region ? ` / ${escape(region)}` : ""} ${period ? ` / ${period}` : ""}</p>
      <div class="purchase-amount"><small>${bill.payment_status === "PAID" ? msg("wallet.paid") : status(bill.payment_status)}</small>
        <strong>${amount(bill.amount, bill.currency)}</strong></div>
      ${stages(order, provision)}
    </section>`;
}

export function runningResources(ctx, order, provision, usage, progress) {
  const { escape } = ctx;
  const info = order.snapshot;
  if (usage) {
    const unit = usageUnits[usage.unit] ?? usage.unit;
    return `<section class="purchase-box" data-api-usage><h3>${msg("usage.title")}</h3>
      <dl class="purchase-fields">
        ${pair(msg("order.unit"), unit, escape)}${pair(msg("purchase.quota"), quantity(info), escape)}
        ${pair(msg("usage.field.billable"), `${decimal(usage.billable_units)} ${unit}`, escape)}
        ${pair(msg("usage.field.amount"), amount(usage.usage_amount,usage.currency), escape)}
      </dl><a href="#orders/${encodeURIComponent(order.id)}/manage">${msg("buyerorder.manage")} <span aria-hidden="true">↗</span></a></section>`;
  }
  const cards = info.compute_schedule?.gpu_count ?? provision?.gpu_count;
  return `<div class="purchase-columns" data-resources>
    <section class="purchase-box order-trend"><div class="purchase-heading"><h3>${msg("buyerorder.util")}</h3>
      <small>${msg("purchase.range")}</small></div>
      <div>${ctx.navigationIcon("monitor")}<strong>${provision?.opened_at ? msg("purchase.no_monitor") : msg("purchase.not_open")}</strong>
        <small>${msg("buyerorder.missing")}</small></div>
    </section>
    <section class="purchase-box purchase-monitor"><h3>${msg("purchase.resources")}</h3>
      <dl>${pair(msg("buyerorder.online"), cards ? `— / ${decimal(cards)}` : msg("buyer.nodata"), escape)}</dl>
      ${progress}
      <dl data-telemetry>${pair(msg("buyerorder.hours"), msg("buyer.nodata"), escape)}
        ${pair(msg("buyerorder.network"), msg("buyer.nodata"), escape)}</dl>
      <small>${msg("buyerorder.note")}</small>
    </section>
  </div>`;
}

export function receiptFields(file) {
  return `<div class="receipt-fields">
    <label>${msg("payment.channel")}<select required name="channel">
      <option value="">${msg("common.select")}</option><option value="bank">${msg("purchase.bank")}</option>
      <option value="custom">${msg("purchase.custom")}</option></select></label>
    ${input("external_reference", msg("payment.transaction_id"), "required maxlength=160")}
    <label hidden>${msg("purchase.channel_name")}<input name="channel_name" required disabled maxlength="160"></label></div>
    <div data-drop-receipt>${file}</div>`;
}

export function bindReceipt(el) {
  const { channel, channel_name: custom, file } = el.elements;
  channel.onchange = () => {
    custom.closest("label").hidden = custom.disabled = channel.value !== "custom";
  };
  const drop = el.querySelector("[data-drop-receipt]");
  setText(drop.querySelector(".file-choice > span"), msg("purchase.drop"));
  drop.ondragover = event => {
    event.preventDefault();
    if (!file.disabled) drop.classList.add("dragging");
  };
  drop.ondragleave = () => drop.classList.remove("dragging");
  drop.ondrop = event => {
    event.preventDefault();
    drop.classList.remove("dragging");
    if (file.disabled) return;
    if (event.dataTransfer.files.length !== 1) {
      const error = el.querySelector(".form-error");
      setText(error, msg("purchase.one_file"));
      error.hidden = false;
      return;
    }
    file.files = event.dataTransfer.files;
    file.dispatchEvent(new Event("input", { bubbles: true }));
    file.dispatchEvent(new Event("change", { bubbles: true }));
  };
}

export function purchaseFacts(ctx, order, reservation, contractFile, download, facts, files, history) {
  const { escape } = ctx;
  const info = order.snapshot;
  const schedule = info.compute_schedule ?? reservation;
  const resource = schedule ? msg("rfq.schedule", { count: decimal(schedule.gpu_count),
    hours: decimal(schedule.duration_hours ?? (Date.parse(schedule.ends_at) - Date.parse(schedule.starts_at)) / 3600000) })
    : quantity(info);
  const spec = info.specification?.gpu_model || info.specification?.model;
  const service = schedule ? `${date(schedule.starts_at)} – ${date(schedule.ends_at)}` : null;
  return `<section class="purchase-box purchase-facts">
    <div class="purchase-heading"><h2>${msg("order.info")}</h2>
      <button class="purchase-link" type="button" data-toggle-panels aria-expanded="false">${msg("purchase.expand")}</button></div>
    <dl class="purchase-fields">
      ${pair(msg("order.created"), date(order.created_at), escape)}${pair(msg("order.expires"), date(reservation?.expires_at), escape)}
      ${pair(msg("order.reserved"), [spec, resource].filter(Boolean).join(" · "), escape)}${pair(msg("monitor.period"), service, escape)}
    </dl>
    <details><summary>${msg("buyerorder.resources")}<small>${order.market === "COMPUTE" ? msg("purchase.no_monitor") : escape(info.specification?.model || info.name)}</small></summary>
      <div class="purchase-data">${facts}</div></details>
    <div class="purchase-files"><details>
      <summary>${msg("order.attachments")}<small>${escape(contractFile?.filename) || (files ? "" : msg("purchase.no_files"))}</small></summary>
      ${files || `<p class="muted">${msg("purchase.no_files")}</p>`}</details>
      ${contractFile ? download(contractFile, msg("order.download_contract")) : ""}</div>
    <details><summary data-step="history">${msg("purchase.history")}</summary>${history}</details>
  </section>`;
}

export function bindPurchaseFacts(panel) {
  const all = panel.querySelector("[data-toggle-panels]");
  const panels = [...panel.querySelectorAll(".purchase-facts details")];
  function sync() {
    const open = panels.every(section => section.open);
    all.setAttribute("aria-expanded", String(open));
    setText(all, open ? msg("purchase.collapse") : msg("purchase.expand"));
  }
  all.onclick = () => {
    const open = !panels.every(section => section.open);
    for (const section of panels) section.open = open;
    sync();
  };
  for (const section of panels) section.ontoggle = sync;
}
