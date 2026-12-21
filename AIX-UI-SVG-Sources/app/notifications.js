import { msg, errorText, markup, setText, dateText, relativeTime } from "./i18n.js";
import { supplierIcon } from "./supplier-ui.js";

const artwork = "prototype_screens/prototype_supplier_09_09_notifications.svg";
const categories = { ALL: msg("rfq.all"), ORDERS: msg("nav.orders"), QUOTES: msg("notification.quotes"), SYSTEM: msg("notification.system") };
const actionLabels = {
  "order.created": msg("event.order_created"),
  "contract.archived": msg("event.contract_archived"),
  "contract.confirmed": msg("event.contract_confirmed"),
  "payment.awaiting_verification": msg("event.payment_pending"),
  "payment.verified": msg("event.payment_verified"),
  "fulfillment.started": msg("event.fulfillment_started"),
  COMPUTE_PROVISIONED: msg("event.provisioned"),
  "order.delivered": msg("event.delivered"),
  "delivery.accepted": msg("event.delivery_accepted"),
  "order.completed": msg("event.completed"),
  "dispute.opened": msg("event.dispute_opened"),
  "dispute.resolved": msg("event.dispute_resolved"),
  "refund.requested": msg("event.refund_requested"),
  "refund.reviewed": msg("event.refund_reviewed"),
  "refund.verified": msg("event.refund_verified"),
  "rfq.submitted": msg("event.rfq_submitted"),
  "rfq.declined": msg("event.rfq_declined"),
  "quote.sent": msg("event.quote_sent"),
  "quote.accepted": msg("event.quote_accepted"),
  COMPUTE_RESERVATION_HELD: msg("event.held"),
  COMPUTE_RESERVATION_CONFIRMED: msg("event.confirmed"),
  COMPUTE_RESERVATION_RELEASED: msg("event.released"),
  TOKEN_CALL_REVIEW_REQUIRED: msg("event.usage_review"),
  TOKEN_CALL_RECONCILED: msg("event.usage_reviewed"),
  COMPUTE_CAPACITY_REVIEW: msg("event.capacity_review"),
  COMPUTE_CAPACITY_REVIEW_RESOLVED: msg("event.capacity_reviewed"),
  GPU_REFUND_REVIEW: msg("event.gpu_review"),
  GPU_REFUND_REVIEW_RESOLVED: msg("event.gpu_reviewed"),
};
const slaLabels = { OUTAGE: msg("event.outage"), RECOVERY: msg("event.recovery"), SLA_BREACH: msg("event.breach") };
const eventDetails = {
  TIMEOUT: msg("event.timeout"), INVALID_RESPONSE: msg("event.invalid_response"), UPSTREAM_ERROR: msg("event.upstream_error"),
  INTERRUPTED: msg("event.interrupted"), CLIENT_DISCONNECT: msg("event.disconnect"),
  RECORDED: msg("event.recorded"), NO_CHARGE: msg("event.no_charge"),
  RESERVATION_MISSING: msg("event.missing_reservation"), RESERVATION_EXPIRED: msg("event.expired_reservation"),
  RESOURCE_UNAVAILABLE: msg("event.unavailable"), CAPACITY_UNAVAILABLE: msg("event.insufficient"),
};
const resolutionLabels = {
  FULFILLING: msg("event.resume"), DELIVERED: msg("order.status.delivered"), ACCEPTED: msg("order.status.accepted"), CANCELLED: msg("event.canceled"),
};
const categoryMarks = { ORDERS: "▣", QUOTES: "✓", SYSTEM: "!" };
function displayTime(date) {
  const minutes = Math.floor((Date.now() - date.getTime()) / 60_000);
  if (minutes < 0) return dateText(date);
  if (minutes === 0) return msg("notification.now");
  if (minutes < 60) return relativeTime(-minutes, "minute");
  if (minutes < 1440) return relativeTime(-Math.floor(minutes / 60), "hour");
  if (minutes < 10080) return relativeTime(-Math.floor(minutes / 1440), "day");
  return dateText(date);
}

function eventTitle({ action, event_kind, category }) {
  if (action === "contract.confirmed" && event_kind === "BUYER") return msg("event.buyer_confirmed");
  if (action === "contract.confirmed" && event_kind === "SUPPLIER") return msg("event.supplier_confirmed");
  return action === "COMPUTE_SLA_EVENT" ? slaLabels[event_kind] ?? msg("notification.service")
    : actionLabels[action] ?? categories[category] ?? categories.SYSTEM;
}

export function buyerAvatar(name, escape) {
  const words = name?.trim().split(/\s+/).filter(word => /^[\p{L}\p{N}]/u.test(word));
  const letters = name ? (words.length ? words : [name]).slice(0, 2).map(word => Array.from(word)[0]).join("").toUpperCase()
    : msg("inbox.personal");
  const tone = name ? name.codePointAt(0) % 4 : 0;
  return `<span class="inbox-mark" data-tone="${tone}" aria-hidden="true">${escape(letters)}</span>`;
}

export function watchMessages(ctx, refresh) {
  const check = () => { if (!document.hidden && ctx.current()) void refresh(); };
  const timer = setInterval(check, 10000);
  document.addEventListener("visibilitychange", check, { signal: ctx.viewSignal });
  ctx.viewSignal.addEventListener("abort", () => clearInterval(timer), { once: true });
}

export async function markRead(ctx, kind, entries) {
  const ids = entries.filter(entry => entry.unread).map(entry => entry.id);
  if (!ids.length || !ctx.current() || document.hidden) return;
  try {
    await ctx.api(`/organizations/${encodeURIComponent(ctx.organizationId)}/inbox/read`,
      { method: "POST", body: { kind, ids } });
  } catch (error) {
    if (ctx.current()) ctx.notify(errorText(error));
  }
}

function inboxRow(item, escape) {
  const system = item.event_id != null;
  const title = system ? categories.SYSTEM : item.peer_name || msg("workspace.personal_buyer");
  const avatar = system ? `<span class="inbox-mark" aria-hidden="true">${supplierIcon("notifications")}</span>` :
    buyerAvatar(item.peer_name, escape);
  const body = system ? eventTitle(item) : item.body || msg("message.empty");
  const link = system ? "#messages/system" : `#messages/${encodeURIComponent(item.rfq_id)}`;
  const reference = item.order_id ? msg("order.reference", { id: item.order_id.slice(0, 8).toUpperCase() })
    : msg("rfq.reference", { id: item.rfq_id.slice(0, 8).toUpperCase() });
  const count = item.unread_count;
  return `<a class="inbox-row${system ? " inbox-system" : ""}" href="${link}" data-thread-key="${escape(item.key)}">
    ${avatar}
    <span class="inbox-content">
      <span class="inbox-heading"><strong>${escape(title)}</strong>
        <time datetime="${escape(item.updated_at)}" title="${dateText(item.updated_at)}">${displayTime(new Date(item.updated_at))}</time></span>
      <span class="inbox-body">${escape(body)}</span>
      <small>${reference} · ${escape(item.product_name)}</small>
    </span>${count ? `<span class="inbox-unread" aria-label="${msg("inbox.unread", { count })}">${count}</span>` : ""}
  </a>`;
}

export async function renderInbox(ctx, panel, header, system = false) {
  const peer = ctx.role === "buyer" ? { SUPPLIERS: msg("inbox.suppliers") } : { BUYERS: msg("inbox.buyers") };
  const filters = { ALL: categories.ALL, ...peer, ORDERS: categories.ORDERS, SYSTEM: categories.SYSTEM };
  const state = ctx.supplierView;
  state.inbox ??= "ALL";
  state.inboxEvent = null;
  markup(panel, `<section class="panel supplier-inbox">
    ${system ? '<ul class="notice-feed" data-inbox-list></ul>' : `
      <div class="inbox-controls">
        <div class="notice-filters" role="group" aria-label="${msg("inbox.filters")}">
          ${Object.entries(filters).map(([key, label]) => `<button type="button" class="notice-filter" data-inbox-filter="${key}">${label}</button>`).join("")}
        </div>
      </div>
      <div data-inquiries><div data-inbox-list></div></div>`}
    <div data-inbox-status role="status"></div>
    <button class="secondary" type="button" data-more hidden>${msg("inbox.more")}</button>
  </section>`);
  markup(header, `<button class="secondary inbox-refresh" type="button" aria-label="${msg("dashboard.refresh")}" title="${msg("dashboard.refresh")}" data-refresh>${supplierIcon("history")}</button>`, "beforeend");
  const list = panel.querySelector("[data-inbox-list]");
  const status = panel.querySelector("[data-inbox-status]");
  const more = panel.querySelector("[data-more]");
  const tabs = panel.querySelectorAll("[data-inbox-filter]");
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/${system ? "inbox/system" : ctx.role + "-inbox"}`;
  let sequence = 0;
  let cursor, busy, paged, last;

  async function load(append = false, quiet = false) {
    if (quiet && (busy || paged || status.querySelector("[data-retry]"))) return;
    const request = ++sequence;
    busy = true;
    if (!append && !quiet) {
      cursor = last = null;
      paged = false;
      list.replaceChildren();
    }
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.inboxFilter === state.inbox));
    if (!quiet) {
      more.hidden = true;
      setText(status, msg("common.loading"));
    }
    try {
      const params = new URLSearchParams({ ...(!system && { category: state.inbox }), ...(append && cursor) });
      const page = await ctx.api(`${path}?${params}`);
      if (!ctx.current() || request !== sequence) return;
      const snapshot = JSON.stringify(page.items);
      if (quiet && snapshot === last) {
        if (system) await markRead(ctx, "system", page.items);
        return;
      }
      paged = append;
      last = snapshot;
      const rows = page.items.map(item => system ? eventRow({
        ...item, category: "SYSTEM", target_type: "order", target_id: item.order_id,
      }, ctx.escape, ctx.role === "supplier") : inboxRow(item, ctx.escape));
      markup(list, rows.join(""), append ? "beforeend" : "replace");
      cursor = system ? (page.next_before_id && { before_id: page.next_before_id }) : page.next;
      more.hidden = !cursor;
      setText(status, list.childElementCount ? "" : msg("message.empty"));
      if (system) await markRead(ctx, "system", page.items);
    } catch (error) {
      if (!ctx.current() || request !== sequence) return;
      if (quiet && ![403, 404].includes(error.status)) return;
      if ([403, 404].includes(error.status)) list.replaceChildren();
      markup(status, `<p role="alert">${ctx.escape(errorText(error))}</p>
        <button class="secondary" type="button" data-retry>${msg("workspace.retry")}</button>`);
      status.querySelector("button").onclick = () => load(append);
    } finally {
      if (request === sequence) busy = false;
    }
  }
  for (const tab of tabs) tab.onclick = () => {
    state.inbox = tab.dataset.inboxFilter;
    void load();
  };
  if (system) list.addEventListener("click", event => {
    const notice = event.target.closest(".notice-trace-link");
    if (notice) state.inboxEvent = notice.hash.split("/")[1];
  });
  more.onclick = () => load(true);
  header.querySelector("[data-refresh]").onclick = () => load();
  watchMessages(ctx, () => load(false, true));
  await load();
}

function eventRow(item, escape, showTrace = true) {
  const { action, category, target_type, target_id, product_name, created_at, event_kind, to_state } = item;
  const title = eventTitle(item);
  const quote = target_type === "rfq";
  const id = target_id.slice(0, 8).toUpperCase();
  const reference = quote ? msg("rfq.reference", { id }) : msg("order.reference", { id });
  const resolution = ["dispute.resolved", "refund.verified"].includes(action) && resolutionLabels[to_state];
  const detail = [product_name, reference, resolution, eventDetails[event_kind]].filter(Boolean).join(" · ");
  const mark = action === "payment.verified" ? "$" : categoryMarks[category];
  const date = new Date(created_at);
  return `<li><a class="notice-event" href="#${quote ? "rfqs" : "orders"}/${encodeURIComponent(target_id)}">
    <span class="notice-icon" aria-hidden="true">${mark}</span>
    <div class="notice-message">
      <h2>${escape(title)}</h2>
      <time class="notice-time muted" datetime="${escape(created_at)}" title="${escape(dateText(date))}">${escape(displayTime(date))}</time>
      <p class="muted">${escape(detail)}</p>
    </div>
  </a>${showTrace ? `<a class="notice-trace-link muted" href="#notifications/${encodeURIComponent(item.id)}">${msg("notification.trace", { id: item.id })}</a>` : ""}</li>`;
}

export async function renderNotifications(ctx, id) {
  const fromInbox = id && id === ctx.supplierView.inboxEvent;
  if (!id) ctx.supplierView.inboxEvent = null;
  const { panel, svg } = await ctx.mount(artwork, {
    title: msg("nav.notifications"), top: 130, remove: ["Bottom Navigation", "Notice 01", "Notice 02", "Notice 03", "Notice 04"],
    back: fromInbox ? "#messages/system" : id ? "#notifications" : "#supply",
    backLabel: fromInbox ? msg("message.back") : id ? msg("notification.back") : msg("supplier.back"),
  });
  svg.querySelector('text[x="22"][y="134"]')?.remove();
  const heading = Array.from(svg.querySelectorAll("text")).find((text) => text.textContent === "Notifications");
  if (heading) setText(heading, msg("nav.notifications"));

  panel.classList.add("supplier-notifications");
  const path = `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-notifications`;
  if (id) {
    markup(panel, `<section class="record stack" data-notice-trace><h2>${msg("notification.detail")}</h2></section>`, "beforeend");
    const trace = panel.querySelector("[data-notice-trace]");
    try {
      const item = await ctx.api(`${path}/${encodeURIComponent(id)}`);
      const escape = ctx.escape;
      if (item.category === "SYSTEM") void markRead(ctx, "system", [{ id: item.id, unread: true }]);
      const recordedAt = dateText(item.created_at, "utc");
      markup(trace, `
        <dl><div><dt>${msg("notification.event_id")}</dt><dd>#${escape(item.id)}</dd></div>
          <div><dt>${msg("notification.time")}</dt><dd><time datetime="${escape(item.created_at)}">${escape(recordedAt)}</time></dd></div>
          ${item.request_id ? `<div><dt>${msg("notification.request_id")}</dt><dd>${escape(item.request_id)}</dd></div>` : ""}
        </dl><ul class="notice-feed" aria-label="${msg("notification.related")}">${eventRow(item, escape, false)}</ul>`, "beforeend");
    } catch (failure) {
      if ([403, 404].includes(failure.status)) throw failure;
      markup(trace, `<p role="alert">${ctx.escape(errorText(failure))}</p>`, "beforeend");
    }
    return;
  }

  markup(panel, `
    <div class="notice-filters" role="group" aria-label="${msg("notification.categories")}">
      ${Object.entries(categories).map(([value, label]) => `<button type="button" class="notice-filter"
        data-category="${value}" aria-pressed="${value === "ALL"}" aria-controls="notice-feed">${label}</button>`).join("")}
    </div>
    <div class="row between">
      <p data-notice-status class="muted" role="status"></p>
      <button type="button" class="secondary" data-refresh>${msg("notification.refresh")}</button>
    </div>
    <p data-error class="form-error" role="alert" hidden></p>
    <ul id="notice-feed" class="notice-feed" aria-label="${msg("notification.feed")}"></ul>
    <button type="button" class="secondary" data-more hidden>${msg("notification.more")}</button>
  `, "beforeend");
  const filters = Array.from(panel.querySelectorAll("[data-category]"));
  const status = panel.querySelector("[data-notice-status]");
  const refresh = panel.querySelector("[data-refresh]");
  const error = panel.querySelector("[data-error]");
  const list = panel.querySelector("#notice-feed");
  const more = panel.querySelector("[data-more]");
  let category = "ALL";
  let beforeId = null;
  let requestNumber = 0;

  async function load(append = false) {
    const request = ++requestNumber;
    const query = new URLSearchParams({ limit: 25 });
    if (category !== "ALL") query.set("category", category);
    if (append) query.set("before_id", beforeId);
    error.hidden = true;
    refresh.disabled = more.disabled = true;
    setText(status, msg("notification.loading"));
    list.setAttribute("aria-busy", "true");
    if (!append) {
      list.replaceChildren();
      beforeId = null;
      more.hidden = true;
    }
    try {
      const { items, next_before_id: nextBeforeId } = await ctx.api(`${path}?${query}`);
      if (request !== requestNumber) return;
      markup(list, items.map((item) => eventRow(item, ctx.escape)).join(""), "beforeend");
      beforeId = nextBeforeId;
      more.hidden = beforeId === null;
      setText(status, list.children.length ? "" : msg("notification.empty"));
    } catch (failure) {
      if (request !== requestNumber) return;
      if (failure.status === 403 || failure.status === 404) {
        list.replaceChildren();
        beforeId = null;
        more.hidden = true;
      }
      (append ? more : list).before(error);
      setText(error, errorText(failure));
      error.hidden = false;
      status.textContent = "";
    } finally {
      if (request === requestNumber) {
        list.removeAttribute("aria-busy");
        refresh.disabled = more.disabled = false;
      }
    }
  }

  for (const filter of filters) filter.addEventListener("click", () => {
    if (category === filter.dataset.category) return;
    category = filter.dataset.category;
    for (const button of filters) button.setAttribute("aria-pressed", String(button === filter));
    void load();
  });
  refresh.addEventListener("click", () => void load());
  more.addEventListener("click", () => void load(true));
  await load();
}
