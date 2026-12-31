import { msg, errorText, markup, setText, decimal, amount } from "./i18n.js";
import { glyph, marketIcon } from "./icons.js";
import { watchServiceProgress } from "./order-resources.js";
import { showCover } from "./product-ui.js";
import { price, usageUnits } from "./pricing.js";
import { status, orderStates, short, date, watchDeadlines, orderDeadlines, watchOrderCards, hasExpiredHold, input, pager, pair,
  buyerName, orderBadge, orderLabel, orderSteps, serviceTimes, servicePhase, pendingVerification } from "./order-ui.js";

const pageLimit = 100;

// Collect older active orders too. A repeated page would double-count rows or loop forever.
export async function orderPages(ctx, path, params = {}) {
  const results = [];
  const seen = new Set();
  // Multiple attachments can belong to one order, but a statement is unique per order.
  const idField = path === "/billing/statements" ? "order_id" : "id";
  while (ctx.current()) {
    const page = await ctx.api(ctx.scoped(path, { ...params, limit: pageLimit, offset: results.length }));
    if (!ctx.current()) return [];
    if (!Array.isArray(page) || page.length > pageLimit) throw new Error(msg("order.inconsistent"));
    for (const row of page) {
      const id = row?.[idField];
      if (typeof id !== "string" || !id || seen.has(id)) throw new Error(msg("order.inconsistent"));
      seen.add(id);
      results.push(row);
    }
    if (page.length < pageLimit) break;
  }
  return results;
}

const purchaseStates = {
  "": msg("order.all_states"),
  ...Object.fromEntries(orderStates.map(state => [state, status(state)])),
  RUNNING: msg("purchase.live"), UNPAID: msg("order.status.pending_payment"),
  PENDING_VERIFICATION: msg("buyerorder.verifying"), EXPIRED: msg("event.expired_reservation"),
};
const categories = ["", "RUNNING", "EXPIRED", "COMPLETED"];

export const purchaseFilter = `<label class="purchase-filter"><span>${msg("order.status_label")}</span><select name="state" aria-label="${msg("order.status_label")}">
  ${Object.entries(purchaseStates).map(([key, label]) => `<option value="${key}">${label}</option>`).join("")}
</select></label>`;

export function bindDetailFilter(ctx, panel, order) {
  const select = panel.querySelector("select[name=state]");
  select.value = order?.state ?? "";
  select.onchange = () => {
    ctx.supplierView.purchases = { state: select.value, offset: 0 };
    ctx.route("orders");
  };
}

function matchesState(order, state, now) {
  if (!state || order.state === state) return true;
  if (state === "EXPIRED") return hasExpiredHold(order, now);
  if (state === "PENDING_VERIFICATION") return order.state === "PAYMENT_PENDING" && pendingVerification(order);
  if (state === "UNPAID") return order.state === "PAYMENT_PENDING" && !pendingVerification(order) && !hasExpiredHold(order, now);
  return state === "RUNNING" && servicePhase(order, serviceTimes(order), now) === "running";
}

function matchesSearch({ id, snapshot }, term) {
  if (!term) return true;
  const spec = snapshot.specification;
  return [id, snapshot.name, snapshot.supplier_organization_name, spec?.gpu_model, spec?.model,
    spec?.physical_region, snapshot.service_region].some(value => value?.toLowerCase().includes(term));
}

async function readPurchases(ctx, results) {
  try {
    const list = await orderPages(ctx, "/orders");
    if (ctx.current()) return list.filter(item => item.buyer_organization_id === ctx.organizationId);
  } catch (error) {
    if (!ctx.current()) return;
    results.removeAttribute("aria-busy");
    markup(results, `<div data-error role="alert" class="form-error">${ctx.escape(errorText(error))}
      <button type="button" data-retry class="secondary">${msg("workspace.retry")}</button></div>`);
    results.querySelector("[data-retry]").onclick = () => ctx.refresh();
  }
}

export async function readOrderUsage(ctx, orderId) {
  const summary = await ctx.api(ctx.scoped("/usage/summary", { order_id: orderId }));
  if (summary?.order_id !== orderId || !Number.isSafeInteger(summary.billable_units) || summary.billable_units < 0) {
    throw new Error(msg("error.unavailable"));
  }
  return summary;
}

function showQuota(el, order, usage) {
  const quota = Number(order.snapshot.quantity);
  if (!Number.isFinite(quota) || quota <= 0) return setText(el, msg("buyer.nodata"));
  const used = usage.billable_units;
  const percent = Math.round(1000 * used / quota) / 10;
  markup(el, `<span>${msg("usage.field.billable")}</span><strong>${decimal(used)} / ${quantity(order.snapshot)} · ${decimal(percent)}%</strong>
    <progress value="${percent}" max="100" aria-label="${msg("usage.field.billable")}"></progress>`);
}

// Keep supplemental reads local to this view. Filtering shares pending and completed
// reads. A manual retry replaces only the failed request, without reloading the list.
function createCardReadouts(ctx, results) {
  let payments;
  const usage = new Map();

  function retry(field, label, action) {
    markup(field, `<button type="button" class="purchase-link">${label}</button>`);
    field.firstElementChild.onclick = action;
  }

  async function showPayments() {
    const fields = results.querySelectorAll("[data-payment-status]");
    if (!fields.length) return;
    for (const field of fields) setText(field, msg("common.loading"));
    // Fulfillment does not imply payment. A running order can already have a refund.
    payments ??= orderPages(ctx, "/billing/statements")
      .then(rows => new Map(rows.map(row => [row.order_id, row.payment_status])))
      .catch(() => null);
    const statuses = await payments;
    if (!ctx.current()) return;
    for (const field of fields) {
      if (!field.isConnected) continue;
      if (!statuses) {
        retry(field, msg("buyerorder.retry_payment"), () => {
          payments = null;
          void showPayments();
        });
        continue;
      }
      const { orderId } = field.closest("[data-order-id]").dataset;
      const value = statuses.get(orderId);
      if (!value) setText(field, msg("buyer.nodata"));
      else setText(field, value === "PAID" ? msg("wallet.paid") : status(value));
    }
  }

  async function showUsage(field, order) {
    setText(field, msg("common.loading"));
    if (!usage.has(order.id)) usage.set(order.id, readOrderUsage(ctx, order.id).catch(() => null));
    const summary = await usage.get(order.id);
    if (!ctx.current() || !field.isConnected) return;
    if (!summary) {
      retry(field, msg("buyerorder.retry_usage"), () => {
        usage.delete(order.id);
        void showUsage(field, order);
      });
      return;
    }
    showQuota(field, order, summary);
  }

  return (cards, orders) => {
    void showPayments();
    cards.forEach((card, index) => {
      const field = card.querySelector("[data-quota]");
      if (field) void showUsage(field, orders[index]);
    });
  };
}

export async function purchaseList(ctx, {panel, header}, saved, renderCard) {
  const size = 10;
  panel.classList.add("purchase-list", "purchase-work", "my-orders");
  watchServiceProgress(ctx, panel);
  header?.classList.add("orders-header");
  markup(header ?? panel, `<p>${msg("buyerorder.intro")}</p>
    <a class="secondary order-wallet" href="#wallet">${ctx.navigationIcon("wallet")}
      ${ctx.mobile ? msg("nav.purchase_billing") : msg("purchase.billing")}${ctx.mobile ? "" : glyph("arrow-up-right")}</a>`, "beforeend");
  markup(panel, `<div class="order-filters">
      <div class="order-toolbar">
        <div class="order-categories" role="group" aria-label="${msg("order.status_label")}">
          ${categories.map(key => `<button type="button" data-order-filter="${key}">${key ? purchaseStates[key] : msg("rfq.all")} <span></span></button>`).join("")}
        </div>
        <div class="order-tools">
          <label>${glyph("search")}<input type="search" data-order-search maxlength="120" value="${ctx.escape(saved.term ?? "")}"
            aria-label="${msg("buyerorder.search")}" placeholder="${ctx.mobile ? msg("buyerorder.short_search") : msg("buyerorder.search")}"></label>
          <button type="button" class="secondary" data-order-more aria-expanded="false" aria-controls="order-options">${glyph("sliders-horizontal")}${msg("rfq.filter")}</button>
        </div>
      </div>
      <div class="order-options" id="order-options" hidden>
        ${purchaseFilter}
        <button type="button" class="purchase-link" data-order-refresh>${msg("buyerorder.refresh")}</button>
      </div>
      <div class="order-applied" role="status"><strong data-order-count></strong>
        <button type="button" class="purchase-link" data-reset-orders>${msg("market.reset")}</button></div>
    </div>
    <div data-results aria-busy="true"><p role="status">${msg("common.loading")}</p></div>${pager}`, "beforeend");
  const results = panel.querySelector("[data-results]");
  const search = panel.querySelector("[data-order-search]");
  const select = panel.querySelector("select[name=state]");
  const reset = panel.querySelector("[data-reset-orders]");
  const tabs = panel.querySelector(".order-categories");
  const buttons = tabs.querySelectorAll("button");
  const pages = panel.querySelector("[data-pager]");
  const watch = watchDeadlines(ctx);
  const showReadouts = createCardReadouts(ctx, results);
  const more = panel.querySelector("[data-order-more]");
  const options = panel.querySelector("#order-options");
  function expand(open) {
    more.setAttribute("aria-expanded", String(open));
    options.hidden = !open;
  }
  select.value = saved.state ?? "";
  expand(!categories.includes(select.value));
  more.onclick = () => expand(options.hidden);
  panel.querySelector("[data-order-refresh]").onclick = () => ctx.refresh();
  const filters = panel.querySelector(".order-filters");
  filters.inert = true;
  const orders = await readPurchases(ctx, results);
  if (!orders) return;
  filters.inert = false;
  function draw(offset = 0) {
    const term = search.value.trim().toLowerCase();
    const now = Date.now();
    const matches = orders.filter(order => matchesSearch(order, term));
    const state = select.value;
    const filtered = matches.filter(o => matchesState(o, state, now));
    if (offset >= filtered.length) offset = 0;
    Object.assign(saved, {term: search.value, state, offset});
    for (const button of buttons) {
      const key = button.dataset.orderFilter;
      button.setAttribute("aria-pressed", String(state === key));
      setText(button.querySelector("span"), String(matches.filter(o => matchesState(o, key, now)).length));
    }
    const active = tabs.querySelector("[aria-pressed=true]");
    reset.hidden = !state && !search.value;
    reset.parentElement.classList.toggle("sr-only", reset.hidden);
    const count = msg("buyerorder.count", {count: filtered.length});
    setText(panel.querySelector("[data-order-count]"), active ? count : `${purchaseStates[state]} · ${count}`);
    const visible = filtered.slice(offset, offset + size);
    const empty = !orders.length ? (ctx.isPersonal ? msg("order.empty_personal") : msg("order.empty_company"))
      : term ? msg("buyerorder.no_match") : msg("order.empty_filtered", {state:purchaseStates[state]});
    markup(results, visible.length ? visible.map(o => renderCard(o, ctx.escape, now)).join("")
      : `<p class="empty-state" role="status">${empty}</p>`);
    results.removeAttribute("aria-busy");
    const cards = results.querySelectorAll(".purchase-card");
    showReadouts(cards, visible);
    cards.forEach((card, index) => {
      const order = visible[index];
      if (order.has_cover) showCover(ctx, card.querySelector(".market-symbol"), { id: order.snapshot.product_id, has_cover: true });
    });
    pages.hidden = filtered.length <= size;
    pages.querySelector("[data-prev]").disabled = offset === 0;
    pages.querySelector("[data-next]").disabled = offset + size >= filtered.length;
  }
  for (const button of buttons) button.onclick = () => { select.value = button.dataset.orderFilter; draw(); };
  select.onchange = search.oninput = () => draw();
  reset.onclick = () => { search.value = select.value = ""; expand(false); draw(); search.focus(); };
  pages.onclick = event => {
    const button = event.target.closest("button");
    if (!button) return;
    draw(saved.offset + (button.hasAttribute("data-next") ? size : -size));
    results.querySelector("a")?.focus({preventScroll:true});
    results.scrollIntoView({block:"start"});
  };
  draw(saved.offset);
  watch(orderDeadlines(orders), () => draw(saved.offset));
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
  const watchCards = watchOrderCards(ctx, root);
  function display(offset) {
    saved.otherOffset = offset;
    const page = orders.slice(offset, offset + size);
    markup(root, `<table><thead><tr>${columns.map(key => `<th scope="col">${key}</th>`).join("")}</tr></thead><tbody>
      ${page.map(order => {
        const info = order.snapshot;
        const link = "#orders/" + encodeURIComponent(order.id);
        const cells = [
          `<a href="${link}" title="${escape(order.id)}">${short(order.id)}</a>`,
          `<a href="${link}">${escape(info.name)}</a>`,
          escape(info.supplier_organization_name) || msg("common.not_provided"),
          orderBadge(order, escape),
          amount(order.amount, order.currency),
          `<a href="${link}/bill">${msg("purchase.bill")} <span aria-hidden="true">↗</span></a>`,
        ];
        return `<tr data-order-id="${escape(order.id)}">${cells.map((value,i) =>
          `<td><span class="cell-title">${columns[i]}</span><strong>${value}</strong></td>`).join("")}</tr>`;
      }).join("")}</tbody></table>${pager}`);
    watchCards(page);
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

export async function purchaseBoard(ctx, panel, saved, focused, target, renderOrder) {
  const { escape } = ctx;
  panel.classList.add("purchase-list", "purchase-work", "order-work");
  watchServiceProgress(ctx, panel);
  markup(panel, `<div class="purchase-intro">
      <p>${msg("purchase.order_intro")}</p>
      <div class="purchase-actions">${purchaseFilter}
        <a href="#wallet" class="primary">${ctx.navigationIcon("wallet")}${msg("purchase.billing")}</a></div>
    </div><div class="order-groups" data-results aria-busy="true"><p role="status">${msg("common.loading")}</p></div>`, "beforeend");
  const groups = panel.querySelector(".order-groups");
  bindDetailFilter(ctx, panel, focused);
  const id = focused.id;
  const first = groupOf(focused);
  saved[first] = id;
  // The requested detail is authoritative. An unavailable or older list must never replace it.
  const other = document.createElement("section");
  const entries = await readPurchases(ctx, other);
  if (!ctx.current()) return;
  const listed = entries?.find(item => item.id === id);
  const orders = entries?.filter(item => item.id !== id) ?? [];
  const currentOrder = {...focused, has_cover:listed?.has_cover};
  orders.splice(listed ? entries.indexOf(listed) : 0, 0, currentOrder);
  const kinds = !entries || first === "other" ? [first] : [first, first === "running" ? "processing" : "running"];
  markup(groups, kinds.map(kind => `<section data-purchase-group="${kind}"></section>`).join(""));
  groups.append(other);
  if (entries) {
    markup(other, `<h2>${msg("purchase.other")}</h2><div class="purchase-table"></div>`);
    const rest = orders.filter(order => first === "other" ? order.id !== id : groupOf(order) === "other");
    historyTable(ctx, other.querySelector(".purchase-table"), rest, saved);
  }
  const titles = { running: msg("buyerorder.resources"), processing: msg("order.payment_title"), other: msg("order.detail_title") };
  async function group(kind) {
    const title = titles[kind];
    const empty = kind === "running" ? msg("purchase.no_running") : msg("purchase.no_processing");
    const root = groups.querySelector(`[data-purchase-group="${kind}"]`);
    const items = kind === "other" ? [currentOrder] : orders.filter(o => groupOf(o) === kind);
    const preferred = items.find(o => o.id === saved[kind]) ?? items.find(o => o.state === "PAYMENT_PENDING") ?? items[0];
    const choiceText = item => `${orderLabel(item)} · ${amount(item.amount, item.currency)}`;
    markup(root, `<div class="purchase-heading"><h2>${title}</h2>
      ${items.length > 1 ? `<details class="purchase-switch">
        <summary>${msg("purchase.switch", { count: items.length })}</summary>
        <div>${items.map(item => `<button type="button" data-choose-order="${escape(item.id)}">
          <strong>${short(item.id)} · ${escape(item.snapshot.name)}</strong>
          <span>${choiceText(item)}</span>
        </button>`).join("")}</div></details>` : ""}
      ${preferred ? `<div role="group" class="purchase-actions" aria-label="${msg("order.navigation")}"></div>` : ""}</div>
      <div class="purchase-selection">${!preferred ? `<p class="empty-state">${empty}</p>` : ""}</div>`);
    if (!preferred) return;
    const area = root.querySelector(".purchase-selection");
    const menu = root.querySelector(".purchase-switch");
    const nav = root.querySelector(".purchase-actions");
    const watch = watchDeadlines(ctx);
    area.addEventListener("input", event => {
      const form = event.target.closest("form");
      if (form) form.dataset.dirty = "true";
    });
    async function choose(item, initial = false, afterWrite = false) {
      if (!afterWrite && area.querySelector("form[aria-busy=true]")) return;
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
      nav.querySelector("a").onclick = event => {
        if (kind !== first || !ctx.current() || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const facts = area.querySelector('[data-section="resources"] summary');
        if (!facts) return;
        // Keep both editors intact when opening more information on the selected order.
        event.preventDefault();
        if (event.currentTarget.hash !== location.hash) history.pushState(null, "", event.currentTarget.hash);
        revealOrderSection(facts);
      };
      nav.querySelector("button").onclick = () => {
        ctx.notify("");
        void choose(item);
      };
      if (kind === first && saved[kind] !== item.id) {
        history.replaceState(null, "", "#orders/" + encodeURIComponent(item.id) + "/overview");
        panel.querySelector("select[name=state]").value = item.state;
      }
      saved[kind] = item.id;
      watch();
      // Detach the previous order immediately. A slow response can only paint its own node.
      markup(area, `<article data-order-id="${escape(item.id)}"${kind === first ? " data-focused-order" : ""} aria-busy="true">
        <p role="status" class="muted">${msg("common.loading")}</p></article>`);
      const card = area.firstElementChild;
      const current = () => ctx.current() && area.firstElementChild === card;
      try {
        const selected = initial && kind === first;
        const fresh = await renderOrder({ ...ctx, current }, item.id, selected ? target : undefined, {
          panel: card, watch, initial: selected ? focused : null,
          reload: () => current() && choose(item, false, true),
        });
        if (!current() || !fresh) return;
        // A remote signature or payment can advance the order during a refresh.
        // Rebuild groups only when doing so cannot discard the other editor.
        const stage = groupOf(fresh);
        if (stage !== kind && kind === first && !groups.querySelector("form[data-dirty], form[aria-busy=true]")) {
          return ctx.refresh();
        }
        setText(root.querySelector("h2"), titles[stage]);
        if (kind === first) panel.querySelector("select[name=state]").value = fresh.state;
        Object.assign(item, { state: fresh.state, compute_reservation: fresh.compute_reservation, service_window: fresh.service_window,
          payment_pending_verification: pendingVerification(fresh) });
        const choice = menu?.querySelector('[aria-pressed="true"] span');
        if (choice) setText(choice, choiceText(item));
        if (ctx.mobile) card.querySelector(".order-overview").after(nav);
        if (item.has_cover) {
          showCover(ctx, card.querySelector(".market-symbol"), { id: item.snapshot.product_id, has_cover: true });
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
    if (choices) {
      watchDeadlines(ctx)(orderDeadlines(items), () => {
        items.forEach((item, i) => setText(choices[i].querySelector("span"), choiceText(item)));
      });
    }
    choices?.forEach((button, index) => {
      button.onclick = () => {
        menu.querySelector("summary").focus();
        if (items[index].id !== saved[kind]) void choose(items[index]);
        else menu.open = false;
      };
    });
    await choose(preferred, true);
  }
  await Promise.all(kinds.map(group));
  groups.removeAttribute("aria-busy");
}

// Reaching a deep link must also open any collapsed containers around the target.
export function revealOrderSection(node) {
  for (let group = node.closest("details"); group; group = group.parentElement.closest("details")) {
    group.open = true;
  }
  node.focus({ preventScroll: true });
  node.scrollIntoView({ block: "start" });
}

function quantity(info) {
  return info.compute_schedule ? msg("unit.gpu_count", { count: decimal(info.compute_schedule.gpu_count) })
    : `${decimal(price(info.quantity))} ${usageUnits[info.unit] ?? info.unit}`;
}

export function purchaseSummary(ctx, order, period) {
  const { escape } = ctx;
  const info = order.snapshot;
  const bill = order.statement;
  const region = info.specification?.physical_region || info.service_region;
  const model = info.specification?.gpu_model || info.specification?.model;
  const title = model && !info.name.includes(model) ? `${info.name} · ${model}` : info.name;
  return `<section class="purchase-box order-overview order-summary">
      <div class="purchase-picture">${marketIcon(order.market)}</div>
      <div class="purchase-title"><h3>${escape(title)}${info.quantity ? ` × ${escape(quantity(info))}` : ""}</h3>
        ${orderBadge(order, escape)}</div>
      <p><strong title="${escape(order.id)}">${escape(short(order.id))}</strong> / ${escape(info.supplier_organization_name) || msg("common.not_provided")}
        ${region ? ` / ${escape(region)}` : ""} ${period ? ` / ${period}` : ""}
        ${info.buyer_organization_name ? `<span data-procurement-subject>${msg("rfq.buyer", {name:buyerName(info)})}</span>` : ""}
        <small class="order-reference">${msg("order.id")} · ${escape(order.id)}</small></p>
      <div class="purchase-amount"${bill.payment_status === "PAID" ? " data-paid" : ""}><small>${bill.payment_status === "PAID" ? msg("wallet.paid") : escape(status(bill.payment_status))}</small>
        <strong>${amount(bill.amount, bill.currency)}</strong></div>
      ${orderSteps(order)}
    </section>`;
}

export function modelUsage(ctx, order, usage) {
  const { escape } = ctx;
  const unit = usageUnits[usage.unit] ?? usage.unit;
  return `<section class="purchase-box" data-api-usage><h3>${msg("usage.title")}</h3>
    <dl class="purchase-fields">
      ${pair(msg("order.unit"), unit, escape)}${pair(msg("purchase.quota"), quantity(order.snapshot), escape)}
      ${pair(msg("usage.field.billable"), `${decimal(usage.billable_units)} ${unit}`, escape)}
      ${pair(msg("usage.field.amount"), amount(usage.usage_amount,usage.currency), escape)}
    </dl></section>`;
}

export function receiptFields(file) {
  return `<div class="receipt-fields">
    <label>${msg("payment.channel")}<select required name="channel">
      <option value="">${msg("common.select")}</option><option value="bank">${msg("purchase.bank")}</option>
      <option value="custom">${msg("purchase.custom")}</option></select></label>
    ${input("external_reference", msg("payment.transaction_id"), `required maxlength=160 placeholder="${msg("purchase.reference_hint")}"`)}
    <label hidden>${msg("purchase.channel_name")}<input name="channel_name" required disabled maxlength="160"></label></div>
    <div data-drop-receipt>${file}</div>`;
}

export function bindReceipt(el) {
  const { channel, channel_name: custom, file } = el.elements;
  channel.onchange = () => {
    custom.closest("label").hidden = custom.disabled = channel.value !== "custom";
  };
  const drop = el.querySelector("[data-drop-receipt]");
  markup(drop.querySelector(".file-choice > span"), glyph("upload") + msg("purchase.drop"));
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

export function purchaseFacts(ctx, order, reservation, sections) {
  const { contractFile, downloadAttachment, facts, runFacts, fileList, history, operations, restingResources } = sections;
  const { escape } = ctx;
  const info = order.snapshot;
  const schedule = info.compute_schedule ?? reservation ?? order.service_window;
  const times = serviceTimes(order, reservation ?? order.service_window);
  const resource = times ? msg("rfq.schedule", { count: decimal(schedule.gpu_count),
    hours: decimal(schedule.duration_hours ?? (times.end - times.start) / 3_600_000) })
    : info.quantity ? quantity(info) : "—";
  const spec = info.specification?.gpu_model || info.specification?.model;
  const service = times ? `${date(times.start)} – ${date(times.end)}` : null;
  return `<section class="purchase-box purchase-facts">
    <div class="purchase-heading"><h2>${msg("order.info")}</h2>
      <button class="purchase-link" type="button" data-toggle-panels aria-expanded="false">${msg("purchase.expand")}</button></div>
    <dl class="purchase-fields">
      ${pair(msg("order.created"), date(order.created_at), escape)}
      ${order.market === "COMPUTE" ? pair(msg("order.expires"), date(reservation?.expires_at), escape) : ""}
      ${pair(order.market === "COMPUTE" ? msg("order.reserved") : msg("purchase.contents"), [spec, resource].filter(Boolean).join(" · "), escape)}
      ${order.market === "COMPUTE" ? pair(msg("monitor.period"), service, escape) : ""}
    </dl>
    <details data-section="service"><summary>${msg("resource.service")}<small>${orderLabel(order)}</small></summary>
      <div class="purchase-data"><dl>${runFacts}</dl></div>${restingResources}</details>
    <details data-section="resources"><summary>${msg("resource.details")}<small>${escape(spec || info.name)}</small></summary>
      <div class="purchase-data">${facts}</div></details>
    <div class="purchase-files"><details data-section="files">
      <summary>${msg("order.attachments")}<small>${escape(contractFile?.filename) || (fileList ? "" : msg("purchase.no_files"))}</small></summary>
      ${fileList || `<p class="muted">${msg("purchase.no_files")}</p>`}</details>
      ${contractFile ? downloadAttachment(contractFile, msg("order.download_contract")) : ""}</div>
    <details data-section="progress"><summary data-step="history">${msg("order.progress")}</summary>${history}</details>
    <details data-section="operations"><summary>${msg("order.operations")}</summary>${operations}</details>
  </section>`;
}

export function bindPurchaseFacts(panel) {
  const all = panel.querySelector("[data-toggle-panels]");
  const panels = [...panel.querySelectorAll(".purchase-facts [data-section]")];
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
