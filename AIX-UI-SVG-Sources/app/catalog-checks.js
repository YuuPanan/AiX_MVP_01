import { markup, msg } from "./i18n.js";
import { date, pager, records } from "./order-ui.js";
import { usageFields, readUsage } from "./pricing.js";
import { regionOption, requiredRegion } from "./regions.js";

const issues = {
  buyer_access: msg("inspect.access"), buyer_policy: msg("inspect.policy"), same_party: msg("inspect.same"),
  registration: msg("inspect.registration"), scope: msg("inspect.scope"), unknown: msg("error.region_unknown"),
  deployment: msg("error.region_deployment"), supplier: msg("error.region_supplier"), service: msg("error.region_service"),
  unpublished: msg("inspect.unpublished"), listing_paused: msg("inspect.paused"), authorization: msg("inspect.authorization"),
  rights_window: msg("inspect.rights_window"), unit: msg("inspect.unit"), pool_missing: msg("inspect.pool_missing"),
  pool_version: msg("inspect.pool_version"), pool_review: msg("inspect.pool_review"), pool_expired: msg("inspect.pool_expired"),
  pool_window: msg("inspect.pool_window"), capacity: msg("inspect.capacity"), route_missing: msg("inspect.route_missing"),
  route_model: msg("inspect.route_model"), route_country: msg("inspect.route_country"),
};

function card(ctx, row) {
  const id = encodeURIComponent(row.product_id);
  const supplier = encodeURIComponent(row.supplier_id);
  const e = ctx.escape;
  return `<article class="record stack inspect-card" data-inspected="${e(row.product_id)}">
    <div class="case-head"><h2>${e(row.product_name)}</h2>
      <span class="${row.issues.length ? "inspect-issue" : "inspect-ok"}">${row.issues.length
        ? msg("inspect.issue_count", {n:row.issues.length}) : msg("inspect.matched")}</span></div>
    <p>${e(row.supplier_name)} · ${msg("inspect.version", {n:row.version})}</p>
    <small>${e(row.product_id)}</small>
    <div class="inspect-values">
      ${row.valid_until ? `<p>${msg("inspect.rights")} <strong>${date(row.valid_until)}</strong></p>` : ""}
      ${row.verified_pools != null ? `<p>${msg("inspect.pools")} <strong>${row.verified_pools}</strong></p>` : ""}
      ${row.available_gpus != null ? `<p>${msg("inspect.cards")} <strong>${row.available_gpus}</strong></p>` : ""}
    </div>
    ${row.issues.length ? `<ul>${row.issues.map(code =>
      `<li data-reason="${e(code)}">${issues[code] ?? msg("error.unknown")}</li>`).join("")}</ul>` : ""}
    <div class="actions">
      <a class="secondary" href="#supply/${supplier}/${id}">${msg("inspect.listing")}</a>
      ${row.published ? `<a class="secondary" href="#ops/scope/${id}">${msg("review_area.product")}</a>` : ""}
      <a class="secondary" href="#ops/regions/${encodeURIComponent(row.organization_id)}">${msg("review_area.registration")}</a>
    </div>
  </article>`;
}

export async function renderCatalogChecks(ctx, target) {
  const {panel} = ctx.mount({title:msg("inspect.title"), back:"#ops", backLabel:msg("nav.tasks")});
  const query = ctx.opsState.catalog ??= {market:"COMPUTE", offset:0};
  if (query.buyer_id !== target) {
    query.buyer_id = target;
    query.offset = 0;
  }
  markup(panel, `<div class="stack ops-work inspect-work">
    <section class="record stack">
      <div class="case-head">
        <h2 data-subject>${target ? ctx.escape(target) : msg("inspect.all")}</h2>
        <div class="actions">
          <a class="secondary" data-pick-buyer href="#ops/regions">${msg("inspect.choose")}</a>
          ${target ? `<a class="secondary" href="#ops/regions/${encodeURIComponent(target)}">${msg("review_area.organization")}</a>
            <a class="secondary" data-clear-buyer href="#ops/catalog">${msg("inspect.clear")}</a>` : ""}
        </div>
      </div>
      <p class="muted">${msg("inspect.note")}</p>
      <form data-inspect class="stack">
        <div class="case-toolbar">
          <label>${msg("nav.market")}<select name="market"><option value="COMPUTE">GPU · ${msg("market.compute")}</option>
            <option value="TOKEN_API">${msg("market.model_api")}</option></select></label>
          <label>${msg("inspect.search")}<input name="q" type="search" maxlength="120" value="${ctx.escape(query.q)}"></label>
          <label>${msg("region.required")}<select name="required_deployment_country"></select></label>
        </div>
        <label class="staff-check" data-window><input type="checkbox"${query.starts_at ? " checked" : ""}>${msg("inspect.window")}</label>
        <div class="case-toolbar" data-period>${usageFields(query, "COMPUTE")}</div>
        <div class="actions">
          <button class="primary" type="submit">${msg("inspect.run")}</button>
          <button class="secondary" type="button" data-clear-inspect>${msg("inspect.reset")}</button>
        </div>
      </form>
    </section>
    <p class="muted" role="status" data-changed hidden>${msg("inspect.changed")}</p>
    <section class="stack" data-report-body>
      <div data-result-info role="status"></div><p data-error role="alert" hidden></p>
      <div class="stack" data-results></div>${pager}
    </section>
  </div>`);
  const form = panel.querySelector("[data-inspect]");
  const market = form.elements.market;
  const scope = form.elements.required_deployment_country;
  const period = form.querySelector("[data-period]");
  const toggle = form.querySelector("[data-window] input");
  market.value = query.market;
  function setRegions(codes, selected) {
    markup(scope, `<option value="">${msg("inspect.any")}</option>` +
      codes.map(code => `<option value="${ctx.escape(code)}">${regionOption(code)}</option>`).join(""));
    scope.value = selected || "";
  }
  // A restored form can be submitted before the full region list arrives.
  const savedRegion = query.required_deployment_country;
  setRegions(savedRegion ? [savedRegion] : [], savedRegion);
  let regionsLoaded = false;
  function windowControls() {
    toggle.parentElement.hidden = market.value !== "COMPUTE";
    period.hidden = toggle.parentElement.hidden || !toggle.checked;
    for (const field of period.querySelectorAll("input")) field.disabled = period.hidden;
  }
  market.onchange = toggle.onchange = windowControls;
  windowControls();
  const info = panel.querySelector("[data-result-info]");
  const previous = panel.querySelector("[data-report-body]");
  const changed = panel.querySelector("[data-changed]");
  form.addEventListener("input", () => {
    previous.hidden = true;
    changed.hidden = false;
  });
  const load = () => records(ctx, panel, "/admin/system/catalog-checks", query, row => card(ctx, row),
    msg("inspect.empty"), (items, data) => {
      if (!items) {
        info.replaceChildren();
        return;
      }
      if (!regionsLoaded) {
        setRegions(data.choices, scope.value);
        regionsLoaded = true;
      }
      if (data.buyer_id) markup(panel.querySelector("[data-subject]"),
        (data.buyer_name ? ctx.escape(data.buyer_name) : msg("account.personal")) + ` <small>${ctx.escape(data.buyer_id)}</small>`);
      const name = data.market === "COMPUTE" ? msg("market.compute") : msg("market.model_api");
      markup(info, `<p><strong>${name} · ${msg("inspect.total", {n:data.total})}</strong> · ${date(data.as_of)}</p>
        ${requiredRegion(query.required_deployment_country)}
        ${data.paused ? `<p class="case-late">${msg("inspect.stopped")}</p>` : ""}`);
    });
  ctx.bind(form, async () => {
    const fields = readUsage(form);
    fields.q = fields.q.trim();
    if (!fields.required_deployment_country) delete fields.required_deployment_country;
    for (const key of Object.keys(query)) delete query[key];
    Object.assign(query, fields, {buyer_id:target, offset:0});
    changed.hidden = true;
    await load();
    if (ctx.current() && changed.hidden) {
      previous.hidden = false;
      if (info.getBoundingClientRect().bottom > innerHeight - 140) info.scrollIntoView({block:"start"});
    }
  });
  form.querySelector("[data-clear-inspect]").onclick = () => {
    delete ctx.opsState.catalog;
    ctx.refresh();
  };
  await load();
}
