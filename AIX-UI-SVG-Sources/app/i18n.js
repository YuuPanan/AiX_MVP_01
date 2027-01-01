import { preferences } from "./storage.js";
import { withDeadline } from "./network.js";

const preference = "aix.language";
const supported = ["zh-CN", "en"];
const saved = preferences.getItem(preference);
export let locale = supported.includes(saved) ? saved : "zh-CN";
document.documentElement.lang = locale;

async function dictionary(lang) {
  return withDeadline(null, 30000, async signal => {
    const response = await fetch(new URL(`./${lang}.json`, import.meta.url), {signal});
    if (!response.ok) throw new Error("Language bundle unavailable");
    return [lang, await response.json()];
  });
}

async function loadMessages() {
  while (true) {
    try {
      return Object.fromEntries(await Promise.all(supported.map(dictionary)));
    } catch {
      const retry = document.createElement("button");
      retry.className = "secondary";
      retry.textContent = locale === "en" ? "Unable to load languages. Retry" : "语言加载失败，请重试";
      document.body.dataset.page = "auth";
      const heading = document.createElement("h1");
      heading.className = "wordmark";
      heading.append(...document.querySelector(".workspace .wordmark").cloneNode(true).childNodes);
      const panel = document.createElement("section");
      panel.className = "language-recovery";
      panel.append(heading, retry);
      document.querySelector("#content").replaceChildren(panel);
      retry.focus();
      await new Promise(resolve => retry.addEventListener("click", resolve, { once: true }));
      retry.disabled = true;
    }
  }
}
const messages = await loadMessages();

export const hasMessage = key => Object.hasOwn(messages[locale], key);

export function t(key, params = {}) {
  if (Number(params.count) === 1 && hasMessage(key + ".single")) key += ".single";
  let pattern = messages[locale][key];
  if (typeof pattern !== "string") {
    console.warn("Missing translation", locale, key);
    pattern = messages["zh-CN"][key] ?? key;
  }
  return pattern.replace(/\{(\w+)\}/g, (_, name) => params[name] ?? "");
}

// A message can be embedded in a larger HTML template or passed to a later
// callback. Only markers from this document are interpreted. Values never
// become HTML, and the WeakMap releases bindings with their DOM nodes.
const prefix = "\uE000" + Math.random().toString(36).slice(2) + ":";
const marker = new RegExp(prefix + "([^\\uE001]+)\\uE001", "g");
const bindings = new WeakMap();
export function msg(key, params) {
  const data = params ? encodeURIComponent(JSON.stringify(params)).replaceAll("'", "%27") : "";
  return prefix + key + "|" + data + "\uE001";
}

export function errorText(error) {
  return error?.message?.startsWith(prefix) ? error.message : msg("error.unknown");
}

const dateOptions = {
  datetime: { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" },
  utc: { timeZone: "UTC", year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" },
  day: { month: "numeric", day: "numeric" },
  rangeStart: { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" },
  rangeEnd: { hour: "2-digit", minute: "2-digit", timeZoneName: "short" },
  rental: { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZoneName: "short" },
  clock: { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short" },
};
export const dateText = (value, style = "datetime") => msg("@date", { value, style });
export function dateRange(start, end) {
  const from = new Date(start), to = new Date(end);
  // Keep both offsets visible across a daylight saving change.
  return from.toDateString() === to.toDateString() && from.getTimezoneOffset() === to.getTimezoneOffset()
    ? `${dateText(start, "rangeStart")} – ${dateText(end, "rangeEnd")}`
    : `${dateText(start)} – ${dateText(end)}`;
}
export const relativeTime = (value, unit) => msg("@relative", { value, unit });
export const decimal = value => msg("@decimal", { value: String(value) });
export const amount = (value, currency) => msg("common.money", { value: decimal(value), currency });

const regions = Object.fromEntries(supported.map(lang => [lang, new Intl.DisplayNames(lang, {type:"region"})]));
export function countryName(code, lang = locale) {
  return code === "CN" ? messages[lang]["region.mainland"] : regions[lang].of(code);
}

function format(template) {
  return template.replace(marker, (_, token) => {
    const [key, data] = token.split("|");
    const params = data ? JSON.parse(decodeURIComponent(data)) : {};
    if (key === "@region") return countryName(params.code);
    if (key === "@date") return new Intl.DateTimeFormat(locale, dateOptions[params.style]).format(new Date(params.value));
    if (key === "@relative") return new Intl.RelativeTimeFormat(locale).format(params.value, params.unit);
    if (key === "@hours") {
      if (params.total < 10000) return String(Math.round(params.total));
      return new Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(params.total);
    }
    if (key === "@decimal") {
      // Group only whole digits. Never round a price or coerce a decimal amount to Number.
      const [whole, fraction] = params.value.split(".");
      if (!/^-?\d+$/.test(whole)) return params.value;
      const integer = whole === "-0" ? "-0" : BigInt(whole).toLocaleString(locale);
      return fraction === undefined ? integer : integer + "." + fraction;
    }
    for (const [name, value] of Object.entries(params)) {
      if (typeof value === "string" && value.includes(prefix)) params[name] = format(value);
    }
    return t(key, params);
  });
}

function bind(node) {
  if (!node?.nodeValue?.includes(prefix)) return;
  // WebKit can recreate Attr wrappers between renders. Keep their templates on the element.
  if (node.ownerElement) {
    const attributes = bindings.get(node.ownerElement) ?? {};
    attributes[node.name] = node.nodeValue;
    bindings.set(node.ownerElement, attributes);
  } else {
    bindings.set(node, node.nodeValue);
  }
  node.nodeValue = format(node.nodeValue);
}

function walk(root, visit) {
  const tree = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let node = tree.nextNode(); node; node = tree.nextNode()) {
    if (node.nodeType === Node.TEXT_NODE) visit(node);
    else for (const attr of node.attributes) {
      if (["title", "aria-label", "placeholder", "alt", "data-subtitle"].includes(attr.name)) visit(attr);
    }
  }
}

export function setText(node, value) {
  node.textContent = value;
  bind(node.firstChild);
}

export function translatedOption(label, value) {
  const option = new Option("", value);
  setText(option, label);
  return option;
}

export function setLabel(node, name, value) {
  node.setAttribute(name, value);
  const attr = node.getAttributeNode(name);
  delete bindings.get(node)?.[name];
  bind(attr);
}

export function markup(node, source, position = "replace") {
  const template = document.createElement("template");
  template.innerHTML = source;
  for (const input of template.content.querySelectorAll('input[type="file"]:not([hidden])')) {
    const choice = document.createElement("span");
    choice.className = "file-choice";
    choice.innerHTML = `<span aria-hidden="true">${msg("attachment.select")}</span><small aria-hidden="true"></small>`;
    const filename = choice.querySelector("small");
    const update = () => setText(filename, input.files[0]?.name || msg("attachment.none"));
    input.replaceWith(choice);
    choice.append(input);
    input.addEventListener("change", update);
    input.form?.addEventListener("reset", () => queueMicrotask(update));
    update();
  }
  for (const form of template.content.querySelectorAll("form:has(input[type=datetime-local])")) {
    if (form.querySelector("[data-time-zone]")) continue;
    const note = document.createElement("small");
    note.className = "muted";
    note.textContent = msg("common.zone", { zone: Intl.DateTimeFormat().resolvedOptions().timeZone });
    form.querySelector("input[type=datetime-local]").closest("label").after(note);
  }
  walk(template.content, bind);
  if (position === "beforebegin") node.before(template.content);
  else if (position === "beforeend") node.append(template.content);
  else if (position === "afterbegin") node.prepend(template.content);
  else node.replaceChildren(template.content);
}

export function setLanguage(lang) {
  if (!supported.includes(lang) || lang === locale) return;
  locale = lang;
  preferences.setItem(preference, lang);
  document.documentElement.lang = lang;
  // Never remount forms, replay a request or recreate the session on a language change.
  walk(document, node => {
    const template = node.ownerElement ? bindings.get(node.ownerElement)?.[node.name] : bindings.get(node);
    if (template) node.nodeValue = format(template);
  });
  for (const select of document.querySelectorAll("select[data-language]")) select.value = lang;
  updateButton();
}

const button = document.createElement("button");
button.type = "button";
button.dataset.language = "";
button.innerHTML = `<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7">
  <circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>
</svg><span></span>`;
function updateButton() {
  button.lang = locale === "en" ? "zh-CN" : "en";
  button.title = button.lang === "en" ? "English" : "简体中文";
  button.setAttribute("aria-label", button.title);
  button.querySelector("span").textContent = button.title;
}
button.addEventListener("click", () => setLanguage(button.lang));
updateButton();
export { button as languageButton };
