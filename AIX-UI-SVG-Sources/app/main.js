import { preferences, tab, storageLimited } from "./storage.js";
import { locale, setLanguage, languageButton, msg, errorText, markup, setLabel, setText, hasMessage } from "./i18n.js";
import { loadModule, withDeadline } from "./network.js";
import { renderRegions, selectedConditions } from "./regions.js";
import { supplierIcon, supplierNavigation } from "./supplier-ui.js";

// Only the navigation shell is required before submitting the login form.
const workspaceReady = loadModule(import("./navigation.js"));

async function pageRenderer(page) {
  switch (page) {
    case "market": return (await import("./market.js")).renderMarket;
    case "market/suppliers": return (await import("./market.js")).renderSuppliers;
    case "market/solutions": return (await import("./solutions.js")).renderSolutions;
    case "supply": return (await import("./supplier.js")).renderSupplier;
    case "orders": return (await import("./orders.js")).renderOrders;
    case "monitor": return (await import("./monitor.js")).renderMonitor;
    case "notifications": return (await import("./notifications.js")).renderNotifications;
    case "wallet": return (await import("./wallet.js")).renderWallet;
    case "ops": return (await import("./operations.js")).renderOps;
    default: {
      const { renderTrade } = await import("./trade.js");
      return (ctx, id) => renderTrade(ctx, page, id);
    }
  }
}

const content = document.querySelector("#content");
const notice = document.querySelector("#notice");
const escape = (text) => String(text ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const menus = {
  buyer: { market: msg("nav.market"), "market/suppliers": msg("store.vendors"), "market/solutions": msg("store.guides"),
    rfqs: msg("nav.purchase_rfqs"), orders: msg("nav.purchases"), wallet: msg("nav.purchase_billing") },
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
const initials = value => escape(Array.from(value.trim()).slice(0,2).join("").toUpperCase());
const buyerInitials = email => initials(email.split("@")[0]);
const workspaceKey = (item) => `${item.organization_id ?? ""}:${item.mode}`;
const workspaceBar = document.querySelector(".workspace");
const brand = workspaceBar.querySelector(".wordmark");
const logo = document.createElement("a");
logo.className = brand.className;
logo.append(...brand.cloneNode(true).childNodes);
const language = languageButton;
setLabel(workspaceBar, "aria-label", msg("workspace.label"));
setLabel(logo, "aria-label", msg("workspace.home_label"));

function navigation(role, page, id, navigationIcon, user, returnTo) {
  const reviewer = user.operator_duty === "finance";
  const menu = reviewer ? { ops: menus.operator.ops, orders: menus.operator.orders, wallet: menus.operator.wallet } : menus[role];
  const common = reviewer ? ["profile"] : role === "supplier" ? ["messages", "notifications", "profile"] : ["messages", "profile"];
  const views = role === "supplier" && supplierViews.find((group) => Object.hasOwn(group, page));
  let active = views ? Object.keys(views)[0] : page;
  if (role === "buyer" && page === "product") {
    const parent = returnTo?.split("/")[0] === "market" ? returnTo.split("/").slice(0, 2).join("/") : returnTo?.split("/")[0];
    active = Object.hasOwn(menu, parent) ? parent : "market";
  }
  if (!Object.hasOwn(menu, active) && !common.includes(page)) return null;
  const title = menu[active] ?? commonPages[page];
  logo.href = "#" + homes[role];
  const mobileSupplier = role === "supplier" && location.pathname === "/mobile/";
  if (mobileSupplier) {
    supplierNavigation(workspaceBar, logo, language, page, id);
  } else if (role === "buyer") {
    markup(workspaceBar, `<div class="workspace-links buyer-tools">
      <a href="#messages" aria-label="${msg("buyer.inbox")}" title="${msg("buyer.inbox")}"${page === "messages" ? ' aria-current="page"' : ""}>${navigationIcon("notifications")}</a>
      <a href="#profile" aria-label="${msg("nav.profile")}" title="${escape(user.email)}"${page === "profile" ? ' aria-current="page"' : ""}>
        <b class="buyer-avatar" aria-hidden="true">${buyerInitials(user.email)}</b>${msg("buyer.badge")}</a>
    </div>`, "beforeend");
    workspaceBar.append(language);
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
const savedToken = tab.getItem("aix.token");
let session = savedToken ? { token: savedToken, key: tab.getItem("aix.workspace") } : null;
let currentRoot;
let currentView;

// A response can arrive before a tap produces a click, or before the browser
// commits the clicked fragment. Keep the link alive until navigation or cancellation.
let linkPress;
function finishLink() {
  linkPress?.resume();
  linkPress = null;
}

function watchLink(event) {
  if (event.type === "keydown" && event.key !== "Enter") return;
  if (event.type === "pointerdown" && !event.isPrimary) return;
  finishLink();
  if (event.button > 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  const link = event.target.closest?.('a[href^="#"]');
  if (!link) return;
  const pending = { link };
  pending.done = new Promise(resolve => { pending.resume = resolve; });
  linkPress = pending;
}

for (const type of ["pointerdown", "keydown", "click"]) {
  window.addEventListener(type, watchLink, true);
}
window.addEventListener("pointerup", event => {
  if (linkPress && event.isPrimary && !linkPress.link.contains(event.target)) finishLink();
}, true);
window.addEventListener("click", event => {
  if (event.defaultPrevented || linkPress?.link.hash === location.hash) finishLink();
});
for (const type of ["pointercancel", "dragstart", "contextmenu", "blur"]) {
  window.addEventListener(type, finishLink);
}

function storageWarning() {
  return storageLimited ? `<p data-storage-warning role="status">${msg("account.storage_limited")}</p>` : "";
}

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
  let response, result;
  const read = async activeSignal => {
    response = await fetch(`/api/v1${path}`, {
      method, headers: requestHeaders, body: raw ? body : JSON.stringify(body), signal: activeSignal, keepalive,
    });
    const type = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
    if (response.ok) {
      if (stream) return response;
      if (download && ["text/csv", "application/pdf", "image/jpeg", "image/png"].includes(type)) return response.blob();
      if (response.status === 204 && (method === "POST" || method === "DELETE")) return null;
      if (download || type !== "application/json") throw new Error();
      return response.json();
    }
    if (type === "application/json") return response.json().catch(() => null);
  };
  const problem = message => {
    const id = response?.headers.get("X-Request-ID");
    return /^[a-f0-9-]{36}$/i.test(id) ? msg("error.tracked", {message, id}) : message;
  };
  try {
    // Streaming has its own cancellation and settlement protocol. Never retry a write.
    result = stream ? await read(signal) : await withDeadline(signal, method === "GET" && !download ? 30000 : 120000, read);
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error(problem(method === "GET" ? msg("error.offline") : msg("error.submission_unknown")));
  }
  if (!response.ok) {
    let code = response.headers.get("X-AIX-Error-Code");
    if (!code?.startsWith("error.") || !hasMessage(code)) {
      code = response.status === 401 ? "error.unauthorized" : response.status === 403 ? "error.forbidden" :
        response.status === 409 ? "error.conflict" :
        method !== "GET" && response.status >= 500 ? "error.submission_unknown" : "error.request";
    }
    if (code === "error.attachment_scan" && path.endsWith("/cover")) code = "error.cover_scan";
    if (code === "error.validation" && result?.detail?.[0]?.loc?.at(-1) === "invitation_code") code = "error.invitation_format";
    const label = msg(code, { status: response.status });
    const message = response.status >= 500 ? problem(label) : label;
    const workspaceChanged = code === "error.workspace_changed";
    throw Object.assign(new Error(message), { status: response.status, code, workspaceChanged, usageId: response.headers.get("X-AIX-Usage-ID") });
  }
  if (path === "/auth/workspaces" && result?.user) result.user.release = response.headers.get("X-AIX-Release");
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
    form.setAttribute("aria-busy", "true");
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
      form.removeAttribute("aria-busy");
      controls.forEach((control) => { control.disabled = false; });
    }
  });
}

function mount(root, navigation, navigationIcon, { title, back, backLabel = msg("common.back") }) {
  const board = document.createElement("div");
  board.className = "board";
  const scroll = document.createElement("div");
  scroll.className = "board-scroll";
  const header = document.createElement("header");
  header.className = "board-header";
  const heading = document.createElement("h1");
  heading.className = "wide-title";
  setText(heading, title || navigation.title);
  header.append(heading);
  if (back) {
    const link = document.createElement("a");
    link.href = back;
    link.className = "board-back";
    setLabel(link, "aria-label", backLabel);
    link.innerHTML = navigationIcon("back");
    header.append(link);
  }
  const panel = document.createElement("section");
  panel.className = "board-body";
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
  return { panel, header };
}

async function renderAuth(root, page, intent, stillCurrent) {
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
    ${storageWarning()}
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
    if (!await stillCurrent()) return;
    if (!workspace) {
      showWorkNotice(root, msg("auth.load_error"), msg("auth.check_connection"), msg("common.refresh_page"), () => location.reload());
      return;
    }
    if (createsAccount) await request("/auth/register", {
      method: "POST", body: { ...body, intent, invitation_code: code },
    });
    if (!await stillCurrent()) return;
    const { access_token: token } = await request("/auth/login", { method: "POST", body });
    try {
      if (!await stillCurrent()) return;
      if (acceptsInvite) await request("/organization-invitations/accept", {
        method: "POST", token, body: { invitation_code: code },
      });
      if (!await stillCurrent()) return;
      tab.setItem("aix.token", token);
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
  tab.removeItem("aix.token");
  tab.removeItem("aix.workspace");
  tab.removeItem("aix.productScope");
  notify(message);
  history.replaceState(null, "", "#login");
  return render();
}

async function renderProfile(ctx, user, options, organization, switchContext) {
  const canApply = ctx.actorRole === "OWNER" && !(ctx.isPersonal && ctx.hasCompanies) &&
    !options.some((option) => option.organization_id === ctx.organizationId && option.mode === "supplier");
  const canPurchase = ctx.isPersonal && !ctx.hasCompanies && ctx.role === "supplier" &&
    !options.some((option) => option.mode === "buyer");
  const supplier = ctx.role === "supplier";
  const buyer = ctx.role === "buyer";
  const trading = supplier || buyer;
  const singleWorkspace = trading && ctx.mobile && options.length === 1;
  const { panel } = await ctx.mount({ title: msg("nav.profile"),
    ...(buyer ? { back: "#market", backLabel: msg("workspace.back_market") } : {}) });
  const password = `<details><summary>${trading ? supplierIcon("security") : ""}${buyer ? msg("buyerprofile.security") : msg("account.change_password")}</summary><form data-password-change>
        ${buyer ? `<strong>${msg("account.change_password")}</strong>` : ""}
        <label>${msg("account.current_password")}<input type="password" name="current_password" autocomplete="current-password" required></label>
        <label>${msg("account.new_password")}<input type="password" name="new_password" minlength="12" maxlength="128" autocomplete="new-password" required></label>
        <button type="submit" class="primary">${msg("account.save_password")}</button>
      </form></details>`;
  const company = organization ? `<strong>${escape(organization.name)}</strong>
        <p class="muted">${msg("account.registration", { country: organization.registration_country || msg("account.missing"), role: organization.role === "OWNER" ? msg("account.owner") : modeLabels[ctx.role] })}</p>`
        : `<p class="muted">${ctx.hasCompanies ? msg("account.company_hint") : msg("account.no_company")}</p>`;
  const invite = organization?.role === "OWNER" ? `<details><summary>${trading ? ctx.navigationIcon("team") + msg("profile.team") : msg("account.invite")}</summary><form data-team="invite">
        <label>${msg("account.invitee")}<input name="email" type="email" maxlength="254" required></label>
        <label>${msg("account.role")}<select name="role"><option value="BUYER">${msg("role.buyer")}</option><option value="SUPPLIER">${msg("account.supply")}</option><option value="FINANCE">${msg("role.finance")}</option></select></label>
        <button type="submit" class="primary">${msg("account.generate_invite")}</button></form>
        <p data-invitation role="status" class="notice" hidden></p></details>` : "";
  markup(panel, `<div class="profile-page${trading ? ` workspace-profile ${ctx.role}-profile` : ""}">
    <section class="panel profile-section">
      ${trading && ctx.mobile ? `<div class="profile-cover"><small>${singleWorkspace ? msg("account.workspace") + " · " : ""}${modeLabels[ctx.role]}</small></div>` : ""}
      <div class="profile-account">
        ${trading ? `<span class="profile-monogram" aria-hidden="true">${ctx.isPersonal ? buyerInitials(user.email) : initials(ctx.organizationName)}</span>` : ""}
        <div><h2>${trading ? escape(ctx.organizationName) : msg("account.account")}</h2><p class="profile-email">${escape(user.email)}</p>
        ${user.is_operator ? `<p class="muted">${user.operator_duty === "finance" ? msg("staff.finance") :
            user.operator_duty === "operations" ? msg("staff.operations") : msg("account.operator")}</p>` : ""}</div>
        ${trading && ctx.mobile ? `<div class="profile-actions">
          <a class="secondary" href="#messages" aria-label="${msg("nav.messages")}">${supplierIcon("messages")}</a>
          <a class="secondary" href="#orders">${msg("nav.orders")}</a></div>` : ""}
        <button type="button" class="secondary" data-logout>${msg("account.sign_out")}</button></div>
      ${storageWarning()}
      <label class="language-setting">${msg("account.language")}
        <select data-language><option value="zh-CN" lang="zh-CN">简体中文</option><option value="en" lang="en">English</option></select>
      </label>
      ${trading ? "" : password}
    </section>
    ${ctx.organizationId && !singleWorkspace ? `<section class="panel profile-section"><h2>${msg("account.workspace")}</h2>
      ${options.length > 1 ? `<div class="profile-controls"><label>${msg("account.switch")}<select data-workspace>
        ${options.map((option) => `<option value="${escape(workspaceKey(option))}"${option.organization_id === ctx.organizationId && option.mode === ctx.role ? " selected" : ""}>${escape(option.personal ? ctx.hasCompanies ? msg("account.personal_history") : msg("account.personal") : option.name)} · ${modeLabels[option.mode]}</option>`).join("")}
      </select></label></div>` : `<p>${trading ? modeLabels[ctx.role] : escape(ctx.organizationName) + (ctx.isPersonal ? "" : " · " + modeLabels[ctx.role])}</p>`}
    </section>` : ""}
    ${buyer ? `<section class="panel profile-menu" data-buyer-menu>
      <details><summary>${supplierIcon("personal")}${msg("buyerprofile.info")}</summary>
        <div data-account-info><p>${escape(user.email)} · ${modeLabels.buyer}</p>${company}</div></details>
      <a href="#profile/regions" data-preferences title="${msg("region.title")}">${supplierIcon("sort")}${msg("buyerprofile.pref")}</a>
      <a href="#wallet">${supplierIcon("payment")}${msg("buyerprofile.wallet")}</a>
      <details data-notice-settings><summary>${supplierIcon("bell")}${msg("buyerprofile.notifications")}</summary>
        <label>${msg("buyerprofile.default")}<select data-inbox-default>
          <option value="ALL">${msg("rfq.all")}</option><option value="SUPPLIERS">${msg("inbox.suppliers")}</option>
          <option value="ORDERS">${msg("nav.orders")}</option><option value="SYSTEM">${msg("notification.system")}</option>
        </select></label><p class="muted">${msg("buyerprofile.notice")}</p></details>
      ${password}
      <details data-help><summary>${supplierIcon("messages")}${msg("buyerprofile.help")}</summary>
        ${user.release ? `<p data-release>${msg("check.release", {label:user.release})}</p>` : ""}
        <p>${msg("buyerprofile.help_contact")}</p><p>${msg("buyerprofile.help_pay")}</p><p>${msg("buyerprofile.help_rules")}</p>
        <a href="#profile/regions" data-help-regions>${msg("region.next")}</a>
      </details>
    </section>` : ""}
    ${supplier ? `<section class="panel profile-menu">
      ${organization ? `<details><summary>${supplierIcon("company")}${msg("profile.company")}</summary>
        <div>${company}</div></details>` : ""}
      <a href="#supply/products">${supplierIcon("catalog")}${msg("profile.products")}</a>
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
    ${user.operator_duty === "finance" ? "" : user.is_operator ? `<section class="panel profile-section"><h2>${msg("account.organizations")}</h2><details><summary>${msg("account.create_organization")}</summary><form data-create-organization>
      <label>${msg("account.company_name")}<input name="name" maxlength="120" required></label>
      <label>${msg("account.country")}<input name="registration_country" placeholder="${msg("account.country_hint")}" pattern="[A-Za-z]{2}" maxlength="2"></label>
      <label>${msg("account.owner_email")}<input name="owner_email" type="email" maxlength="254" required></label>
      <button type="submit" class="primary">${msg("account.create_organization")}</button>
    </form></details></section>` : buyer ? (invite ? `<section class="panel profile-section">${invite}</section>` : "") :
        supplier ? "" : `<section class="panel profile-section"><h2>${msg("account.my_organization")}</h2>
      ${company}
      ${invite}
    </section>`}</div>`);
  panel.querySelector(".profile-cover")?.prepend(logo);
  for (const link of panel.querySelectorAll("[data-preferences], [data-help-regions]")) {
    link.addEventListener("click", () => { ctx.marketSearch.regionReturn = "profile"; });
  }
  const inbox = panel.querySelector("[data-inbox-default]");
  if (inbox) {
    inbox.value = ctx.inboxDefault;
    inbox.onchange = () => {
      preferences.setItem(ctx.inboxKey,inbox.value);
      ctx.supplierView.inbox = inbox.value;
    };
  }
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
  finishLink();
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
  // Keep existing links while treating each buyer destination as its own page.
  if (page === "market" && Object.hasOwn(menus.buyer, "market/" + id)) {
    page = "market/" + id;
    id = target;
  }
  workspaceBar.replaceChildren(logo);
  logo.href = "#home";
  delete document.body.dataset.mode;
  document.body.dataset.page = active ? "loading" : "auth";
  let home, productBack, loadingPanel;
  // Native links update the address before hashchange replaces the view.
  const current = () => currentRoot === root && session === active && location.hash.slice(1) === fragment;
  async function stillCurrent() {
    while (linkPress) await linkPress.done;
    return current();
  }
  function updateFragment(hash, replace = false) {
    if (!current()) return;
    if (replace) history.replaceState(null, "", hash);
    else history.pushState(null, "", hash);
    fragment = location.hash.slice(1);
  }
  try {
    if (!active) {
      if (!["login", "register"].includes(page)) {
        page = "login";
        updateFragment("#login", true);
      }
      await renderAuth(root, page, id, stillCurrent);
      return;
    }
    if (active.switching) await active.switching;
    if (!current()) return;
    const [shell, state] = await Promise.all([
      workspaceReady, request("/auth/workspaces", { token: active.token, signal: view.signal }),
    ]);
    if (!current()) return;
    if (!shell) {
      workspaceBar.replaceChildren(brand);
      throw new Error(msg("workspace.load_failed"));
    }
    const { mountMobile, navigationIcon } = shell;
    const { user, options } = state;
    if (!options.length) return logout(msg("workspace.unavailable"));
    const preference = "aix.last." + user.id;
    const saved = active.restore && preferences.getItem(preference);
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
      tab.removeItem("aix.productScope");
      active.modelAttempts = null;
      active.supplierView = null;
      active.opsState = null;
      if (active.key || !state.current) {
        notify(state.current ? "" : msg("workspace.role_changed"));
        page = "home";
      }
    }
    active.key = key;
    preferences.setItem(preference, key);
    tab.setItem("aix.workspace", key);
    if (role === "buyer" && page === "product" && id) {
      let scope = tab.getItem("aix.productScope");
      if (!scope) {
        scope = crypto.getRandomValues(new Uint32Array(4)).join("-");
        tab.setItem("aix.productScope", scope);
      }
      productBack = shell.productNavigation(active.marketSearch ??= {}, id, scope);
    }
    let links = navigation(role, page, id, navigationIcon, user, active.marketSearch?.returnTo);
    if (!links) {
      page = home;
      id = undefined;
      updateFragment(`#${page}`, true);
      links = navigation(role, page, null, navigationIcon, user);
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
      if (productBack?.back.startsWith("#orders/")) {
        return showNotice(msg("renewal.unavailable"), message, msg("renewal.back"), () => route(productBack.back.slice(1)));
      }
      if (message === purchaseBlocked && isPersonal && buyerCompanies.length) {
        const multiple = buyerCompanies.length > 1;
        showNotice(title, message, multiple ? msg("workspace.choose_company") : msg("workspace.switch_company"),
          () => multiple ? route("profile") : switchContext(buyerCompanies[0]));
      } else {
        showNotice(title, message, msg("workspace.back_market"), () => route("market"));
      }
    };
    const inboxKey = "aix.inbox." + user.id + "." + key;
    const savedInbox = role === "buyer" && preferences.getItem(inboxKey);
    const store = page === "market" || page.startsWith("market/");
    let menuScreen;
    const ctx = {
      role, actorRole, organizationId, organizationName, isPersonal, hasCompanies,
      userId: user.id, duty: user.operator_duty, opsState: active.opsState ??= {},
      inboxKey, inboxDefault:["SUPPLIERS","ORDERS","SYSTEM"].includes(savedInbox) ? savedInbox : "ALL",
      needsSupplierProfile: selected.needs_supplier_profile,
      openCompanySupply: supplierCompany ? () => switchContext(supplierCompany) : null,
      purchaseBlocked, showPurchaseIssue, showNotice, productBack,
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
      api, escape, bind, navigationIcon, updateFragment,
      route: async next => await stillCurrent() && route(next),
      refresh: async () => await stillCurrent() && render(),
      notify: (message) => current() && notify(message),
      mobile: mobile && role !== "operator",
      mount: (options = {}) => {
        if (menuScreen) return menuScreen;
        if (links.tabs) options = { ...options, title: links.title };
        if (role === "supplier" && !options.back && !["supply", "messages"].includes(page)) options = { ...options, back: "#supply", backLabel: msg("supplier.back") };
        let screen;
        if (!mobile || role === "operator" || store || page === "product") {
          screen = mount(root, links, navigationIcon, options);
        } else {
          const panel = mountMobile(root, {
            ...links, title: options.title ?? links.title,
            back: options.back, backLabel: options.backLabel,
          });
          screen = { panel, header: root.querySelector(".figma-header") };
        }
        if (links.tabs) markup(screen.panel, links.tabs, "beforeend");
        if (options.loading) {
          screen.panel.setAttribute("aria-busy", "true");
          markup(screen.panel, `<p class="loading" role="status" data-page-loading>${msg("common.loading")}</p>`, "beforeend");
          loadingPanel = screen.panel;
        }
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
          const required = selectedConditions(ctx, body.product_id).required_deployment_country;
          if (required) body.required_deployment_country = required;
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
    if (page === "profile") {
      if (role === "buyer" && id === "regions") await renderRegions(ctx);
      else await renderProfile(ctx, user, options, isPersonal ? null : selected, switchContext);
      return;
    }
    // Keep all six links usable while a buyer page is being downloaded.
    if (role === "buyer" && Object.hasOwn(menus.buyer, page) && (store || !id)) {
      menuScreen = ctx.mount(page === "orders" ? {title: msg("buyerorder.title")} : {});
      markup(menuScreen.panel, `<p class="loading" role="status">${msg("common.loading")}</p>`);
    }
    const renderPage = await loadModule(pageRenderer(page));
    if (!current()) return;
    if (!renderPage) return shell.pageUnavailable(ctx.mount().panel);
    menuScreen?.panel.replaceChildren();
    await renderPage(ctx, id, target);
  } catch (error) {
    if (!current()) return;
    if (error.status === 401) return logout(msg("workspace.sign_in_again"));
    if (!home && error.workspaceChanged) {
      notify(msg("workspace.expired"));
      history.replaceState(null, "", "#home");
      return render();
    }
    if (home && id && [403, 404].includes(error.status)) {
      notify(msg("workspace.detail_unavailable"));
      history.replaceState(null, "", "#" + home);
      return render();
    }
    const back = productBack ?? {back: "#" + home, backLabel: home === "market" ? msg("workspace.back_market") : msg("workspace.home")};
    markup(root, `<section class="panel"><h1>${msg("workspace.page_error")}</h1><p role="alert">${escape(errorText(error))}</p>
      <div class="actions"><button class="secondary" type="button">${msg("workspace.retry")}</button>
        ${home && page !== home ? `<a class="primary" href="${escape(back.back)}">${back.backLabel}</a>` : ""}
      </div></section>`);
    root.querySelector("button").addEventListener("click", async () => {
      // A rejected ES module is cached until the document is reloaded.
      const shell = await workspaceReady;
      if (current()) shell ? render() : location.reload();
    });
  } finally {
    if (loadingPanel) {
      loadingPanel.querySelector("[data-page-loading]")?.remove();
      loadingPanel.removeAttribute("aria-busy");
    }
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
  finishLink();
  currentView?.abort();
  currentRoot = null;
  content.replaceChildren();
  workspaceBar.replaceChildren(logo);
  notify();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
// Clicking a matching fragment does not fire hashchange. Keep drafts and avoid replaying requests.
document.addEventListener("click", event => {
  if (!document.body.dataset.mode || event.defaultPrevented || event.button !== 0 ||
      event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest(".board-nav a, .figma-nav a, .workspace a");
  if (!link) return;
  if (document.body.dataset.mode === "buyer") delete session?.marketSearch?.productReturn;
  if (link.hash !== location.hash) return;
  event.preventDefault();
  const scroll = content.querySelector(".board-scroll, .figma-body");
  if (scroll) scroll.scrollTop = 0;
});

window.addEventListener("hashchange", () => {
  notify();
  render();
});
render();
