import { amount, errorText, markup, msg, setText } from "./i18n.js";
import { capacityReviewReasons, date, pager, records, short, status } from "./order-ui.js";
import { loadModule } from "./network.js";
import { pageUnavailable } from "./navigation.js";
import { localTime } from "./pricing.js";

const waiting = {
  PENDING_CONTRACT: msg("ops.queue.contract"), PENDING_START: msg("ops.queue.start"),
  PENDING_PROVISION: msg("ops.queue.provision"), PENDING_COMPLETION: msg("ops.queue.complete"),
  PENDING_RECEIPT: msg("ops.queue.payment"), EXPIRED_RESERVATION: msg("ops.queue.reservation"), OPEN_DISPUTE: msg("ops.queue.dispute"),
  PENDING_REFUND: msg("ops.queue.refund"), TOKEN_REVIEW: msg("ops.queue.reconciliation"), FULFILLMENT_OVERDUE: msg("ops.queue.overdue"),
  AUTHORIZATION_REVIEW: msg("ops.queue.authorization"), COMPUTE_CAPACITY_REVIEW: msg("ops.queue.capacity"),
  GPU_REFUND_REVIEW: msg("ops.queue.gpu_refund"),
};
const opsActions = {
  PENDING_CONTRACT: msg("ops.archive"), PENDING_START: msg("ops.start"),
  PENDING_PROVISION: msg("ops.provision"), PENDING_COMPLETION: msg("ops.complete"),
  AUTHORIZATION_REVIEW: msg("ops.review"), COMPUTE_CAPACITY_REVIEW: msg("ops.capacity"),
  TOKEN_REVIEW: msg("ops.usage"),
  GPU_REFUND_REVIEW: msg("ops.refund"),
};

const financeCases = ["PENDING_RECEIPT", "PENDING_REFUND"];

const filters = {
  all: msg("ops.all"), unassigned: msg("staff.open"), mine: msg("staff.mine"), overdue: msg("staff.overdue"),
  handover: msg("staff.transfer_queue"),
};

function followup(ctx, item) {
  const info = item.follow_up;
  const canManage = ctx.duty !== "finance" || financeCases.includes(item.kind);
  const transfer = info && info.owner_id !== ctx.userId;
  const action = transfer ? msg("staff.handover") : info ? msg("staff.edit") : msg("staff.claim");
  return `<div class="case-follow">
    ${info ? `<p class="case-owner">${ctx.escape(info.owner_email)}
      <strong class="${info.overdue ? "case-late" : ""}">${info.overdue ? msg("staff.overdue") : msg("staff.due")} · ${date(info.due_at)}</strong></p>
      <p class="case-next">${ctx.escape(info.next_step)}</p>` : `<p class="muted">${msg("staff.open")}</p>`}
    ${canManage ? `<details><summary>${action}</summary>
      <form class="stack" data-follow-up>
        <label>${msg("staff.due_local")}<input type="datetime-local" required name="due_at" value="${info ? localTime(info.due_at) : ""}"></label>
        <label>${msg("staff.next")}<textarea name="next_step" required maxlength="500">${ctx.escape(info?.next_step)}</textarea></label>
        ${transfer ? `<label class="staff-check"><input type="checkbox" name="take_over" required>${msg("staff.confirm_transfer")}</label>` : ""}
        <button type="submit" class="primary">${msg("staff.save")}</button>
      </form></details>` : ""}
  </div>`;
}

function bindFollowup(ctx, article, item, load) {
  const form = article.querySelector("[data-follow-up]");
  if (!form) return;
  ctx.bind(form, async fields => {
    const due = new Date(fields.due_at);
    if (!Number.isFinite(+due) || localTime(due) !== fields.due_at || due <= Date.now()) throw new Error(msg("staff.future"));
    const {kind, opened_at, record_id} = item;
    await ctx.api("/admin/orders/" + encodeURIComponent(item.order_id) + "/follow-up", {
      method: "PUT", body: {kind, opened_at, record_id, due_at: due.toISOString(), next_step: fields.next_step.trim(),
        take_over: Boolean(fields.take_over), expected_version: item.follow_up?.version ?? 0},
    });
    if (!ctx.current()) return;
    ctx.notify(msg("staff.saved"));
    await load();
  });
}

function intakeCard(ctx, card, setting) {
  const { market, paused, updated_at } = setting;
  const name = market === "COMPUTE" ? msg("market.compute") : msg("market.model_api");
  const action = paused ? msg("review.resume") : msg("review.suspend");
  const stopped = market ? setting.effective_paused : paused;
  const label = stopped ? msg("supplier.status.suspended") : msg("resource.enabled");
  const heading = market ? msg("staff.market", {name, status: label}) : msg("ops.status", { status: label });
  const toggle = market ? msg("staff.toggle", {action, name}) : msg("ops.toggle", {action});
  const disabled = setting.enabled === false;
  card.dataset.state = stopped ? "closed" : "open";
  markup(card, `<details><summary>${heading}</summary>
    ${updated_at ? `<small>${date(updated_at)}</small>` : ""}
    ${setting.reason ? `<p class="muted">${ctx.escape(setting.reason)}</p>` : ""}
    <p>${disabled ? msg("staff.excluded") : market && stopped && !paused ? msg("staff.global_hold") : msg("ops.pause_hint")}</p>
    ${ctx.duty !== "finance" && !disabled ? `<form class="stack">
      <label>${msg("review.reason", {action})}<textarea name="reason" required maxlength="500"></textarea></label>
      <button type="submit" class="secondary">${toggle}</button>
    </form>` : ""}</details>`);
  const form = card.querySelector("form");
  if (!form) return;
  ctx.bind(form, async fields => {
    const url = market ? "/admin/intake/markets/" + market : "/admin/intake";
    await ctx.api(url, {method:"PATCH", body:{paused: !paused, reason: fields.reason.trim(), expected_updated_at: updated_at}});
    ctx.notify(market ? msg("staff.market_saved", {name}) : msg("ops.updated", {action}));
    await ctx.refresh();
  });
}

async function loadIntake(ctx, panel) {
  const global = panel.querySelector("[data-intake]");
  const markets = [...panel.querySelectorAll("[data-market-switch]")];
  const unavailable = (card, error) => markup(card, `<p role="alert">${msg("ops.unavailable", {reason:errorText(error)})}</p>`);
  await Promise.all([
    ctx.api("/admin/intake").then(result => intakeCard(ctx, global, result)).catch(err => unavailable(global, err)),
    ctx.api("/admin/intake/markets").then(rows => {
      for (const card of markets) intakeCard(ctx, card, rows.find(r => r.market === card.dataset.marketSwitch));
    }).catch(err => markets.forEach(card => unavailable(card, err))),
  ]);
}

function bindChecks(ctx, details, loading) {
  const issues = {
    release: msg("check.bundle"), fixture: msg("check.fixture"), scanner: msg("check.scanner"),
    region_policy: msg("check.policy"), staff: msg("check.staff"), unrestricted_staff: msg("check.legacy"),
    all_paused: msg("check.paused"), provider: msg("check.provider"), catalog: msg("check.catalog"),
  };
  const results = details.querySelector("[data-report]");
  let sequence = 0;
  details.ontoggle = async () => {
    const version = ++sequence;
    markup(results, loading);
    if (!details.open) return;
    try {
      const report = await ctx.api("/admin/system/checks");
      if (!ctx.current() || version !== sequence) return;
      const {blockers, markets, runtime_sha256, staff, provider} = report;
      const market = (name, row) => row.paused ? msg("check.stopped", {name}) :
        msg("check.market", {name, total:row.published, matched:row.verified_matches});
      markup(results, `<div>
        <p data-release>${msg("check.release", {label:report.release})} · ${msg("check.version", {schema:report.schema})}</p>
        ${runtime_sha256 ? `<small>SHA-256 ${ctx.escape(runtime_sha256)}</small>` : ""}
      </div>
      <div><p>${market(msg("market.model_api"), markets.TOKEN_API)}</p>
      <p>${market(msg("market.compute"), markets.COMPUTE)}</p></div>
      ${report.status === "site_review_required" ? `<strong>${msg("check.review")}</strong>` : `<div>
        <strong class="case-late">${msg("check.blocked")}</strong>
        <ul>${blockers.map(code => `<li>${issues[code] ?? msg("error.unknown")}</li>`).join("")}</ul></div>`}
      <div class="check-facts">
        <p>${msg("check.people", staff)}</p>
        ${provider ? `<p>${msg("check.routes", {n:Object.keys(provider.slots).length,
          valid:Object.values(provider.slots).filter(fields => !fields.length).length})}</p>` : ""}
        ${provider?.unmatched_routes ? `<p class="case-late">${msg("check.unmatched", {n:provider.unmatched_routes})}</p>` : ""}
        ${provider?.status === "blocked" ? `<p class="muted">${msg("check.route_help")} <code>python -m aix provider-check</code></p>` : ""}
      </div>
      <p class="muted">${msg("check.hint")}</p>`);
    } catch (error) {
      if (ctx.current() && version === sequence) markup(results, `<p role="alert">${errorText(error)}</p>`);
    }
  };
}

export async function renderOps(ctx, id, target) {
  if (ctx.duty !== "finance" && id === "catalog") {
    const checks = await loadModule(import("./catalog-checks.js"));
    if (!ctx.current()) return;
    if (!checks) return pageUnavailable(ctx.mount().panel);
    return checks.renderCatalogChecks(ctx, target);
  }
  if (ctx.duty !== "finance" && ["regions", "scope"].includes(id)) {
    const review = await loadModule(import("./region-review.js"));
    if (!ctx.current()) return;
    if (!review) return pageUnavailable(ctx.mount().panel);
    await review.renderReview(ctx, id, target);
    return;
  }
  const { panel } = ctx.mount({ title: msg("nav.tasks") });
  const query = ctx.opsState.query ??= {offset: 0};
  ctx.opsState.fromCase = null;
  panel.addEventListener("click", event => {
    const card = event.target.closest("[data-case] a")?.closest("[data-case]");
    if (card) ctx.opsState.fromCase = card.dataset.case;
  });
  const loading = `<p class="muted" role="status">${msg("ops.loading")}</p>`;
  markup(panel, `<div class="ops-work">
    <div class="row between ops-head">
      <strong>${ctx.duty === "finance" ? msg("staff.finance") : ctx.duty === "operations" ? msg("staff.operations") : msg("account.operator")}</strong>
      ${ctx.duty === "finance" ? "" : `<div class="actions">
        <a class="secondary" href="#ops/regions">${msg("review_area.title")}</a>
        <a class="primary" href="#ops/catalog">${msg("inspect.title")}</a></div>`}
    </div>
    <div class="ops-intake">
      <section class="record" data-intake aria-label="${msg("ops.intake")}">${loading}</section>
      <section class="record" data-market-switch="TOKEN_API">${loading}</section>
      <section class="record" data-market-switch="COMPUTE">${loading}</section>
    </div>
    ${ctx.duty === "finance" ? "" : `<details class="record" data-checks>
      <summary>${msg("check.title")}</summary><div class="stack" data-report aria-live="polite"></div>
    </details>`}
    <div class="case-filters">${Object.entries(filters).map(([key, label]) =>
      `<button type="button" data-assignment="${key}"><span>${label}</span><b>—</b></button>`).join("")}</div>
    <div class="case-toolbar"><label>${msg("ops.type")}<select name="kind"><option value="">${msg("ops.all")}</option>
      ${Object.entries(waiting).filter(([key]) => ctx.duty !== "finance" || financeCases.includes(key)).map(([key, text]) => `<option value="${key}">${text}</option>`).join("")}</select></label>
      <p data-total class="muted" role="status"></p>
      <button type="button" class="secondary" data-refresh-ops>${msg("ops.refresh")}</button></div>
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}
  </div>`);
  const checks = panel.querySelector("[data-checks]");
  if (checks) bindChecks(ctx, checks, loading);
  const kind = panel.querySelector("[name=kind]");
  kind.value = query.kind || "";
  const buttons = [...panel.querySelectorAll("[data-assignment]")];
  const guidance = {
    EXPIRED_RESERVATION: msg("ops.payment_hint"), OPEN_DISPUTE: msg("ops.dispute_hint"),
    FULFILLMENT_OVERDUE: msg("ops.overdue_hint"), TOKEN_REVIEW: msg("ops.reconciliation_hint"),
    GPU_REFUND_REVIEW: msg("ops.gpu_hint"), AUTHORIZATION_REVIEW: msg("ops.authorization_hint"),
  };
  const load = () => {
    // The previous filter's cases must not remain actionable while the new page is in flight.
    panel.querySelector("[data-results]").replaceChildren();
    buttons.forEach(button => button.setAttribute("aria-pressed", button.dataset.assignment === (query.assignment || "all")));
    return records(ctx, panel, "/admin/orders/exception-list", query, item =>
      `<article class="record case-item" data-case="${ctx.escape(item.order_id)}">
        <div class="case-head"><span>${waiting[item.kind]}</span><small>${status(item.order_state)}</small></div>
        <h2>${ctx.escape(item.product_name)}</h2>
        <p class="muted">${msg("order.summary", {id:short(item.order_id), detail:date(item.opened_at)})}</p>
        ${item.kind === "PENDING_RECEIPT" ? `<p>${msg("ops.pending_amount", {amount:amount(item.pending_verification, item.currency)})}</p>` : ""}
        ${item.kind === "COMPUTE_CAPACITY_REVIEW" ? `<p>${msg("ops.capacity_hint", {reason:capacityReviewReasons[item.reason] ?? msg("ops.original_capacity")})}</p>` : ""}
        ${item.kind === "PENDING_REFUND" ? `<p>${item.reason === "APPROVED" ? msg("ops.approved_hint") : msg("ops.refund_hint")}</p>` : ""}
        ${guidance[item.kind] ? `<p>${guidance[item.kind]}</p>` : ""}
        ${followup(ctx, item)}
        <a class="secondary" href="#orders/${encodeURIComponent(item.order_id)}">${ctx.duty === "finance" ? msg("monitor.details") : opsActions[item.kind] ?? msg("ops.manage")}</a>
      </article>`, msg("ops.empty"), (items, result) => {
        setText(panel.querySelector("[data-total]"), result ? msg("ops.count", { count: result.total }) : "");
        buttons.forEach(button => { button.querySelector("b").textContent = result?.assignments?.[button.dataset.assignment] ?? "—"; });
        if (items && !items.length && query.offset) {
          query.offset = 0;
          queueMicrotask(load);
        }
        panel.querySelectorAll("[data-case]").forEach((article, i) => bindFollowup(ctx, article, items[i], load));
      });
  };
  kind.onchange = () => { query.offset = 0; query.kind = kind.value || undefined; void load(); };
  for (const button of buttons) button.onclick = () => {
    query.offset = 0;
    query.assignment = button.dataset.assignment === "all" ? undefined : button.dataset.assignment;
    void load();
  };
  const refresh = panel.querySelector("[data-refresh-ops]");
  refresh.onclick = async () => {
    refresh.disabled = true;
    if (checks) checks.open = false;
    for (const card of panel.querySelectorAll(".ops-intake section")) markup(card, loading);
    try {
      await Promise.all([load(), loadIntake(ctx, panel)]);
    } finally {
      refresh.disabled = false;
    }
  };
  await refresh.onclick();
}
