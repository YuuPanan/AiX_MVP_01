import { countryName, markup, msg, setText } from "./i18n.js";

export const region = code => code ? msg("@region", {code}) : msg("buyer.confirm_region");

export const regionOption = code => `${code} · ${region(code)}`;
export const requiredRegionText = code => code ? `${msg("region.required")} · ${regionOption(code)}` : "";

export function regionSummary(codes) {
  return codes == null ? msg("region.unset") : codes.length ? codes.map(region).join(" · ") : msg("region.none");
}

const reasons = {
  market_paused: msg("error.market_paused"), processing: msg("error.region_processing"),
  preference: msg("error.region_preference"), supplier: msg("error.region_supplier"),
  service: msg("error.region_service"), deployment: msg("error.region_deployment"),
  unknown: msg("error.region_unknown"), pending: msg("region.pending"), eligible: msg("region.eligible"),
};

export function restriction(p) {
  const rule = p.eligibility;
  if (rule?.can_inquire !== false) return "";
  if (rule.review_target === "buyer") return msg("region.buyer_review");
  if (rule.review_target === "product") return msg("region.product_review");
  return reasons[rule.code] ?? msg("error.region_unknown");
}

export function reviewLink(p) {
  if (!restriction(p) || p.eligibility.code === "market_paused") return "";
  return `<a href="#profile/regions" data-review-path>${msg("region.next")}</a>`;
}

export function eligibilityNote(p) {
  const rule = p.eligibility;
  if (!rule) return "";
  return `<small class="eligibility ${rule.can_inquire ? rule.code : "blocked"}">${restriction(p) || reasons[rule.code]}</small>`;
}

export function selectedConditions(ctx, id) {
  const selected = ctx.marketSearch.conditions;
  return selected?.ids.includes(id) ? selected.query : {};
}

export function requiredRegion(code) {
  return code ? `<p data-required-region>${requiredRegionText(code)}</p>` : "";
}

export function productPath(ctx, id) {
  const required = selectedConditions(ctx, id).required_deployment_country;
  return "/products/" + encodeURIComponent(id) + (required ? "?required_deployment_country=" + encodeURIComponent(required) : "");
}

export function countryChoices(choices, countries, policy = false) {
  return `<input type="search" name="find" autocomplete="off" aria-label="${msg("region.search")}" placeholder="${msg("region.search")}">
    <div class="region-actions"><strong data-count aria-live="polite"></strong>
      <button class="secondary" type="button" data-unset>${policy ? msg("review_area.reset") : msg("region.reset")}</button>
      ${policy ? `<button class="secondary" type="button" data-deny>${msg("review_area.deny")}</button>` : ""}</div>
    <div class="region-choices">
      ${choices.map(code => `<label>${region(code)} <small>${code}</small>
        <input type="checkbox" name="country" value="${code}" ${countries?.includes(code) ? "checked" : ""}></label>`).join("")}
      <p class="empty-state" hidden>${msg("region.no_match")}</p>
    </div>`;
}

export function bindChoices(form, countries, policy = false) {
  let unset = countries == null;
  const find = form.querySelector("[name=find]");
  const inputs = [...form.querySelectorAll("[name=country]")];
  const checked = () => inputs.filter(el => el.checked).map(el => el.value);
  function count() {
    const codes = checked();
    const n = codes.length;
    const label = unset ? (policy ? msg("review_area.unset") : msg("region.unset")) :
      n ? msg("region.chosen", {count:n}) : policy ? msg("review_area.blocked") : msg("region.none");
    setText(form.querySelector("[data-count]"), label);
    if (policy) setText(form.querySelector("[data-selection]"), n && n <= 3 ? codes.map(region).join(" · ") : label);
  }
  // Filtering is local. Enter in the search field must not submit the preference form.
  find.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing) event.preventDefault();
  };
  find.oninput = () => {
    const term = find.value.trim().toLowerCase();
    for (const el of inputs) {
      el.closest("label").hidden = ![el.value, countryName(el.value, "zh-CN"), countryName(el.value, "en")]
        .some(name => name.toLowerCase().includes(term));
    }
    form.querySelector(".empty-state").hidden = !!form.querySelector("label:not([hidden])");
  };
  form.onchange = event => {
    if (event.target.name !== "country") return;
    unset = false;
    count();
  };
  form.querySelector("[data-unset]").onclick = () => {
    unset = true;
    inputs.forEach(el => el.checked = false);
    count();
  };
  count();
  if (policy) form.querySelector("[data-deny]").onclick = () => {
    unset = false;
    inputs.forEach(el => el.checked = false);
    count();
  };
  return () => unset ? null : checked();
}

function currentPolicy(ctx, subject, policy, product) {
  if (!policy) return "";
  if (subject !== ctx.organizationId) throw new Error(msg("error.workspace_changed"));
  const scope = codes => codes == null ? msg("review_area.unset") :
    codes.length ? codes.map(region).join(" · ") : msg("review_area.blocked");
  return `<details data-current-policy${product ? " open" : ""}>
    <summary>${msg("region.policy")}</summary>
    <p>${ctx.escape(ctx.organizationName)} · ${msg("region.subject_id")} <code>${ctx.escape(subject)}</code></p>
    ${product ? `<p>${msg("region.product_id")} <code>${ctx.escape(product)}</code></p>` : ""}
    <dl>
      <dt>${msg("review_area.buyer")}</dt><dd>${region(policy.buyer_country)}</dd>
      <dt>${msg("review_area.suppliers")}</dt><dd>${scope(policy.supplier_countries)}</dd>
      <dt>${msg("review_area.deployment")}</dt><dd>${scope(policy.deployment_countries)}</dd>
    </dl>
    <p class="muted">${msg("region.subject_help")}</p>
    ${ctx.hasCompanies ? `<p><a href="#profile">${msg("region.identity")}</a></p>` : ""}
  </details>`;
}

export async function renderRegions(ctx) {
  const back = ctx.marketSearch.regionReturn ?? "profile";
  const product = /^product\/([\da-f-]+)$/i.exec(back)?.[1];
  const {panel} = ctx.mount({loading:true, title:msg("region.title"), back:"#" + back});
  const {countries, choices, subject_id, policy} = await ctx.api("/users/me/supplier-regions");
  if (!ctx.current()) return;
  markup(panel, `<form class="region-editor" data-regions>
    ${currentPolicy(ctx, subject_id, policy, product)}
    <p>${msg("region.hint")}</p>
    ${countryChoices(choices, countries)}
    <p class="muted">${msg("region.rules")}</p>
    <button class="primary" type="submit">${msg("region.save")}</button>
  </form>`);
  const form = panel.querySelector("form");
  const selection = bindChoices(form, countries);
  ctx.bind(form, async () => {
    const body = {countries: selection()};
    await ctx.api("/users/me/supplier-regions", {method:"PUT", body});
    if (!ctx.current()) return;
    ctx.notify(msg("region.saved"));
    ctx.route(back);
  });
}
