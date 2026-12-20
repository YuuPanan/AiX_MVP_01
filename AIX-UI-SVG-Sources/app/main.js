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
const navLabels = {
  market: "市场", supply: "供给", rfqs: "询价", orders: "订单", messages: "沟通",
  wallet: "账单", profile: "个人", ops: "待办", monitor: "监控", notifications: "通知",
};
const supplierTabs = ["supply", "market", "orders", "monitor", "messages", "notifications", "profile"];
const navPages = {
  buyer: ["market", "rfqs", "orders", "messages", "wallet", "profile"],
  supplier: [...supplierTabs, "rfqs", "wallet"],
  finance: ["orders", "wallet", "messages", "market", "profile"],
  operator: ["ops", "market", "supply", "rfqs", "orders", "messages", "wallet", "profile"],
  member: ["market", "profile"],
};
const roleModes = { BUYER: "buyer", SUPPLIER: "supplier", FINANCE: "finance" };
const modeLabels = { buyer: "采购", supplier: "供应", finance: "财务", member: "成员" };
const requestErrors = new Map([
  ["Invalid login credentials", "邮箱或密码不正确，请核对后重试。"],
  ["Invalid current password", "当前密码不正确。"],
  ["New password must differ from the current password", "新密码不能与当前密码相同。"],
  ["Receiving account credit must match the receipt channel, reference, amount and currency",
    "到账渠道、流水号、金额或币种与买方回单不一致，请核对后重试。"],
  ["Receiving account credit time must be between order creation and now",
    "入账时间须在订单生成之后，且不能晚于当前时间。"],
  ["Receiving account credit details and proof are required", "请填写收款方实际到账信息并上传独立到账凭证。"],
  ["Attach independent proof from the receiving account", "请上传收款方的独立到账凭证。"],
  ["Payment must match the order amount and currency", "付款金额和币种须与订单一致。"],
  ["Payment reference already linked to another order", "该渠道和流水号已用于其他订单，请核对后重试。"],
  ["Order already has a pending payment receipt", "订单已有待核验回单，请刷新后查看。"],
  ["Payment receipt was already reviewed", "该回单已处理，请刷新后查看核验结果。"],
  ["External refund must match the approved amount and order currency", "实际退款金额和币种须与原审批及订单一致。"],
  ["Only an approved refund can be confirmed", "请先完成该退款审批，再核验外部实退。"],
  ["Upload a refund attachment before confirming external payment", "请上传本订单的已实退凭证。"],
  ["Refund reference already linked to another refund", "该外部退款流水号已用于其他实退记录，请核对。"],
  ["Reconcile unresolved Token calls before refunding the order", "请先核对本订单的未决模型用量，再办理退款。"],
  ["An approved refund is awaiting external confirmation", "退款已批准，请先核验外部实退，再继续交付操作。"],
  ["GPU disposition proof must differ from the opening proof", "容量处置凭证须与原开通凭证不同。"],
  ["Upload a GPU disposition attachment before closing this review", "请上传本订单的 GPU 容量处置凭证。"],
  ["Refund is not awaiting GPU capacity review", "该退款当前无需容量复核，请刷新查看处理结果。"],
  ["Upload a dispute attachment before submitting evidence", "请上传本订单的争议凭证。"],
  ["Product not available", "商品当前不可交易，请返回市场刷新目录。"],
  ["Compute schedule must start in the future", "请选择晚于当前时间的算力开始时间。"],
  ["Quote expiration must be in the future", "报价有效期须晚于当前时间。"],
  ["Quote total is outside supported currency precision", "报价总额超出范围，请检查数量和单价。"],
  ["Quantity and requirements are needed without a Compute schedule", "请填写采购数量和具体要求。"],
  ["Buyer and supplier must be different organizations", "当前采购主体不能采购自己的商品。请选择其他供应商的商品。"],
  ["New personal transactions require an unaffiliated account", "当前账号已加入企业，请切换至具备相应权限的企业办理新业务。"],
  ["Use a public supplier name without your account email", "供应商名称会公开显示，请使用不包含账号邮箱的名称。"],
  ["Historical product specifications no longer match", "商品规格已变更，请按当前规格重新询价。"],
  ["No verified capacity for the scheduled window", "该时段没有足够的已核验算力，请选择其他开始时间。"],
  ["Supplier authorization must cover the entire scheduled window", "供应商授权未覆盖整个服务时段，请选择其他开始时间。"],
  ["Compute renewal requires a new start time", "请选择续单的开始时间。"],
  ["Historical order has no reusable Compute schedule", "此历史算力订单没有可复用的时长，请重新选择算力规格和时间窗。"],
  ["The requested Compute schedule has already started", "续单时段已开始，请选择新的开始时间。"],
  ["Pilot intake is paused", "试点接单已暂停，请稍后重试。"],
  ["Quote cannot be accepted because product authorization is no longer valid", "商品已暂停或授权发生变化，这份报价无法接受。"],
  ["A different quote was accepted", "该询价已有其他报价成交，请刷新后查看订单。"],
  ["Quote is no longer available", "这份报价已不可接受，请刷新报价。"],
  ["Product changed after the quote was issued", "商品版本已变更，请联系供应商重新报价。"],
  ["Order authorization requires operations review", "商品授权待运营复核，当前无法继续履约。"],
  ["Request already recorded. See the order usage records.", "该请求已记录，请查看订单用量。"],
  ["Previous request is still pending or requires reconciliation", "本订单上一条模型请求仍在执行或待运营复核，请查看订单用量。"],
  ["Messages exceed the pilot input limit", "消息总长度超出试点限制。"],
  ["Order does not match this image API", "此订单未绑定当前图片模型。请返回订单查看已购模型。"],
  ["No pilot image provider configured for this product", "该图片商品暂未配置生成服务，请联系运营。"],
  ["Order usage limit reached", "订单的可用模型用量已用完。"],
  ["Provider timed out. Reconciliation required.", "上游模型响应超时，已进入运营复核，请查看订单用量。"],
  ["Provider response could not be verified. Reconciliation required.", "上游模型响应无法核验，已进入运营复核，请查看订单用量。"],
  ["Account already exists", "该邮箱已注册。可使用已有账号接受邀请。"],
  ["Invitation not found or expired", "邀请码无效或已过期，请核对邀请码和受邀邮箱。"],
  ["Account is already a member", "该账号已加入此企业。"],
  ["Owner account not found", "找不到负责人账号，请确认该邮箱已注册。"],
  ["Organization role is not permitted", "当前企业角色没有此操作权限。"],
  ["Organization not found", "无法访问该企业，请核对当前企业和成员权限。"],
  ["Order not found", "无法访问该订单，请核对当前企业和成员权限。"],
  ["Attachment not found", "无法访问该附件，请核对当前企业和成员权限。"],
  ["Attachment exceeds 5 MiB", "附件超过 5 MiB，请选择较小的文件。"],
  ["Only PDF, PNG and JPEG attachments are supported", "请选择 PDF、PNG 或 JPEG 文件。"],
  ["Filename extension does not match the attachment type", "文件扩展名与附件格式不一致，请重新选择。"],
  ["File signature does not match the attachment type", "文件内容与附件格式不一致，请重新选择。"],
  ["Only JPEG and PNG covers are supported", "商品图片仅支持 JPG 或 PNG。"],
  ["Cover dimensions exceed the limit", "图片不能超过 1,600 万像素，单边不能超过 8,192 像素。"],
  ["Only single-frame covers are supported", "请选择静态图片。"],
  ["Invalid or damaged cover image", "图片损坏或格式不符，请重新选择。"],
]);
let session = null;
let currentRoot;
let currentView;

function notify(message = "") {
  notice.textContent = message;
  notice.hidden = !message;
}

function showWorkNotice(root, title, message, actionLabel, action) {
  const dialog = document.createElement("dialog");
  dialog.className = "panel rfq-query";
  dialog.setAttribute("aria-labelledby", "work-notice-title");
  dialog.innerHTML = `<h2 id="work-notice-title"></h2><p></p><div class="actions rfq-query-actions">
    <button class="secondary" type="button" data-close>关闭</button>
    <button class="primary" type="button" data-action></button>
  </div>`;
  dialog.querySelector("h2").textContent = title;
  dialog.querySelector("p").textContent = message;
  const next = dialog.querySelector("[data-action]");
  next.textContent = actionLabel;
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
    throw new Error(method === "GET" ? "暂时无法连接服务，请检查网络后重试。" :
      "网络连接中断，提交结果尚未确认。请先核对记录，避免重复提交。");
  }
  if (response.ok && stream) return response;
  if (response.ok && download) return response.blob();
  if (response.status === 204) return null;
  const result = response.headers.get("content-type")?.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    const detail = result?.detail;
    let message = Array.isArray(detail)
      ? detail.map((issue) => `${issue.loc.at(-1)}：${issue.msg}`).join("，")
      : detail || `请求失败（${response.status}）`;
    if (/^Attachment scan/.test(message) && response.status === 503) message = "安全扫描暂不可用，附件未归档。";
    if (message === "Attachment failed the security scan") {
      message = path.endsWith("/cover") ? "图片未通过安全扫描，请重新选择。" : "附件未通过安全扫描。";
    }
    message = requestErrors.get(message) ?? message;
    throw Object.assign(new Error(message), { status: response.status, usageId: response.headers.get("X-AIX-Usage-ID") });
  }
  return result;
}

function bind(form, action) {
  const error = document.createElement("p");
  error.className = "form-error";
  error.setAttribute("role", "alert");
  error.hidden = true;
  form.append(error);
  if (form.dataset.auth) {
    // WebKit's validation bubble can cover the invitation toggle on narrow screens.
    form.addEventListener("invalid", (event) => {
      event.preventDefault();
      const field = event.target;
      if (field !== form.querySelector("input:invalid")) return;
      error.textContent = {
        email: "请输入有效的邮箱地址。",
        password: "请输入 12 至 128 个字符的密码。",
        invitation_code: "请输入邀请码。",
      }[field.name] ?? field.validationMessage;
      (field.closest(".auth-password") ?? field.closest("label")).after(error);
      error.hidden = false;
      field.focus();
      field.scrollIntoView({ block: "center" });
    }, true);
    form.addEventListener("input", (event) => {
      if (!event.target.name || !error.nextElementSibling) return;
      error.hidden = true;
      form.append(error);
    });
  }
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
      error.textContent = failure.message;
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
  if (!response.ok) throw new Error("无法读取源画板。");
  const svg = new DOMParser().parseFromString(await response.text(), "image/svg+xml").documentElement;
  if (svg.namespaceURI !== svgNamespace || svg.localName !== "svg" || svg.getAttribute("viewBox") !== "0 0 390 844") {
    throw new Error("当前画板尺寸无效。");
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
    if (!template) throw new Error("当前账户画板无效。");
    for (const part of [...template.children]) {
      if (part.localName !== "text" || part.textContent !== "Profile") part.remove();
    }
    svg.getElementById("Bottom Navigation")?.remove();
  }
  return document.importNode(svg, true);
}

async function mount(root, role, page, artwork, navigationIcon, {
  title, top = 120, crop = artwork.startsWith("prototype_screens/prototype_supplier_") ? 62 : 40,
  remove = [], back, backLabel = "返回",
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
  heading.textContent = title || navLabels[page];
  header.append(heading);
  if (back) {
    const link = document.createElement("a");
    link.href = back;
    link.className = "board-back";
    link.setAttribute("aria-label", backLabel);
    link.innerHTML = '<img src="/mobile/assets/back.svg" width="22" height="22" alt="">';
    header.append(link);
  }
  const panel = document.createElement("section");
  panel.className = "board-body";
  if (title) panel.innerHTML = `<h1 class="sr-only">${escape(title)}</h1>`;
  scroll.append(header, panel);
  board.append(scroll);
  if (role) {
    const nav = document.createElement("nav");
    nav.className = "board-nav";
    nav.setAttribute("aria-label", "主导航");
    const tabs = role === "supplier" ? supplierTabs : navPages[role];
    const current = page === "product" ? "market" : tabs.includes(page) ? page : "supply";
    nav.innerHTML = tabs.map((tab) => {
      const selected = tab === current;
      return `<a href="#${tab}"${selected ? ' aria-current="page"' : ""}>${navigationIcon(tab)}${navLabels[tab]}</a>`;
    }).join("");
    board.append(nav);
  }
  root.replaceChildren(board);
  return { svg, panel, header };
}

function renameProfile(svg, title) {
  const label = svg.querySelector("text");
  if (label?.textContent === "Profile") label.textContent = title;
}

async function renderAuth(root, page) {
  const register = page === "register";
  const title = register ? "创建账号" : "登录 AIX";
  document.title = `${title} · 算力与模型采购`;
  root.innerHTML = `<div class="board"><div class="board-scroll auth-layout">
    <aside class="auth-cover">
      <div class="wordmark">AI<span>X</span></div>
      <div><strong>算力与模型采购平台</strong>
        <p>筛选 GPU 算力与模型 API，跟进报价、合同和交付。</p></div>
    </aside>
    <section class="board-body auth-page"></section></div></div>`;
  const panel = root.querySelector(".auth-page");
  const credentials = (autocomplete) => `
    <label>邮箱<input name="email" type="email" maxlength="254" autocomplete="username" placeholder="请输入邮箱地址" required></label>
    <div class="auth-password"><label>密码<input name="password" type="password" minlength="12" maxlength="128" autocomplete="${autocomplete}" placeholder="${autocomplete === "new-password" ? "请设置 12 至 128 个字符" : "请输入密码"}" required></label>
      <label class="auth-reveal" title="切换明文显示"><input type="checkbox" aria-label="显示明文" autocomplete="off">
        <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round">
          <path d="M2 12Q12-3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/><path d="M4 4l16 16"/></svg>
      </label></div>`;
  const invitationField = (required) => `<label>邀请码${required ? "" : "（选填）"}
    <input name="invitation_code" maxlength="64" autocomplete="off"${required ? " required" : ""}></label>`;
  panel.innerHTML = `<div class="auth-form"><h1>${title}</h1>
    <p class="muted">${register ? "个人可直接注册采购。加入企业请填写受邀邮箱和邀请码。" : "使用账号邮箱登录，进入采购市场。"}</p>
    <form data-auth="${page}">
      ${credentials(register ? "new-password" : "current-password")}
      ${register ? invitationField(false) : ""}
      <button type="submit" class="primary">${register ? "注册并登录" : "登录"}</button>
    </form>
    ${register ? `<details><summary>使用已有账号接受邀请</summary>
      <form data-auth="accept-invitation">
        ${credentials("current-password")}
        ${invitationField(true)}
        <button type="submit" class="primary">登录并接受邀请</button>
      </form></details>` : ""}
    <p class="auth-switch">${register ? "" : "还没有账号？"}<a href="#${register ? "login" : "register"}">${register ? "已有账号，去登录" : "创建账号"}</a></p></div>`;
  for (const toggle of panel.querySelectorAll(".auth-reveal input")) {
    toggle.addEventListener("change", () => {
      toggle.form.elements.password.type = toggle.checked ? "text" : "password";
    });
  }
  for (const form of panel.querySelectorAll("[data-auth]")) bind(form, async ({email, password, invitation_code}) => {
    const createsAccount = form.dataset.auth === "register";
    const body = {email: email.trim(), password};
    const code = invitation_code?.trim();
    if (form.dataset.auth === "accept-invitation" && !code) throw new Error("请输入邀请码。");
    const submit = form.querySelector('button[type="submit"]');
    const label = submit.textContent;
    submit.textContent = "加载工作台…";
    const workspace = await workspaceReady;
    submit.textContent = label;
    if (currentRoot !== root) return;
    if (!workspace) {
      showWorkNotice(root, "工作台加载失败", "请检查网络后刷新页面。账号信息尚未提交。", "刷新页面", () => location.reload());
      return;
    }
    if (createsAccount) await request("/auth/register", { method: "POST", body });
    if (currentRoot !== root) return;
    const { access_token: token } = await request("/auth/login", { method: "POST", body });
    try {
      if (currentRoot !== root) return;
      const joined = code && await request("/organization-invitations/accept", {
        method: "POST", token, body: { invitation_code: code },
      });
      if (currentRoot !== root) return;
      session = { token, workspace, organizationId: joined?.organization_id, modelAttempts: new Map() };
    } catch (error) {
      if (createsAccount) throw new Error(`${error.message}账号已创建，可使用已有账号重新接受邀请。`);
      throw error;
    } finally {
      if (session?.token !== token) await request("/auth/logout", { method: "POST", token }).catch(() => {});
    }
    notify(code ? "已加入企业。可在「个人」切换当前身份。" : "");
    history.replaceState(null, "", "#market");
    await render();
  });
}

function logout(message) {
  session = null;
  notify(message);
  history.replaceState(null, "", "#login");
  return render();
}

async function renderProfile(ctx, user, companies, organization, personalId, switchContext) {
  const { svg, panel } = await ctx.mount(profileArt, { title: "个人", top: 124 });
  renameProfile(svg, "个人");
  panel.innerHTML = `<div class="profile-page">
    ${ctx.mobile ? "" : '<h1 class="sr-only">个人</h1>'}
    <section class="panel profile-section">
      <div class="profile-account"><div><h2>我的账户</h2><p class="profile-email">${escape(user.email)}</p>
        ${user.is_operator ? '<p class="muted">平台运营</p>' : ""}</div>
        <button type="button" class="secondary" data-logout>退出登录</button></div>
      <details><summary>修改密码</summary><form data-password-change>
        <label>当前密码<input type="password" name="current_password" autocomplete="current-password" required></label>
        <label>新密码<input type="password" name="new_password" minlength="12" maxlength="128" autocomplete="new-password" required></label>
        <button type="submit" class="primary">保存新密码</button>
      </form></details>
    </section>
    ${ctx.organizationId ? `<section class="panel profile-section"><h2>身份与工作模式</h2>
      <div class="profile-controls"><label>当前身份<select data-organization>
        ${companies.map((company) => `<option value="${escape(company.id)}"${company.id === ctx.organizationId ? " selected" : ""}>${escape(company.name)}</option>`).join("")}
        ${personalId ? `<option value="${escape(personalId)}"${ctx.isPersonal ? " selected" : ""}>${ctx.hasCompanies ? "个人历史记录" : "个人"}</option>` : ""}
      </select></label><label>工作模式<select data-mode${ctx.actorRole === "OWNER" ? "" : " disabled"}>
        ${(ctx.actorRole === "OWNER" ? ["buyer", "supplier"] : [ctx.role]).map((mode) =>
          `<option value="${mode}"${mode === ctx.role ? " selected" : ""}>${modeLabels[mode]}</option>`).join("")}
      </select></label></div>
    </section>` : ""}
    ${ctx.openPersonalSupply ? `<section class="panel profile-section"><h2>个人业务</h2><div class="profile-actions">
      ${ctx.openPersonalOrders ? '<button type="button" class="secondary" data-personal-orders>查看个人历史订单</button>' : ""}
      <button type="button" class="secondary" data-personal-supply>${ctx.hasCompanies ? "管理个人供应记录" : "申请或管理个人供应"}</button>
    </div></section>` : ""}
    ${user.is_operator ? `<section class="panel profile-section"><h2>企业管理</h2><details><summary>创建企业</summary><form data-create-organization>
      <label>企业名称<input name="name" maxlength="120" required></label>
      <label>注册国家或地区代码<input name="registration_country" placeholder="例如 CN" pattern="[A-Za-z]{2}" maxlength="2"></label>
      <label>已注册的负责人邮箱<input name="owner_email" type="email" maxlength="254" required></label>
      <button type="submit" class="primary">创建企业</button>
    </form></details></section>` : `<section class="panel profile-section"><h2>我的企业</h2>
      ${organization ? `<strong>${escape(organization.name)}</strong>
        <p class="muted">注册地区 ${escape(organization.registration_country || "未填写")} · 我的角色 ${escape(modeLabels[roleModes[organization.role]] ?? "企业负责人")}</p>`
        : `<p class="muted">${ctx.hasCompanies ? "切换至企业身份可查看企业资料。" : "你尚未加入企业。"}</p>`}
      ${organization?.role === "OWNER" ? `<details><summary>邀请成员</summary><form data-team="invite">
        <label>受邀邮箱<input name="email" type="email" maxlength="254" required></label>
        <label>权限<select name="role"><option value="BUYER">采购</option><option value="SUPPLIER">供给</option><option value="FINANCE">财务</option></select></label>
        <button type="submit" class="primary">生成邀请</button></form>
        <p data-invitation role="status" class="notice" hidden></p></details>` : ""}
    </section>`}</div>`;
  panel.querySelector("[data-organization]")?.addEventListener("change", (event) => {
    switchContext(event.target.value, "profile");
  });
  panel.querySelector("[data-mode]")?.addEventListener("change", (event) => {
    switchContext(ctx.organizationId, "profile", event.target.value);
  });
  ctx.bind(panel.querySelector("[data-password-change]"), async (body) => {
    await ctx.api("/auth/password/change", { method: "POST", body });
    ctx.passwordChanged();
  });
  panel.querySelector("[data-personal-orders]")?.addEventListener("click", ctx.openPersonalOrders);
  panel.querySelector("[data-personal-supply]")?.addEventListener("click", ctx.openPersonalSupply);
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
    ctx.notify("企业已创建。");
  });
  panel.querySelector("[data-logout]").addEventListener("click", ctx.signOut);
  if (organization?.role !== "OWNER") return;
  const output = panel.querySelector("[data-invitation]");
  ctx.bind(panel.querySelector('[data-team="invite"]'), async (fields) => {
    output.hidden = true;
    output.textContent = "";
    const result = await ctx.api(`/organizations/${encodeURIComponent(organization.id)}/invitations`, {
      method: "POST", body: fields,
    });
    if (!ctx.current()) return;
    output.textContent = `邀请码 ${result.invitation_code}`;
    output.hidden = false;
  });
}

async function render() {
  currentView?.abort();
  const view = new AbortController();
  currentView = view;
  const root = document.createElement("div");
  root.className = "view";
  currentRoot = root;
  content.replaceChildren(root);
  root.innerHTML = '<p class="loading" role="status">正在加载…</p>';
  const active = session;
  const mobile = location.pathname === "/mobile/";
  let fragment = location.hash.slice(1);
  if (fragment === "team" || fragment === "account") {
    fragment = "profile";
    history.replaceState(null, "", "#profile");
  }
  let [page, id] = fragment.split("/");
  document.body.dataset.page = active ? page : "auth";
  const current = () => currentRoot === root && session === active;
  try {
    if (!active) {
      if (!["login", "register"].includes(page)) {
        page = "login";
        history.replaceState(null, "", "#login");
      }
      await renderAuth(root, page);
      return;
    }
    const api = async (path, options) => {
      if (!current()) throw new Error("页面已切换。");
      try {
        const signal = !options?.method || options.method === "GET" ? view.signal : undefined;
        return await request(path, { signal, ...options, token: active.token });
      } catch (error) {
        if (error.status === 401 && current()) logout("请重新登录后继续。");
        throw error;
      }
    };
    const [user, companies] = await Promise.all([active.user || api("/users/me"), api("/organizations")]);
    if (!current()) return;
    const [trade, { mountMobile, navigationIcon }, orders, supplier, monitor, notifications] = active.workspace;
    active.user = user;
    const personalId = user.is_operator ? null : user.personal_organization_id || null;
    const selected = companies.find(({id}) => id === active.organizationId);
    const selectedPersonal = personalId && personalId === active.organizationId;
    if (active.organizationId && !selected && !selectedPersonal && !user.is_operator) {
      active.marketSearch = null;
      notify("原企业权限已变更，请确认当前身份后再继续。");
      page = "profile";
      id = undefined;
      history.replaceState(null, "", "#profile");
    }
    const organization = user.is_operator || selectedPersonal ? null : selected || companies[0];
    const isPersonal = Boolean(personalId && !organization);
    const organizationId = isPersonal ? personalId : organization?.id;
    const actorRole = user.is_operator ? "OPERATOR" : isPersonal ? "OWNER" : organization?.role;
    const role = user.is_operator ? "operator" : actorRole === "OWNER"
      ? active.organizationId === organizationId && active.mode === "supplier" ? "supplier" : "buyer"
      : roleModes[actorRole] || "member";
    const organizationName = isPersonal ? role === "supplier" ? "个人供应" : "个人采购" : organization?.name;
    const hasCompanies = companies.length > 0;
    active.organizationId = organizationId;
    active.mode = role;
    const allowed = navPages[role];
    if (!allowed.includes(page) && !(page === "product" && allowed.includes("market"))) {
      page = allowed[0];
      id = undefined;
      history.replaceState(null, "", `#${page}`);
    }
    document.body.dataset.page = page;
    document.title = `${page === "product" ? "商品详情" : navLabels[page]} · AIX`;
    const switchContext = (nextId, destination, mode = null) => {
      if (!current()) return;
      active.organizationId = nextId;
      active.mode = mode;
      active.marketSearch = null;
      notify();
      return route(destination);
    };
    const buyerCompany = companies.find((company) => ["OWNER", "BUYER"].includes(company.role));
    const supplierCompany = companies.find((company) => ["OWNER", "SUPPLIER"].includes(company.role));
    const purchaseBlocked = isPersonal && hasCompanies
      ? buyerCompany ? "请切换至有采购权限的企业发起新询价。" : "请联系企业负责人开通采购权限后再发起询价。"
      : role !== "buyer" || !organizationId ? actorRole === "OWNER" && role === "supplier"
        ? "当前是供应模式，请切换至采购模式后发起询价。"
        : "当前身份不能发起询价。请使用有采购权限的账号或联系运营。" : "";
    const showNotice = (title, message, actionLabel, action) => {
      if (current()) showWorkNotice(root, title, message, actionLabel, action);
    };
    const showPurchaseIssue = (message = purchaseBlocked, title = "暂无法发起询价") => {
      const destination = page === "product" ? fragment : "market";
      let actionLabel = "返回市场";
      let action = () => route("market");
      if (message === purchaseBlocked && isPersonal && buyerCompany) {
        const multiple = companies.filter((company) => ["OWNER", "BUYER"].includes(company.role)).length > 1;
        actionLabel = multiple ? "选择采购企业" : "切换至企业采购";
        action = () => multiple ? route("profile") : switchContext(buyerCompany.id, destination, "buyer");
      } else if (message === purchaseBlocked && role === "supplier" && actorRole === "OWNER") {
        actionLabel = "切换至采购模式";
        action = () => switchContext(organizationId, destination, "buyer");
      }
      showNotice(title, message, actionLabel, action);
    };
    if (page !== "market" && page !== "product") active.marketSearch = null;
    const ctx = {
      role, actorRole, organizationId, organizationName, isPersonal, hasCompanies,
      openPersonalOrders: personalId && hasCompanies ? () => switchContext(personalId, "orders", "buyer") : null,
      openPersonalSupply: personalId ? () => switchContext(personalId, "supply/products", "supplier") : null,
      openCompanySupply: supplierCompany ? () => switchContext(supplierCompany.id, "supply/products", "supplier") : null,
      purchaseBlocked, showPurchaseIssue, showNotice,
      modelAttempts: active.modelAttempts,
      marketSearch: active.marketSearch ??= {},
      current, viewSignal: view.signal,
      signOut() {
        if (!current()) return;
        logout("已退出当前窗口。");
        const loginPage = currentRoot;
        request("/auth/logout", { method: "POST", token: active.token, keepalive: true }).catch((error) => {
          if (!session && currentRoot === loginPage && error.status !== 401) notify("已退出当前窗口，服务端注销未确认。");
        });
      },
      passwordChanged() { if (session === active) logout("密码已修改，请重新登录。"); },
      api, escape, bind, route: (next) => current() && route(next), refresh: () => current() && render(),
      notify: (message) => current() && notify(message),
      mobile: mobile && role !== "operator",
      mount: async (art, options = {}) => {
        if (!mobile || role === "operator" || !["rfqs","orders","wallet","messages","supply","profile","notifications","monitor"].includes(page)) {
          return mount(root, role, page, art, navigationIcon, options);
        }
        const svg = await loadArt(art);
        for (const key of options.remove ?? []) svg.getElementById(key)?.remove();
        const panel = mountMobile(root, {
          title: options.title ?? navLabels[page] ?? "账户", role, active: page,
          back: options.back, backLabel: options.backLabel,
        });
        return { svg, panel, header: root.querySelector(".figma-header") };
      },
      mountMobile: (options) => mountMobile(root, { role, ...options }),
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
          notify("询价已提交，等待供应商报价。");
          return route(`rfqs/${encodeURIComponent(rfq.id)}`);
        } catch (error) {
          if (![403, 404, 409, 429, 503].includes(error.status)) throw error;
          showPurchaseIssue(error.message);
        }
      },
      upload(path, file, kind) {
        if (!(file instanceof File) || !file.size) throw new Error("请选择非空附件。");
        if (file.size > 5 * 1024 * 1024) throw new Error(requestErrors.get("Attachment exceeds 5 MiB"));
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
    if (page === "supply") await supplier.renderSupplier(ctx, id);
    else if (page === "orders") await orders.renderOrders(ctx, id);
    else if (page === "monitor") await monitor.renderMonitor(ctx, id);
    else if (page === "notifications") await notifications.renderNotifications(ctx, id);
    else if (page === "wallet") await orders.renderWallet(ctx);
    else if (page === "ops") await orders.renderOps(ctx);
    else if (page === "profile") await renderProfile(ctx, user, companies, organization, personalId, switchContext);
    else await trade.renderTrade(ctx, page, id);
  } catch (error) {
    if (!current()) return;
    root.innerHTML = `<section class="panel"><h1>无法加载此页面</h1><p role="alert">${escape(error.message)}</p>
      <div class="actions"><button class="secondary" type="button">重试</button>
        ${active && page !== "market" ? '<a class="primary" href="#market">返回市场</a>' : ""}
      </div></section>`;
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

window.addEventListener("hashchange", () => {
  notify();
  render();
});
render();
