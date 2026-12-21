import { locale, setLanguage, languageButton, msg, errorText, markup, setLabel, setText, hasMessage } from "./i18n.js";
import { supplierIcon, supplierNavigation } from "./supplier-ui.js";

// Fetch signed-in pages in parallel without blocking the login and invitation forms.
const workspaceReady = Promise.all([
  import("./trade.js"), import("./mobile-trade.js"), import("./orders.js"),
  import("./supplier.js"), import("./monitor.js"), import("./notifications.js"),
]).catch(() => null);

const content = document.querySelector("#content");
const notice = document.querySelector("#notice");
const profileArt = "prototype_screens/prototype_supplier_10_10_profile_and_settings.svg";
const escape = (text) => String(text ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const svgNamespace = "http://www.w3.org/2000/svg";
const svgElements = new Set("svg g rect circle path text line tspan defs linearGradient stop".split(" "));
const svgAttributes = new Set("cx cy d fill font-family font-size font-weight height id letter-spacing offset opacity r rx stop-color stroke stroke-linecap stroke-linejoin stroke-opacity stroke-width text-anchor transform viewBox width x x1 x2 y y1 y2".split(" "));
const menus = {
  buyer: { market: msg("nav.market"), rfqs: msg("nav.purchase_rfqs"), orders: msg("nav.purchases"), wallet: msg("nav.purchase_billing") },
  supplier: { supply: msg("nav.dashboard"), rfqs: msg("nav.quotes"), orders: msg("nav.sales"), wallet: msg("nav.sales_billing") },
  finance: { orders: msg("nav.orders"), wallet: msg("nav.billing") },
  operator: { ops: msg("nav.tasks"), supply: msg("nav.review_suppliers"), rfqs: msg("nav.rfqs"), orders: msg("nav.review_orders"), wallet: msg("nav.billing") },
};
// The first list in each supplier section is its navigation destination.
const supplierViews = [
  { rfqs: msg("nav.incoming_rfqs"), quotes: msg("nav.quote_history") },
  { orders: msg("nav.supplier_orders"), monitor: msg("nav.fulfillment") },
];
const homes = { buyer: "market", supplier: "supply", finance: "orders", operator: "ops" };
const commonPages = { messages: msg("nav.messages"), notifications: msg("nav.notifications"), profile: msg("nav.profile") };
const modeLabels = { buyer: msg("role.buyer"), supplier: msg("role.supplier"), finance: msg("role.finance"), operator: msg("role.operator") };
const workspaceKey = (item) => `${item.organization_id ?? ""}:${item.mode}`;
const workspaceBar = document.querySelector(".workspace");
const logo = workspaceBar.querySelector(".wordmark");
const language = languageButton;
setLabel(workspaceBar, "aria-label", msg("workspace.label"));
setLabel(logo, "aria-label", msg("workspace.home_label"));

function navigation(role, page, id, navigationIcon) {
  const menu = menus[role];
  const common = role === "supplier" ? ["messages", "notifications", "profile"] : ["messages", "profile"];
  const views = role === "supplier" && supplierViews.find((group) => Object.hasOwn(group, page));
  const active = views ? Object.keys(views)[0] : page === "product" && id ? "market" : page;
  if (!Object.hasOwn(menu, active) && !common.includes(page)) return null;
  const title = menu[active] ?? commonPages[page];
  logo.href = "#" + homes[role];
  const mobileSupplier = role === "supplier" && location.pathname === "/mobile/";
  if (mobileSupplier) {
    supplierNavigation(workspaceBar, logo, language, page, id);
  } else {
    markup(workspaceBar, `<div class="workspace-links">${common.map((key) =>
      `<a href="#${key}" title="${commonPages[key]}"${key === page ? ' aria-current="page"' : ""}>${role === "supplier" ? supplierIcon(key) : navigationIcon(key)}<span>${commonPages[key]}</span></a>`).join("")}</div>`, "beforeend");
    workspaceBar.append(language);
  }
  document.body.dataset.mode = role;
  document.body.dataset.page = page;
  document.body.toggleAttribute("data-detail", Boolean(id));
  setText(document.querySelector("title"), `${page === "product" ? msg("product.details") : title} · AIX`);
  const tabs = views && !id ? `<nav class="supplier-views" aria-label="${title}">
    ${Object.entries(views).map(([key, label]) =>
      `<a href="#${key}"${key === page ? ' aria-current="page"' : ""}>${label}</a>`).join("")}
  </nav>` : "";
  return { nav: Object.entries(menu), active, title, tabs, hideNav: mobileSupplier };
}
const savedToken = sessionStorage.getItem("aix.token");
let session = savedToken ? { token: savedToken, key: sessionStorage.getItem("aix.workspace") } : null;
let currentRoot;
let currentView;

function notify(message = "") {
  setText(notice, message);
  notice.hidden = !message;
}

function showWorkNotice(root, title, message, actionLabel, action) {
  const dialog = document.createElement("dialog");
  dialog.className = "panel rfq-query";
  dialog.setAttribute("aria-labelledby", "work-notice-title");
  markup(dialog, `<h2 id="work-notice-title"></h2><p></p><div class="actions rfq-query-actions">
    <button class="secondary" type="button" data-close>${msg("common.close")}</button>
    <button class="primary" type="button" data-action></button>
  </div>`);
  setText(dialog.querySelector("h2"), title);
  setText(dialog.querySelector("p"), message);
  const next = dialog.querySelector("[data-action]");
  setText(next, actionLabel);
  next.addEventListener("click", () => { dialog.close(); action(); });
  dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  root.append(dialog);
  dialog.showModal();
}

function route(value) {
  const hash = `#${value}`;
  if (location.hash === hash) return render();
  history.pushState(null, "", hash);
  return render();
}

async function request(path, { method = "GET", body, token, headers = {}, raw = false, download = false, stream = false, signal, keepalive } = {}) {
  const requestHeaders = new Headers(headers);
  if (token) requestHeaders.set("Authorization", `Bearer ${token}`);
  if (body !== undefined && !raw) requestHeaders.set("Content-Type", "application/json");
  let response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method, headers: requestHeaders, body: raw ? body : JSON.stringify(body), signal, keepalive,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error(method === "GET" ? msg("error.offline") :
      msg("error.submission_unknown"));
  }
  if (response.ok && stream) return response;
  if (response.ok && download) return response.blob();
  if (response.status === 204) return null;
  const result = response.headers.get("content-type")?.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    let code = response.headers.get("X-AIX-Error-Code");
    if (!code?.startsWith("error.") || !hasMessage(code)) {
      code = response.status === 401 ? "error.unauthorized" : response.status === 403 ? "error.forbidden" :
        response.status === 409 ? "error.conflict" : "error.request";
    }
    if (code === "error.attachment_scan" && path.endsWith("/cover")) code = "error.cover_scan";
    if (code === "error.validation" && result?.detail?.[0]?.loc?.at(-1) === "invitation_code") code = "error.invitation_format";
    const message = msg(code, { status: response.status });
    const workspaceChanged = code === "error.workspace_changed";
    throw Object.assign(new Error(message), { status: response.status, workspaceChanged, usageId: response.headers.get("X-AIX-Usage-ID") });
  }
  return result;
}

function bind(form, action) {
  const error = document.createElement("p");
  error.className = "form-error";
  error.setAttribute("role", "alert");
  error.hidden = true;
  form.append(error);
  form.addEventListener("invalid", (event) => {
    event.preventDefault();
    const field = event.target;
    if (field !== form.querySelector("input:invalid, textarea:invalid, select:invalid")) return;
    const authErrors = { email: msg("error.email"), password: msg("error.password"), invitation_code: msg("error.invitation_required") };
    const { valueMissing, rangeUnderflow, rangeOverflow, stepMismatch, badInput } = field.validity;
    let message = msg("error.validation");
    if (field.name === "email") message = msg("error.email");
    else if (field.type === "file") message = msg("error.choose_file");
    else if (field.tagName === "SELECT") message = msg("error.choose");
    else if (valueMissing) message = msg("error.required");
    else if (field.type === "datetime-local") message = msg("error.date");
    else if (rangeUnderflow || rangeOverflow) message = msg("error.range");
    else if (stepMismatch || badInput) message = msg("error.number");
    setText(error, form.dataset.auth ? authErrors[field.name] ?? message : message);
    (field.closest(".auth-password") ?? field.closest("label") ?? field).after(error);
    error.hidden = false;
    field.focus();
    field.scrollIntoView({ block: "center" });
  }, true);
  form.addEventListener("input", () => {
    if (error.hidden) return;
    error.hidden = true;
    form.append(error);
  });
  let busy = false;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const fields = Object.fromEntries(new FormData(form));
    const controls = [...form.querySelectorAll('button:not([type]), button[type="submit"], input[type="file"], [data-clear-attachment]')]
      .filter((control) => !control.disabled);
    busy = true;
    controls.forEach((control) => { control.disabled = true; });
    error.hidden = true;
    try {
      await action(fields, form);
    } catch (failure) {
      setText(error, errorText(failure));
      error.hidden = false;
      error.scrollIntoView({ block: "nearest" });
    } finally {
      busy = false;
      controls.forEach((control) => { control.disabled = false; });
    }
  });
}

async function loadArt(name) {
  const path = name.split("/").map(encodeURIComponent).join("/");
  const response = await fetch(`/source/design/${path}`);
  if (!response.ok) throw new Error(msg("error.artwork"));
  const svg = new DOMParser().parseFromString(await response.text(), "image/svg+xml").documentElement;
  if (svg.namespaceURI !== svgNamespace || svg.localName !== "svg" || svg.getAttribute("viewBox") !== "0 0 390 844") {
    throw new Error(msg("error.artwork_dimensions"));
  }
  for (const element of [svg, ...svg.querySelectorAll("*")]) {
    if (element.namespaceURI !== svgNamespace || !svgElements.has(element.localName)) {
      element.remove();
      continue;
    }
    for (const attribute of [...element.attributes]) {
      const value = attribute.value;
      if (attribute.namespaceURI || !svgAttributes.has(attribute.name) ||
          (/url\s*\(/i.test(value) && !/^url\(#[\w-]+\)$/.test(value))) {
        element.removeAttributeNode(attribute);
      }
    }
  }
  for (const statusBar of svg.querySelectorAll('g[id="Status_Bar"], g[id="Status Bar"]')) {
    statusBar.remove();
  }
  for (const label of svg.querySelectorAll("text")) {
    if (label.textContent.trim() === "9:41") label.remove();
  }
  if (name === profileArt) {
    const template = svg.getElementById("10 Profile and Settings Content");
    if (!template) throw new Error(msg("error.profile_artwork"));
    for (const part of [...template.children]) {
      if (part.localName !== "text" || part.textContent !== "Profile") part.remove();
    }
    svg.getElementById("Bottom Navigation")?.remove();
  }
  return document.importNode(svg, true);
}

async function mount(root, navigation, artwork, navigationIcon, {
  title, top = 120, crop = artwork.startsWith("prototype_screens/prototype_supplier_") ? 62 : 40,
  remove = [], back, backLabel = msg("common.back"),
} = {}) {
  const svg = await loadArt(artwork);
  for (const id of remove) svg.getElementById(id)?.remove();
  // Only the live header and summary belong above the form. Scale both axes from the width.
  svg.classList.add("source-art");
  svg.setAttribute("viewBox", `0 ${crop} 390 ${top - crop}`);
  svg.setAttribute("height", top - crop);
  svg.setAttribute("preserveAspectRatio", "xMidYMin meet");
  svg.setAttribute("aria-hidden", "true");
  const board = document.createElement("div");
  board.className = "board";
  board.dataset.artwork = artwork;
  const scroll = document.createElement("div");
  scroll.className = "board-scroll";
  const header = document.createElement("header");
  header.className = "board-header";
  header.append(svg);
  const heading = document.createElement("div");
  heading.className = "wide-title";
  heading.setAttribute("aria-hidden", "true");
  setText(heading, title || navigation.title);
  if (artwork === "aix_buyer_region_filtered_marketplace.svg") setLabel(heading, "data-subtitle", msg("market.subtitle"));
  header.append(heading);
  if (back) {
    const link = document.createElement("a");
    link.href = back;
    link.className = "board-back";
    setLabel(link, "aria-label", backLabel);
    link.innerHTML = document.body.dataset.mode === "supplier" ? supplierIcon("back") :
      '<img src="/mobile/assets/back.svg" width="22" height="22" alt="">';
    header.append(link);
  }
  const panel = document.createElement("section");
  panel.className = "board-body";
  if (title) markup(panel, `<h1 class="sr-only">${escape(title)}</h1>`);
  scroll.append(header, panel);
  board.append(scroll);
  const nav = document.createElement("nav");
  nav.className = "board-nav";
  setLabel(nav, "aria-label", msg("nav.main"));
  markup(nav, navigation.nav.map(([tab, label]) => {
    const selected = tab === navigation.active;
    return `<a href="#${tab}"${selected ? ' aria-current="page"' : ""}>${navigationIcon(tab)}${label}</a>`;
  }).join(""));
  board.append(nav);
  root.replaceChildren(board);
  return { svg, panel, header };
}

function renameProfile(svg, title) {
  const label = svg.querySelector("text");
  if (label?.textContent === "Profile") setText(label, title);
}

async function renderAuth(root, page, intent) {
  const register = page === "register";
  const paths = {
    buyer: [msg("auth.buy"), msg("auth.buy_hint")],
    supplier: [msg("auth.sell"), msg("auth.sell_hint")],
    join: [msg("auth.join"), msg("auth.join_hint")],
  };
  const selected = register && Object.hasOwn(paths, intent);
  const title = !register ? msg("auth.heading") : selected ? paths[intent][0] : msg("auth.create");
  setText(document.querySelector("title"), msg("auth.page_title", { title }));
  markup(root, `<div class="board"><div class="board-scroll auth-layout">
    <aside class="auth-cover">
      <div class="wordmark">AI<span>X</span></div>
      <div><strong>${msg("auth.marketplace")}</strong>
        <p>${msg("auth.tagline")}</p></div>
    </aside>
    <section class="board-body auth-page"></section></div></div>`);
  const panel = root.querySelector(".auth-page");
  const credentials = (autocomplete) => `
    <label>${msg("auth.email")}<input name="email" type="email" maxlength="254" autocomplete="username" placeholder="${msg("auth.email_hint")}" required></label>
    <div class="auth-password"><label>${msg("auth.password")}<input name="password" type="password" minlength="12" maxlength="128" autocomplete="${autocomplete}" placeholder="${autocomplete === "new-password" ? msg("auth.new_password_hint") : msg("auth.password_hint")}" required></label>
      <label class="auth-reveal" title="${msg("auth.toggle_password")}"><input type="checkbox" aria-label="${msg("auth.show_password")}" autocomplete="off">
        <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">
          <path d="M2 12Q12-3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/><path d="M4 4l16 16"/></svg>
      </label></div>`;
  const invitationField = `<label>${msg("auth.invitation_code")}
    <input name="invitation_code" maxlength="64" autocomplete="off" placeholder="${msg("auth.invitation_hint")}" required></label>`;
  const choices = `<div class="auth-choices">
    <a href="#register/buyer">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 8h16l1 13H3L4 8ZM8 10V7a4 4 0 1 1 8 0v3"/></svg>
      <strong>${msg("auth.buy")}</strong><span>${msg("auth.buy_short")}</span>
    </a>
    <a href="#register/supplier">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 11v10h16V11M4 3h16l2 5a3.3 3.3 0 0 1-6.6 0 3.4 3.4 0 0 1-6.8 0A3.3 3.3 0 0 1 2 8l2-5ZM9 21v-6h6v6"/></svg>
      <strong>${msg("auth.sell")}</strong><span>${msg("auth.sell_short")}</span>
    </a>
    <a href="#register/join"><strong>${msg("auth.join")}</strong><span>${msg("auth.join_short")}</span></a>
  </div>`;
  markup(panel, `<div class="auth-form">
    ${selected ? `<a class="auth-back" href="#register">${msg("auth.choose_again")}</a>` : ""}
    <div class="auth-heading"><h1>${title}</h1></div>
    <p class="muted">${!register ? msg("auth.login_hint") : selected ? paths[intent][1] : msg("auth.choose")}</p>
    ${register && !selected ? choices : `<form data-auth="${page}">
      ${credentials(register ? "new-password" : "current-password")}
      ${register && intent === "join" ? invitationField : ""}
      <button type="submit" class="primary">${!register ? msg("auth.login") : intent === "join" ? msg("auth.register_join") : msg("auth.register_login")}</button>
    </form>`}
    ${register && (!selected || intent === "join") ? `<details><summary>${msg("auth.accept_existing")}</summary>
      <form data-auth="accept-invitation">
        ${credentials("current-password")}
        ${invitationField}
        <button type="submit" class="primary">${msg("auth.login_accept")}</button>
      </form></details>` : ""}
    <p class="auth-switch">${register ? "" : msg("auth.new_user")}<a href="#${register ? "login" : "register"}">${register ? msg("auth.registered") : msg("auth.create")}</a></p></div>`);
  panel.querySelector(".auth-heading").append(language);
  for (const toggle of panel.querySelectorAll(".auth-reveal input")) {
    toggle.addEventListener("change", () => {
      toggle.form.elements.password.type = toggle.checked ? "text" : "password";
    });
  }
  for (const form of panel.querySelectorAll("[data-auth]")) bind(form, async ({email, password, invitation_code}) => {
    const createsAccount = form.dataset.auth === "register";
    const body = {email: email.trim(), password};
    const code = invitation_code?.trim();
    const acceptsInvite = form.dataset.auth === "accept-invitation";
    if ((acceptsInvite || (createsAccount && intent === "join")) && !code) throw new Error(msg("error.invitation_required"));
    const submit = form.querySelector('button[type="submit"]');
    const label = !createsAccount ? acceptsInvite ? msg("auth.login_accept") : msg("auth.login") :
      intent === "join" ? msg("auth.register_join") : msg("auth.register_login");
    setText(submit, msg("auth.loading"));
    const workspace = await workspaceReady;
    setText(submit, label);
    if (currentRoot !== root) return;
    if (!workspace) {
      showWorkNotice(root, msg("auth.load_error"), msg("auth.check_connection"), msg("common.refresh_page"), () => location.reload());
      return;
    }
    if (createsAccount) await request("/auth/register", {
      method: "POST", body: { ...body, intent, invitation_code: code },
    });
    if (currentRoot !== root) return;
    const { access_token: token } = await request("/auth/login", { method: "POST", body });
    try {
      if (currentRoot !== root) return;
      if (acceptsInvite) await request("/organization-invitations/accept", {
        method: "POST", token, body: { invitation_code: code },
      });
      if (currentRoot !== root) return;
      sessionStorage.setItem("aix.token", token);
      session = { token, restore: !code };
    } finally {
      if (session?.token !== token) await request("/auth/logout", { method: "POST", token }).catch(() => {});
    }
    notify(code ? msg("auth.joined") : "");
    history.replaceState(null, "", "#home");
    await render();
  });
}

function logout(message) {
  session = null;
  sessionStorage.removeItem("aix.token");
  sessionStorage.removeItem("aix.workspace");
  notify(message);
  history.replaceState(null, "", "#login");
  return render();
}

async function renderProfile(ctx, user, options, organization, switchContext) {
  const canApply = ctx.actorRole === "OWNER" && !(ctx.isPersonal && ctx.hasCompanies) &&
    !options.some((option) => option.organization_id === ctx.organizationId && option.mode === "supplier");
  const canPurchase = ctx.isPersonal && !ctx.hasCompanies && ctx.role === "supplier" &&
    !options.some((option) => option.mode === "buyer");
  const { svg, panel } = await ctx.mount(profileArt, { title: msg("nav.profile"), top: 124 });
  renameProfile(svg, msg("nav.profile"));
  const supplier = ctx.role === "supplier";
  const password = `<details><summary>${supplier ? supplierIcon("security") : ""}${msg("account.change_password")}</summary><form data-password-change>
        <label>${msg("account.current_password")}<input type="password" name="current_password" autocomplete="current-password" required></label>
        <label>${msg("account.new_password")}<input type="password" name="new_password" minlength="12" maxlength="128" autocomplete="new-password" required></label>
        <button type="submit" class="primary">${msg("account.save_password")}</button>
      </form></details>`;
  const company = organization ? `<strong>${escape(organization.name)}</strong>
        <p class="muted">${msg("account.registration", { country: organization.registration_country || msg("account.missing"), role: organization.role === "OWNER" ? msg("account.owner") : modeLabels[ctx.role] })}</p>`
        : `<p class="muted">${ctx.hasCompanies ? msg("account.company_hint") : msg("account.no_company")}</p>`;
  const invite = organization?.role === "OWNER" ? `<details><summary>${supplier ? supplierIcon("team") + msg("profile.team") : msg("account.invite")}</summary><form data-team="invite">
        <label>${msg("account.invitee")}<input name="email" type="email" maxlength="254" required></label>
        <label>${msg("account.role")}<select name="role"><option value="BUYER">${msg("role.buyer")}</option><option value="SUPPLIER">${msg("account.supply")}</option><option value="FINANCE">${msg("role.finance")}</option></select></label>
        <button type="submit" class="primary">${msg("account.generate_invite")}</button></form>
        <p data-invitation role="status" class="notice" hidden></p></details>` : "";
  markup(panel, `<div class="profile-page${supplier ? " supplier-profile" : ""}">
    ${ctx.mobile ? "" : `<h1 class="sr-only">${msg("nav.profile")}</h1>`}
    <section class="panel profile-section">
      ${supplier && ctx.mobile ? `<div class="profile-cover" aria-hidden="true">AI<span>X</span>${supplierIcon("identity")}</div>` : ""}
      <div class="profile-account">
        ${supplier ? `<span class="profile-monogram">${supplierIcon("identity")}</span>` : ""}
        <div><h2>${supplier ? escape(ctx.organizationName) : msg("account.account")}</h2><p class="profile-email">${escape(user.email)}</p>
        ${user.is_operator ? `<p class="muted">${msg("account.operator")}</p>` : ""}</div>
        ${supplier && ctx.mobile ? `<div class="profile-actions">
          <a class="secondary" href="#messages" aria-label="${msg("nav.messages")}">${supplierIcon("messages")}</a>
          <a class="secondary" href="#orders">${msg("nav.orders")}</a></div>` : ""}
        <button type="button" class="secondary" data-logout>${msg("account.sign_out")}</button></div>
      <label class="language-setting">${msg("account.language")}
        <select data-language><option value="zh-CN" lang="zh-CN">简体中文</option><option value="en" lang="en">English</option></select>
      </label>
      ${supplier ? "" : password}
    </section>
    ${ctx.organizationId ? `<section class="panel profile-section"><h2>${msg("account.workspace")}</h2>
      ${options.length > 1 ? `<div class="profile-controls"><label>${msg("account.switch")}<select data-workspace>
        ${options.map((option) => `<option value="${escape(workspaceKey(option))}"${option.organization_id === ctx.organizationId && option.mode === ctx.role ? " selected" : ""}>${escape(option.personal ? ctx.hasCompanies ? msg("account.personal_history") : msg("account.personal") : option.name)} · ${modeLabels[option.mode]}</option>`).join("")}
      </select></label></div>` : `<p>${supplier ? modeLabels.supplier : escape(ctx.organizationName) + (ctx.isPersonal ? "" : " · " + modeLabels[ctx.role])}</p>`}
    </section>` : ""}
    ${supplier ? `<section class="panel profile-menu">
      ${organization ? `<details><summary>${supplierIcon("company")}${msg("profile.company")}</summary>
        <div>${company}</div></details>` : ""}
      <a href="#supply/products">${supplierIcon("products")}${msg("profile.products")}</a>
      ${invite}
      <a href="#wallet">${supplierIcon("payment")}${msg("nav.sales_billing")}</a>
      <a href="#notifications">${supplierIcon("bell")}${msg("nav.notifications")}</a>
      ${password}
    </section>` : ""}
    ${canPurchase ? `<section class="panel profile-section"><details><summary>${msg("account.enable_purchasing")}</summary>
      <form data-enable-purchasing>
        <p class="muted">${msg("account.enable_hint")}</p>
        <button class="primary" type="submit">${msg("account.enable_market")}</button>
      </form></details></section>` : ""}
    ${canApply ? `<section class="panel profile-section"><details><summary>${ctx.isPersonal ? msg("account.apply_individual") : msg("account.apply_company")}</summary>
      <form data-register-supplier>
        <label>${msg("account.public_name")}<input name="name" maxlength="120" required></label>
        <label>${msg("nav.market")}<select name="market"><option value="COMPUTE">${msg("market.compute")}</option><option value="TOKEN_API">${msg("market.model_api")}</option></select></label>
        <button class="primary" type="submit">${msg("account.open_dashboard")}</button>
      </form></details></section>` : ""}
    ${user.is_operator ? `<section class="panel profile-section"><h2>${msg("account.organizations")}</h2><details><summary>${msg("account.create_organization")}</summary><form data-create-organization>
      <label>${msg("account.company_name")}<input name="name" maxlength="120" required></label>
      <label>${msg("account.country")}<input name="registration_country" placeholder="${msg("account.country_hint")}" pattern="[A-Za-z]{2}" maxlength="2"></label>
      <label>${msg("account.owner_email")}<input name="owner_email" type="email" maxlength="254" required></label>
      <button type="submit" class="primary">${msg("account.create_organization")}</button>
    </form></details></section>` : supplier ? "" : `<section class="panel profile-section"><h2>${msg("account.my_organization")}</h2>
      ${company}
      ${invite}
    </section>`}</div>`);
  const languages = panel.querySelector("select[data-language]");
  languages.value = locale;
  languages.addEventListener("change", () => setLanguage(languages.value));
  panel.querySelector("[data-workspace]")?.addEventListener("change", (event) => {
    switchContext(options.find((option) => workspaceKey(option) === event.target.value));
  });
  const purchasing = panel.querySelector("[data-enable-purchasing]");
  if (purchasing) ctx.bind(purchasing, async () => {
    await ctx.api("/auth/personal/purchasing", { method: "POST" });
    ctx.route("market");
  });
  const application = panel.querySelector("[data-register-supplier]");
  if (application) ctx.bind(application, async (fields) => {
    await ctx.api("/suppliers", { method: "POST", body: { ...fields, organization_id: ctx.organizationId } });
    ctx.route("supply");
  });
  ctx.bind(panel.querySelector("[data-password-change]"), async (body) => {
    await ctx.api("/auth/password/change", { method: "POST", body });
    ctx.passwordChanged();
  });
  const creation = panel.querySelector("[data-create-organization]");
  if (creation) ctx.bind(creation, async ({name, registration_country, owner_email}) => {
    await ctx.api("/organizations", {
      method: "POST",
      body: {
        name: name.trim(),
        registration_country: registration_country.trim().toUpperCase() || null,
        owner_email: owner_email.trim(),
      },
    });
    if (!ctx.current()) return;
    creation.reset();
    ctx.notify(msg("account.created"));
  });
  panel.querySelector("[data-logout]").addEventListener("click", ctx.signOut);
  if (organization?.role !== "OWNER") return;
  const output = panel.querySelector("[data-invitation]");
  ctx.bind(panel.querySelector('[data-team="invite"]'), async (fields) => {
    output.hidden = true;
    output.textContent = "";
    const result = await ctx.api(`/organizations/${encodeURIComponent(ctx.organizationId)}/invitations`, {
      method: "POST", body: fields,
    });
    if (!ctx.current()) return;
    setText(output, msg("account.invite_code", { code: result.invitation_code }));
    output.hidden = false;
  });
}

async function applyWorkspace(token, { organization_id, mode }) {
  return request("/auth/workspace", { method: "POST", token, body: { organization_id, mode } });
}

async function render() {
  currentView?.abort();
  const view = new AbortController();
  currentView = view;
  const root = document.createElement("div");
  root.className = "view";
  currentRoot = root;
  content.replaceChildren(root);
  markup(root, `<p class="loading" role="status">${msg("common.loading")}</p>`);
  const active = session;
  const mobile = location.pathname === "/mobile/";
  let fragment = location.hash.slice(1);
  if (fragment === "team" || fragment === "account") {
    fragment = "profile";
    history.replaceState(null, "", "#profile");
  }
  let [page, id, target] = fragment.split("/");
  workspaceBar.replaceChildren(logo);
  logo.href = "#home";
  delete document.body.dataset.mode;
  document.body.dataset.page = active ? "loading" : "auth";
  let home;
  const current = () => currentRoot === root && session === active;
  try {
    if (!active) {
      if (!["login", "register"].includes(page)) {
        page = "login";
        history.replaceState(null, "", "#login");
      }
      await renderAuth(root, page, id);
      return;
    }
    if (active.switching) await active.switching;
    if (!current()) return;
    const [modules, state] = await Promise.all([
      workspaceReady, request("/auth/workspaces", { token: active.token, signal: view.signal }),
    ]);
    if (!current()) return;
    if (!modules) throw new Error(msg("workspace.load_failed"));
    const [trade, { mountMobile, navigationIcon }, orders, supplier, monitor, notifications] = modules;
    const { user, options } = state;
    if (!options.length) return logout(msg("workspace.unavailable"));
    const preference = "aix.last." + user.id;
    const saved = active.restore && localStorage.getItem(preference);
    active.restore = false;
    const selected = options.find((item) => workspaceKey(item) === saved) || state.current || options[0];
    if (!state.current || workspaceKey(selected) !== workspaceKey(state.current)) {
      await applyWorkspace(active.token, selected);
      if (!current()) return;
    }
    const key = workspaceKey(selected);
    const { mode: role, role: actorRole, organization_id: organizationId, personal: isPersonal } = selected;
    home = homes[role];
    if (active.key !== key || !state.current) {
      active.marketSearch = null;
      active.modelAttempts = null;
      active.supplierView = null;
      if (active.key || !state.current) {
        notify(state.current ? "" : msg("workspace.role_changed"));
        page = "home";
      }
    }
    active.key = key;
    localStorage.setItem(preference, key);
    sessionStorage.setItem("aix.workspace", key);
    let links = navigation(role, page, id, navigationIcon);
    if (!links) {
      page = home;
      id = undefined;
      history.replaceState(null, "", `#${page}`);
      links = navigation(role, page, null, navigationIcon);
    }
    const api = async (path, options) => {
      if (!current()) throw new Error(msg("workspace.page_changed"));
      try {
        const signal = !options?.method || options.method === "GET" ? view.signal : undefined;
        const headers = { ...options?.headers, "X-AIX-Workspace": key };
        return await request(path, { signal, ...options, headers, token: active.token });
      } catch (error) {
        if (error.status === 401 && current()) logout(msg("workspace.sign_in_again"));
        else if (error.workspaceChanged && current()) render();
        throw error;
      }
    };
    const switchContext = (next) => {
      if (!current() || !next) return;
      notify();
      active.switching = applyWorkspace(active.token, next).finally(() => { active.switching = null; });
      history.replaceState(null, "", "#home");
      return render();
    };
    const organizationName = isPersonal ? role === "supplier" ? msg("workspace.personal_supplier") : msg("workspace.personal_buyer") : selected.name;
    const companies = options.filter((item) => item.organization_id && !item.personal);
    const hasCompanies = companies.length > 0;
    const supplierCompany = companies.find((item) => item.mode === "supplier");
    const buyerCompanies = companies.filter((item) => item.mode === "buyer");
    const purchaseBlocked = isPersonal && hasCompanies
      ? buyerCompanies.length ? msg("workspace.switch_buyer") : msg("workspace.request_access")
      : role !== "buyer" ? msg("workspace.denied") : "";
    const showNotice = (title, message, actionLabel, action) => {
      if (current()) showWorkNotice(root, title, message, actionLabel, action);
    };
    const showPurchaseIssue = (message = purchaseBlocked, title = msg("workspace.inquiry_failed")) => {
      if (message === purchaseBlocked && isPersonal && buyerCompanies.length) {
        const multiple = buyerCompanies.length > 1;
        showNotice(title, message, multiple ? msg("workspace.choose_company") : msg("workspace.switch_company"),
          () => multiple ? route("profile") : switchContext(buyerCompanies[0]));
      } else {
        showNotice(title, message, msg("workspace.back_market"), () => route("market"));
      }
    };
    if (page !== "market" && page !== "product") active.marketSearch = null;
    const ctx = {
      role, actorRole, organizationId, organizationName, isPersonal, hasCompanies,
      needsSupplierProfile: selected.needs_supplier_profile,
      openCompanySupply: supplierCompany ? () => switchContext(supplierCompany) : null,
      purchaseBlocked, showPurchaseIssue, showNotice,
      modelAttempts: active.modelAttempts ??= new Map(),
      marketSearch: active.marketSearch ??= {},
      supplierView: active.supplierView ??= {},
      current, viewSignal: view.signal,
      signOut() {
        if (!current()) return;
        logout(msg("workspace.signed_out"));
        const loginPage = currentRoot;
        request("/auth/logout", { method: "POST", token: active.token, keepalive: true }).catch((error) => {
          if (!session && currentRoot === loginPage && error.status !== 401) notify(msg("workspace.sign_out_pending"));
        });
      },
      passwordChanged() { if (session === active) logout(msg("workspace.password_changed")); },
      api, escape, bind, route: (next) => current() && route(next), refresh: () => current() && render(),
      notify: (message) => current() && notify(message),
      mobile: mobile && role !== "operator",
      mount: async (art, options = {}) => {
        if (links.tabs && !mobile) options = { ...options, title: links.title };
        if (role === "supplier" && !options.back && !["supply", "messages"].includes(page)) options = { ...options, back: "#supply", backLabel: msg("supplier.back") };
        let screen;
        if (!mobile || role === "operator" || ["market", "product"].includes(page)) {
          screen = await mount(root, links, art, navigationIcon, options);
        } else {
          const svg = await loadArt(art);
          for (const key of options.remove ?? []) svg.getElementById(key)?.remove();
          const panel = mountMobile(root, {
            ...links, title: options.title ?? links.title,
            back: options.back, backLabel: options.backLabel,
            backIcon: role === "supplier" ? supplierIcon("back") : undefined,
          });
          screen = { svg, panel, header: root.querySelector(".figma-header") };
        }
        if (links.tabs) markup(screen.panel, links.tabs, "beforeend");
        return screen;
      },
      mountMobile: (options) => mountMobile(root, { ...links, ...options }),
      scoped(path, parameters = {}) {
        const [base, query] = path.split("?");
        const params = new URLSearchParams(query);
        for (const [key, value] of Object.entries(parameters)) if (value != null) params.set(key, value);
        if (organizationId) params.set("organization_id", organizationId);
        return params.size ? `${base}?${params}` : base;
      },
      async submitInquiry(body) {
        if (purchaseBlocked) return showPurchaseIssue();
        try {
          const rfq = await api("/rfqs", { method: "POST", body });
          if (!current()) return;
          notify(msg("workspace.inquiry_sent"));
          return route(`rfqs/${encodeURIComponent(rfq.id)}`);
        } catch (error) {
          if (![403, 404, 409, 429, 503].includes(error.status)) throw error;
          showPurchaseIssue(errorText(error));
        }
      },
      upload(path, file, kind) {
        if (!(file instanceof File) || !file.size) throw new Error(msg("workspace.file_required"));
        if (file.size > 5 * 1024 * 1024) throw new Error(msg("error.file_size"));
        const url = kind ? `${path}${path.includes("?") ? "&" : "?"}kind=${encodeURIComponent(kind)}` : path;
        return api(url, { method: "POST", body: file, raw: true, headers: {
          "Content-Type": file.type || "application/octet-stream", "X-Filename": encodeURIComponent(file.name),
        } });
      },
      async download(path, filename) {
        const blob = await api(path, { download: true });
        if (!current()) return;
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = filename;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      },
    };
    if (page === "supply") await supplier.renderSupplier(ctx, id, target);
    else if (page === "orders") await orders.renderOrders(ctx, id);
    else if (page === "monitor") await monitor.renderMonitor(ctx, id);
    else if (page === "notifications") await notifications.renderNotifications(ctx, id);
    else if (page === "wallet") await orders.renderWallet(ctx);
    else if (page === "ops") await orders.renderOps(ctx);
    else if (page === "profile") await renderProfile(ctx, user, options, isPersonal ? null : selected, switchContext);
    else await trade.renderTrade(ctx, page, id);
  } catch (error) {
    if (!current()) return;
    if (error.status === 401) return logout(msg("workspace.sign_in_again"));
    if (!home && error.workspaceChanged) {
      notify(msg("workspace.expired"));
      history.replaceState(null, "", "#home");
      return render();
    }
    if (home && id && [403, 404].includes(error.status)) {
      history.replaceState(null, "", "#" + home);
      return render();
    }
    markup(root, `<section class="panel"><h1>${msg("workspace.page_error")}</h1><p role="alert">${escape(errorText(error))}</p>
      <div class="actions"><button class="secondary" type="button">${msg("workspace.retry")}</button>
        ${home && page !== home ? `<a class="primary" href="#${home}">${home === "market" ? msg("workspace.back_market") : msg("workspace.home")}</a>` : ""}
      </div></section>`);
    root.querySelector("button").addEventListener("click", render);
  }
}

// Some mobile keyboards resize only the visual viewport. Leave pinch zoom to the browser.
function fitFocusedField() {
  const viewport = window.visualViewport;
  if (viewport && Math.abs(viewport.scale - 1) > 0.01) return;
  if (viewport && viewport.height < window.innerHeight - 1) {
    document.body.style.setProperty("--visible-height", `${viewport.height}px`);
  } else {
    document.body.style.removeProperty("--visible-height");
  }
  const field = document.activeElement;
  if (field?.matches("input, textarea, select")) field.scrollIntoView({ block: "nearest" });
}
(window.visualViewport ?? window).addEventListener("resize", fitFocusedField);

window.addEventListener("pagehide", () => {
  currentView?.abort();
  currentRoot = null;
  content.replaceChildren();
  workspaceBar.replaceChildren(logo);
  notify();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
window.addEventListener("hashchange", () => {
  notify();
  render();
});
render();
