import { markup, msg } from "./i18n.js";
import { date, pager, records } from "./order-ui.js";
import { bindChoices, countryChoices, region, regionOption } from "./regions.js";

const name = (ctx, item) => item.personal ? msg("account.personal") : ctx.escape(item.name);

async function directory(ctx) {
  const {panel} = ctx.mount({title: msg("review_area.title"), back:"#ops", backLabel:msg("nav.tasks")});
  const query = ctx.opsState.directory ??= {offset:0};
  markup(panel, `<div class="stack ops-directory">
    <form class="case-toolbar">
      <label>${msg("review_area.search")}<input type="search" name="q" maxlength="120" value="${ctx.escape(query.q)}"></label>
      <button class="primary" type="submit">${msg("review_area.find")}</button>
    </form>
    <p class="muted">${msg("review_area.directory")} <a href="#supply">${msg("nav.review_suppliers")}</a></p>
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}
  </div>`);
  const load = () => records(ctx, panel, "/admin/organizations/region-directory", query, org =>
    `<article class="record stack">
      <h2>${name(ctx, org)}</h2><small>${ctx.escape(org.id)}</small>
      <p>${msg("region.registered")} · ${region(org.registration_country)}</p>
      <div class="actions">
        <a class="secondary" data-region-org href="#ops/regions/${encodeURIComponent(org.id)}">${msg("review_area.organization")}</a>
        <a class="secondary" data-check-org href="#ops/catalog/${encodeURIComponent(org.id)}">${msg("inspect.for_buyer")}</a>
      </div>
    </article>`, msg("review_area.no_match"));
  ctx.bind(panel.querySelector("form"), async fields => {
    query.offset = 0;
    query.q = fields.q.trim();
    await load();
  });
  await load();
}

function editor(ctx, panel, data, path, product) {
  const {escape} = ctx;
  const choices = data.choices;
  const info = product ? data.scope : data.policy;
  const countries = product ? [["deployment_country", msg("region.confirmed"), info.deployment_country]] : [
    ["registration_country", msg("region.registered"), data.registration_country],
    ["buyer_country", msg("review_area.buyer"), info.buyer_country],
  ];
  const single = ([key, label, value]) => `<label>${label}<select name="${key}">
    <option value="">${msg("buyer.confirm_region")}</option>
    ${choices.map(code => `<option value="${code}"${code === value ? " selected" : ""}>${regionOption(code)}</option>`).join("")}
  </select></label>`;
  const lists = product ? [["service_countries", msg("review_area.service")]] :
    [["supplier_countries", msg("review_area.suppliers")], ["deployment_countries", msg("review_area.deployment")]];
  const h = value => value ? escape(value) : msg("buyer.confirm_region");
  markup(panel, `<div class="ops-region stack">
    <section class="record stack">
      <h2>${name(ctx, data)}</h2>
      <small>${escape(data.product_id || data.organization_id)}</small>
      ${product ? `<p>${escape(data.supplier_name)} · ${msg("region.registered")} · ${region(data.registration_country)}</p>
        <p>${msg("review_area.evidence", {version:data.product_version})} · ${escape(data.publication_evidence_id)}</p>
        <p>${msg("review_area.labels")} · ${h(data.service_label)} / ${h(data.deployment_label || data.physical_label)}</p>
        <a href="#ops/regions/${encodeURIComponent(data.organization_id)}">${msg("review_area.registration")}</a>` : ""}
      ${data.stale ? `<p role="alert" class="notice">${msg("review_area.stale")}</p>` : ""}
      ${data.reviewed_at ? `<p class="muted">${msg("review_area.previous")} · ${date(data.reviewed_at)} ${escape(data.verification_reference)}</p>` : ""}
      <p class="muted">${data.verified_only ? msg("review_area.strict") : msg("review_area.policy_note")}</p>
    </section>
    <form data-region-review class="stack">
      <div class="record stack">
        ${countries.map(single).join("")}
        <p class="muted">${product ? msg("review_area.scope_note") : msg("review_area.org_note")}</p>
      </div>
      ${lists.map(([key, label]) => `<details class="record" data-set="${key}">
        <summary>${label} <small data-selection></small></summary><div class="stack">${countryChoices(choices, info[key], true)}</div>
      </details>`).join("")}
      <div class="record stack">
        <p class="muted">${msg("review_area.empty_hint")}</p>
        <label>${msg("review_area.reference")}<input name="verification_reference" required maxlength="240" autocomplete="off"></label>
        <div data-review-countries class="stack" aria-live="polite"></div>
        <label class="staff-check"><input type="checkbox" required>${msg("review_area.confirm")}</label>
        <div class="actions">
          <button type="submit" class="primary">${msg("review_area.save")}</button>
          <button type="button" class="secondary" data-reread>${msg("common.refresh_page")}</button>
        </div>
      </div>
    </form>
  </div>`);
  const form = panel.querySelector("[data-region-review]");
  // Native selects may clip long region names. Show the full choices at confirmation.
  const reviewCountries = () => markup(form.querySelector("[data-review-countries]"), countries.map(([key,label]) => {
    const code = form.elements[key].value;
    return `<p>${label} · <strong>${code ? regionOption(code) : msg("buyer.confirm_region")}</strong></p>`;
  }).join(""));
  for (const [key] of countries) form.elements[key].addEventListener("change", reviewCountries);
  reviewCountries();
  const selections = lists.map(([key]) => [key, bindChoices(form.querySelector(`[data-set="${key}"]`), info[key], true)]);
  form.querySelector("[data-reread]").onclick = () => ctx.refresh();
  ctx.bind(form, async fields => {
    const body = {expected_revision:data.revision, verification_reference:fields.verification_reference.trim()};
    if (product) body.deployment_country = fields.deployment_country || null;
    else {
      body.buyer_country = fields.buyer_country || null;
      if (fields.registration_country || choices.includes(data.registration_country)) {
        body.registration_country = fields.registration_country || null;
      }
    }
    for (const [key, read] of selections) body[key] = read();
    await ctx.api(path, {method:"PUT", body});
    ctx.notify(msg("review_area.saved"));
    await ctx.refresh();
  });
}

export async function renderReview(ctx, id, target) {
  if (!target) return directory(ctx);
  const product = id === "scope";
  const key = encodeURIComponent(target);
  const path = product ? `/admin/products/${key}/region-scope` : `/admin/organizations/${key}/procurement-regions`;
  const data = await ctx.api(path);
  if (!ctx.current()) return;
  if ((product ? data.product_id : data.organization_id) !== target) throw new Error(msg("error.region_changed"));
  const {panel} = ctx.mount({
    title: product ? msg("review_area.product") : msg("review_area.organization"),
    back: product ? "#supply/" + encodeURIComponent(data.supplier_id) : "#ops/regions",
    backLabel: product ? msg("nav.review_suppliers") : msg("review_area.title"),
  });
  editor(ctx, panel, data, path, product);
}
