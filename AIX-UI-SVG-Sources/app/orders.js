import { msg, errorText, markup, setText, decimal, amount } from "./i18n.js";
import { glyph, marketIcon } from "./icons.js";
import { bindStatusFilters, statusFilters } from "./supplier-ui.js";
import { fixedDigits, price, usageUnits } from "./pricing.js";
import { rescheduleInquiry } from "./navigation.js";
import { computeResources, hourMs, serviceProgress, watchServiceProgress } from "./order-resources.js";
import {
  orderPages, readOrderUsage, purchaseList, purchaseBoard, purchaseSummary, modelUsage,
  receiptFields, bindReceipt, purchaseFacts, bindPurchaseFacts, revealOrderSection,
} from "./purchase-orders.js";
import {
  status, reservationLabels, timelineLabels, orderStates, date, short, orderDeadlines, orderLabel, buyerName, pair,
  capacityReviewReasons, usageLabels, reviewReasons, pager, records, sideNames, personalSides, followOrders,
  supplierOrderCard, orderWindow, reservationWarning, watchOrderCards, watchDeadlines, holdDeadline, hasExpiredHold,
  quoteBreakdown, usageRows, orderBadge, orderSteps, serviceTimes, servicePhase, checkOrderStatement, statementFields, input, currencyField, amountAttrs
} from "./order-ui.js";

const labelRef = (kind) => ({
  CONTRACT: msg("attachment.contract"), PAYMENT: msg("attachment.receipt"), BANK_CREDIT: msg("attachment.deposit"),
  DELIVERY: msg("attachment.delivery"), REFUND: msg("attachment.refund"), DISPUTE: msg("attachment.dispute"),
})[kind] ?? kind;
function currentOrder(ctx, order) {
  if (ctx.role === "operator") return true;
  const buyer = ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.organizationId === order.supplier_organization_id;
  return ctx.role === "buyer" ? buyer : ctx.role === "supplier" ? supplier : ctx.role === "finance" && (buyer || supplier);
}

function servicePeriod(times) {
  if (!times) return "";
  return `<span>${msg("buyerorder.period")} · ${date(times.start)} – ${date(times.end)}</span>`;
}

function purchaseCard(order, escape, now) {
  const info = order.snapshot;
  const link = "#orders/" + encodeURIComponent(order.id);
  const region = info.specification?.physical_region || info.service_region;
  const period = info.compute_schedule ?? order.service_window;
  const times = serviceTimes(order);
  const expired = hasExpiredHold(order, now);
  const active = order.state === "FULFILLING";
  const payment = order.state === "PAYMENT_PENDING";
  const contract = order.state === "CONTRACT_PENDING";
  const completed = order.state === "COMPLETED";
  let action = msg("buyerorder.manage"), target = "manage", detail = "";
  if (active) {
    target = "overview";
    if (servicePhase(order,times,now) === "running") action = msg("buyerorder.running");
    if (order.market === "TOKEN_API") {
      detail = `<div class="service-progress" data-quota>${msg("common.loading")}</div>`;
    } else {
      detail = serviceProgress(order, times, true, now);
    }
  } else if (payment || contract) {
    target = "overview";
    action = contract && !expired ? msg("purchase.contract") : msg("buyerorder.verification");
    if (times) {
      const hours = (times.end - times.start) / hourMs;
      detail = `<p>${msg("unit.gpu_count",{count:period.gpu_count})} × ${msg("purchase.hours",{hours:decimal(hours)})}</p>`;
    }
    if (expired) {
      const note = order.payment_pending_verification ? msg("payment.capacity_submitted")
        : contract ? msg("payment.check_window") : msg("buyerorder.receipt_hint");
      detail += `<div class="expiry-note" data-hold-expired>
        <strong>${msg("buyerorder.no_payment")}</strong><small>${note}</small></div>`;
    }
  } else if (completed) {
    action = msg("order.bill");
    target = "bill";
  }
  const total = amount(order.amount, order.currency);
  return `<article class="record purchase-card" data-order-id="${escape(order.id)}" data-stage="${escape(order.state)}">
    <div class="purchase-picture">${marketIcon(order.market)}</div>
    <div class="purchase-item">
      <header><h2><a href="${link}" title="${msg("monitor.details")}">${escape(info.name)}${period ? ` × ${decimal(period.gpu_count)}` : ""}</a></h2>
        ${orderBadge(order, escape, now)}</header>
      <p><span title="${escape(order.id)}">${escape(short(order.id))}</span><span class="sr-only">${escape(order.id)}</span>
        / ${escape(info.supplier_organization_name) || msg("common.not_provided")}${region && !completed ? ` / ${escape(region)}` : ""}</p>
      ${orderWindow(times)}
      ${detail}
    </div>
    <div class="purchase-price"><strong>${total}</strong>
      ${active ? "<small data-payment-status></small>" : payment || contract ? `<small>${order.payment_pending_verification ? status("PENDING_VERIFICATION") : status("UNPAID")}</small>` : ""}</div>
    <a class="${completed ? "secondary" : "primary"}" href="${link}/${target}"${completed ? ` title="${msg("buyerorder.bill")}"` : ""}>${action}${glyph(completed ? "arrow-up-right" : "arrow-right")}</a>
  </article>`;
}

export async function renderOrders(ctx, id, target) {
  if (ctx.role === "buyer") {
    const saved = ctx.supplierView.purchases ??= {offset:0};
    if (!id) return purchaseList(ctx, ctx.mount(), saved, purchaseCard);
    const order = await readOrder(ctx, id);
    if (!ctx.current()) return;
    const { panel } = ctx.mount({title: msg("nav.purchases"), back: "#orders", backLabel: msg("order.back")});
    return purchaseBoard(ctx, panel, saved, order, target, renderOrder);
  }
  if (id) return renderOrder(ctx, id, target);
  if (ctx.role === "operator") ctx.opsState.fromCase = null;
  const side = (ctx.isPersonal ? personalSides : sideNames)[ctx.role];
  const title = side ? msg("order.heading", { side }) : msg("nav.orders");
  const { panel } = ctx.mount({ title });
  const supplier = ctx.role === "supplier";
  const query = supplier ? ctx.supplierView.orders ??= { offset: 0 } : { offset: 0 };
  const filterMarkup = `<label>${msg("order.status_label")}<select name="state"><option value="">${msg("order.all_states")}</option>${orderStates.map((state) => `<option value="${state}">${status(state)}</option>`).join("")}</select></label>`;
  markup(panel, `<div class="stack">
    ${supplier ? statusFilters(msg("order.status_label"), { "": msg("rfq.all"),
      ...Object.fromEntries(orderStates.map(state => [state, status(state)])) }, ["", "FULFILLING", "COMPLETED"])
      : filterMarkup}
    ${supplier ? '<small data-synced></small>' : ""}
    <p data-error role="alert" hidden></p><div class="stack" data-results></div>${pager}</div>`, "beforeend");
  const path = supplier ? `/organizations/${encodeURIComponent(ctx.organizationId)}/supplier-orders` : "/orders";
  const select = panel.querySelector("select");
  select.value = query.state ?? "";
  const watchCards = watchOrderCards(ctx, panel);
  const empty = () => query.state
    ? `${msg("order.empty_filtered", { state: status(query.state) })} <button class="secondary" type="button" data-reset-orders>${msg("market.reset")}</button>`
    : ctx.isPersonal ? msg("order.empty_personal") : msg("order.empty_company");
  const load = (background = false) => records(ctx, panel, path, query, (order) => {
    if (supplier) return supplierOrderCard(order, ctx.escape);
    if (!currentOrder(ctx, order)) return "";
    const info = order.snapshot;
    return `<article class="record" data-order-id="${ctx.escape(order.id)}">
      <h2>${ctx.escape(info.name)}</h2>
      <p>${orderBadge(order, ctx.escape)} · ${ctx.escape(amount(order.amount, order.currency))}</p>
      ${reservationWarning(order)}
      ${orderWindow(serviceTimes(order))}
      ${buyerName(info) ? `<p class="muted">${msg("rfq.buyer", { name: buyerName(info) })}</p>` : ""}
      <p class="muted">${short(order.id)} · ${date(order.created_at)}</p>
      <div class="actions"><a class="secondary" href="#orders/${encodeURIComponent(order.id)}">${msg("quote.order")}</a>
      </div></article>`;
  }, empty(), watchCards, background);
  const filter = (value) => {
    query.offset = 0;
    query.state = value || undefined;
    void load();
  };
  if (supplier) bindStatusFilters(panel, filter);
  else select.onchange = event => filter(event.target.value);
  panel.addEventListener("click", event => {
    if (!event.target.closest("[data-reset-orders]")) return;
    select.value = "";
    select.dispatchEvent(new Event("change"));
    (panel.querySelector('[data-quick-state=""]') ?? select).focus();
  });
  if (supplier) panel.addEventListener("click", (event) => {
    const link = event.target.closest(".inspect-order");
    if (link) ctx.supplierView.fromOrder = link.closest("article").dataset.orderId;
  });

  await load();
  if (supplier) followOrders(ctx, panel, () => load(true));
  if (supplier && ctx.supplierView.fromOrder) {
    const card = panel.querySelector(`[data-order-id="${CSS.escape(ctx.supplierView.fromOrder)}"]`);
    card?.scrollIntoView({ block: "nearest" });
    ctx.supplierView.fromOrder = null;
  }
}

const textarea = (name, title, attrs = "required maxlength=\"3000\"") => `<label>${title}<textarea name="${name}" ${attrs}></textarea></label>`;
const fileField = (title, required = true) => input("file", title,
  `type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" ${required ? "required" : ""}`) +
  `<button type="button" class="secondary" data-clear-attachment hidden>${msg("common.clear_file")}</button>`;
const timeAttrs = 'type="datetime-local" step="1" required';
const confirmation = (value) => value ? msg("contract.confirmed_at", { time: date(value) }) : msg("quote.status.sent");

function proofTime(value, earliest, message, wholeSeconds = false) {
  const instant = Date.parse(value);
  const start = Date.parse(earliest);
  const minimum = wholeSeconds ? Math.floor(start / 1000) * 1000 : start;
  if (!Number.isFinite(instant) || instant < minimum || instant > Date.now()) throw new Error(message);
  return new Date(instant).toISOString();
}

function moneyCents(value) {
  const text = price(value.trim());
  if (!/^(?:\d{1,21}(?:\.\d{0,2})?|\.\d{1,2})$/.test(text)) return null;
  return fixedDigits(text, 2);
}

function centsLabel(cents, currency) {
  return amount(`${cents / 100n}.${String(cents % 100n).padStart(2, "0")}`, currency);
}

function refundError(value, remaining, currency) {
  const requested = moneyCents(value);
  if (requested == null || requested <= 0n) return msg("refund.invalid");
  if (requested <= remaining) return "";
  return msg("refund.excess", {
    limit: centsLabel(remaining, currency), excess: centsLabel(requested - remaining, currency),
  });
}

function creditText(credit) {
  return `${amount(credit.amount, credit.currency)} · ${credit.channel} · ${credit.external_reference}`;
}

const settledUsage = (entry) => entry?.status === "RECORDED" || entry?.status === "NO_CHARGE";

function generatedPng(image) {
  const maxBytes = 4 * 1024 * 1024;
  if (image?.content_type !== "image/png" || typeof image.b64_json !== "string" ||
      image.b64_json.length > 4 * Math.ceil(maxBytes / 3)) {
    throw new Error(msg("usage.image_error"));
  }
  const bytes = Uint8Array.from(atob(image.b64_json), (character) => character.charCodeAt(0));
  if (bytes.length < 33 || bytes.length > maxBytes ||
      ![137, 80, 78, 71, 13, 10, 26, 10].every((value, index) => bytes[index] === value)) {
    throw new Error(msg("usage.image_error"));
  }
  const header = new DataView(bytes.buffer);
  const width = header.getUint32(16), height = header.getUint32(20);
  if (header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452 ||
      !width || !height || width > 2048 || height > 2048) {
    throw new Error(msg("usage.image_error"));
  }
  return new Blob([bytes], { type: "image/png" });
}

function downloadGeneratedPng(blob) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "aix-generated.png";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function readModelStream(response, append) {
  const usageId = response.headers.get("X-AIX-Usage-ID");
  const interrupted = () => Object.assign(new Error(msg("usage.no_terminal")), { usageId });
  if (response.headers.get("content-type")?.split(";")[0] !== "text/event-stream" || !response.body || !usageId) {
    throw interrupted();
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw interrupted();
      pending += decoder.decode(value, { stream: true });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(pending))) {
        const lines = pending.slice(0, boundary.index).split(/\r?\n/);
        pending = pending.slice(boundary.index + boundary[0].length);
        const event = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        if (!["delta", "done", "review"].includes(event)) continue;
        const data = JSON.parse(lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n"));
        if (event === "delta") {
          if (typeof data?.content !== "string") throw interrupted();
          append(data.content);
        } else {
          if (data?.usage?.id !== usageId || data.usage.status !== (event === "done" ? "RECORDED" : "REVIEW_REQUIRED")) {
            throw interrupted();
          }
          return { event, usage: data.usage };
        }
      }
    }
  } catch {
    throw interrupted();
  } finally {
    await reader.cancel().catch(() => {});
  }
}

// Running compute orders can start an independent RFQ. Only the normal RFQ form submits it.
function openRenewal(ctx, order, provision) {
  if (ctx.purchaseBlocked) return ctx.showPurchaseIssue(ctx.purchaseBlocked, msg("renewal.unavailable"));
  const times = serviceTimes(order, provision);
  if (servicePhase(order,times) !== "running") return ctx.showPurchaseIssue(msg("purchase.changed"));
  const info = order.snapshot;
  const schedule = info.compute_schedule;
  const query = {
    required_deployment_country: info.required_deployment_country,
    renewal: { unit: info.unit, quantity: info.quantity, supplier: order.supplier_id, gpu_model: info.specification?.gpu_model },
  };
  if (info.unit === "GPU_HOUR") {
    query.gpu_count = schedule?.gpu_count ?? provision.gpu_count;
    query.duration_hours = schedule?.duration_hours ?? (times.end - times.start) / hourMs;
    // datetime-local has minute precision. Never round into the existing service period.
    query.starts_at = new Date(Math.ceil(times.end / 60000) * 60000).toISOString();
  }
  ctx.marketSearch.returnTo = "orders/" + encodeURIComponent(order.id);
  ctx.marketSearch.conditions = { ids: [info.product_id], query };
  ctx.route("product/" + encodeURIComponent(info.product_id) + "/quote");
}

function mountOrder(ctx, order) {
  const title = order.state === "CONTRACT_PENDING" ? msg("order.contract_title")
    : order.state === "PAYMENT_PENDING" ? msg("order.payment_title")
    : ["DELIVERED", "ACCEPTED", "COMPLETED", "CANCELLED", "DISPUTED"].includes(order.state)
      ? msg("order.settlement_title") : msg("order.fulfillment_title");
  if (ctx.role === "operator" && ctx.opsState.fromCase === order.id) return ctx.mount({ loading: true, title, back: "#ops", backLabel: msg("nav.tasks") });
  return ctx.mount({ loading: true, title, back: "#orders", backLabel: msg("order.back") });
}

async function orderHistory(ctx, path, buyer) {
  const history = [];
  while (ctx.current()) {
    const page = await ctx.api(ctx.scoped(`${path}/timeline`, {
      limit: 100, after_id: history.at(-1)?.id, include_receipts: buyer || undefined,
    }));
    let previous = history.at(-1)?.id ?? 0;
    if (!Array.isArray(page) || page.length > 100) throw new Error(msg("order.inconsistent"));
    for (const event of page) {
      if (!Number.isSafeInteger(event?.id) || event.id <= previous) throw new Error(msg("order.inconsistent"));
      previous = event.id;
    }
    history.push(...page);
    if (page.length < 100) break;
  }
  return history;
}

async function readOrder(ctx, id) {
  const order = await ctx.api(ctx.scoped(`/orders/${encodeURIComponent(id)}`));
  if (order?.id !== id || !currentOrder(ctx, order)) throw Object.assign(new Error(msg("order.denied")), { status: 404 });
  checkOrderStatement(order);
  return order;
}

async function renderOrder(ctx, id, target, slot) {
  const orderPath = `/orders/${encodeURIComponent(id)}`;
  const computePath = `/compute/orders/${encodeURIComponent(id)}`;
  const order = slot?.initial ?? await readOrder(ctx, id);
  if (!ctx.current()) return;
  const { panel } = slot ?? mountOrder(ctx, order);
  const { escape } = ctx;
  const platform = ctx.role === "operator";
  const operator = platform && ctx.duty !== "finance";
  const verifyFunds = platform && ctx.duty !== "operations";
  const buyer = ctx.role === "buyer" && ctx.organizationId === order.buyer_organization_id;
  const supplier = ctx.role === "supplier" && ctx.organizationId === order.supplier_organization_id;
  const finance = ctx.role === "finance" && ctx.organizationId === order.buyer_organization_id;
  const compute = order.market === "COMPUTE";
  const scheduledCompute = compute && Boolean(order.snapshot.compute_schedule || order.compute_reservation);
  const capacityReview = order.compute_capacity_review;
  const tokenOrder = order.market === "TOKEN_API";
  const modelSpec = order.snapshot.specification ?? {};
  const imageOrder = tokenOrder && modelSpec.api_type === "IMAGE" && order.snapshot.unit === "IMAGE";
  const contract = order.contract;
  const contractConfirmed = contract && contract.buyer_confirmed_at && contract.supplier_confirmed_at;
  const pendingParty = !contract || contractConfirmed ? null : contract.buyer_confirmed_at ? msg("contract.parties.supplier")
    : contract.supplier_confirmed_at ? msg("contract.parties.buyer") : msg("contract.parties.both");
  const canConfirm = contract && ((buyer && !contract.buyer_confirmed_at) || (supplier && !contract.supplier_confirmed_at));
  const usagePath = platform ? "/admin/token/usage" : "/usage/records";
  const usePath = ctx.scoped(usagePath, { order_id: order.id, limit: 200 });
  const mayReadPayment = platform || buyer || finance;
  const [files, timeline, reservation, provision, receipts, usage, metering] = await Promise.all([
    orderPages(ctx, `${orderPath}/attachments`, { with_status: true }),
    orderHistory(ctx, orderPath, buyer),
    compute && order.compute_reservation ? ctx.api(`${computePath}/reservation`) : null,
    compute && !["CONTRACT_PENDING", "PAYMENT_PENDING", "PAID"].includes(order.state)
      ? ctx.api(`${computePath}/provisioning?allow_unprovisioned=true`) : null,
    mayReadPayment ? ctx.api(ctx.scoped(`${orderPath}/payment-receipts`, { limit: 50 })) : [],
    tokenOrder ? ctx.api(usePath) : [],
    tokenOrder && buyer ? readOrderUsage(ctx, id) : null,
  ]);
  if (!ctx.current()) return;
  if ([reservation, provision, ...receipts, ...files, ...usage].some(row => row?.order_id != null && row.order_id !== id)) {
    throw new Error(msg("order.inconsistent"));
  }
  const contractFile = contract && files.find(item => item.kind === "CONTRACT" &&
    item.reference === contract.evidence_ref && item.sha256 === contract.sha256);
  const attachments = files.filter(item => {
    if (item.kind === "CONTRACT") return operator || item === contractFile;
    if (item.kind === "BANK_CREDIT") return verifyFunds;
    return mayReadPayment || !["PAYMENT", "REFUND"].includes(item.kind);
  });
  const activeReceipt = receipts.find((receipt) => receipt.state === "PENDING");
  // Suppliers can read the statement but not the buyer's payment receipts.
  const awaitingCredit = Boolean(activeReceipt) || order.statement.payment_status === "PENDING_VERIFICATION";
  const imageBillDetails = (bill) => pair(msg("order.image_count"), msg("fleet.count", { count: bill.billed_images }), escape) +
    pair(msg("order.image_charges"), amount(bill.image_usage_amount, bill.currency), escape);
  const refreshImageBill = async () => {
    const details = panel.querySelector("[data-image-statement]");
    if (!details) return;
    const fresh = await readOrder(ctx, id).catch(() => null);
    if (ctx.current() && fresh?.statement?.billed_images != null) markup(details, imageBillDetails(fresh.statement));
  };
  let usageVersion = 0;
  const updateUsage = (entry) => {
    if (entry.order_id !== order.id || !ctx.current()) return;
    const index = usage.findIndex((item) => item.id === entry.id);
    if (index === -1) usage.push(entry);
    else usage[index] = entry;
    markup(panel.querySelector("[data-model-usage]"), usageRows(usage, escape, operator));
    if (metering) {
      const version = ++usageVersion;
      readOrderUsage(ctx, id).then(summary => {
        if (ctx.current() && version === usageVersion) markup(panel.querySelector("[data-meter]"), modelUsage(ctx, order, summary));
      }).catch(error => {
        if (ctx.current() && version === usageVersion) setText(panel.querySelector("[data-meter]"), errorText(error));
      });
    }
    updateGuide();
  };
  const approvedRefund = order.refunds.some((refund) => refund.state === "APPROVED");
  const pendingRefund = approvedRefund || order.refunds.some((refund) => refund.state === "REQUESTED");
  const active = ["PAID", "FULFILLING", "DELIVERED", "ACCEPTED"].includes(order.state);
  const missingCredit = active && !order.payment?.bank_credited_at;
  const unsettledUsage = usage.some((entry) => ["REVIEW_REQUIRED", "PENDING"].includes(entry.status));
  const rejectedReceipt = receipts.find((receipt) => receipt.state === "REJECTED");
  // The second read can cross the hold deadline after the order summary was fetched.
  const summaryOrder = { ...order, compute_reservation: reservation ?? order.compute_reservation, service_window: provision };
  let reservationExpired = hasExpiredHold(summaryOrder);
  const paymentInstructions = !reservationExpired && mayReadPayment && contractConfirmed && !capacityReview && (!scheduledCompute ||
    (reservation && !["EXPIRED", "RELEASED"].includes(reservation.status))) ? contract.payment_instructions : null;
  const actionHandlers = [];
  const form = (fields, label, handler, variant = "primary") => {
    const index = actionHandlers.push(handler) - 1;
    return `<form class="stack" data-order-action="${index}">${fields}<button type="submit" class="${variant}">${label}</button></form>`;
  };
  const post = (path, body, options = {}) => ctx.api(path, { method: "POST", body, ...options });
  const change = (path, body, message) => async (fields, el) => {
    const value = typeof body === "function" ? await body(fields, el) : body;
    await post(path, value);
    if (!ctx.current()) return;
    ctx.notify(message);
    return slot ? slot.reload() : ctx.refresh();
  };
  const staged = new WeakMap();
  const upload = async (fields, el, kind) => {
    if (!fields.file?.size) throw new Error(msg("workspace.file_required"));
    const saved = staged.get(el);
    if (saved?.file === fields.file) return saved.attachment;
    const attachment = await ctx.upload(`${orderPath}/attachments`, fields.file, kind);
    staged.set(el, { file: fields.file, attachment });
    return attachment;
  };
  const downloadButtons = [];
  const download = (path, name, label) => {
    const index = downloadButtons.push(() => ctx.download(path, name)) - 1;
    return `<button type="button" class="secondary" data-order-download="${index}">${glyph("download")}${escape(label)}</button>`;
  };
  const downloadAttachment = (attachment, label) => download(ctx.scoped(`${orderPath}/attachments/${encodeURIComponent(attachment.id)}`), attachment.filename, label);

  const schedule = order.snapshot.compute_schedule;
  const shortage = !contract && schedule && order.available_gpus != null && order.available_gpus < schedule.gpu_count;
  let actions = "";
  if (order.state === "CONTRACT_PENDING") {
    if (shortage) {
      actions = `<p class="notice" data-archive-capacity>${msg("capacity.archive", {
        available: decimal(order.available_gpus), requested: decimal(schedule.gpu_count),
      })}</p>`;
      if (buyer) actions += `<button class="secondary" type="button" data-reschedule>${msg("capacity.change")}</button>`;
      if (operator) actions += `<button type="button" class="primary" disabled>${msg("contract.archive")}</button>`;
    } else if (!contract && operator) {
      actions = `<p class="muted">${msg("contract.archive_hint")}</p>`;
      const archive = change(`${orderPath}/contract`, async (fields, el) => {
        const attachment = await upload(fields, el, "CONTRACT");
        return { version: fields.version, payment_instructions: fields.payment_instructions,
          evidence_ref: attachment.reference, sha256: attachment.sha256 };
      }, msg("contract.archived"));
      actions += form(input("version", msg("contract.version"), "required maxlength=160") + textarea("payment_instructions", msg("contract.instructions")) + fileField(msg("contract.file")),
        msg("contract.archive"), async (fields, el) => {
          try {
            await archive(fields, el);
          } catch (error) {
            if (["error.capacity_short", "error.authorization_window", "error.start_time"].includes(error.code)) {
              ctx.showNotice(msg("contract.not_archived"), msg("capacity.recheck"), msg("order.refresh"), ctx.refresh);
            }
            throw error;
          }
        });
    } else if (!contract) {
      actions = `<p class="muted">${msg("contract.waiting")}</p>`;
    } else {
      actions = `<dl>${pair(msg("contract.buyer"), confirmation(contract.buyer_confirmed_at), escape)}
        ${pair(msg("contract.supplier"), confirmation(contract.supplier_confirmed_at), escape)}</dl>
        <p class="muted">${msg("contract.receipt_hint", { pending: pendingParty ? msg("contract.waiting_for", { parties: pendingParty }) : "" })}</p>`;
      if (canConfirm) {
        actions += form("", msg("contract.confirm"),
          change(`${orderPath}/contract/confirm`, { organization_id: ctx.organizationId }, msg("contract.confirmed")));
      }
    }
  }
  const deadline = holdDeadline(summaryOrder);
  if (operator && reservationExpired) {
    actions += form("", msg("payment.update"), change(`${computePath}/reservation`, undefined, msg("payment.updated")));
  }
  if (order.state === "PAYMENT_PENDING") {
    if (rejectedReceipt && !awaitingCredit) {
      actions += `<p class="muted">${msg("payment.returned", { reason: rejectedReceipt.review_note })}</p>`;
    }
    if (activeReceipt && verifyFunds) {
      const reviewPath = `${orderPath}/payment-receipts/${encodeURIComponent(activeReceipt.id)}/review`;
      const attachment = attachments.find((item) => item.id === activeReceipt.attachment_id);
      actions += `<p>${msg("payment.awaiting", { payment: creditText(activeReceipt) })}</p>${attachment ? downloadAttachment(attachment, msg("payment.download")) : ""}`;
      actions += `<p class="muted">${msg("payment.check_hint")}</p>`;
      actions += form(input("channel", msg("payment.method"), "required maxlength=160") + input("external_reference", msg("payment.reference"), "required maxlength=160") +
        input("amount", msg("payment.credit_amount"), amountAttrs) + currencyField(msg("payment.credit_currency")) + input("credited_at", msg("payment.credited_at"), timeAttrs) +
        fileField(msg("attachment.deposit")) + textarea("note", msg("payment.notes")), reservationExpired ? msg("payment.verify") : msg("payment.confirm"),
        change(reviewPath, async (fields, el) => {
          if (fields.currency !== activeReceipt.currency || moneyCents(fields.amount) !== fixedDigits(activeReceipt.amount, 2)) {
            throw new Error(msg("error.payment_mismatch"));
          }
          if (fields.channel.trim().toLowerCase() !== activeReceipt.channel.toLowerCase() ||
              fields.external_reference.trim() !== activeReceipt.external_reference) {
            throw new Error(msg("error.deposit_mismatch"));
          }
          const creditedAt = proofTime(fields.credited_at, order.created_at, msg("error.deposit_time"));
          const proof = await upload(fields, el, "BANK_CREDIT");
          return { decision: "APPROVE", note: fields.note, bank_credit: { channel: fields.channel,
            external_reference: fields.external_reference, amount: fields.amount.trim(), currency: fields.currency,
            credited_at: creditedAt, evidence_ref: proof.reference } };
        }, msg("event.payment_verified")));
      actions += form(textarea("note", msg("payment.return_reason")), msg("payment.return"), change(reviewPath,
        (fields) => ({ decision: "REJECT", note: fields.note }), msg("payment.returned_status")), "secondary");
    } else if (awaitingCredit) {
      actions += `<p class="muted" data-credit-pending>${reservationExpired ? msg("payment.capacity_submitted") : msg("payment.submitted")}</p>`;
    } else if ((buyer || finance) && contractConfirmed && (paymentInstructions || scheduledCompute)) {
      actions += paymentInstructions ? `<p data-payment-instructions>${msg("payment.instructions")}</p>
        <dl data-payment-instructions>${pair(msg("payment.due"), amount(order.amount, order.currency), escape)}
        ${pair(msg("contract.instructions"), paymentInstructions, escape)}</dl>` :
        reservationExpired ? "" : `<p class="muted">${msg("payment.closed")}</p>`;
      const file = fileField(msg("attachment.receipt"));
      const fields = receiptFields(file);
      actions += form(fields,
        paymentInstructions ? msg("payment.submit") : msg("payment.submit_paid"), change(`${orderPath}/payment-receipts`, async (fields, el) => ({
          channel: fields.channel_name ?? fields.channel, external_reference: fields.external_reference, amount: order.amount,
          currency: order.currency, evidence_ref: (await upload(fields, el, "PAYMENT")).reference,
        }), msg("payment.submitted")));
    } else if (!reservationExpired) {
      if (buyer || finance) {
        actions += `<p class="muted">${msg("payment.unavailable")}</p>`;
      } else {
        actions += `<p class="muted" data-payment-instructions>${msg("payment.pending")}</p>`;
      }
    }
  }
  const canProceed = !missingCredit && !capacityReview && !approvedRefund;
  if (order.state === "PAID" && canProceed) {
    actions = operator ? form("", msg("ops.start"), change(`${orderPath}/start-fulfillment`, undefined, msg("event.fulfillment_started")))
      : `<p class="muted">${msg("payment.verified")}</p>`;
  }
  if (order.state === "FULFILLING" && canProceed) {
    if (compute && !provision && operator && (!reservation || reservation.status === "CONFIRMED")) {
      let schedule = "";
      if (!reservation) {
        const resources = await ctx.api(`/compute/resources?product_id=${encodeURIComponent(order.snapshot.product_id)}`);
        schedule = `<label>${msg("provisioning.verified")}<select name="resource_id" required><option value="">${msg("common.select")}</option>${resources
          .filter((item) => item.verified_at && Date.parse(item.rights_valid_until) > Date.now() &&
            (!order.snapshot.product_version || item.product_version === order.snapshot.product_version))
          .map((item) => `<option value="${escape(item.id)}">${escape(item.gpu_model)} · ${short(item.id)}</option>`).join("")}</select></label>` +
          input("starts_at", msg("provisioning.start"), timeAttrs) + input("ends_at", msg("provisioning.end"), timeAttrs);
      }
      actions = form(schedule + input("instance_reference", msg("provisioning.instance"), "required maxlength=200") + input("opened_at", msg("provisioning.opened"), timeAttrs) +
        input("delivery_owner", msg("provisioning.lead"), "required maxlength=200") + fileField(msg("provisioning.proof")),
        msg("provisioning.submit"), change(`${computePath}/provisioning`, async (fields, el) => {
          const openedAt = new Date(fields.opened_at).toISOString();
          const proof = await upload(fields, el, "DELIVERY");
          return { resource_id: reservation?.resource_id ?? fields.resource_id,
            starts_at: reservation?.starts_at ?? new Date(fields.starts_at).toISOString(),
            ends_at: reservation?.ends_at ?? new Date(fields.ends_at).toISOString(),
            opened_at: openedAt, instance_reference: fields.instance_reference,
            delivery_owner: fields.delivery_owner, opening_attachment_id: proof.id };
        }, msg("provisioning.recorded")));
    }
    if (imageOrder && buyer && !ctx.mobile) {
      actions += form(textarea("prompt", msg("image.prompt"), "required maxlength=2000") +
        `<p class="muted">${msg("image.hint")}</p>` +
        '<p data-image-status role="status" class="muted" hidden></p>' +
        `<figure data-image-preview class="stack" hidden><figcaption>${msg("image.latest")}</figcaption>` +
        `<canvas role="img" aria-label="${msg("image.generated")}" hidden></canvas>` +
        `<button type="button" class="secondary" data-image-download>${msg("image.download")}</button></figure>`, msg("image.generate"),
      async ({ prompt }, el) => {
        const previous = ctx.modelAttempts.get(order.id);
        if (previous && previous.prompt !== prompt &&
            !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
          throw new Error(msg("image.last_pending"));
        }
        const attempt = previous?.prompt === prompt ? previous : { prompt, key: crypto.randomUUID() };
        ctx.modelAttempts.set(order.id, attempt);
        const status = el.querySelector("[data-image-status]");
        const showStatus = (message) => {
          setText(status, message);
          status.hidden = !message;
        };
        const finish = () => {
          if (ctx.modelAttempts.get(order.id) !== attempt) return;
          ctx.modelAttempts.delete(order.id);
          if (el.elements.prompt.value === prompt) el.elements.prompt.value = "";
        };
        ctx.notify("");
        showStatus(msg("image.working"));
        let result;
        try {
          result = await post(`/model-gateway/${encodeURIComponent(modelSpec.model)}/images/generations`,
            { order_id: order.id, prompt }, {
              headers: { "Idempotency-Key": attempt.key }, signal: ctx.viewSignal,
            });
          if (!ctx.current()) return;
          if (result?.usage?.order_id !== order.id || result.usage.idempotency_key !== attempt.key
              || result.usage.unit !== "IMAGE" || result.usage.status !== "RECORDED") {
            throw new Error(msg("image.unverified"));
          }
        } catch (error) {
          if (!ctx.current()) return;
          if (error.usageId) {
            const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
            const records = await ctx.api(recordPath).catch(() => []);
            if (!ctx.current()) return;
            const original = records.find((entry) => entry.idempotency_key === attempt.key);
            if (original) {
              updateUsage(original);
              if (settledUsage(original)) {
                showStatus(original.status === "RECORDED"
                  ? msg("image.replay")
                  : msg("image.no_charge"));
                finish();
                if (original.status === "RECORDED") await refreshImageBill();
                return;
              }
            }
          }
          showStatus("");
          if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt &&
              ctx.modelAttempts.get(order.id) === attempt) ctx.modelAttempts.delete(order.id);
          if (!error.status) throw new Error(msg("image.pending"));
          throw error;
        }
        updateUsage(result.usage);
        finish();
        const billRefresh = refreshImageBill();
        const preview = el.querySelector("[data-image-preview]");
        const canvas = preview.querySelector("canvas");
        let png;
        try {
          png = generatedPng(result.image);
        } catch {
          showStatus(msg("image.display_error"));
          return billRefresh;
        }
        preview.querySelector("[data-image-download]").onclick = () => downloadGeneratedPng(png);
        preview.hidden = false;
        canvas.hidden = true;
        showStatus(msg("image.done"));
        try {
          const bitmap = await createImageBitmap(png);
          try {
            if (!ctx.current()) return;
            canvas.width = bitmap.width;
            canvas.height = bitmap.height;
            canvas.getContext("2d").drawImage(bitmap, 0, 0);
            canvas.hidden = false;
          } finally {
            bitmap.close();
          }
        } catch {
          if (ctx.current()) showStatus(msg("image.download_hint"));
        }
        await billRefresh;
      });
    }
    if (tokenOrder && buyer && modelSpec.api_type !== "IMAGE") {
      const streamControls = `<label class="row" data-model-mode><input type="checkbox" name="stream">${msg("model.stream")}</label>
        <button type="button" class="secondary" data-model-stop hidden>${msg("model.stop")}</button>`;
      actions += form(textarea("prompt", msg("model.prompt"), "required maxlength=8000") + streamControls +
        '<p data-model-status role="status" class="muted" hidden></p><p data-model-output aria-live="polite"></p>', msg("model.run"),
        async (fields, el) => {
          const previous = ctx.modelAttempts.get(order.id);
          if (previous && previous.prompt !== fields.prompt
              && !usage.some((entry) => entry.idempotency_key === previous.key && settledUsage(entry))) {
            throw new Error(msg("model.prior_pending"));
          }
          const attempt = previous?.prompt === fields.prompt ? previous : {
            prompt: fields.prompt, key: crypto.randomUUID(), streamed: fields.stream === "on",
          };
          ctx.modelAttempts.set(order.id, attempt);
          if (el.elements.stream) el.elements.stream.checked = Boolean(attempt.streamed);
          const output = el.querySelector("[data-model-output]");
          const status = el.querySelector("[data-model-status]");
          const stop = el.querySelector("[data-model-stop]");
          const controller = attempt.streamed ? new AbortController() : null;
          const stopReceiving = () => controller.abort();
          const showStatus = (message) => {
            setText(status, message);
            status.hidden = !message;
          };
          showStatus("");
          const finish = () => {
            if (ctx.modelAttempts.get(order.id) !== attempt) return;
            ctx.modelAttempts.delete(order.id);
            if (el.elements.prompt.value === fields.prompt) el.elements.prompt.value = "";
          };
          try {
            const path = `/model-gateway/${encodeURIComponent(modelSpec.model)}/chat/completions`;
            const body = { order_id: order.id, messages: [{ role: "user", content: fields.prompt }], max_output_tokens: 128 };
            const headers = { "Idempotency-Key": attempt.key };
            if (controller) {
              output.textContent = "";
              output.setAttribute("aria-busy", "true");
              ctx.notify("");
              showStatus(msg("model.streaming"));
              stop.hidden = false;
              stop.onclick = stopReceiving;
              ctx.viewSignal.addEventListener("abort", stopReceiving, { once: true });
              const response = await post(path, { ...body, stream: true }, {
                stream: true, headers: { ...headers, Accept: "text/event-stream" },
                signal: controller.signal,
              });
              const terminal = await readModelStream(response, (content) => { if (ctx.current()) output.append(content); });
              if (!ctx.current()) return;
              updateUsage(terminal.usage);
              if (terminal.event === "review") {
                showStatus(msg("model.review", { reason: reviewReasons[terminal.usage.review_reason] ?? msg("model.incomplete") }));
                return;
              }
              showStatus(msg("model.done"));
            } else {
              const result = await post(path, body, { headers, signal: ctx.viewSignal });
              if (!ctx.current()) return;
              output.textContent = result.output.content;
              updateUsage(result.usage);
            }
            finish();
            if (!controller) ctx.notify(msg("model.recorded"));
          } catch (error) {
            if (!ctx.current()) return;
            let original;
            if (error.usageId || controller?.signal.aborted) {
              const recordPath = ctx.scoped(usagePath, { order_id: order.id, usage_id: error.usageId });
              const records = await ctx.api(recordPath, { signal: ctx.viewSignal }).catch(() => []);
              if (!ctx.current()) return;
              original = records.find((entry) => entry.idempotency_key === attempt.key);
              if (original) updateUsage(original);
              if (settledUsage(original)) {
                showStatus(msg("model.original", { id: original.id, status: usageLabels[original.status] }));
                finish();
                return;
              }
            }
            if (controller?.signal.aborted) {
              showStatus(original?.status === "REVIEW_REQUIRED" ? msg("model.disconnected")
                : msg("model.stopped"));
              return;
            }
            showStatus(controller && original?.status === "REVIEW_REQUIRED" ? msg("model.pending") : "");
            if (error.status >= 400 && error.status < 500 && !error.usageId && previous !== attempt
                && ctx.modelAttempts.get(order.id) === attempt) {
              ctx.modelAttempts.delete(order.id);
            }
            if (!error.status) throw new Error(controller
              ? msg("model.no_terminal")
              : msg("model.no_result"));
            throw error;
          } finally {
            output.removeAttribute("aria-busy");
            if (controller) {
              ctx.viewSignal.removeEventListener("abort", stopReceiving);
              stop.hidden = true;
              stop.onclick = null;
            }
          }
        });
    }
    if ((supplier || operator) && (compute ? provision?.opened_at : !unsettledUsage && usage.some((event) => event.status === "RECORDED"))) {
      actions += form(textarea("summary", msg("delivery.notes")) + fileField(msg("delivery.optional"), false) + input("evidence_ref", msg("delivery.reference"), "maxlength=500"),
        msg("delivery.submit"), change(`${orderPath}/delivery-evidences`, async (fields, el) => {
          const evidence = fields.file?.size ? (await upload(fields, el, "DELIVERY")).reference : fields.evidence_ref.trim();
          if (!evidence) throw new Error(msg("delivery.required"));
          return { summary: fields.summary, evidence_ref: evidence };
        }, msg("delivery.submitted")));
    }
    if (!actions && compute) {
      actions = provision?.opened_at ? `<p class="muted">${msg("delivery.provisioned")}</p>`
        : `<p class="muted">${msg("delivery.waiting")}</p>`;
    } else if (!actions && tokenOrder && unsettledUsage) {
      actions = `<p class="muted">${msg("delivery.usage")}</p>`;
    } else if (imageOrder && buyer && ctx.mobile) {
      actions = `<p>${msg("delivery.desktop_image")}</p>` +
        `<div class="actions"><a class="primary" href="/#orders/${encodeURIComponent(id)}">${msg("delivery.desktop_link")}</a></div>`;
    } else if (!actions && tokenOrder) {
      actions = `<p class="muted">${imageOrder ? msg("delivery.await_image") : msg("delivery.await_model")}</p>`;
    }
  }
  if (capacityReview && ["PAID", "FULFILLING"].includes(order.state)) {
    actions = `<p class="notice">${msg("delivery.review_capacity", { reason: capacityReviewReasons[capacityReview] ?? msg("delivery.check_period") })}</p>`;
    if (operator && !approvedRefund) actions += form("", msg("delivery.recheck"),
      change(`${computePath}/reservation`, undefined, msg("delivery.reconfirmed")));
  }
  if (order.state === "DELIVERED" && canProceed) {
    actions = buyer ? form(textarea("note", msg("delivery.notes_accept"), "maxlength=3000"), msg("delivery.accept"), change(`${orderPath}/acceptance`,
      (fields) => fields.note.trim() ? { note: fields.note } : {}, msg("delivery.accepted")))
      : `<p class="muted">${msg("delivery.waiting_buyer")}</p>`;
  }
  if (order.state === "ACCEPTED" && canProceed && !pendingRefund) {
    actions = operator ? form("", msg("ops.complete"), change(`${orderPath}/complete`, undefined, msg("event.completed")))
      : `<p class="muted">${msg("delivery.ready")}</p>`;
  }
  if (buyer && order.state === "COMPLETED") {
    const schedule = order.snapshot.compute_schedule;
    if (ctx.purchaseBlocked) {
      actions = `<button type="button" class="secondary" data-blocked-renewal>${msg("renewal.reorder")}</button>`;
    } else if (compute && !schedule) {
      actions = `<p class="muted">${msg("error.schedule_missing")}</p>`;
      if (order.snapshot.product_id) actions +=
        `<a href="#product/${encodeURIComponent(order.snapshot.product_id)}">${msg("renewal.original_product")}</a>`;
    } else {
      const specs = compute ? msg("rfq.schedule", { count: schedule.gpu_count, hours: schedule.duration_hours })
        : msg("order.reorder_quantity", { quantity: decimal(order.snapshot.quantity), unit: usageUnits[order.snapshot.unit] ?? order.snapshot.unit });
      const timeZone = compute ? Intl.DateTimeFormat().resolvedOptions().timeZone : "";
      const windowFields = compute
        ? `<p>${msg("renewal.original_period", { start: date(schedule.starts_at), end: date(schedule.ends_at) })}</p>
          <p class="muted" data-time-zone>${msg("renewal.time_zone", { zone: timeZone })}</p>
          ${input("starts_at", msg("renewal.start"), timeAttrs)}<p data-renewal-window class="muted" role="status"></p>`
        : "";
      actions = `<p>${msg("renewal.new_rfq", { specs })}</p>` +
        form(windowFields, msg("renewal.reorder"), async (fields) => {
          const body = { organization_id: ctx.organizationId };
          if (compute) body.starts_at = new Date(fields.starts_at).toISOString();
          let rfq;
          try {
            rfq = await post(`${orderPath}/reorder`, body);
          } catch (error) {
            if (![403, 404, 409, 503].includes(error.status)) throw error;
            ctx.showPurchaseIssue(errorText(error), msg("renewal.unavailable"));
            return;
          }
          ctx.notify(msg("renewal.sent"));
          return ctx.route(`rfqs/${encodeURIComponent(rfq.id)}`);
        });
    }
  }

  if (approvedRefund && active) {
    actions += `<p class="notice">${msg("refund.hold")}</p>`;
  }
  const afterSale = [];
  if (buyer && active) {
    afterSale.push(form(textarea("reason", msg("dispute.reason")) + `<p class="muted">${msg("dispute.hint")}</p>`, msg("dispute.open"),
      change(`${orderPath}/disputes`, (fields) => ({ reason: fields.reason }), msg("event.dispute_opened")), "secondary"));
  }
  const bill = order.statement;
  const remaining = fixedDigits(bill.verified_paid, 2) - fixedDigits(bill.verified_refunded, 2);
  if ((buyer || finance) && order.payment && order.state !== "CANCELLED" && !pendingRefund && remaining > 0n) {
    afterSale.push(form(input("amount", msg("refund.amount"), amountAttrs) +
      `<p data-refund-limit role="status">${msg("refund.limit", { limit: centsLabel(remaining, bill.currency) })}</p>` +
      textarea("reason", msg("refund.reason")), msg("refund.request"),
      change(`${orderPath}/refund-requests`, fields => {
        const error = refundError(fields.amount, remaining, bill.currency);
        if (error) throw new Error(error);
        return { amount: fields.amount.trim(), reason: fields.reason };
      }, msg("event.refund_requested")), "secondary"));
  }
  for (const item of order.disputes) {
    const path = `${orderPath}/disputes/${encodeURIComponent(item.id)}`;
    afterSale.push(`<p>${msg("dispute.summary", { reason: item.reason, result: item.resolved_at ? ` · ${item.decision}` : ` ${msg("dispute.pending")}` })}</p>`);
    if (!item.resolved_at) {
      afterSale.push(form(textarea("summary", msg("dispute.notes")) + fileField(msg("attachment.dispute")), msg("dispute.add"),
        change(`${path}/evidences`, async (fields, el) => ({ summary: fields.summary,
          evidence_ref: (await upload(fields, el, "DISPUTE")).reference }), msg("dispute.added")), "secondary"));
      const canRedeliver = order.state === "DISPUTED" && !approvedRefund && !capacityReview &&
        !(tokenOrder && order.refunds.some((refund) => refund.state === "PROCESSED"));
      if (operator) afterSale.push(form(textarea("decision", msg("dispute.decision")) +
        (canRedeliver ? `<label class="row"><input type="checkbox" name="redeliver">${msg("dispute.redeliver")}</label>` : ""),
        msg("dispute.resolve"), change(`${path}/resolve`, (fields) => ({ decision: fields.decision, redeliver: fields.redeliver === "on" }), msg("event.dispute_resolved"))));
    }
  }
  for (const item of order.refunds) {
    const path = `${orderPath}/refund-requests/${encodeURIComponent(item.id)}`;
    const states = { REQUESTED: msg("refund.pending"), APPROVED: msg("payment.status.refund_approved"), REJECTED: msg("refund.rejected"), PROCESSED: msg("event.refund_paid") };
    afterSale.push(`<p>${msg("refund.summary", { amount: amount(item.amount, order.currency), state: states[item.state] ?? item.state, reason: item.reason, result: item.received_at ? ` · ${date(item.received_at)}` : item.confirmed_at ? ` · ${date(item.confirmed_at)} (${msg("refund.by_confirmation")})` : "" })}</p>`);
    if (operator && item.state === "REQUESTED") {
      if (tokenOrder && unsettledUsage) afterSale.push(`<p class="notice">${msg("refund.usage")}</p>`);
      const disabled = tokenOrder && unsettledUsage ? " disabled" : "";
      afterSale.push(form(`<label>${msg("refund.decision")}<select name="decision" required><option value="">${msg("common.select")}</option><option value="APPROVE"${disabled}>${msg("refund.approve")}</option><option value="REJECT">${msg("refund.reject")}</option></select></label>` +
        textarea("note", msg("refund.notes")), msg("refund.review"), change(`${path}/review`, ({ decision, note }) => ({ decision, note }), msg("refund.recorded"))));
    } else if (verifyFunds && item.state === "APPROVED") {
      afterSale.push(form(input("external_reference", msg("refund.reference"), "required maxlength=160") +
        input("received_at", msg("refund.received_at"), timeAttrs) +
        input("amount", msg("refund.amount_paid"), amountAttrs) + currencyField(msg("refund.currency")) + fileField(msg("refund.proof")),
        msg("refund.verify"), change(`${path}/confirm`, async (fields, el) => {
          if (fields.currency !== order.currency || moneyCents(fields.amount) !== fixedDigits(item.amount, 2)) {
            throw new Error(msg("error.refund_mismatch"));
          }
          const paidAt = order.payment?.bank_credited_at ?? order.payment?.verified_at;
          const receivedAt = proofTime(fields.received_at, paidAt, msg("error.refund_time"), true);
          return { external_reference: fields.external_reference.trim(), received_at: receivedAt,
            amount: fields.amount.trim(), currency: fields.currency, evidence_ref: (await upload(fields, el, "REFUND")).reference };
        }, msg("refund.verified"))));
    }
    if (item.capacity_review === "PENDING") {
      afterSale.push(`<p class="notice">${msg("refund.manual_review")}</p>`);
      if (operator) afterSale.push(form(textarea("note", msg("refund.outcome")) + fileField(msg("refund.evidence")),
        msg("refund.confirm"), change(`${path}/capacity-review`, async (fields, el) => ({
          note: fields.note, evidence_ref: (await upload(fields, el, "DELIVERY")).reference,
        }), msg("refund.recorded_outcome")), "secondary"));
    } else if (item.capacity_review === "RESOLVED") {
      afterSale.push(`<p class="muted">${msg("refund.original_period")}</p>`);
    }
  }

  const reconcile = operator ? usage.filter((item) => item.status === "REVIEW_REQUIRED" ||
    (item.status === "PENDING" && Date.now() - Date.parse(item.created_at) > 120000)).map((item) => {
      const path = `/admin/token/usage/${encodeURIComponent(item.id)}/reconciliation`;
      const evidence = input("evidence_ref", msg("usage.evidence"), "required maxlength=500");
      const numberAttrs = 'type="number" min="0" step="1" required';
      const image = item.unit === "IMAGE";
      const billable = input("provider_request_id", msg("usage.request_id"), "required maxlength=500") +
        input("provider_model", msg("usage.provider_model"), "required maxlength=500") +
        (image ? `<p class="muted">${msg("usage.verify_image")}</p>` :
          input("prompt_tokens", msg("unit.input_token"), numberAttrs) + input("completion_tokens", msg("unit.output_token"), numberAttrs));
      return `<details><summary>${msg("usage.reconciliation", { id: short(item.id) })}</summary><div class="stack">
        ${form(evidence + billable, msg("usage.submit"), change(path, (fields) => ({
          outcome: "RECORDED", evidence_ref: fields.evidence_ref, provider_request_id: fields.provider_request_id,
          provider_model: fields.provider_model, usage: image ? { images: 1 } : {
            prompt_tokens: Number(fields.prompt_tokens), completion_tokens: Number(fields.completion_tokens),
          },
        }), msg("usage.saved")))}
        ${form(evidence, msg("usage.submit_no_charge"), change(path, (fields) => ({ outcome: "NO_CHARGE", evidence_ref: fields.evidence_ref }),
          msg("usage.confirmed_no_charge")), "secondary")}</div></details>`;
    }).join("") : "";

  const details = [
    [msg("message.buyer"), buyerName(order.snapshot)],
    [msg("message.supplier"), order.snapshot.supplier_organization_name], [msg("order.created"), date(order.created_at)],
  ];
  if (tokenOrder) {
    details.push([msg("order.id"), order.id], [imageOrder ? msg("product.image_model") : msg("order.text_model"), modelSpec.model], [msg("product.version"), modelSpec.model_version],
      [msg("order.region"), order.snapshot.service_region], [msg("order.unit"), usageUnits[order.snapshot.unit] ?? order.snapshot.unit]);
  }
  if (compute) {
    details.push([msg("product.gpu_model"), modelSpec.gpu_model], [msg("product.physical_region"), modelSpec.physical_region],
      [msg("product.region"), order.snapshot.service_region]);
  }
  if (order.snapshot.terms) details.push([msg("order.terms"), order.snapshot.terms]);
  if (reservation) {
    details.push([msg("order.reservation_status"), reservationLabels[reservation.status], "hold"],
      [msg("order.reserved"), msg("order.schedule", { count: reservation.gpu_count, start: date(reservation.starts_at), end: date(reservation.ends_at) })]);
    if (["HELD", "EXPIRED"].includes(reservation.status)) details.push([msg("order.expires"), date(reservation.expires_at)]);
  }
  if (contract) {
    details.push([msg("contract.version"), contract.version, "verification"],
      [msg("contract.buyer"), confirmation(contract.buyer_confirmed_at), "verification"],
      [msg("contract.supplier"), confirmation(contract.supplier_confirmed_at), "verification"]);
    if (paymentInstructions && (platform || ((buyer || finance) && (activeReceipt || order.payment)))) {
      details.push([msg("contract.instructions"), paymentInstructions, "instructions"]);
    }
  }
  if (order.payment) details.push([msg("order.verified_at"), date(order.payment.verified_at), "verification"],
    [msg("order.credited_at"), date(order.payment.bank_credited_at), "verification"]);
  const orderFacts = (rows = details) => rows.map(([key, value, kind]) => {
    if (reservationExpired && kind === "instructions") return "";
    return pair(key, reservationExpired && kind === "hold" ? reservationLabels.EXPIRED : value, escape);
  }).join("");
  const verified = buyer && order.state === "PAID";
  const actionTitle = order.state === "PAYMENT_PENDING" ? msg(mayReadPayment ? "order.receipts" : "order.payment_status")
    : msg(verified ? "order.payment_title" : "order.next");
  const nextStep = () => {
    const state = order.state;
    const issues = [];
    if (order.disputes.some((item) => !item.resolved_at)) issues.push(msg("order.guide.dispute"));
    if (approvedRefund) issues.push(msg("order.guide.approved_refund"));
    else if (pendingRefund) issues.push(msg("order.guide.pending_refund"));
    if (order.refunds.some((item) => item.capacity_review === "PENDING")) issues.push(msg("order.guide.capacity_refund"));
    if (issues.length) return [issues.join(" "), "support"];
    if (state === "CANCELLED" || state === "COMPLETED") {
      return [bill.payment_status === "PARTIALLY_REFUNDED" ? msg("order.guide.partial") : msg("order.guide.closed"), "bill"];
    }
    if (reservationExpired && ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(state)) {
      return [msg("order.guide.expired"), "actions"];
    }
    if (state === "CONTRACT_PENDING") {
      if (shortage) return [operator ? msg("capacity.recheck") : msg("error.capacity_short"), "actions"];
      if (!contract) return [msg("order.guide.archive"), operator ? "actions" : "history"];
      if (canConfirm) return [msg("order.guide.confirm"), "actions"];
      return [pendingParty ? msg("order.guide.pending_confirmation", { parties: pendingParty }) : msg("order.guide.confirmed"), "history"];
    }
    if (state === "PAYMENT_PENDING") {
      if (awaitingCredit) return [msg("order.guide.verification"), verifyFunds && activeReceipt ? "actions" : "history"];
      if (buyer || finance) {
        if (!paymentInstructions) return [msg("order.guide.closed_instructions"), "actions"];
        return [rejectedReceipt ? msg("order.guide.returned") : msg("order.guide.payment"), "actions"];
      }
      return [msg("order.guide.receipt"), "history"];
    }
    if (capacityReview && ["PAID", "FULFILLING"].includes(state)) return [msg("order.guide.capacity"), "actions"];
    if (missingCredit) return [msg("order.guide.missing_credit"), "bill"];
    if (state === "PAID") return [msg("order.guide.verified"), operator ? "actions" : "history"];
    if (state === "FULFILLING") {
      if (compute && !provision?.opened_at) return [msg("order.guide.provisioning"), operator ? "actions" : "history"];
      if (tokenOrder) {
        if (usage.some((item) => item.status === "REVIEW_REQUIRED")) return [msg("order.guide.usage"), "usage"];
        if (usage.some((item) => item.status === "PENDING")) return [msg("order.guide.running"), "usage"];
        if (!usage.some((item) => item.status === "RECORDED")) {
          if (buyer && ctx.mobile && imageOrder) return [msg("order.guide.desktop"), "actions"];
          return [imageOrder ? msg("order.guide.image") : msg("order.guide.model"), buyer ? "actions" : "usage"];
        }
      }
      return [msg("order.guide.delivery"), supplier || operator ? "actions" : "history"];
    }
    if (state === "DELIVERED") return [msg("order.guide.acceptance"), buyer ? "actions" : "history"];
    if (state === "ACCEPTED") return [msg("order.guide.completion"), operator ? "actions" : "history"];
    return [msg("order.guide.latest"), "history"];
  };

  const statement = `<section class="record stack purchase-statement"><h2 data-step="bill" tabindex="-1">${supplier ? msg("nav.sales_billing") : msg("billing.statement")}</h2>
      ${reservationWarning(summaryOrder)}<dl>
      ${bill.buyer_title ? pair(msg("billing.buyer"), buyerName(order.snapshot) ?? bill.buyer_title, escape) : ""}
      ${statementFields(bill, escape, supplier)}</dl>
      ${bill.billed_images != null ? `<dl data-image-statement>${imageBillDetails(bill)}</dl>` : ""}
      ${download(ctx.scoped(`${orderPath}/statement.csv`), `aix-statement-${order.id}.csv`, msg("billing.download"))}</section>`;
  const fileList = attachments.map(item => {
    const draft = item.kind === "CONTRACT" && item !== contractFile;
    const kind = labelRef(item.kind);
    const name = draft ? msg("contract.unarchived")
      : item.use_status === "UNLINKED" ? msg("attachment.unlinked", { kind })
      : item.use_status === "REJECTED" ? msg("attachment.rejected")
      : kind;
    const review = item.use_status === "PENDING" ? status("PENDING_VERIFICATION")
      : item.use_status === "APPROVED" ? msg("purchase.approved") : "";
    const label = provision?.opening_attachment_id === item.id ? msg("order.download_proof") : msg("order.download_file", { name });
    return `<div class="attachment-row" data-use-status="${escape(item.use_status ?? "")}">
      <div><strong>${escape(name)}</strong>${review ? `<small> · ${review}</small>` : ""}<span>${escape(item.filename)}</span></div>
      ${downloadAttachment(item, label)}</div>`;
  }).join("");
  const events = timeline.map(event => {
    const note = event.action === "order.delivered" ? event.details?.summary :
      event.action === "COMPUTE_CAPACITY_REVIEW" ? capacityReviewReasons[event.details?.reason] : null;
    const org = event.details?.organization_id;
    const party = event.action === "contract.confirmed" && org && (
      org === order.buyer_organization_id ? msg("event.buyer_confirmed")
        : org === order.supplier_organization_id ? msg("event.supplier_confirmed") : null);
    const review = event.action === "payment_receipt.reviewed" && (event.details?.state === "REJECTED"
      ? msg("payment.returned_status") : msg("purchase.approved"));
    const rejected = event.action === "refund.reviewed" && event.details?.state === "REJECTED";
    const title = rejected ? msg("purchase.refund_rejected") : party || review || timelineLabels[event.action] || event.action;
    return { event, note, title: escape(title) + (event.details?.to_state === "CANCELLED" ? ` · ${msg("event.canceled")}` : "") };
  });
  const none = `<p class="muted">${msg("monitor.no_activity")}</p>`;
  const history = events.length ? `<ol class="event-timeline">${events.map(({event, note, title}, index) => `
      <li data-event-id="${escape(event.id)}"><div class="event-heading"><strong>${title}</strong>
        ${index === events.length - 1 ? `<small>${msg("progress.latest")}</small>` : ""}</div>
        <time datetime="${escape(event.created_at)}">${date(event.created_at)}</time>
        ${note ? `<p>${escape(note)}</p>` : ""}</li>`).join("")}</ol>` : none;
  const operations = events.length ? `<ol class="order-log">${events.slice().reverse().map(({event,title}) => `
      <li><strong>${title}</strong><time>${date(event.created_at)}</time>
        <small>${msg("order.operation_ref", {id:event.id})}${event.request_id ? ` · ${escape(event.request_id)}` : ""}</small></li>`).join("")}</ol>` : none;
  const times = serviceTimes(order, provision);
  const facts = `<dl data-order-facts>${orderFacts()}</dl>${quoteBreakdown(order.snapshot, order.quote_id, escape)}`;
  const navigation = slot ? "" : `<nav class="actions" aria-label="${msg("order.navigation")}">
    ${ctx.role === "finance" || ctx.duty === "finance" ? "" : `<a href="#rfqs/${encodeURIComponent(order.rfq_id)}">${msg("order.related")}</a>`}
    ${supplier ? `<a class="secondary inspect-order" href="#monitor/${encodeURIComponent(order.id)}">${msg("monitor.inspect")}</a>` : ""}
    <button type="button" class="secondary" data-order-refresh>${msg("order.refresh")}</button></nav>`;
  const paymentFirst = ["CONTRACT_PENDING", "PAYMENT_PENDING"].includes(order.state);
  const supportInCard = buyer && compute && !paymentFirst;
  const contact = buyer ? `<a class="${supportInCard ? "primary" : "secondary"}" data-contact-support href="#messages/${encodeURIComponent(order.rfq_id)}"
    title="${msg("renewal.recipient")}">${msg("renewal.contact")}</a>` : "";
  const actionPanel = `<section class="record stack purchase-payment">
    <h2 data-step="actions" tabindex="-1">${actionTitle}</h2>
    ${reservationWarning(summaryOrder)}
    ${actions || `<p class="muted">${msg("order.no_action")}</p>`}
    ${verified ? `<dl data-verification>${orderFacts(details.filter(([, , kind]) => kind === "verification"))}</dl>` : ""}</section>`;
  const renderResources = () => computeResources(ctx, order, provision, supportInCard ? contact : "");
  const resources = compute ? `<div data-compute>${renderResources()}</div>`
    : metering ? `<div data-meter>${modelUsage(ctx, order, metering)}</div>` : "";
  const transaction = `<div class="purchase-columns">${actionPanel}${statement}</div>`;
  const runFacts = compute
    ? pair(msg("order.instance"), provision?.instance_reference, escape)
      + pair(msg("buyerorder.gpu"), provision?.opened_at ? decimal(provision.gpu_count) : "—", escape)
      + pair(msg("order.provisioned"), date(provision?.opened_at), escape)
      + pair(msg("provisioning.lead"), provision?.delivery_owner, escape)
    : pair(msg("order.unit"), usageUnits[order.snapshot.unit] ?? order.snapshot.unit, escape)
      + pair(msg("purchase.quota"), order.snapshot.quantity, escape);
  const guide = `<div class="order-guide"><p aria-live="polite"></p>
    <button type="button" class="secondary"></button>${supportInCard ? "" : contact}</div>`;
  const support = afterSale.length ? `<details class="record"><summary data-step="support">${msg("order.after_sales")}</summary>
    <div class="stack">${afterSale.join("")}</div></details>` : "";
  const usagePanel = tokenOrder ? `<section class="record stack"><h2 data-step="usage" tabindex="-1">${msg("usage.title")}</h2>
    <p class="muted">${msg("usage.per_request", { note: imageOrder && !ctx.mobile ? msg("usage.image_summary") : msg("usage.summary") })}</p>
    <ul data-model-usage>${usageRows(usage, escape, operator)}</ul>${reconcile}</section>` : "";
  // Before payment there is no live compute. Keep its details with the order's service information.
  const deferResources = buyer && compute && paymentFirst;
  const info = purchaseFacts(ctx, summaryOrder, reservation, {
    contractFile, downloadAttachment, facts, runFacts, fileList, history, operations, restingResources: deferResources ? resources : "",
  });
  const panels = paymentFirst ? transaction + (deferResources ? "" : resources) : resources + transaction;
  const compact = buyer && compute && order.state === "FULFILLING" && !capacityReview;
  const body = compact ? `${resources}<div class="order-disclosures">${guide}
    <details class="order-docs"><summary>${msg("purchase.detailed_bill")}</summary>${transaction}${info}</details>${support}</div>`
    : `${guide}${panels}${usagePanel}${support}${info}`;
  markup(panel, `<div class="purchase-work order-work order-detail">
    ${navigation}
    ${purchaseSummary(ctx, summaryOrder, servicePeriod(times))}
    ${body}
  </div>`);
  bindPurchaseFacts(panel);
  panel.querySelector("[data-reschedule]")?.addEventListener("click", () =>
    rescheduleInquiry(ctx, order.snapshot, "orders/" + encodeURIComponent(order.id)));
  if (!slot && compute && order.state === "FULFILLING") watchServiceProgress(ctx, panel);
  function bindRenewal() {
    panel.querySelector("[data-renew-order]")?.addEventListener("click", () => openRenewal(ctx, order, provision));
  }
  bindRenewal();
  if (compute && order.state === "FULFILLING" && times?.activeFrom != null) {
    // Update just the time-sensitive sections. Preserve in-progress uploads and dispute drafts.
    const watch = slot?.watch ?? watchDeadlines(ctx);
    watch(orderDeadlines([summaryOrder]), () => {
      markup(panel.querySelector("[data-compute]"), renderResources());
      const summary = panel.querySelector(".order-overview");
      summary.querySelector(".purchase-stages")?.remove();
      markup(summary, orderSteps(summaryOrder), "beforeend");
      const badge = summary.querySelector("[data-order-status]");
      setText(badge, orderLabel(summaryOrder));
      setText(panel.querySelector('[data-section="service"] summary small'), orderLabel(summaryOrder));
      bindRenewal();
    });
  }
  function updateGuide() {
    const [message, step] = nextStep();
    const target = panel.querySelector(`[data-step="${step}"]`);
    const button = panel.querySelector(".order-guide button");
    const guide = panel.querySelector(".order-guide p");
    if (reservationExpired) {
      const note = awaitingCredit ? msg("payment.capacity_submitted")
        : contractConfirmed && mayReadPayment ? msg("payment.paid_hint") : msg("payment.check_window");
      guide.classList.add("purchase-warning");
      guide.toggleAttribute("data-hold-expired", true);
      setText(guide, [msg("order.guide.expired"), note, step === "support" ? message : ""].join(" ").trim());
    } else setText(guide, message);
    setText(button, { actions: msg("order.actions"), bill: msg("order.bill"), history: msg("order.history"), usage: msg("order.usage"), support: msg("order.support") }[step]);
    button.onclick = () => revealOrderSection(target);
  }
  updateGuide();
  if (!reservationExpired && Number.isFinite(deadline)) {
    // A full page refresh here would discard a receipt or other in-progress form.
    const watch = slot?.watch ?? watchDeadlines(ctx);
    watch([deadline], () => {
      reservationExpired = true;
      for (const node of panel.querySelectorAll("[data-reservation-warning]")) node.hidden = false;
      for (const node of panel.querySelectorAll("[data-payment-instructions]")) node.remove();
      const pending = panel.querySelector("[data-credit-pending]");
      if (pending) setText(pending, msg("payment.capacity_submitted"));
      const submit = panel.querySelector('form:has([name=channel]) button[type=submit]');
      if (submit && !submit.disabled) setText(submit, verifyFunds ? msg("payment.verify") : msg("payment.submit_paid"));
      const badge = panel.querySelector("[data-order-status]");
      badge.dataset.state = "EXPIRED";
      setText(badge, msg("event.expired_reservation"));
      setText(panel.querySelector('[data-section="service"] summary small'), orderLabel(summaryOrder));
      markup(panel.querySelector("[data-order-facts]"), orderFacts());
      updateGuide();
    });
  }
  if (buyer && (target === "bill" || target === "manage")) {
    const section = panel.querySelector(target === "bill" ? '[data-step="bill"]' : ".order-guide button");
    if (target === "bill") revealOrderSection(section);
    else section.focus({preventScroll:true});
  }
  if (!slot) panel.querySelector("[data-order-refresh]").onclick = () => {
    ctx.notify("");
    void ctx.refresh();
  };
  const renewalWindow = panel.querySelector("[data-renewal-window]");
  panel.querySelector("[data-blocked-renewal]")?.addEventListener("click", () =>
    ctx.showPurchaseIssue(ctx.purchaseBlocked, msg("renewal.unavailable")));
  if (renewalWindow) {
    const startsAt = renewalWindow.closest("form").elements.starts_at;
    startsAt.addEventListener("input", () => {
      const start = new Date(startsAt.value);
      const end = new Date(start.getTime() + order.snapshot.compute_schedule.duration_hours * 3600000);
      setText(renewalWindow, Number.isFinite(end.getTime()) ? msg("renewal.new_period", { start: date(start), end: date(end) }) : "");
    });
  }
  for (const el of panel.querySelectorAll("[data-order-action]")) {
    const previous = el.elements?.prompt && ctx.modelAttempts.get(order.id);
    if (previous) {
      el.elements.prompt.value = previous.prompt;
      if (el.elements.stream) el.elements.stream.checked = Boolean(previous.streamed);
    }
    const handler = actionHandlers[Number(el.dataset.orderAction)];
    const limit = el.querySelector("[data-refund-limit]");
    if (limit) el.elements.amount.addEventListener("input", event => {
      const value = event.target.value.trim();
      const error = value && refundError(value, remaining, bill.currency);
      limit.classList.toggle("notice", Boolean(error));
      setText(limit, error || msg("refund.limit", { limit: centsLabel(remaining, bill.currency) }));
    });
    if (el.querySelector("[data-drop-receipt]")) {
      bindReceipt(el);
      ctx.bind(el, async (fields, form) => {
        const submit = el.querySelector("[type=submit]");
        setText(submit, msg("purchase.submitting"));
        try {
          await handler(fields, form);
        } finally {
          setText(submit, !reservationExpired && paymentInstructions ? msg("payment.submit") : msg("payment.submit_paid"));
        }
      });
    } else ctx.bind(el, handler);
    const clearAttachment = el.querySelector("[data-clear-attachment]");
    if (clearAttachment) {
      const fileInput = el.elements.file;
      const onSelection = () => { clearAttachment.hidden = !fileInput.files.length; };
      fileInput.addEventListener("change", onSelection);
      clearAttachment.onclick = () => {
        fileInput.value = "";
        staged.delete(el);
        fileInput.dispatchEvent(new Event("change"));
        fileInput.focus();
      };
    }
  }
  for (const el of panel.querySelectorAll("[data-order-download]")) {
    el.addEventListener("click", async () => {
      el.disabled = true;
      try {
        await downloadButtons[Number(el.dataset.orderDownload)]();
      } catch (error) {
        ctx.notify(errorText(error));
      } finally {
        el.disabled = false;
      }
    });
  }
  return summaryOrder;
}
