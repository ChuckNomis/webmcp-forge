// Built from loader/src/ by `webmcp-forge-publish build-loader`. Do not change this file: change loader/src/, then build again.
(() => {
  "use strict";
  const LOG = "[webmcp-forge]";
  const LOADER_VERSION = "1.3.0";

  const ownFetch = window.fetch.bind(window);
  const OwnRequest = window.Request;
  const ownConfirm = window.confirm.bind(window);
  const ownParse = JSON.parse;
  const ownStringify = JSON.stringify;
  const ownCreate = Object.create;
  const ownKeys = Object.keys;
  const ownFreeze = Object.freeze;
  const ownFromEntries = Object.fromEntries;
  const ownDecoder = new TextDecoder();
  const ownDecode = ownDecoder.decode.bind(ownDecoder);
  const ownHasOwn = Object.hasOwn;
  const ownApply = Reflect.apply;
  const ownArrayBuffer = Response.prototype.arrayBuffer;
  const fnToString = Function.prototype.toString;
  const isBrowsers = (fn, name) => {
    try { return new RegExp(`^function ${name}\\(\\)\\s*\\{\\s*\\[native code\\]\\s*\\}$`).test(fnToString.call(fn)); } catch { return false; }
  };
  const REPLACED = ownFreeze([["fetch", window.fetch], ["confirm", window.confirm]].filter(([name, fn]) => !isBrowsers(fn, name)).map(([name]) => name));
  const confirmReplaced = REPLACED.includes("confirm");

  const script = document.currentScript || document.querySelector("script[data-site-id]");
  const siteId = script?.dataset.siteId;
  if (!siteId) return console.warn(LOG, "missing data-site-id");

  let previewAsked = script.dataset.webmcpForgePreview === "1";
  try { previewAsked ||= new URLSearchParams(location.search).get("webmcp-forge") === "preview"; } catch { /* no address to read */ }

  if (window.__webmcpForgeLoaderLoaded) {
    return console.warn(LOG, "already loaded, ignoring this copy (or another script set window.__webmcpForgeLoaderLoaded before the loader ran)");
  }
  try {
    Object.defineProperty(window, "__webmcpForgeLoaderLoaded", { value: true, writable: false, configurable: false, enumerable: true });
  } catch {
    window.__webmcpForgeLoaderLoaded = true;   // a page that locked window itself: the plain flag still stops a second copy
  }

  const options = window.__webmcpForgeLoaderOptions ?? {};
  const FETCH_TIMEOUT_MS =
    Number.isFinite(options.fetchTimeoutMs) && options.fetchTimeoutMs > 0 ? options.fetchTimeoutMs : 15000;
  const FIELD_WAIT_MS =
    Number.isFinite(options.fieldWaitMs) && options.fieldWaitMs >= 0 ? options.fieldWaitMs : 2000;
  const WAIT_FOR_MS =
    Number.isFinite(options.waitForMs) && options.waitForMs >= 0 ? options.waitForMs : 5000;
  const SETTLE_MS =
    Number.isFinite(options.settleMs) && options.settleMs >= 0 ? options.settleMs : 1500;
  const CHANGE_WAIT_MS =
    Number.isFinite(options.changeWaitMs) && options.changeWaitMs >= 0 ? options.changeWaitMs : 10000;
  const MODEL_CONTEXT_WAIT_MS =
    Number.isFinite(options.modelContextWaitMs) && options.modelContextWaitMs >= 0 ? options.modelContextWaitMs : 1000;
  const PASS_TTL_MS =
    Number.isFinite(options.passTtlMs) && options.passTtlMs >= 0 ? options.passTtlMs : 60000;
  const MAX_RESULT_CHARS = 100000;
  const SCHEMA_VERSIONS = ["1", "2"];

  const LIMIT_OPTIONS = options.rateLimit !== null && typeof options.rateLimit === "object" ? options.rateLimit : {};
  const whole = (v, min) => Number.isInteger(v) && v >= min;
  const windowOption = (v, fallback) => (Array.isArray(v) && v.length === 2 && whole(v[0], 1) && whole(v[1], 1) ? [v[0], v[1]] : fallback);
  const LIMITS = {
    perTool: windowOption(LIMIT_OPTIONS.perTool, [10, 10000]),
    total: windowOption(LIMIT_OPTIONS.total, [30, 10000]),
    perPage: whole(LIMIT_OPTIONS.perPage, 1) ? LIMIT_OPTIONS.perPage : 500,
    failures: whole(LIMIT_OPTIONS.failures, 1) ? LIMIT_OPTIONS.failures : 5,
    pauseMs: whole(LIMIT_OPTIONS.pauseMs, 0) ? LIMIT_OPTIONS.pauseMs : 30000,
  };

  const toolsAttr = script.dataset.tools;
  let toolsUrl;
  try {
    toolsUrl = toolsAttr === undefined
      ? new URL(`manifests/${encodeURIComponent(siteId)}.json`, new URL("..", script.src))
      : new URL(toolsAttr, script.src);
  } catch {
    toolsUrl = undefined;
  }


  function findModelContext() {
    try { return document.modelContext ?? navigator.modelContext; } catch { return undefined; }
  }

  async function getModelContext() {
    let mc = findModelContext();
    if (!mc && document.readyState !== "complete") {
      await new Promise((resolve) => window.addEventListener("load", resolve, { once: true }));
      mc = findModelContext();
    }
    for (const deadline = Date.now() + MODEL_CONTEXT_WAIT_MS; !mc && Date.now() < deadline;) {
      await sleep(100);
      mc = findModelContext();
    }
    return mc ? { mc, runtime: "native" } : undefined;
  }

  function reportUnsupported() {
    console.info(
      LOG,
      `this browser has no WebMCP (document.modelContext is missing), so no tools were registered for ${siteId}. ` +
      "This is not an error on the site. Chrome has WebMCP behind chrome://flags/#enable-webmcp-testing. " +
      "No fallback script is loaded.",
    );
    document.documentElement.dataset.webmcpForgeMode = "unsupported";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "unsupported",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }


  const PLACEHOLDER = /\{\{(\w+)\}\}/g;
  const WHOLE_PLACEHOLDER = /^\{\{(\w+)\}\}$/;

  function fill(template, input) {
    if (typeof template === "string") {
      const whole = template.match(WHOLE_PLACEHOLDER);
      if (whole) return input[whole[1]];
      return template.replace(PLACEHOLDER, (_, k) => String(input[k] ?? ""));
    }
    if (Array.isArray(template)) return template.map((t) => fill(t, input));
    if (template && typeof template === "object") {
      const out = {};
      for (const [k, v] of Object.entries(template)) {
        const value = fill(v, input);
        if (value !== undefined) out[k] = value;
      }
      return out;
    }
    return template;
  }

  function pathSegments(path, name) {
    return path.split(/[?#]/, 1)[0].split(/[/\\]/).map((segment) => {
      let text;
      try { text = decodeURIComponent(segment); } catch {
        throw new Error(`${name}: path segment "${segment}" is not valid %-encoding`);
      }
      if (text === "." || text === "..") throw new Error(`${name}: path segment "${segment}" is "${text}"`);
      return text;
    });
  }

  function buildUrl(tool, input) {
    const { request } = tool.action;
    const path = request.path.replace(PLACEHOLDER, (_, k) => {
      const value = input[k];
      const text = value === undefined || value === null ? "" : String(value);
      if (text === "") throw new Error(`missing value for "${k}"`);
      if (text === "." || text === "..") throw new Error(`value for "${k}" must not be "." or ".."`);
      if (text.includes("\\")) throw new Error(`value for "${k}" must not contain a backslash`);
      return encodeURIComponent(text);
    });
    pathSegments(path, tool.name);
    const url = new URL(path, location.origin);
    for (const [k, v] of Object.entries(fill(request.query ?? {}, input))) {
      if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
    }
    return url;
  }

  function buildNavigateUrl(navigateTo, input) {
    const path = navigateTo.replace(PLACEHOLDER, (_, k) => encodeURIComponent(input[k] ?? ""));
    if (pathSegments(path, "address").some((text) => text.includes("\\"))) throw new Error("address: a path segment has a backslash");
    return new URL(path, location.origin);
  }

  const NAVIGATE_DELAY_MS = 250;

  const isAllowed = (url, manifest) =>
    url.origin === location.origin || (manifest.endpoint_allowlist ?? []).includes(url.origin);

  const needsApproval = (tool) => tool.consequential === true || tool.requires_end_user_approval === true;

  const UNSHOWN_MS = 50;
  const ranBefore = (completed) => (completed > 0
    ? `; the ${completed === 1 ? "1 step" : `${completed} steps`} before it already ran (a new call runs ${completed === 1 ? "it" : "them"} again), nothing after it`
    : ", so nothing was sent");
  function approvalUnavailable(completed) {
    const foreignFrame = window.top !== window && (() => { try { void window.top.location.href; return false; } catch { return true; } })();
    const ran = ranBefore(completed);
    const ask = foreignFrame
      ? "This page runs in a frame of another site, where the browser may not show the box at all: ask the person to open the site in a tab of its own, or to bring this tab to the front (or to reload the page if its dialogs stopped), then call the tool again"
      : "Ask the person to bring this tab to the front (or to reload the page if its dialogs stopped), then call the tool again";
    return `the Allow? box could not be shown to the person (this tab is in the background, or the browser does not show this page's dialogs)${ran}. ${ask}`;
  }
  const confirmReplacedText = (completed) => "the Allow? box of this page was replaced by another script before the loader ran, " +
    `so nothing that needs the person's yes runs on this page${ranBefore(completed)}. The site's owner can fix it; calling again does not help`;
  const notAllowed = (answer, extra = {}) => answer === "replaced"
    ? { ok: false, approval_unavailable: true, error: confirmReplacedText(extra.completed ?? 0), ...extra }
    : answer === "unshown"
      ? { ok: false, approval_unavailable: true, error: approvalUnavailable(extra.completed ?? 0), ...extra }
      : { cancelled: true, reason: "user declined", ...extra };

  const MAX_SHOWN_CHARS = 2000;
  const MAX_APPROVAL_VALUE = 60;
  const MAX_APPROVAL_SUMMARY = 400;                  // the filled sentence (200 of the manifest's plus the values)
  const MAX_TERM_NAME = 64;
  const cut = (text, max) => {
    const chars = Array.from(text);
    return chars.length > max ? `${chars.slice(0, max).join("")}…` : text;
  };
  const LINE_BREAKS = /[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g;
  function approvalValue(value) {
    if (value === undefined || value === null || value === "") return "(not given)";
    const isText = typeof value === "string";
    let text = isText ? value : (ownStringify(value) ?? String(value));
    text = text.replace(HIDDEN_CHARS, "").replace(LINE_BREAKS, " ").replace(/ {2,}/g, " ").trim();
    if (!text) return "(not given)";
    text = cut(text, MAX_APPROVAL_VALUE);
    return isText ? ownStringify(text) : text;     // a number, true or false holds no words; an object shows its braces
  }
  function plainWords(tool, input) {
    const approval = isObject(tool?.approval) ? tool.approval : {};
    const summary = typeof approval.summary === "string"
      ? cut(approval.summary.replace(LINE_BREAKS, " ").replace(PLACEHOLDER, (_, k) => approvalValue(input[k])), MAX_APPROVAL_SUMMARY)
      : undefined;
    const terms = (Array.isArray(approval.terms) ? approval.terms : []).filter((term) => typeof term === "string")
      .map((term) => `  ${cut(term, MAX_TERM_NAME)}: ${approvalValue(input[term])}`);
    return { summary, terms: terms.length ? `\n${terms.join("\n")}` : "" };
  }
  async function confirmWithUser(input, what, client, risk = undefined, tool = undefined) {
    if (confirmReplaced) return "replaced";
    const plain = plainWords(tool, input);
    const limit = plain.summary === undefined ? MAX_SHOWN_CHARS : MAX_SHOWN_CHARS / 4;
    let shown = (ownStringify(input, null, 2) ?? "").replace(HIDDEN_CHARS, (c) => `\\u{${c.codePointAt(0).toString(16)}}`)
      .replace(/[\u2028\u2029]/g, (c) => `\\u{${c.codePointAt(0).toString(16)}}`);
    if (shown.length > limit) shown = `${shown.slice(0, limit)}\n... (${shown.length - limit} more characters)`;
    const why = risk ? `\n\nThis looks hard to undo: ${risk}.` : "";
    const text = plain.summary === undefined
      ? `An AI agent wants to run ${what}:${plain.terms}\n\n${shown}${why}\n\nAllow?`
      : `An AI agent wants to: ${plain.summary}${plain.terms}${why}\n\nTechnical: ${what}\n${shown}\n\nAllow?`;
    const ask = () => {
      if (document.visibilityState === "hidden") return "unshown";
      const started = performance.now();
      if (ownConfirm(text)) return "yes";
      return performance.now() - started < UNSHOWN_MS ? "unshown" : "no";
    };
    return client?.requestUserInteraction ? client.requestUserInteraction(async () => ask()) : ask();
  }


  const RISK_VERBS = ["delete", "remove", "cancel", "unsubscribe", "deactivate", "destroy", "close account"];
  const RISK_STEMS = ["מחק(?!ר)", "מחוק", "מחיק", "ביטול", "בטל(?!פ)", "הסר(?!ט)"];
  const MONEY_WORDS = ["pay", "buy", "purchase", "checkout", "check out", "refund", "transfer", "withdraw",
    "שלם", "שלמו", "קנה", "קנו", "ושלם", "ושלמו", "וקנה", "וקנו"];
  const MONEY_STEMS = ["תשלו(?:ם|מ)", "רכיש", "רכש", "לרכוש", "לשלם", "לקנות", "קנייה", "קניה", "קניית"];
  const LETTER = "[\\p{L}\\p{N}]";
  const escapeForRegExp = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const RISKY = new RegExp(
    `(?<!${LETTER})(?:(?:${[...RISK_VERBS, ...MONEY_WORDS].map((w) => escapeForRegExp(w).replaceAll(" ", " ?")).join("|")})(?!${LETTER})` +
    `|[והבלמכש]{0,2}(?:${[...RISK_STEMS, ...MONEY_STEMS].join("|")})${LETTER}{0,15})`,
    "u",
  );
  const MAX_RISK_TEXT = 10000;
  const MAX_RISK_TEXTS = 2000;                                     // a flat body of hundreds of fields is read whole
  const MAX_RISK_DEPTH = 32;
  const TOO_MUCH_TO_CHECK = "it has more text than the loader reads to check it";

  function riskyWord(texts) {
    const given = texts.filter((text) => typeof text === "string" && text !== "");
    for (const text of given.slice(0, MAX_RISK_TEXTS)) {
      const words = text.slice(0, MAX_RISK_TEXT).replace(/\p{M}+/gu, "").replace(/(?<=[a-z0-9])(?=[A-Z])/g, " ")
        .replace(/[^\p{L}\p{N}]+/gu, " ").toLowerCase();
      const found = words.match(RISKY);
      if (found) return `it says "${found[0]}"`;
    }
    if (given.length > MAX_RISK_TEXTS || given.some((text) => text.length > MAX_RISK_TEXT)) return TOO_MUCH_TO_CHECK;
    return undefined;
  }

  function readable(text) {
    return text.replace(/(?:%[0-9A-Fa-f]{2})+/g, (run) => {
      try { return decodeURIComponent(run); } catch { return run; }
    });
  }

  const addressWords = (url) => readable(url.pathname + url.search);

  function templateTexts(template, out = [], depth = 0) {
    if (out.cut) return out;
    if (depth > MAX_RISK_DEPTH || out.length > MAX_RISK_TEXTS) {
      out.cut = true;
      return out;
    }
    if (typeof template === "string") out.push(template.replace(PLACEHOLDER, " "));
    else if (Array.isArray(template)) template.forEach((t) => templateTexts(t, out, depth + 1));
    else if (isObject(template)) {
      for (const [key, value] of Object.entries(template)) {
        out.push(key);
        templateTexts(value, out, depth + 1);
      }
    }
    return out;
  }

  function riskOfRequest(request) {
    const method = String(request.method ?? "").toUpperCase();
    if (method === "DELETE") return "it is a DELETE request";
    if (method === "GET") return undefined;
    const query = templateTexts(request.query ?? {});
    const body = templateTexts(request.body);
    const path = readable(String(request.path ?? "").replace(PLACEHOLDER, " "));
    return riskyWord([path, ...query, ...body]) ?? (query.cut || body.cut ? TOO_MUCH_TO_CHECK : undefined);
  }

  const ownLabels = (el) => [attr(el, "aria-label"), attr(el, "title"), attr(el, "value"), attr(el, "alt")];

  function labelsOf(el) {
    const icons = queryAll(el, "img[alt]").slice(0, 20).map((img) => attr(img, "alt"));
    return [el.innerText ?? el.textContent, ...ownLabels(el), ...icons];
  }

  const getterOf = (proto, name) => Object.getOwnPropertyDescriptor(proto, name).get;
  function formItSubmits(el) {
    if (el instanceof HTMLButtonElement) {
      return getterOf(HTMLButtonElement.prototype, "type").call(el) === "submit" ? getterOf(HTMLButtonElement.prototype, "form").call(el) : null;
    }
    if (el instanceof HTMLInputElement) {
      const type = getterOf(HTMLInputElement.prototype, "type").call(el);
      return type === "submit" || type === "image" ? getterOf(HTMLInputElement.prototype, "form").call(el) : null;
    }
    return null;
  }

  const USER_STEP = "data-poppy-user-step";
  const ONLY_PERSON = {
    interaction: `is marked ${USER_STEP}="interaction" by the site: only the person may change it`,
    submission: `would send what the site marked ${USER_STEP}: only the person may send it`,
  };
  const getRootNode = Node.prototype.getRootNode;
  const parentOf = getterOf(Node.prototype, "parentElement");
  const slotOf = getterOf(Element.prototype, "assignedSlot");
  const hostOf = getterOf(ShadowRoot.prototype, "host");
  const matchesOf = Element.prototype.matches;
  const rootOf = (node) => getRootNode.call(node);
  const composedParent = (node) => {
    const up = slotOf.call(node) ?? parentOf.call(node);
    if (up) return up;
    const root = rootOf(node);
    return root instanceof ShadowRoot ? hostOf.call(root) : null;
  };
  const closestComposed = (el, selector) => {
    for (let node = el; node; node = composedParent(node)) if (matchesOf.call(node, selector)) return node;
    return null;
  };
  function userStep(el) {
    let mark = null;
    for (let node = el; node; node = composedParent(node)) {
      const value = node instanceof Element ? attr(node, USER_STEP) : null;
      if (value === null) continue;
      if (value.trim().toLowerCase() !== "submission") return "interaction";
      mark = "submission";
    }
    return mark;
  }
  function isField(el) {
    if (el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement) return true;
    if (!(el instanceof HTMLInputElement)) return false;
    const type = getterOf(HTMLInputElement.prototype, "type").call(el);
    return TEXT_FIELD_TYPES.has(type) || type === "radio" || type === "checkbox";
  }
  function onlyFills(el) {
    if (el instanceof HTMLInputElement || el instanceof HTMLSelectElement || el instanceof HTMLTextAreaElement
      || el instanceof HTMLButtonElement) return isField(el);
    const holder = el.closest("label, summary");
    if (!holder) return false;
    const control = el.closest('a[href], button, [role="button"], [role="link"]');
    if (control && holder.contains(control)) return false;
    if (holder.localName === "summary") return true;
    return holder instanceof HTMLLabelElement && isField(holder.control);
  }
  const sendMarked = (form) => Boolean(userStep(form))
    || queryAll(rootOf(form), "button, input").some((el) => formItSubmits(el) === form && userStep(el))
    || [...getterOf(HTMLFormElement.prototype, "elements").call(form)].some((el) => userStep(el) === "submission");
  function formItResets(el) {
    const proto = el instanceof HTMLButtonElement ? HTMLButtonElement.prototype : el instanceof HTMLInputElement ? HTMLInputElement.prototype : null;
    return proto && getterOf(proto, "type").call(el) === "reset" ? getterOf(proto, "form").call(el) : null;
  }
  const resetMarked = (form) => userStep(form) === "interaction"
    || [...getterOf(HTMLFormElement.prototype, "elements").call(form)].some((el) => userStep(el) === "interaction");
  const formRefusal = (form) => `the form ${userStep(form) === "interaction" ? ONLY_PERSON.interaction : ONLY_PERSON.submission}`;

  const PASS_LEAVES = "it takes your login pass to another site";
  function passLeaves(request) {
    if (request.auth !== true) return false;
    const path = String(request.path ?? "");
    return ["x", "1"].some((v) => {
      try { return new URL(path.replace(PLACEHOLDER, v), location.origin).origin !== location.origin; } catch { return /\{\{\w+\}\}/.test(path); }
    });
  }

  function riskOfTool(tool) {
    const action = tool.action ?? {};
    if (action.type === "api_call") return riskOfRequest(action.request ?? {}) ?? (passLeaves(action.request ?? {}) ? PASS_LEAVES : undefined);
    if (action.type === "bridge_call") return riskyWord([String(action.method ?? "")]);
    return undefined;
  }

  const agentSignal = (client) => (client?.signal instanceof AbortSignal ? client.signal : undefined);
  const wasCancelled = (client) => agentSignal(client)?.aborted === true;

  function callSignal(client) {
    const deadline = AbortSignal.timeout(FETCH_TIMEOUT_MS);
    const agent = agentSignal(client);
    return agent && typeof AbortSignal.any === "function" ? AbortSignal.any([deadline, agent]) : deadline;
  }

  async function readCapped(res, limit) {
    if (!res.body) return { text: "", complete: true };
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let text = "";
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return { text: text + decoder.decode(), complete: true };
        text += decoder.decode(value, { stream: true });
        if (text.length > limit) return { text, complete: false };
      }
    } finally {
      reader.cancel().catch(() => {});
    }
  }


  function readCookie(name) {
    for (const pair of document.cookie.split(";")) {
      const eq = pair.indexOf("=");
      if (eq === -1 || pair.slice(0, eq).trim() !== name) continue;
      const raw = pair.slice(eq + 1).trim();
      try { return decodeURIComponent(raw); } catch { return raw; }
    }
    return undefined;
  }

  function readCsrf({ from, name }) {
    if (from === "cookie") return readCookie(name);
    if (from === "meta") return document.querySelector(`meta[name="${CSS.escape(name)}"]`)?.content;
    if (from === "input") return document.querySelector(`input[name="${CSS.escape(name)}"]`)?.value;
    return undefined;
  }

  const HEADER_NAME = /^[A-Za-z0-9!#$&'*+.^_`|~-]+$/;
  const RESERVED_HEADERS = new Set([
    "host", "cookie", "cookie2", "accept-charset", "content-type", "content-length", "origin", "referer", "user-agent", "accept",
    "accept-encoding", "connection", "authorization", "transfer-encoding", "set-cookie",
    "access-control-request-method", "access-control-request-headers", "dnt", "via", "upgrade",
    "expect", "keep-alive", "te", "trailer", "date", "x-http-method", "x-http-method-override",
    "x-method-override",
  ]);
  const RESERVED_HEADER_PREFIXES = ["sec-", "proxy-", "access-control-request-"];
  function isUsableHeader(key) {
    if (typeof key !== "string" || !HEADER_NAME.test(key)) return false;
    const lower = key.toLowerCase();
    return !RESERVED_HEADERS.has(lower) && !RESERVED_HEADER_PREFIXES.some((p) => lower.startsWith(p));
  }

  const CSRF_MASK = "[csrf-token]";
  const SECRET_MASK = "[secret]";  // the login pass, and secrets found by their shape
  const MIN_SCRUB_CHARS = 6;
  const replaceAll = (text, find, by) => text.split(find).join(by);
  const jsonEscaped = (text) => ownStringify(text).slice(1, -1);

  const htmlEscaped = (text) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const htmlNamed = (text) => text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const lowerHex = (text) => text.replace(/%[0-9A-F]{2}/g, (m) => m.toLowerCase());
  function tokenForms(token) {
    const forms = new Set();
    try { forms.add(encodeURIComponent(token)); } catch { /* no %-encoded form */ }
    forms.add(new URLSearchParams([["", token]]).toString().slice(1));
    for (const form of [...forms]) forms.add(lowerHex(form));
    const wellFormed = token.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "\uFFFD");
    let layer = new Set();
    for (const base of [token, wellFormed]) {
      for (const text of [base, htmlEscaped(base), htmlNamed(base), htmlNamed(base).replaceAll("&#39;", "&apos;")]) {   // &apos; too (#581)
        layer.add(text);
        layer.add(text.replaceAll("/", "\\/"));
      }
    }
    for (let level = 0; level < 3; level++) {
      layer.forEach((text) => forms.add(text));
      const next = new Set();
      layer.forEach((text) => {
        const escaped = jsonEscaped(text);
        next.add(escaped);
        next.add(escaped.replaceAll("/", "\\/"));
      });
      layer = next;
    }
    forms.delete("");
    return [...forms].sort((a, b) => b.length - a.length);
  }

  const scrubText = (text, forms, mask) => forms.reduce((out, form) => replaceAll(out, form, mask), text);

  function scrubValue(value, forms, numberLike, mask) {
    if (typeof value === "string") return scrubText(value, forms, mask);
    if (numberLike && typeof value === "number") {
      const printed = String(value);
      return scrubText(printed, forms, mask) === printed ? value : mask;
    }
    if (Array.isArray(value)) return value.map((v) => scrubValue(v, forms, numberLike, mask));
    if (isObject(value)) {
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [scrubText(k, forms, mask), scrubValue(v, forms, numberLike, mask)]));
    }
    return value;
  }

  const unescapeU = (text) => text.replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
  function scrubPlain(text, forms, mask) {
    const decoded = unescapeU(text);
    const found = scrubText(decoded, forms, mask);
    return found === decoded ? scrubText(text, forms, mask) : found;
  }

  const NUMBER_LIKE = /^[-+0-9.eE]+$/;

  const formsOf = (secrets) => [...new Set(secrets.flatMap(tokenForms))].sort((a, b) => b.length - a.length);

  const scrubMargin = (secrets) => 6 * Math.max(0, ...formsOf(secrets).map((form) => form.length));

  function scrubAnswer(text, secrets, mask) {
    const forms = formsOf(secrets);
    const clean = scrubText(text, forms, mask);
    const numberLike = secrets.some((secret) => NUMBER_LIKE.test(secret));
    for (const candidate of [clean, text]) {
      if (candidate === text && numberLike && clean !== text) break;
      let parsed;
      try {
        parsed = ownParse(candidate);
      } catch (error) {
        if (error instanceof RangeError) return mask;
        continue;
      }
      try { return scrubValue(parsed, forms, numberLike, mask); } catch { return mask; }
    }
    return scrubPlain(text, forms, mask);
  }


  const JWT = /(?<![\w-])eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?/g;
  const SCHEME_TOKEN = /\b(Bearer|Basic)(\s+)([\w~+/.=-]{8,})/gi;
  function schemeToken(match, scheme, space, token) {
    let hidden = /\d/.test(token);
    if (/^basic$/i.test(scheme)) {
      try { hidden = atob(token).includes(":"); } catch { hidden = false; }
    }
    return hidden ? `${scheme}${space}${SECRET_MASK}` : match;
  }
  const SECRET_HEADER = /\b((?:http_)?(?:(?:proxy[-_])?authorization|set[-_]cookie|cookie|x[-_]api[-_]key|x[-_]auth[-_]token|x[-_]x?csrf[-_]token|x[-_]xsrf[-_]token))(["']?[ \t]*:[ \t]*["']?)([^"'\\\r\n<]+)/gi;
  const SECRET_PAIR = /(?<![a-z])(password|passwd|passphrase|client[-_]?secret|secret(?:[-_]?access)?(?:[-_]?key)?|api[-_]?(?:key|token)|access[-_]?token|refresh[-_]?token|id[-_]?token|auth[-_]?token|session[-_]?(?:id|token)|sessid|phpsessid|jsessionid|asp\.net_sessionid|connect\.sid|laravel_session|private[-_]?key)(["']?[ \t]*[:=][ \t]*["']?)([^\s"'\\&<>,;}]{4,})/gi;
  const SECRET_KEYS = new Set(["passwd", "passphrase", "apikey", "xapikey", "apitoken", "accesstoken", "refreshtoken",
    "idtoken", "authtoken", "xauthtoken", "sessionid", "sessid", "phpsessid", "jsessionid", "sessiontoken",
    "privatekey", "authorization", "proxyauthorization"]);
  const SECRET_KEY_ENDS = ["password", "secret", "secretkey", "secretaccesskey", "cookie", "cookies"];
  const MIN_COOKIE_CHARS = 16;
  const MAX_SHAPE_DEPTH = 64;

  const MASKS = [SECRET_MASK, CSRF_MASK];
  function isSecretKey(key) {
    const k = key.toLowerCase().replace(/[-_]/g, "");
    return SECRET_KEYS.has(k) || SECRET_KEY_ENDS.some((end) => k.endsWith(end));
  }
  const hidesValue = (v) => (typeof v === "string" && v !== "" && !MASKS.includes(v)) || typeof v === "number"
    || (Array.isArray(v) && v.length > 0) || (isObject(v) && Object.keys(v).length > 0);
  const JSON_KEY = /"((?:[^"\\]|\\.){1,200})"\s*:/g;
  const hasSecretKey = (json) => [...json.matchAll(JSON_KEY)].some((m) => isSecretKey(m[1]));

  function readableCookies() {
    const values = new Set();
    let jar = "";
    try { jar = document.cookie; } catch { /* a sandboxed page has no cookies */ }
    for (const pair of jar.split(";")) {
      const eq = pair.indexOf("=");
      if (eq === -1) continue;
      const raw = pair.slice(eq + 1).trim();
      let decoded = raw;
      try { decoded = decodeURIComponent(raw); } catch { /* not %-encoded */ }
      for (const value of [raw, decoded]) {
        if (value.length >= MIN_COOKIE_CHARS && !/["\\\x00-\x1F]/.test(value)) values.add(value);
      }
    }
    return [...values].sort((a, b) => b.length - a.length);
  }

  function shapeText(text, cookies) {
    return cookies.reduce((out, cookie) => replaceAll(out, cookie, SECRET_MASK), text)
      .replace(SECRET_HEADER, `$1$2${SECRET_MASK}`)
      .replace(JWT, SECRET_MASK)
      .replace(SCHEME_TOKEN, schemeToken)
      .replace(SECRET_PAIR, `$1$2${SECRET_MASK}`);
  }

  function scrubShapes(value, cookies, depth = 0) {
    if (typeof value === "string") return shapeText(value, cookies);
    if (value === null || typeof value !== "object") return value;
    if (depth >= MAX_SHAPE_DEPTH) {
      let json;
      try { json = ownStringify(value); } catch { return SECRET_MASK; }
      return shapeText(json, cookies) === json && !hasSecretKey(json) ? value : SECRET_MASK;
    }
    if (Array.isArray(value)) return value.map((v) => scrubShapes(v, cookies, depth + 1));
    const taken = new Set(Object.keys(value));
    return Object.fromEntries(Object.entries(value).map(([k, v]) => {
      let key = shapeText(k, cookies);
      if (key !== k) {
        for (let n = 2; taken.has(key); n++) key = `${shapeText(k, cookies)} ${n}`;
        taken.add(key);
      }
      return [key, isSecretKey(k) && hidesValue(v) ? SECRET_MASK : scrubShapes(v, cookies, depth + 1)];
    }));
  }


  const HIDDEN_CHARS = /[\u200B-\u200F\u202A-\u202E\u2060-\u206F\u061C\uFEFF\u180E\u3164\uFFA0\u{E0000}-\u{E007F}]/gu;
  const visible = (text) => text.replace(HIDDEN_CHARS, "");
  const NOT_READABLE = "[not readable]";

  function withoutHidden(value, depth = 0) {
    if (typeof value === "string") return visible(value);
    if (value === null || typeof value !== "object") return value;
    if (depth >= MAX_SHAPE_DEPTH) {                       // too deep to walk: its JSON text is cleaned and read back
      try { return ownParse(visible(ownStringify(value))); } catch { return NOT_READABLE; }
    }
    if (Array.isArray(value)) return value.map((v) => withoutHidden(v, depth + 1));
    const taken = new Set(Object.keys(value));
    return Object.fromEntries(Object.entries(value).map(([k, v]) => {
      let key = visible(k);
      if (key !== k) {
        for (let n = 2; taken.has(key); n++) key = `${visible(k)} ${n}`;
        taken.add(key);
      }
      return [key, withoutHidden(v, depth + 1)];
    }));
  }

  const NOT_READ = new Set(["head", "script", "style", "noscript", "template", "svg", "nav", "header", "footer"]);
  const PAGE_PARTS = new Set(["nav", "header", "footer"]);
  const TAG_HERE = /<!--|<(?:\/?[a-z]|!doctype|\?xml)(?:[^<>"']|"[^"]*"|'[^']*')*>/iy;
  const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'", apos: "'", nbsp: " " };
  function pageText(html, fragment = false) {
    const lower = html.toLowerCase();
    const parts = [];
    let i = 0;
    while (i < html.length) {
      const open = html.indexOf("<", i);
      if (open === -1) { parts.push(html.slice(i)); break; }
      TAG_HERE.lastIndex = open;
      if (fragment && !TAG_HERE.test(html)) {
        parts.push(html.slice(i, open + 1));
        i = open + 1;
        continue;
      }
      parts.push(html.slice(i, open), " ");
      if (html.startsWith("<!--", open)) {
        const end = html.startsWith("<!-->", open) ? open + 2 : html.startsWith("<!--->", open) ? open + 3 : html.indexOf("-->", open + 4);
        if (end === -1) break;
        i = end + 3;
        continue;
      }
      const close = fragment ? TAG_HERE.lastIndex - 1 : html.indexOf(">", open);
      if (close === -1) break;
      const name = /^<([a-z0-9]+)/i.exec(html.slice(open, Math.min(close, open + 20)))?.[1]?.toLowerCase();
      i = close + 1;
      if (name && NOT_READ.has(name) && !(fragment && PAGE_PARTS.has(name))) {
        const end = lower.indexOf(`</${name}`, i);
        if (end === -1) break;
        const after = html.indexOf(">", end);
        if (after === -1) break;
        i = after + 1;
      }
    }
    return parts.join("").replace(/&(amp|lt|gt|quot|#39|apos|nbsp);/g, (_, name) => ENTITIES[name]).replace(/\s+/g, " ").trim();
  }

  const MAX_ERROR_CHARS = 2000;
  const NOTHING_SEEN = { raw: undefined, json: false, forms: [], mask: CSRF_MASK };
  const cleanPageText = (raw, seen, fragment) => shapeText(scrubText(visible(pageText(raw, fragment)), seen.forms, seen.mask), readableCookies());
  function shortenError(result, res, seen = { ...NOTHING_SEEN, raw: result.data }) {
    const html = !seen.json && (/html/i.test(res.headers.get("content-type") ?? "")
      || (typeof result.data === "string" && /^\s*</.test(result.data)));
    if (res.status >= 500 && html) {
      delete result.data;
      result.data_omitted = "html error page";
      return;
    }
    if (html && typeof seen.raw === "string") result.data = cleanPageText(seen.raw, seen);
    const text = typeof result.data === "string" ? result.data : ownStringify(result.data);
    if (text !== undefined && text.length > MAX_ERROR_CHARS) {
      result.data = text.slice(0, MAX_ERROR_CHARS);
      result.truncated = true;
    }
  }

  const WEB_PAGE_NOTE = "the site answered with a web page, not data (a login page, or the site's own page for an address it " +
    `does not know?): data is the page's text, at most ${MAX_ERROR_CHARS.toLocaleString("en")} characters`;
  function isWholePage(text) {
    let i = 0;
    const space = () => { while (i < text.length && /\s/.test(text[i])) i++; };
    for (space(); ; space()) {
      let end;
      if (text.startsWith("<?", i)) end = text.indexOf("?>", i + 2) + 2;
      else if (text.startsWith("<!-->", i)) end = i + 5;
      else if (text.startsWith("<!--->", i)) end = i + 6;
      else if (text.startsWith("<!--", i)) end = text.indexOf("-->", i + 4) + 3;
      else break;
      if (end < i + 4) return false;                       // never closed
      i = end;
    }
    return /^<(?:!doctype\s+html|html)[\s>]/i.test(text.slice(i, i + 100));   // not "<!doctype htmlx>"
  }
  function asPageText(result, res, seen) {
    if (seen.json || typeof seen.raw !== "string" || !isWholePage(seen.raw)) return;
    const text = cleanPageText(seen.raw, seen);
    result.web_page = true;
    result.note = WEB_PAGE_NOTE;
    result.data = text.slice(0, MAX_ERROR_CHARS);
    if (text.length > MAX_ERROR_CHARS) result.truncated = true;
  }

  const HTML_TAG = /<!--|<\/?[a-z][^<>]*>/i;                // no "<" inside a tag, so many "<" cost one pass
  function withoutHtml(value, seen, depth = 0) {
    if (typeof value === "string") {
      const shown = visible(value);                         // first: a hidden character can split a tag
      return HTML_TAG.test(shown) ? cleanPageText(shown, seen, true) : value;
    }
    if (value === null || typeof value !== "object" || depth >= MAX_SHAPE_DEPTH) return value;
    if (Array.isArray(value)) return value.map((v) => withoutHtml(v, seen, depth + 1));
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, withoutHtml(v, seen, depth + 1)]));
  }
  const FIELDS_GONE = "the answer of the site does not have the fields of this tool: the site may have changed";
  function pickFields(result, tool, seen) {
    const { output } = tool.action;
    const fields = Object.entries(output.fields);
    const data = scrubShapes(withoutHidden(result.data), readableCookies());
    const from = output.from === undefined ? data : valueAt(data, visible(output.from));
    const list = Array.isArray(from);
    if (from === null || (list && from.length === 0)) {
      result.data = from;
      return;
    }
    const missing = new Set(fields.map(([name]) => name));
    const pick = (item) => Object.fromEntries(fields.flatMap(([name, path]) => {
      const value = isObject(item) ? valueAt(item, visible(path)) : undefined;
      if (value === undefined) return [];
      missing.delete(name);
      return [[name, withoutHtml(value, seen)]];
    }));
    if (list) result.data = from.map(pick);
    else result.data = isObject(from) ? pick(from) : null;
    if (missing.size) result.missing_fields = [...missing];
    if (missing.size === fields.length && tool.action.request.method === "GET" && onlyReads(tool)) {
      delete result.data;
      result.ok = false;
      result.error = FIELDS_GONE;
    }
  }

  function redirectedTo(address, manifest) {
    let url;
    try { url = new URL(address); } catch { return undefined; }
    const ours = url.origin === location.origin;
    if (!ours && ![...(manifest.origins ?? []), ...(manifest.endpoint_allowlist ?? [])].includes(url.origin)) return "(another site)";
    const known = new Set();
    for (const tool of manifest.tools ?? []) {
      const { request, navigate_to: to } = tool.action ?? {};
      for (const path of [...(Array.isArray(tool.available_on) ? tool.available_on : []), request?.path, to]) {
        if (typeof path !== "string") continue;
        for (const part of path.split(/[?#]/, 1)[0].split("/")) if (segmentParts(part).every((p) => p !== null)) known.add(part);
      }
    }
    const path = url.pathname.split("/").map((part) => {
      let plain;
      try { plain = decodeURIComponent(part); } catch { return "…"; }
      return part === "" || known.has(part) || known.has(plain) ? plain : "…";
    }).join("/");
    return ((ours ? "" : url.origin) + path).slice(0, 120);
  }

  const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const isFlat = (body) => isObject(body) && Object.values(body).every((v) => v === null || typeof v !== "object");

  const CSRF_KEY = /csrf|xsrf|authenticity_token|__requestverificationtoken|^_token$/i;
  const MAX_BODY_DEPTH = 8;

  function bodyKeyError(value, template, depth) {
    if (value === null || typeof value !== "object") return undefined;
    const literal = depth === undefined && template !== null && typeof template === "object";
    const level = literal ? undefined : (depth ?? 0);
    if (level >= MAX_BODY_DEPTH) return "body is nested too deeply to check for a csrf token";
    const next = literal ? undefined : level + 1;
    if (Array.isArray(value)) {
      for (let i = 0; i < value.length; i++) {
        const error = bodyKeyError(value[i], literal && Array.isArray(template) ? template[i] : undefined, next);
        if (error) return error;
      }
      return undefined;
    }
    const known = literal && isObject(template) ? template : {};
    for (const [k, v] of Object.entries(value)) {
      const inTemplate = Object.hasOwn(known, k);
      if (!inTemplate && CSRF_KEY.test(k)) return "body key not in the manifest looks like a csrf token";
      const error = bodyKeyError(v, inTemplate ? known[k] : undefined, next);
      if (error) return error;
    }
    return undefined;
  }

  function formBody(body) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(body)) {
      if (v !== null) params.append(k, String(v));
    }
    return params;
  }

  const isTimeout = (err) => err?.name === "TimeoutError" || err?.name === "AbortError";


  const MAX_SECRET_CHARS = 8192;
  const HEADER_VALUE = /^[\x21-\x7E](?:[\x20-\x7E]*[\x21-\x7E])?$/;  // printable ASCII, no edge spaces
  const JSON_PATH = /^[^.\s]+(?:\.[^.\s]+)*$/;
  const SAME_ORIGIN_PATH = /^\/(?![/\\])\S*$/;
  const PAGE_SOURCES = ["cookie", "meta", "local_storage", "session_storage"];
  const CHANGING_METHODS = ["POST", "PUT", "PATCH", "DELETE"];
  const ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];

  class AuthError extends Error {
    constructor(message, loginRequired = false) {
      super(message);
      this.loginRequired = loginRequired;
    }
  }

  const isPassHeader = (name) =>
    typeof name === "string" && name.length <= 64 &&
    (isUsableHeader(name) || (HEADER_NAME.test(name) && name.toLowerCase() === "authorization"));

  function sourceError(source) {
    if (!isObject(source)) return "is not an object";
    if (source.from === "request") {
      if (source.method !== "GET" && source.method !== "POST") return "request method must be GET or POST";
      if (typeof source.path !== "string" || !SAME_ORIGIN_PATH.test(source.path) || source.path.includes("\\")) {
        return "request path must be a same-origin path";
      }
      const keys = isObject(source.read) ? Object.keys(source.read) : [];
      if (keys.length !== 1 || (keys[0] !== "json" && keys[0] !== "header")) return "read needs exactly one of json and header";
      if (keys[0] === "json" && !(typeof source.read.json === "string" && JSON_PATH.test(source.read.json))) return "read.json is not a dotted path";
      if (keys[0] === "header" && !(typeof source.read.header === "string" && HEADER_NAME.test(source.read.header))) return "read.header is not a header name";
      if (source.csrf !== undefined) {
        const c = source.csrf;
        if (!isObject(c) || !["cookie", "meta", "input"].includes(c.from) || typeof c.name !== "string" || !c.name) return "csrf is not a csrf block";
        if (c.send_as !== "header" || !isUsableHeader(c.key)) return "csrf of a login pass request must go in a usable header";
      }
      if (source.body !== undefined) {
        if (source.encoding === "form" && !isFlat(source.body)) return "a form body must be flat";
        if (ownStringify(source.body).includes("{{")) return "body takes no placeholder";
      }
      return undefined;
    }
    if (PAGE_SOURCES.includes(source.from)) {
      if (typeof source.name !== "string" || !source.name || source.name.length > 256) return "name is missing";
      if (source.json !== undefined && !(typeof source.json === "string" && JSON_PATH.test(source.json))) return "json is not a dotted path";
      return undefined;
    }
    return "from is not a known source";
  }

  function authDefinitionError(auth) {
    if (!isObject(auth)) return "auth is not an object";
    const bad = sourceError(auth.token);
    if (bad) return `token ${bad}`;
    if (!isObject(auth.send) || !isPassHeader(auth.send.header)) return "send.header is not a usable header name";
    const prefix = auth.send.prefix;
    if (prefix !== undefined && !(typeof prefix === "string" && prefix.length <= 32 && /^[\x20-\x7E]*$/.test(prefix))) return "send.prefix is not plain text";
    const renew = auth.renew_on;
    if (renew !== undefined && !(Array.isArray(renew) && renew.length >= 1 && renew.length <= 8 &&
        renew.every((s) => Number.isInteger(s) && s >= 400 && s <= 599))) return "renew_on is not a list of statuses";
    if (auth.send_to !== undefined && !(Array.isArray(auth.send_to) && auth.send_to.every((o) => typeof o === "string"))) return "send_to is not a list of origins";
    if (auth.extra_headers !== undefined) {
      const extras = auth.extra_headers;
      if (!Array.isArray(extras) || extras.length > 8) return "extra_headers is not a short list";
      const names = new Set([auth.send.header.toLowerCase()]);
      for (const extra of extras) {
        if (!isObject(extra) || !isUsableHeader(extra.name)) return "an extra header has no usable name";
        if (names.has(extra.name.toLowerCase())) return `header ${extra.name} is named twice`;
        names.add(extra.name.toLowerCase());
        const problem = sourceError(extra.value);
        if (problem) return `extra header ${extra.name}: ${problem}`;
        if (extra.on_methods !== undefined && !(Array.isArray(extra.on_methods) && extra.on_methods.every((m) => ALL_METHODS.includes(m)))) {
          return `extra header ${extra.name}: on_methods is not a list of methods`;
        }
      }
    }
    return undefined;
  }

  const renewOn = (auth) => auth.renew_on ?? [401];

  const mayGetPass = (origin, auth, manifest) =>
    origin === location.origin || ((auth.send_to ?? []).includes(origin) && isAllowed(new URL(origin), manifest));

  function valueAt(value, path) {
    for (const key of path.split(".")) {
      if (value === null) return null;
      if (typeof value !== "object" || !Object.hasOwn(value, key)) return undefined;
      value = value[key];
    }
    return value;
  }

  function jsonAt(text, path) {
    let value;
    try { value = valueAt(ownParse(text), path); } catch { return undefined; }
    return typeof value === "string" || typeof value === "number" ? String(value) : undefined;
  }

  function pageSourceValue(source) {
    let value;
    try {
      if (source.from === "cookie") value = readCookie(source.name);
      else if (source.from === "meta") value = document.querySelector(`meta[name="${CSS.escape(source.name)}"]`)?.content;
      else value = (source.from === "local_storage" ? window.localStorage : window.sessionStorage).getItem(source.name);
    } catch { value = undefined; }
    if (typeof value !== "string" || value === "") return undefined;
    return source.json === undefined ? value : jsonAt(value, source.json);
  }

  async function requestSourceValue(source, more, signal) {
    const url = new URL(source.path, location.origin);
    if (url.origin !== location.origin) throw new AuthError("the login pass request must stay on this site");
    const headers = { ...more };
    let payload;
    if (source.csrf) {
      const csrfToken = readCsrf(source.csrf);
      if (!csrfToken) throw new AuthError("csrf token for the login pass request not found", true);
      headers[source.csrf.key] = csrfToken;
    }
    if (source.body !== undefined && source.method === "POST") {
      if (source.encoding === "form") {
        payload = formBody(source.body);
      } else {
        headers["Content-Type"] = "application/json";
        payload = ownStringify(source.body);
      }
    }
    let res;
    try {
      res = await ownFetch(url, { method: source.method, credentials: "same-origin", headers, body: payload, signal, redirect: "manual" });
      if (res.type === "opaqueredirect") throw new AuthError("the login pass request was redirected, so it was not followed");
      if (res.status === 401 || res.status === 403) {
        throw new AuthError(`the site answered ${res.status} to the login pass request`, true);
      }
      if (!res.ok) throw new AuthError(`the site answered ${res.status} to the login pass request`);
      if (source.read.header !== undefined) return res.headers.get(source.read.header) ?? undefined;
      const { text, complete } = await readCapped(res, MAX_RESULT_CHARS);
      if (!complete || text.length > MAX_RESULT_CHARS) throw new AuthError("the answer to the login pass request is too large");
      return jsonAt(text, source.read.json);
    } catch (error) {
      if (error instanceof AuthError) throw error;
      if (isTimeout(error)) throw new AuthError("timeout reading the login pass");
      throw new AuthError("could not read the login pass");
    } finally {
      if (res?.body && !res.body.locked) res.body.cancel().catch(() => {});
    }
  }

  function usableSecret(value, what) {
    if (value === undefined || value === "") throw new AuthError(`${what} not found`, true);
    if (value.length > MAX_SECRET_CHARS || !HEADER_VALUE.test(value)) throw new AuthError(`${what} is not a usable header value`);
    return value;
  }

  const authState = { token: undefined, tokenAt: 0, extras: new Map(), extrasFor: undefined, flights: new Map(),
    login: [], loginSeen: [], loginGen: 0, tokenGen: -1 };

  function sharedRead(key, read, client) {
    let flight = authState.flights.get(key);
    if (!flight) {
      flight = read(AbortSignal.timeout(FETCH_TIMEOUT_MS)).finally(() => authState.flights.delete(key));
      authState.flights.set(key, flight);
    }
    const signal = agentSignal(client);
    return signal ? raceAbort(flight, signal) : flight;
  }

  async function sourceValue(source, more, signal) {
    return source.from === "request" ? requestSourceValue(source, more, signal) : pageSourceValue(source);
  }

  function loginSources(manifest) {
    const sources = [];
    const add = (source) => {
      if (!isObject(source) || !PAGE_SOURCES.includes(source.from) || typeof source.name !== "string") return;
      if (!sources.some((s) => s.from === source.from && s.name === source.name)) sources.push({ from: source.from, name: source.name });
    };
    if (isObject(manifest.auth)) {
      add(manifest.auth.token?.csrf);
      for (const extra of Array.isArray(manifest.auth.extra_headers) ? manifest.auth.extra_headers : []) {
        add(extra?.value);
        add(extra?.value?.csrf);                  // the CSRF of an extra header's own request
      }
    }
    for (const tool of manifest.tools) add(tool?.action?.request?.csrf);
    return sources;
  }
  function loginGeneration() {
    const now = authState.login.map((source) => pageSourceValue(source));
    if (now.length !== authState.loginSeen.length || now.some((value, i) => value !== authState.loginSeen[i])) {
      authState.loginSeen = now;
      authState.loginGen += 1;
    }
    return authState.loginGen;
  }
  const passKept = () => authState.token !== undefined && Date.now() - authState.tokenAt < PASS_TTL_MS
    && authState.tokenGen === loginGeneration();

  async function getToken(auth, client) {
    const gen = loginGeneration();
    if (auth.token.from !== "request") return { token: usableSecret(pageSourceValue(auth.token), "login pass"), gen };
    if (passKept()) return { token: authState.token, gen };
    const token = await sharedRead(`token:${gen}`, async (signal) => {
      const read = usableSecret(await sourceValue(auth.token, {}, signal), "login pass");
      if (loginGeneration() === gen) {           // not kept when the login values changed during the read
        authState.token = read;
        authState.tokenAt = Date.now();
        authState.tokenGen = gen;
      }
      return read;
    }, client);
    return { token, gen };
  }

  async function getPass(auth, method, client) {
    const kept = auth.token.from === "request" && passKept();
    const before = authState.token;
    try {
      return await readPass(auth, method, client);
    } catch (error) {
      if (!(kept && error instanceof AuthError && error.loginRequired)) throw error;
      dropPass(before);
      return readPass(auth, method, client);
    }
  }

  async function readPass(auth, method, client) {
    const { token, gen } = await getToken(auth, client);
    const owner = `${gen}:${token}`;
    if (authState.extrasFor !== owner) {
      authState.extras.clear();
      authState.extrasFor = owner;
    }
    const headers = { [auth.send.header]: (auth.send.prefix ?? "") + token };
    const secrets = [token];
    const extras = auth.extra_headers ?? [];
    for (let i = 0; i < extras.length; i++) {
      const extra = extras[i];
      if (!(extra.on_methods ?? CHANGING_METHODS).includes(method)) continue;
      let value = authState.extrasFor === owner ? authState.extras.get(i) : undefined;
      if (value === undefined) {
        value = await sharedRead(`extra:${i}:${owner}`, async (signal) => {
          const found = usableSecret(await sourceValue(extra.value, { [auth.send.header]: headers[auth.send.header] }, signal), `header ${extra.name}`);
          if (authState.extrasFor === owner) authState.extras.set(i, found);
          return found;
        }, client);
      }
      headers[extra.name] = value;
      secrets.push(value);
    }
    return { token, headers, secrets };
  }

  function dropPass(failed) {
    if (authState.token === failed) authState.token = undefined;
    authState.extras.clear();
    authState.extrasFor = undefined;
  }

  function passFailure(error, client) {
    if (wasCancelled(client) || error?.name === "AbortError") return { ok: false, error: "cancelled" };
    if (error instanceof AuthError) {
      return error.loginRequired ? { ok: false, login_required: true, error: error.message } : { ok: false, error: error.message };
    }
    return { ok: false, error: "could not read the login pass" };
  }

  class Redirected extends Error {}
  const REDIRECTED = "the site answered with a redirect, which was not followed; the request was sent and may have been done, so check before sending it again";

  class NotReached extends Error {
    constructor(status) { super("not reached"); this.status = status; }
  }
  const notReached = (tool) => "the request did not reach the site, or its answer could not be read: the site may be down, " +
    "there may be no network, or the browser blocked it (another site's API that does not allow this page, or this page's " +
    `Content-Security-Policy).${onlyReads(tool) ? "" : " It may have reached the site anyway, so check before sending it again."}`;
  const onTheNetwork = (err, status = undefined) => (isTimeout(err) ? err : new NotReached(status));
  const brokenAnswer = (tool, status) => `the site answered ${status}, but the connection broke while its answer was read` +
    (onlyReads(tool) ? "" : "; the request reached the site, so check before sending it again");

  async function runApiCall(tool, input, manifest, client, hold = () => {}) {
    const { request } = tool.action;
    const { csrf } = request;
    const auth = request.auth === true ? manifest.auth : undefined; // its block was checked when the manifest loaded
    const form = request.encoding === "form";
    let url;
    try { url = buildUrl(tool, input); } catch (error) { return { ok: false, error: error.message }; }
    if (!isAllowed(url, manifest)) return { ok: false, error: `blocked: ${url.origin} is not allowed for this site` };

    if (csrf && url.origin !== location.origin) return { ok: false, error: "csrf token only goes to the page origin" };
    if (csrf?.send_as === "header" && !isUsableHeader(csrf.key)) {
      return { ok: false, error: "csrf key is not a usable header name" };
    }
    if (auth && !mayGetPass(url.origin, auth, manifest)) return { ok: false, error: "the login pass is not sent to this origin" };
    if (auth && csrf?.send_as === "header") {
      const names = [auth.send.header, ...(auth.extra_headers ?? []).map((e) => e.name)].map((n) => n.toLowerCase());
      if (names.includes(csrf.key.toLowerCase())) return { ok: false, error: "csrf key is the same header as an auth header" };
    }

    let body = request.body === undefined ? undefined : fill(request.body, input);
    const keyError = bodyKeyError(body, request.body);
    if (keyError) return { ok: false, error: keyError };
    if (csrf?.send_as === "field") {
      body ??= {};
      if (!isObject(body)) return { ok: false, error: "csrf field needs an object body" };
    }
    if (form && body !== undefined && !isFlat(body)) return { ok: false, error: "form body must be flat" };

    const csrfToken = csrf ? readCsrf(csrf) : undefined;
    if (csrf && !csrfToken) return { ok: false, error: "csrf token not found" };

    const method = request.method.toUpperCase();
    let pass;
    if (auth) {
      try { pass = await getPass(auth, method, client); } catch (error) { return passFailure(error, client); }
    }

    const leaves = Boolean(auth) && url.origin !== location.origin;
    const what = leaves
      ? `${tool.name} (${method} ${url.origin}${url.pathname}${url.search}, with your login pass)`
      : `${tool.name} (${method} ${url.pathname}${url.search})`;
    const risk = riskOfRequest(request);
    if (needsApproval(tool) || leaves || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }

    const baseHeaders = {};
    if (csrf) {
      if (csrf.send_as === "header") baseHeaders[csrf.key] = csrfToken;
      else body = { ...body, [csrf.key]: csrfToken };
    }

    let payload;
    if (body !== undefined && form) {
      payload = formBody(body); // fetch sets Content-Type: application/x-www-form-urlencoded
    } else if (body !== undefined) {
      baseHeaders["Content-Type"] = "application/json";
      payload = ownStringify(body);
    }

    const used = csrfToken === undefined ? [] : [csrfToken];
    if (pass) used.push(...pass.secrets);
    const scrubbed = () => used.filter((secret) => secret.length >= MIN_SCRUB_CHARS);

    const send = async (current) => {
      const init = {
        method: request.method,
        credentials: "same-origin",
        headers: { ...baseHeaders, ...current?.headers },
        body: payload,
        signal: callSignal(client),
        redirect: current || csrfToken !== undefined ? "manual" : "follow",
      };
      new OwnRequest(url, init);
      let answer;
      try { answer = await ownFetch(url, init); } catch (err) { throw onTheNetwork(err); }
      if (answer.type === "opaqueredirect") throw new Redirected();
      const margin = scrubMargin(scrubbed());
      let read;
      try { read = await readCapped(answer, MAX_RESULT_CHARS + Math.min(margin, MAX_RESULT_CHARS)); } catch (err) { throw onTheNetwork(err, answer.status); }
      return { res: answer, margin, ...read };
    };

    let res, text, complete, margin;
    try {
      ({ res, text, complete, margin } = await send(pass));
      if (pass && renewOn(auth).includes(res.status)) {
        dropPass(pass.token);
        let fresh;
        try { fresh = await getPass(auth, method, client); } catch (error) { return passFailure(error, client); }
        if (fresh.token !== pass.token) {
          used.push(...fresh.secrets);
          ({ res, text, complete, margin } = await send(fresh));
        }
      }
    } catch (err) {
      if (wasCancelled(client)) return { ok: false, error: "cancelled" };
      if (isTimeout(err)) return { ok: false, error: "timeout" };
      if (err instanceof Redirected) return { ok: false, sent: true, error: REDIRECTED };
      if (err instanceof AuthError) return { ok: false, error: err.message };
      if (err instanceof NotReached) {
        return err.status === undefined ? { ok: false, error: notReached(tool) } : { ok: false, status: err.status, error: brokenAnswer(tool, err.status) };
      }
      throw err;                                   // not the network: execute() answers it and logs it (#579)
    }

    const truncated = !complete || text.length > MAX_RESULT_CHARS;
    const secrets = scrubbed();
    const mask = pass ? SECRET_MASK : CSRF_MASK;
    let data, whole;
    if (truncated) {
      let kept = secrets.length ? scrubPlain(text, formsOf(secrets), mask) : text;
      if (!complete) kept = kept.slice(0, Math.max(0, kept.length - margin));
      whole = kept;     // a page's text is made from all of it (#581): a secret a hidden character split is whole there
      data = kept.slice(0, MAX_RESULT_CHARS);
    } else if (secrets.length) {
      data = scrubAnswer(text, secrets, mask);
    } else {
      try { data = ownParse(text); } catch { data = text; }
    }
    const result = { ok: res.ok, status: res.status, data: scrubShapes(data, readableCookies()) };
    if (truncated) result.truncated = true;
    if (res.redirected) result.redirected_to = redirectedTo(res.url, manifest);     // a redirect that was followed (#581)
    const seen = { raw: whole ?? data, json: /^\s*"/.test(text), forms: secrets.length ? formsOf(secrets) : [], mask };
    if (res.status >= 400) shortenError(result, res, seen);
    else asPageText(result, res, seen);                                 // a whole web page, not data (#581)
    if (isObject(tool.action.output) && res.ok && !result.truncated && !result.web_page) pickFields(result, tool, seen);

    const { navigate_to: navigateTo } = tool.action;
    if (navigateTo && res.ok) {
      let target;
      try { target = buildNavigateUrl(navigateTo, input); } catch { /* the call itself went well: only the move is left out */ }
      if (target?.origin !== location.origin) {
        result.navigate_blocked = true;
      } else {
        result.navigated_to = target.pathname + target.search;
        leaveFor(target, hold);
      }
    }
    return result;
  }


  function raceAbort(promise, signal) {
    return new Promise((resolve, reject) => {
      const onAbort = () => reject(signal.reason ?? new DOMException("aborted", "AbortError"));
      if (signal.aborted) return onAbort();
      signal.addEventListener("abort", onAbort, { once: true });
      promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", onAbort));
    });
  }

  async function runBridgeCall(tool, input, manifest, client, hold = () => {}) {
    const { method, args } = tool.action;
    const bridge = window.__toolBridge;
    if (bridge === null || typeof bridge !== "object") return { ok: false, error: "bridge not available on this page" };
    if (!Object.hasOwn(bridge, method) || typeof bridge[method] !== "function") {
      return { ok: false, error: `bridge method ${method} is not available` };
    }
    const filled = fill(args ?? {}, input);
    const what = `${tool.name} (bridge ${method})`;
    const risk = riskyWord([method]);
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }

    const signal = callSignal(client);
    let value;
    try {
      const work = Promise.resolve().then(() => bridge[method](filled, { signal }));
      hold(work);
      value = await raceAbort(work, signal);
    } catch (err) {
      if (wasCancelled(client)) return { ok: false, error: "cancelled" };
      if (isTimeout(err)) return { ok: false, error: "timeout" };
      return { ok: false, error: "bridge method failed", data: shapeText(visible(String(err?.message ?? err)), readableCookies()).slice(0, 300) };
    }

    if (value === undefined) return { ok: true };
    let json;
    try { json = ownStringify(value); } catch { return { ok: false, error: "bridge result is not JSON" }; }
    if (json === undefined) return { ok: true };                   // a function or a symbol
    if (json.length > MAX_RESULT_CHARS) {
      return { ok: true, data: ownStringify(scrubShapes(ownParse(json), readableCookies())).slice(0, MAX_RESULT_CHARS), truncated: true };
    }
    return { ok: true, data: ownParse(json) };
  }


  const SUBMIT_DELAY_MS = 250;
  const TEXT_FIELD_TYPES = new Set([
    "text", "search", "email", "tel", "url", "number", "date", "time", "datetime-local", "month", "week",
  ]);

  class FormToolError extends Error {
    constructor(message, later = false) {
      super(message);
      this.later = later;
    }
  }
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const qsaDoc = Document.prototype.querySelectorAll;
  const qsaPart = DocumentFragment.prototype.querySelectorAll;
  const qsaEl = Element.prototype.querySelectorAll;
  const plainAll = (root, selector) =>
    [...(root instanceof Document ? qsaDoc : root instanceof DocumentFragment ? qsaPart : qsaEl).call(root, selector)];
  const shadowRootOf = getterOf(Element.prototype, "shadowRoot");
  const shadowsOwn = isBrowsers(shadowRootOf, "get shadowRoot") && isBrowsers(qsaPart, "querySelectorAll");
  const NO_PAGE = document.createDocumentFragment();
  function shadowParts(selector) {
    if (!selector.includes(">>>")) return [selector];
    const parts = [];
    let start = 0, quote = "", depth = 0;
    for (let i = 0; i < selector.length; i++) {
      const c = selector[i];
      if (c === "\\") i++;
      else if (quote) { if (c === quote) quote = ""; }
      else if (c === "/" && selector[i + 1] === "*") { const end = selector.indexOf("*/", i + 2); i = end < 0 ? selector.length : end + 1; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === "[") depth++;
      else if (c === "]") depth = Math.max(0, depth - 1);
      else if (depth === 0 && selector.startsWith(">>>", i)) { parts.push(selector.slice(start, i)); start = i + 3; i += 2; }
    }
    return [...parts, selector.slice(start)];
  }
  const queryAll = (root, selector) => {
    const [first, ...inside] = shadowParts(selector);
    for (const part of inside) plainAll(NO_PAGE, part);       // throws for a part that is not valid
    let found = plainAll(root, first);
    for (const part of inside) {
      found = shadowsOwn ? found.flatMap((host) => { const shadow = shadowRootOf.call(host); return shadow ? plainAll(shadow, part) : []; }) : [];
    }
    return found;
  };
  const attr = (el, name) => Element.prototype.getAttribute.call(el, name);

  const MAX_FALLBACKS = 3;
  const keepSelector = (root, selector) => selector;
  function selectorPicker(tool) {
    const given = tool.action?.fallback_selectors;
    const map = isObject(given) && !needsApproval(tool) ? given : null;
    const used = [];
    const count = (root, selector) => { try { return fieldsOf(root, selector).length; } catch { return -1; } };   // a form field as planField finds it (#690)
    const pick = (root, selector) => {
      const list = map && typeof selector === "string" && Object.hasOwn(map, selector) && Array.isArray(map[selector]) ? map[selector] : [];
      if (list.length === 0 || count(root, selector) !== 0) return selector;
      const other = list.slice(0, MAX_FALLBACKS).find((f) => typeof f === "string" && f.length > 0 && f.length <= 1000 && count(root, f) > 0);
      if (other === undefined) return selector;
      if (!used.some((u) => u.selector === selector && u.fallback === other)) used.push({ selector, fallback: other });
      return other;
    };
    pick.used = used;
    return pick;
  }
  const withFallbacksUsed = (result, pick) => (isObject(result) && pick.used.length ? { ...result, fallbacks_used: [...pick.used] } : result);
  const formCall = (form, name) => HTMLFormElement.prototype[name].call(form);

  function styledChoice(el) {
    if (!(el instanceof HTMLInputElement) || !["radio", "checkbox"].includes(el.type)) return false;
    const parent = el.parentElement;
    const alone = parent && parent.querySelectorAll("input, select, textarea, button").length === 1;
    const near = alone ? [...parent.querySelectorAll(":scope > label")].filter((n) => !n.control || n.control === el) : [];
    return [...(el.labels || []), ...near].some((n) => hiding(n) === null && (n.innerText || "").trim() !== "");
  }
  function hiding(el, settling = false) {
    let faded = false;
    for (let node = composedParent(el); node; node = composedParent(node)) {
      if (attr(node, "aria-hidden") === "true") return "trap";
      const look = getComputedStyle(node);
      faded ||= look.display !== "contents" && Number(look.opacity) === 0;
    }
    if (attr(el, "aria-hidden") === "true") return "trap";
    if (el.getClientRects().length === 0) return "later";
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    if (rect.right <= 0 || rect.bottom <= 0
        || ((rect.width <= 1 || rect.height <= 1 || Number(style.opacity) === 0) && !styledChoice(el))) {
      return settling ? "later" : "trap";
    }
    return faded || style.visibility === "hidden" ? "later" : null;
  }

  function typeInto(el, value, kept, typed) {
    el.dispatchEvent(new FocusEvent("focus", { composed: true }));
    el.dispatchEvent(new FocusEvent("focusin", { bubbles: true, composed: true }));
    const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value")?.set;
    if (setter) setter.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    const outcome = !el.isConnected ? "gone" : kept() ? "ok" : "refused";
    if (typed) el.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, cancelable: true, composed: true, key: "Unidentified" }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return outcome;
  }
  function leaveBox(el) {
    el.dispatchEvent(new FocusEvent("blur", { composed: true }));
    el.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
  }
  const FILL_FAILURE = { refused: "refused the value", gone: "was taken off the page while it was filled" };

  const EDITOR_WAIT_MS = 300;
  const EDITOR_TEXT_PARTS = "p, div, span, li, h1, h2, h3, h4, h5, h6, blockquote, pre";
  const editingHost = (el) => el.closest('[contenteditable]:not([contenteditable="false"])') ?? el;
  const NOT_TYPED = new RegExp("[" + String.fromCharCode(0x200b, 0x200c, 0x200d, 0xfeff) + "]|\\s", "g");
  const plainText = (text) => String(text).replace(NOT_TYPED, "");
  function editorText(host) {
    const copy = host.cloneNode(true);
    for (const part of copy.querySelectorAll('[contenteditable="false"]')) part.remove();
    return plainText(copy.textContent ?? "");
  }
  function typeIntoEditor(host, text, saved) {
    const selection = getSelection();
    saved.active = document.activeElement;
    for (let inner; saved.active instanceof Element && (inner = shadowRootOf.call(saved.active)?.activeElement);) saved.active = inner;
    saved.ranges = selection ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i)) : [];
    saved.quiet = !document.hasFocus();
    host.focus({ preventScroll: true });
    if (saved.quiet) {
      host.dispatchEvent(new FocusEvent("focus", { composed: true }));
      host.dispatchEvent(new FocusEvent("focusin", { bubbles: true, composed: true }));
    }
    const range = document.createRange();
    range.selectNodeContents(host);
    selection?.removeAllRanges();
    selection?.addRange(range);
    const want = plainText(text);
    const before = host.innerHTML;
    if (host.dispatchEvent(new InputEvent("beforeinput", { bubbles: true, cancelable: true, composed: true, inputType: "insertText", data: text }))
        && host.innerHTML === before) {
      let typed = false;
      try { typed = document.execCommand("insertText", false, text); } catch { typed = false; }
      if (!typed) {
        host.textContent = text;
        host.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "insertText", data: text }));
      }
    }
    host.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, cancelable: true, composed: true, key: "Unidentified" }));
    return !host.isConnected ? "gone" : editorText(host) === want ? "ok" : "refused";
  }
  function leaveEditor(host, saved) {
    host.blur();
    if (saved.quiet) {                                    // the window was not in front: no real event came on entry either
      host.dispatchEvent(new FocusEvent("blur", { composed: true }));
      host.dispatchEvent(new FocusEvent("focusout", { bubbles: true, composed: true }));
    }
    try {
      if (saved.active instanceof HTMLElement && saved.active !== document.body && saved.active !== host && saved.active.isConnected) {
        saved.active.focus({ preventScroll: true });
      }
      const selection = getSelection();
      if (selection) {
        selection.removeAllRanges();
        for (const range of saved.ranges ?? []) selection.addRange(range);
      }
    } catch { /* the page moved on: nothing to put back */ }
  }

  function fillPlan(el, value, kept, typed, risk, editor = false) {
    let outcome;
    let emptied = false;
    const saved = {};
    let left = false;
    const look = () => {
      if (outcome === "ok" && (editor ? plainText(value) !== "" && editorText(el) === "" : value !== "" && el.value === "")) emptied = true;
    };
    const plan = {
      el, risk,
      apply: (leave = true) => { outcome = editor ? typeIntoEditor(el, value, saved) : typeInto(el, value, kept, typed); look(); if (leave) plan.leave(); },
      leave: (check = true) => { left = true; if (editor) leaveEditor(el, saved); else leaveBox(el); if (check) look(); },
      finish: editor ? () => { if (!left && saved.ranges !== undefined) { left = true; leaveEditor(el, saved); } } : undefined,
      settle: editor ? async () => {
        const want = plainText(value);
        for (let waited = 0; outcome === "refused" && waited < EDITOR_WAIT_MS; waited += 25) {
          await sleep(25);
          outcome = !el.isConnected ? "gone" : editorText(el) === want ? "ok" : "refused";
        }
        look();
      } : undefined,
      verify: () => outcome === "ok",
      why: () => FILL_FAILURE[outcome] ?? FILL_FAILURE.refused,
      emptied: () => emptied,
    };
    return plan;
  }

  function oneShown(found, fail, failLater, settling) {
    const looks = found.map((el) => hiding(el, settling));
    const shown = found.filter((el, i) => !looks[i]);
    if (shown.length === 1) return shown[0];
    if (shown.length > 1) return fail(`matches ${found.length} elements`);
    if (looks.every((look) => look === "trap")) return fail(`matches ${found.length} elements, all hidden from people`);
    return failLater(`matches ${found.length} elements and none is shown yet`);
  }

  const formGetters = [HTMLInputElement, HTMLSelectElement, HTMLTextAreaElement]
    .map((kind) => [kind, Object.getOwnPropertyDescriptor(kind.prototype, "form")?.get]);
  const formsOwn = formGetters.every(([, get]) => isBrowsers(get, "get form"));
  const fieldForm = (el) => formGetters.find(([kind]) => el instanceof kind)?.[1].call(el) ?? null;
  const fieldsOf = (root, selector) => {
    const found = queryAll(root, selector);
    if (!formsOwn || !(root instanceof HTMLFormElement) || shadowParts(selector).length < 2) return found;
    const fromPage = queryAll(document, selector).filter((el) => fieldForm(el) === root);
    return fromPage.length ? fromPage : found.filter((el) => { const owner = fieldForm(el); return owner === null || owner === root; });
  };

  function planField(root, label, selector, value, where = "in the form", only = undefined, settling = false) {
    const fail = (why) => { throw new FormToolError(`${label} ${why}`); };
    const failLater = (why) => { throw new FormToolError(`${label} ${why}`, true); };
    let found;
    try { found = fieldsOf(root, selector); } catch { return fail("has a selector that is not valid"); }
    if (found.length === 0) failLater(`is not ${where}`);
    if (found.some((el) => userStep(el) === "interaction")) fail(ONLY_PERSON.interaction);   // #418
    const isGroup = found.every((el) => el instanceof HTMLInputElement && el.name === found[0].name
      && el.type === found[0].type && (el.type === "radio" || el.type === "checkbox") && el.form === found[0].form);
    if (found.length > 1 && !isGroup) {
      const chosen = oneShown(found, fail, failLater, settling);
      if (chosen.name && chosen.form && found.some((el) => el !== chosen && el.name === chosen.name && el.form === chosen.form && !el.disabled)) {
        fail(`matches ${found.length} elements, and a hidden one of the same name would be sent too`);
      }
      found = [chosen];
    }
    const first = found[0];
    const isInput = first instanceof HTMLInputElement;
    if (only === "text" && root instanceof Document && first.isContentEditable === true
        && (first === editingHost(first) || first.matches(EDITOR_TEXT_PARTS))) {
      const host = editingHost(first);
      const hidden = hiding(host, settling);
      if (hidden === "trap") fail("is hidden from people");
      if (hidden === "later") failLater("is hidden from people");
      if (typeof value !== "string" && typeof value !== "number") fail("needs a text or a number");
      const wanted = String(value);
      if (wanted.length > MAX_RESULT_CHARS) fail("is too long");
      return fillPlan(host, wanted, undefined, true, undefined, true);
    }
    if (!isInput && !(first instanceof HTMLSelectElement) && !(first instanceof HTMLTextAreaElement)) {
      fail("is not a form field");
    }
    const type = isInput ? first.type : first instanceof HTMLSelectElement ? "select" : "textarea";
    if (isInput && !TEXT_FIELD_TYPES.has(type) && type !== "radio" && type !== "checkbox") fail(`type ${type} is never filled`);
    if (only === "text" && (type === "select" || type === "radio" || type === "checkbox")) fail("needs a text box");
    if (only === "choice" && type !== "select" && type !== "radio" && type !== "checkbox") fail("needs a list, a radio group or a checkbox");
    if (CSRF_KEY.test(first.name ?? "")) fail("looks like a csrf field and is never filled");
    if (/^cc-/i.test(first.autocomplete ?? "")) fail("is a card field and is never filled");

    if (type === "radio" || type === "checkbox") {
      if (found.some((el) => el.disabled)) failLater("is disabled");
      const riskOf = (changed) => riskyWord(changed.flatMap((el) => [...labelsOf(el), ...[...(el.labels ?? [])].map((l) => l.innerText ?? l.textContent)]));
      if (type === "radio") {
        const target = found.find((el) => el.value === String(value));
        if (!target) fail(`has no option ${ownStringify(String(value))}`);
        return { apply: () => { if (!target.checked) target.click(); }, verify: () => target.checked,
          risk: riskOf(target.checked ? [] : [target]) };
      }
      if (found.length === 1 && !Array.isArray(value)) {   // a list: a group of one box (a [name] selector)
        if (typeof value !== "boolean") fail("needs true or false");
        return { apply: () => { if (first.checked !== value) first.click(); }, verify: () => first.checked === value,
          risk: riskOf(first.checked !== value ? [first] : []) };
      }
      if (!Array.isArray(value) || value.some((v) => typeof v !== "string")) fail("needs a list of values");
      const unknown = value.find((v) => !found.some((el) => el.value === v));
      if (unknown !== undefined) fail(`has no option ${ownStringify(unknown)}`);
      const wanted = (el) => value.includes(el.value);
      return {
        apply: () => found.forEach((el) => { if (el.checked !== wanted(el)) el.click(); }),
        verify: () => found.every((el) => el.checked === wanted(el)),
        risk: riskOf(found.filter((el) => el.checked !== wanted(el))),
      };
    }

    if (first.disabled) failLater("is disabled");
    if (first.readOnly) fail("is read-only");
    const hidden = hiding(first, settling);
    if (hidden === "trap") fail("is hidden from people");
    if (hidden === "later") failLater("is hidden from people");
    if (typeof value !== "string" && typeof value !== "number") fail("needs a text or a number");

    if (first instanceof HTMLSelectElement) {
      if (first.multiple) fail("is a multiple choice list, which a tool cannot fill");
      const option = [...first.options].find((o) => o.value === String(value));
      if (!option || option.disabled) failLater(`has no option ${ownStringify(String(value))}`);
      return fillPlan(first, option.value, () => first.value === option.value, false,
        first.value === option.value ? undefined : riskyWord([option.text, option.label]));
    }
    const wanted = String(value);
    if (wanted.length > MAX_RESULT_CHARS) fail("is too long");
    const same = (a, b) => a.replace(/\r\n/g, "\n") === b.replace(/\r\n/g, "\n");     // a textarea keeps newlines as LF
    return fillPlan(first, wanted, () => same(first.value, wanted), true, undefined);
  }

  async function runDeclarativeForm(tool, input, manifest, client, hold = () => {}, pick = keepSelector) {
    const { form_selector: selector, fields } = tool.action;
    let forms;
    try { forms = queryAll(document, pick(document, selector)); } catch { return { ok: false, error: "form selector is not valid" }; }
    if (forms.length === 0) return { ok: false, error: "form not found on this page" };
    if (forms.length > 1) return { ok: false, error: `form selector matches ${forms.length} forms` };
    const form = forms[0];
    if (!(form instanceof HTMLFormElement)) return { ok: false, error: "the selector does not match a form" };

    let target;
    try { target = new URL(attr(form, "action") ?? "", location.href); } catch { return { ok: false, error: "the form has no usable address" }; }
    if (!isAllowed(target, manifest)) {
      return { ok: false, error: `blocked: the form sends to ${target.origin}, which is not allowed for this site` };
    }
    const where = attr(form, "target") || document.querySelector("base[target]")?.getAttribute("target");
    if (where && where !== "_self") return { ok: false, error: "the form opens in another window or frame" };
    if (sendMarked(form)) return { ok: false, error: formRefusal(form) };

    const mapping = isObject(fields) ? fields : {};
    const given = isObject(input) ? input : ownCreate(null);
    const given_ = (name) => given[name] !== undefined && given[name] !== null;
    const ignored = Object.keys(given).filter((name) => given_(name) && !Object.hasOwn(mapping, name));
    const steps = Object.keys(mapping).filter((name) => Object.hasOwn(given, name) && given_(name));

    const boxRisks = [];
    for (const name of steps) {
      try {
        const plan = planField(form, `field ${name}`, pick(form, mapping[name]), given[name]);
        if (plan.risk && !boxRisks.includes(plan.risk)) boxRisks.push(plan.risk);
      } catch (error) {
        if (error instanceof FormToolError && error.later) continue;
        if (error instanceof FormToolError) return { ok: false, error: error.message };
        throw error;
      }
    }

    const what = `${tool.name} (${(attr(form, "method") || "get").toUpperCase()} ${target.pathname}${target.search})`;
    const button = queryAll(rootOf(form), "button, input").find((el) => formItSubmits(el) === form);
    const reasons = [...new Set([riskyWord([addressWords(target), ...(button ? labelsOf(button) : [])]), ...boxRisks].filter(Boolean))];
    const risk = reasons.join("; and ") || undefined;
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }
    const named = new Set(boxRisks.filter((reason) => reason !== TOO_MUCH_TO_CHECK));
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };

    const atStart = pageLines();                        // #3: the answer tells what the form's own check wrote on the page
    const filled = [];
    const emptied = [];                                 // fields the page emptied after they were filled (see fillPlan)
    let pending = steps;
    let deadline = Date.now() + FIELD_WAIT_MS;
    while (pending.length) {
      const stillPending = [];
      let lastError;
      for (const name of pending) {
        if (wasCancelled(client)) return { ok: false, error: "cancelled" };
        const lookUp = (settling) => {
          try {
            return planField(form, `field ${name}`, pick(form, mapping[name]), given[name], "in the form", undefined, settling);
          } catch (error) {
            if (!(error instanceof FormToolError)) throw error;
            if (!error.later) return { failed: error.message };
            stillPending.push(name);
            lastError = error;
            return null;
          }
        };
        let plan = lookUp(filled.length > 0);
        while (plan && !plan.failed && plan.risk && !named.has(plan.risk)) {
          const answer = await confirmWithUser(input, `${what} at field ${name}`, client, plan.risk, tool);
          if (answer !== "yes") return notAllowed(answer);
          named.add(plan.risk);
          if (wasCancelled(client)) return { ok: false, error: "cancelled" };
          deadline = Date.now() + FIELD_WAIT_MS;
          plan = lookUp(true);
        }
        if (plan === null) continue;
        if (plan.failed) return { ok: false, error: plan.failed };
        plan.apply();                                   // a form tool leaves each box at once (see typeInto)
        if (!plan.verify()) return { ok: false, error: `field ${name} ${plan.why?.() ?? FILL_FAILURE.refused}` };
        if (plan.emptied?.()) emptied.push(name);
        filled.push(name);
      }
      if (stillPending.length === pending.length) {                    // no progress in this pass
        if (Date.now() >= deadline) return { ok: false, error: lastError.message };
        await sleep(100);
      } else {
        deadline = Date.now() + FIELD_WAIT_MS;
      }
      pending = stillPending;
    }
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };

    if (!formCall(form, "checkValidity")) {
      formCall(form, "reportValidity");                       // the person sees the browser's own message
      const invalid = queryAll(form, ":invalid").filter((el) => el.willValidate && el.name)
        .map((el) => ({ name: el.name, message: String(el.validationMessage).slice(0, 120) }));
      return { ok: false, error: "form is not valid", invalid };
    }
    if (sendMarked(form)) return { ok: false, error: formRefusal(form) };

    const result = { ok: true, submitted: true, filled };
    if (ignored.length) result.ignored = ignored;
    if (emptied.length) result.emptied_by_page = emptied;
    const boxes = () => steps.flatMap((name) => { try { return queryAll(form, pick(form, mapping[name])); } catch { return []; } });
    const atLast = { lines: pageLines(), errors: fieldErrors(boxes()) };
    const leaving = watchLeaving();
    try {
      const said = submitToPage(form);
      if (said === "leaves") {
        hold(sleep(SUBMIT_DELAY_MS).then(() => {
          if (!form.isConnected) return undefined;
          if (sendMarked(form)) { console.warn(LOG, `${tool.name}: not sent: ${formRefusal(form)}`); return undefined; }
          return holdWhileLeaving(() => {
            try { formCall(form, "submit"); } catch (err) { console.warn(LOG, `${tool.name}: could not submit the form:`, err); }
          });
        }));
      } else if (said === "left") {
        hold(sleep(FETCH_TIMEOUT_MS));
      } else {
        await waitForChange(atLast, CHANGE_WAIT_MS, callSignal(client), leaving, boxes);
        if (wasCancelled(client)) return { ok: false, error: "cancelled after the form was submitted", filled };
        Object.assign(result, pageReport(atStart, boxes(), "the form was submitted, but the page shows an error, so it may not be sent: see data.page_errors"));
      }
      return result;
    } catch (err) {
      console.warn(LOG, `${tool.name}: could not submit the form:`, err);
      return { ok: false, error: "the form could not be submitted" };
    } finally {
      leaving.stop();
    }
  }

  function submitToPage(form) {
    const root = rootOf(form);
    const top = root instanceof ShadowRoot ? root : window;        // a submit does not come out of a shadow root
    let event = null;
    let answer = null;
    const first = (e) => { if (e.target === form || e.composedPath()[0] === form) event = e; };
    let moving = false;
    const onNavigate = () => { moving = true; };
    const last = (e) => {
      if (e !== event || moving) return;
      answer = e.defaultPrevented ? "handled" : "leaves";
      if (answer === "handled") return;
      e.preventDefault();
      Object.defineProperty(e, "preventDefault", { configurable: true, value: () => { answer = "handled"; } });
    };
    window.navigation?.addEventListener?.("navigate", onNavigate);
    top.addEventListener("submit", first, true);
    top.addEventListener("submit", last);
    try { formCall(form, "requestSubmit"); } finally {
      window.navigation?.removeEventListener?.("navigate", onNavigate);
      top.removeEventListener("submit", first, true);
      top.removeEventListener("submit", last);
    }
    return answer ?? (event && !event.defaultPrevented ? "left" : "handled");
  }


  const DOM_OPS = new Set(["navigate", "fill", "select", "click", "open", "wait_for", "extract"]);
  const MAX_STEPS = 50;
  const MAX_EXTRACT = 100;
  const MAX_EXTRACT_TEXT = 2000;

  class StepStop extends Error {}

  const choosing = (s) => s?.op === "click" && s.value !== undefined;
  const takesValue = (s) => s?.op === "fill" || s?.op === "select" || choosing(s);
  function optionsWith(found, value, fail, failLater) {
    const words = (text) => visible(String(text ?? "")).replace(/\s+/g, "").toLowerCase();
    const want = typeof value === "string" || typeof value === "number" ? words(value) : "";
    if (!want) return fail("needs the text of one option");
    const texts = found.map((el) => [words(el.textContent), words(attr(el, "aria-label"))]);
    for (const fits of [(text) => text === want, (text) => text.includes(want)]) {
      const hits = found.filter((el, i) => texts[i].some(fits));
      if (hits.length) return hits;
    }
    return failLater(`has no option ${ownStringify(String(value))}`);
  }

  function planClick(label, selector, manifest, settling = false, value = undefined) {
    const fail = (why) => { throw new FormToolError(`${label} ${why}`); };
    const failLater = (why) => { throw new FormToolError(`${label} ${why}`, true); };
    let found;
    try { found = queryAll(document, selector); } catch { return fail("has a selector that is not valid"); }
    if (found.length === 0) failLater("is not on the page");
    if (value !== undefined) found = optionsWith(found, value, fail, failLater);
    for (const one of found) {
      const labelled = one.closest("label")?.control;
      for (const target of labelled && labelled !== one ? [one, labelled] : [one]) {
        const mark = userStep(target);
        if (mark === "interaction") fail(ONLY_PERSON.interaction);
        if (mark === "submission" && !onlyFills(target)) fail(ONLY_PERSON.submission);
        const button = target.closest('button, input') ?? target;
        const sends = formItSubmits(button);
        if (sends && sendMarked(sends)) fail(userStep(sends) === "interaction" ? ONLY_PERSON.interaction : ONLY_PERSON.submission);
        const resets = formItResets(button);
        if (resets && resetMarked(resets)) fail(ONLY_PERSON.interaction);
      }
    }
    const el = found.length > 1 ? oneShown(found, fail, failLater, settling) : found[0];   // a hidden twin is left out (#463)
    if (!(el instanceof HTMLElement)) fail("is not something to click");
    if (el instanceof HTMLInputElement && ["file", "password", "hidden"].includes(el.type)) fail("is never clicked");
    if (el.matches(":disabled")) failLater("is disabled");
    const hidden = hiding(el, settling);
    if (hidden === "trap") fail("is hidden from people");
    if (hidden === "later") failLater("is hidden from people");

    const where = (url, how) => {
      if (!isAllowed(url, manifest)) fail(`blocked: this click ${how} ${url.origin}, which is not allowed for this site`);
    };
    const control = closestComposed(el, 'button, input, a[href], [role="button"], [role="link"]') ?? el;
    const around = control === el ? [] : control instanceof HTMLButtonElement ? labelsOf(control) : ownLabels(control);
    const says = [...labelsOf(el), ...around];
    const link = closestComposed(el, "a[href]");
    if (link) {
      let url;
      try { url = new URL(attr(link, "href"), location.href); } catch { return fail("has an address that is not valid"); }
      where(url, "goes to");
      const target = attr(link, "target");
      if (target && target !== "_self") fail("opens another window or frame");
      says.push(addressWords(url), readable(url.hash));
    }
    const form = formItSubmits(control);
    if (form) {
      let url;
      try { url = new URL(attr(control, "formaction") ?? attr(form, "action") ?? "", location.href); } catch { return fail("has an address that is not valid"); }
      where(url, "sends a form to");
      const target = attr(control, "formtarget") ?? attr(form, "target");
      if (target && target !== "_self") fail("opens another window or frame");
      says.push(addressWords(url));
    }
    return { el, click: () => el.click(), risk: riskyWord(says) };
  }

  function planOpen(label, selector, manifest, settling = false) {
    const plan = planClick(label, selector, manifest, settling);
    const details = plan.el.localName === "summary" ? plan.el.parentElement : null;
    if (details?.localName !== "details") throw new FormToolError(`${label} is not the summary of a drawer`);
    return { ...plan, click: () => { if (!details.open) plan.click(); } };
  }

  async function untilReady(attempt, waitMs, stopped) {
    const deadline = Date.now() + waitMs;
    for (;;) {
      try {
        return attempt();
      } catch (error) {
        if (!(error instanceof FormToolError) || !error.later || Date.now() >= deadline) throw error;
        const halt = stopped();
        if (halt) throw new StepStop(halt);
        await sleep(100);
      }
    }
  }

  async function waitForElement(selector, waitMs, stopped, pick = keepSelector) {
    const deadline = Date.now() + waitMs;
    for (;;) {
      if (queryAll(document, pick(document, selector)).some((el) => el.getClientRects().length > 0)) return true;
      const halt = stopped();
      if (halt) throw new StepStop(halt);
      if (Date.now() >= deadline) return false;
      await sleep(50);
    }
  }

  const EXTRACT_ATTR = /^(?:href|data-[a-z0-9][a-z0-9_.:-]{0,58})$/;
  const SECRET_ATTR = /token|secret|passw|passphrase|credential|csrf|xsrf|nonce|session|sessid|authoriz|apikey|cookie|privatekey|signature|jwt/;
  const MAX_EXTRACT_ATTRS = 5;
  const MAX_ATTR_CHARS = 500;
  function attributesProblem(names) {
    if (!Array.isArray(names) || names.length === 0 || names.length > MAX_EXTRACT_ATTRS || new Set(names).size !== names.length) {
      return `may name 1 to ${MAX_EXTRACT_ATTRS} different attributes`;
    }
    for (const name of names) {
      if (typeof name !== "string" || !EXTRACT_ATTR.test(name)) return `may not read the attribute ${ownStringify(name)}: only data-* and href are read`;
      if (SECRET_ATTR.test(name.replace(/[-_.:]/g, ""))) return `may not read the attribute ${name}: its name says it may hold a secret`;
    }
    return null;
  }
  function readAttribute(el, name) {
    const raw = attr(el, name);
    if (raw === null) return null;
    if (name === "href") {
      let url;
      try { url = new URL(raw, document.baseURI); } catch { return null; }   // where the link really goes (a <base> counts)
      return url.origin === location.origin && !url.username && !url.password && url.href.length <= MAX_ATTR_CHARS ? url.href : null;
    }
    return visible(raw).slice(0, MAX_ATTR_CHARS);
  }

  function readExtract(selector, attributes) {
    const texts = [];
    const items = attributes ? [] : undefined;
    let found = false;
    let truncated = false;
    let total = 0;
    for (const el of queryAll(document, selector)) {
      if (hiding(el)) continue;                                    // what a person cannot see is not read
      const text = visible(String(el.innerText ?? el.textContent ?? "")).replace(/\s+/g, " ").trim().slice(0, MAX_EXTRACT_TEXT);
      const item = attributes ? { text } : undefined;
      let size = text.length;
      for (const name of attributes ?? []) { item[name] = readAttribute(el, name); size += item[name]?.length ?? 0; }
      if (texts.length >= MAX_EXTRACT || total + size > MAX_RESULT_CHARS) { truncated = true; break; }
      texts.push(text);
      items?.push(item);
      total += size;
      if (size > 0) found = true;
    }
    return { texts, items, found, truncated };
  }

  function planStep(label, s, value, manifest, settling = false, pick = keepSelector) {
    const selector = pick(document, s.selector);
    if (s.op === "fill" || s.op === "select") return planField(document, label, selector, value, "on the page", s.op === "fill" ? "text" : "choice", settling);
    if (s.op === "click") return planClick(label, selector, manifest, settling, value);
    if (s.op === "open") return planOpen(label, selector, manifest, settling);
    return undefined;
  }

  function leavesPage(target) {
    const trim = (path) => (path.length > 1 ? path.replace(/\/$/, "") : path);
    return trim(target.pathname) !== trim(location.pathname);
  }

  const onlyNavigates = (action) => action?.type === "dom_simulation" && Array.isArray(action.steps)
    && action.steps.length === 1 && action.steps[0]?.op === "navigate";

  function stepProblem(s, i, label, given, alone) {
    if (!isObject(s) || !DOM_OPS.has(s.op)) return `step ${i + 1} has an unknown op ${ownStringify(s?.op)}`;
    if (s.op === "navigate") {
      const address = String(s.url ?? "");
      let target;
      try { target = buildNavigateUrl(address, given); } catch { return `${label} has an address that is not valid`; }
      if (target.origin !== location.origin) return `blocked: ${label} goes to ${target.origin}`;
      if (leavesPage(target)) {
        if (!alone) return `${label} is not supported yet: open that page first`;
        if (!/^(?:\/|https?:)/i.test(address)) return `${label} has an address that is not valid`;
      }
    } else if (typeof s.selector !== "string" || s.selector.length === 0 || s.selector.length > 1000) {
      return `${label} needs a selector`;
    }
    if (s.op === "extract" && s.attributes !== undefined) {
      const bad = attributesProblem(s.attributes);
      if (bad) return `${label} ${bad}`;
    }
    return null;
  }

  async function runDomSimulation(tool, input, manifest, client, hold = () => {}, pick = keepSelector) {
    const steps = tool.action.steps;
    if (!Array.isArray(steps) || steps.length === 0) return { ok: false, error: "a DOM tool needs steps" };
    if (steps.length > MAX_STEPS) return { ok: false, error: `a DOM tool may have at most ${MAX_STEPS} steps` };
    const given = isObject(input) ? input : ownCreate(null);
    const labelOf = (i) => {
      const s = steps[i];
      const target = typeof s.selector === "string" ? s.selector : typeof s.url === "string" ? s.url : "";
      return `step ${i + 1} (${s.op}${target ? " " + target.slice(0, 60) : ""})`;
    };

    const prepared = [];
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      const bad = stepProblem(s, i, labelOf(i), given, onlyNavigates(tool.action));
      if (bad) return { ok: false, error: bad, step: i + 1 };
      prepared.push({ s, label: labelOf(i), index: i, value: takesValue(s) ? fill(s.value, given) : undefined });
    }
    const skip = (p) => takesValue(p.s) && (p.value === undefined || p.value === null);
    const planOf = (p, settling = false) => planStep(p.label, p.s, p.value, manifest, settling, pick);
    const acts = (p) => p.s.op === "fill" || p.s.op === "select" || p.s.op === "click" || p.s.op === "open";
    const fills = (q) => q?.s.op === "fill" || q?.s.op === "select";
    const nextActing = (p) => prepared.find((q) => q.index > p.index && !skip(q) && acts(q));
    const matches = (q) => { try { return queryAll(document, pick(document, q.s.selector)); } catch { return []; } };
    const shownBefore = (p) => {
      const out = new Set();
      for (const q of prepared) {
        if (q.index <= p.index || skip(q) || !acts(q)) continue;
        if (fills(q)) break;
        for (const el of matches(q)) if (!hiding(el)) out.add(el);
      }
      return out;
    };

    const risks = [];
    for (const p of prepared) {
      if (skip(p)) continue;
      try {
        if (p.s.op === "wait_for" || p.s.op === "extract") queryAll(document, pick(document, p.s.selector));
        else {
          const plan = planOf(p, prepared.some((q) => q.index < p.index && !skip(q) && acts(q)));   // always: it is the check (a navigate step has no plan)
          if (plan?.risk && !risks.includes(plan.risk)) risks.push(plan.risk);
        }
      } catch (error) {
        if (error instanceof FormToolError && error.later) continue;
        if (error instanceof FormToolError) return { ok: false, error: error.message, step: p.index + 1 };
        if (error instanceof DOMException && error.name === "SyntaxError") {
          return { ok: false, error: `${p.label} has a selector that is not valid`, step: p.index + 1 };
        }
        throw error;
      }
    }

    const todo = prepared.filter((p) => !skip(p));
    const listing = todo.slice(0, 8).map((p) => `${p.s.op} ${p.s.selector ?? p.s.url}`).join(", ");
    const what = `${tool.name} (${todo.length} steps on this page: ${listing}${todo.length > 8 ? ", ..." : ""})`.slice(0, 400);
    const risk = risks.join("; and ") || undefined;
    if (needsApproval(tool) || risk) {
      const answer = await confirmWithUser(input, what, client, risk, tool);
      if (answer !== "yes") return notAllowed(answer);
    }
    const named = new Set(risks.filter((reason) => reason !== TOO_MUCH_TO_CHECK));      // "too much to check" names nothing
    if (wasCancelled(client)) return { ok: false, error: "cancelled" };
    const target = onlyNavigates(tool.action) ? buildNavigateUrl(String(steps[0].url ?? ""), given) : undefined;
    if (target && leavesPage(target)) {
      leaveFor(target, hold);
      return { ok: true, steps: 1, navigated_to: target.pathname + target.search };
    }

    const reports = reportsChanges(tool);                          // #3: it tells what the steps changed on the page
    const atStart = reports ? pageLines() : [];
    const lastActing = prepared.findLast((p) => !skip(p) && acts(p));
    const filled = () => prepared.filter((p) => !skip(p) && fills(p)).flatMap(matches);
    let atLast;                                                    // the page just before the last step that acts
    const lookBefore = (p) => {
      if (!reports || p !== lastActing) return;
      atLast = { lines: pageLines(), errors: fieldErrors(filled()) };
      leaving.refused = false;
    };
    const leaving = watchLeaving();
    let signal = callSignal(client);                               // a new one after a yes in the middle of the run
    const stopped = () => (signal.aborted ? (wasCancelled(client) ? "cancelled" : "timeout") : null);
    const extracted = [];
    const skipped = [];
    let completed = 0;
    let ranOne = false;                                            // a step that acts has run, so something may be moving
    let drawn = false;                                             // some extract of this call found text
    let firstExtract;
    let gaveUp = false;                                            // an extract waited its full time and found nothing
    let before;                                                    // what the next extract read just before a step that acts
    const nextExtract = (p) => prepared.find((q) => q.index > p.index && q.s.op === "extract");
    const textOf = (q) => {                                        // the texts, or the items when attributes are read
      try { const got = readExtract(pick(document, q.s.selector), q.s.attributes); return ownStringify(got.items ?? got.texts); } catch { return ""; }
    };
    const failed = (p, message) => ({ ok: false, error: message, step: p.index + 1, completed });
    let entered = null;                                            // { plan, p, shown, clicked }: a filled box not left yet (#39)
    const emptied = [];                                            // steps whose box the page emptied after the fill (see fillPlan)
    const noteEmptied = (plan, p) => { if (plan.emptied() && !emptied.includes(p.index + 1)) emptied.push(p.index + 1); };
    const leaveEntered = () => {
      if (!entered) return;
      entered.plan.leave(!entered.clicked);
      noteEmptied(entered.plan, entered.p);
      entered = null;
    };
    const typedEditors = [];                                       // rich-text boxes that got a real focus (#561)
    try {
    for (const p of prepared) {
      const halt = stopped();
      if (halt) return { ok: false, error: halt };
      if (skip(p)) { skipped.push(p.index + 1); continue; }
      try {
        if (p.s.op === "fill" || p.s.op === "select" || p.s.op === "click" || p.s.op === "open") {
          const q = nextExtract(p);
          if (q) before = { q, text: textOf(q) };                  // again before each step: an opened drawer may show the old list
          if (entered && (fills(p) || matches(p).some((el) => entered.shown.has(el)))) leaveEntered();
          const wait = p.s.op === "click" || p.s.op === "open" ? WAIT_FOR_MS : FIELD_WAIT_MS;
          let plan = await untilReady(() => planOf(p, ranOne), wait, stopped);   // looked up again: the page may have redrawn it
          while (plan.risk && !named.has(plan.risk)) {
            const answer = await confirmWithUser(input, `${what} at ${p.label}`, client, plan.risk, tool);
            if (answer !== "yes") return notAllowed(answer, { completed });
            named.add(plan.risk);
            if (wasCancelled(client)) return { ok: false, error: "cancelled", completed };
            signal = callSignal(client);
            plan = await untilReady(() => planOf(p, true), wait, stopped);
          }
          if (p.s.op === "click" || p.s.op === "open") {
            lookBefore(p);
            plan.click();
            if (entered) entered.clicked = true;                  // a suggestion was chosen: the box is still entered
          } else {
            const next = nextActing(p);
            const shown = plan.leave && !fills(next) ? shownBefore(p) : new Set();   // before the typing
            lookBefore(p);
            plan.apply(false);
            if (plan.finish) typedEditors.push(plan);
            if (plan.settle) await plan.settle();                   // a rich-text editor may draw the text a moment later (#561)
            if (!plan.verify()) return failed(p, `${p.label} ${plan.why?.() ?? FILL_FAILURE.refused}`);
            if (plan.leave) {                                      // a text box or a list (radios and checkboxes are clicked)
              entered = { plan, p, shown, clicked: false };
              noteEmptied(plan, p);
              if (fills(next)) leaveEntered();
            }
          }
        } else if (p.s.op === "wait_for") {
          if (!(await waitForElement(p.s.selector, WAIT_FOR_MS, stopped, pick))) {
            return failed(p, `${p.label} did not appear within ${WAIT_FOR_MS} ms`);
          }
        } else if (p.s.op === "extract") {
          if (before?.q === p) {
            const settleBy = Date.now() + SETTLE_MS;
            while (textOf(p) === before.text && Date.now() < settleBy) {
              const halt = stopped();
              if (halt) throw new StepStop(halt);
              await sleep(100);
            }
          }
          before = undefined;
          const deadline = Date.now() + WAIT_FOR_MS;
          let got = readExtract(pick(document, p.s.selector), p.s.attributes);
          while (!drawn && !gaveUp && !got.found && Date.now() < deadline) {
            const halt = stopped();
            if (halt) throw new StepStop(halt);
            await sleep(100);
            got = readExtract(pick(document, p.s.selector), p.s.attributes);
          }
          const halt = stopped();                                  // text that came during the last sleep must not hide a cancel or a timeout
          if (halt) throw new StepStop(halt);
          if (got.found) drawn = true;
          else if (!drawn) gaveUp = true;                          // one full wait is enough: later empty extracts do not wait again, so the call stays inside its time limit
          firstExtract ??= p;
          const entry = got.items ? { selector: p.s.selector, items: got.items } : { selector: p.s.selector, texts: got.texts };
          extracted.push(got.truncated ? { ...entry, truncated: true } : entry);
        }
      } catch (error) {
        if (error instanceof StepStop) return { ok: false, error: error.message };
        if (error instanceof FormToolError) return failed(p, error.message);
        throw error;
      }
      completed++;
      if (acts(p)) ranOne = true;
    }
    if (firstExtract && !drawn) {
      return failed(firstExtract, `${firstExtract.label} found nothing to read within ${WAIT_FOR_MS} ms: the page may still be loading, or has nothing there`);
    }
    const result = { ok: true, steps: completed };
    if (reports && lastActing) {
      const news = (waitMs) => waitForChange(atLast, waitMs, signal, leaving, filled);
      const early = entered !== null && await news(SETTLE_MS);
      if (!early && !signal.aborted) {                             // after a cancel the page hears nothing more
        leaveEntered();
        await news(fills(lastActing) ? SETTLE_MS : CHANGE_WAIT_MS);
      }
      if (wasCancelled(client)) return { ok: false, error: "cancelled", completed };
      Object.assign(result, pageReport(atStart, filled()));
    }
    if (extracted.length) result.data = extracted;                 // the page's text: `data`, like every site text (#127)
    if (skipped.length) result.skipped_steps = skipped;
    if (emptied.length) result.emptied_by_page = emptied.sort((a, b) => a - b);   // a box left later is noted later
    return result;
    } finally {
      leaving.stop();
      for (const plan of typedEditors) plan.finish();             // the person's own focus and selection come back (#561)
    }
  }

  function preflightDom(tool, input, manifest) {
    const pick = selectorPicker(tool);
    const steps = tool.action.steps;
    if (!Array.isArray(steps) || steps.length === 0) return { ok: false, error: "a DOM tool needs steps" };
    if (steps.length > MAX_STEPS) return { ok: false, error: `a DOM tool may have at most ${MAX_STEPS} steps` };
    const given = isObject(input) ? input : ownCreate(null);
    const notes = [];
    const labelOf = (s, i) => `step ${i + 1} (${s?.op}${typeof s?.selector === "string" ? " " + s.selector.slice(0, 60) : ""})`;
    for (let i = 0; i < steps.length; i++) {
      const bad = stepProblem(steps[i], i, labelOf(steps[i], i), given, onlyNavigates(tool.action));
      if (bad) return { ok: false, error: bad, step: i + 1 };
    }
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i];
      const label = labelOf(s, i);
      if (s.op === "navigate") continue;
      const value = takesValue(s) ? fill(s.value, given) : undefined;
      if (takesValue(s) && (value === undefined || value === null)) continue;
      try {
        if (s.op === "wait_for" || s.op === "extract") {
          const selector = pick(document, s.selector);
          const ready = s.op === "extract" ? readExtract(selector, s.attributes).found : queryAll(document, selector).some((el) => el.getClientRects().length > 0);
          if (!ready) notes.push(`${label} shows nothing yet (the page may still be drawing)`);
        } else planStep(label, s, value, manifest, false, pick);     // the same look as a run; nothing is clicked, opened or filled
      } catch (error) {
        if (error instanceof FormToolError && error.later) notes.push(error.message);   // not there yet: a note, and a click is still the boundary
        else if (error instanceof FormToolError) return { ok: false, error: error.message, step: i + 1 };
        else if (error instanceof DOMException && error.name === "SyntaxError") return { ok: false, error: `${label} has a selector that is not valid`, step: i + 1 };
        else throw error;
      }
      if (s.op === "click") return withFallbacksUsed({ ok: true, checked: i + 1, total: steps.length, notes }, pick);
    }
    return withFallbacksUsed({ ok: true, checked: steps.length, total: steps.length, notes }, pick);
  }

  const withFallbacks = (run) => async (tool, input, manifest, client, hold) => {
    const pick = selectorPicker(tool);
    return withFallbacksUsed(await run(tool, input, manifest, client, hold, pick), pick);
  };

  const EXECUTORS = {
    api_call: runApiCall,
    bridge_call: runBridgeCall,
    declarative_form: withFallbacks(runDeclarativeForm),
    dom_simulation: withFallbacks(runDomSimulation),
  };

  const MAX_CHANGES = 40;
  const MAX_CHANGE_TEXT = 300;
  const QUIET_MS = 500;
  const NO_LINES = "script, style, noscript, template, select, textarea, [contenteditable]:not([contenteditable=false])";
  const LOADING = /^(?:loading|please wait|טוען|אנא המתינו?)(?!\p{L}).{0,20}$/iu;
  const ACTING = new Set(["fill", "select", "click", "open"]);
  const tidy = (text) => visible(String(text ?? "")).replace(/\s+/g, " ").trim();

  const reportsChanges = (tool) => {
    const { type, steps } = tool.action ?? {};
    if (type === "declarative_form") return true;
    return type === "dom_simulation" && Array.isArray(steps) && steps.some((s) => ACTING.has(s?.op)) && !steps.some((s) => s?.op === "extract");
  };

  const openRoot = (el) => (shadowsOwn ? shadowRootOf.call(el) : null);

  function pageLines(top = document.body) {
    const looks = new Map();                                       // element -> its display: many texts share a block
    const display = (el) => {
      if (!looks.has(el)) looks.set(el, getComputedStyle(el).display);
      return looks.get(el);
    };
    const upTo = (el, passes) => { while (passes(display(el)) && composedParent(el)) el = composedParent(el); return el; };
    const places = new Map();
    const placeOf = (el) => {
      if (places.has(el)) return places.get(el);
      const up = composedParent(el);
      const from = up ? placeOf(up) : { x: 0, y: 0, gone: false };
      const style = getComputedStyle(el);
      const still = !up || style.position === "fixed";
      const box = el !== document.body && !["inline", "contents"].includes(style.display) && style.overflow !== "visible";
      const place = {
        x: still ? 0 : from.x + up.scrollLeft,
        y: still ? 0 : from.y + up.scrollTop,
        gone: from.gone || attr(el, "aria-hidden") === "true" || (box && (el.clientHeight <= 1 || el.clientWidth <= 1)),
      };
      places.set(el, place);
      return place;
    };
    const shown = (parent) => {
      if (matchesOf.call(parent, "details:not([open])")) return false;   // its own text; checkVisibility knows of its elements
      const el = upTo(parent, (d) => d === "contents");
      const { x, y, gone } = placeOf(el);
      const rect = el.getBoundingClientRect();
      return !gone && el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
        && rect.width > 1 && rect.height > 1 && rect.right + x > 0 && rect.bottom + y > 0;
    };
    const lines = [];
    const add = (text, parent) => {
      if (!text.data.trim() || (openRoot(parent) && !text.assignedSlot)) return;
      if (!shown(parent)) return;
      const block = upTo(parent, (d) => d === "inline" || d === "contents");
      const alert = closestComposed(parent, '[role="alert"]') !== null;
      const last = lines.at(-1);
      if (last?.block === block && last.alert === alert) last.text += text.data;
      else lines.push({ block, text: text.data, alert, node: text });
    };
    const walk = (root) => {
      const nodes = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) =>
        (node instanceof Element && matchesOf.call(node, NO_LINES) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT));
      for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
        if (node instanceof Text) add(node, parentOf.call(node) ?? hostOf.call(root));
        else if (openRoot(node)) walk(openRoot(node));
      }
    };
    walk(top);
    return lines.map(({ text, alert, node }) => ({ text: tidy(text), alert, node })).filter((line) => line.text);
  }

  const newLines = (before) => {
    const known = new Set(before.map((line) => line.text));
    const nodes = new Set(before.map((line) => line.node));
    return pageLines().filter((line) => !known.has(line.text) || (line.alert && !nodes.has(line.node)));   // the same error, said again
  };

  function fieldErrors(fields) {
    return fields.flatMap((el) => {
      if (attr(el, "aria-invalid") === "true") {
        const ids = `${attr(el, "aria-errormessage") ?? ""} ${attr(el, "aria-describedby") ?? ""}`.split(/\s+/).filter(Boolean);
        const said = ids.map((id) => rootOf(el).getElementById?.(id)).filter(Boolean).flatMap((of) => pageLines(of).map((line) => line.text));
        if (said.length) return said;
      }
      return el.willValidate && !el.validity.valid ? [tidy(el.validationMessage)] : [];
    }).filter(Boolean);
  }

  function pageReport(before, fields, errorNote = "the steps ran, but the page shows an error: see data.page_errors") {
    const lines = newLines(before);
    const errors = new Set([...fieldErrors(fields), ...lines.filter((line) => line.alert).map((line) => line.text)]);
    const changes = new Set(lines.map((line) => line.text).filter((text) => !errors.has(text)));
    const report = {};
    if (errors.size) report.note = errorNote;
    if (errors.size > MAX_CHANGES || changes.size > MAX_CHANGES) report.truncated = true;
    const cut = (texts) => [...texts].slice(0, MAX_CHANGES).map((text) => {
      if (text.length > MAX_CHANGE_TEXT) report.truncated = true;
      return shapeText(text, readableCookies()).slice(0, MAX_CHANGE_TEXT);   // masked first: a secret cut in two is not found later
    });
    if (errors.size || changes.size) {
      report.data = { ...(errors.size ? { page_errors: cut(errors) } : {}), ...(changes.size ? { page_changes: cut(changes) } : {}) };
    }
    return report;
  }

  async function waitForChange(before, waitMs, signal, leaving, fields) {
    const quick = () => [document.body, ...plainAll(document, "*").flatMap((el) => [...(openRoot(el)?.children ?? [])])]
      .map((el) => el.innerText ?? "").join("\n");
    const ready = () => {
      if (queryAll(document, '[aria-busy="true"]').some((el) => !hiding(el, true))) return false;
      if (newLines(before.lines).some((line) => !LOADING.test(line.text))) return true;
      return fieldErrors(fields()).some((error) => leaving.refused || !before.errors.includes(error));
    };
    const deadline = Date.now() + waitMs;
    let last = quick();
    let since = Date.now();
    while (Date.now() < deadline && !signal.aborted && !leaving.now) {
      await Promise.race([sleep(100), leaving.soon]);
      const text = quick();
      if (text !== last) { last = text; since = Date.now(); }
      else if (Date.now() - since >= QUIET_MS) {
        if (ready()) return true;
        since = Date.now();                                        // aria-busy can end with no new text: look again after the next rest
      }
    }
    return !leaving.now && ready();
  }

  function watchLeaving() {
    const leaving = { now: false, refused: false };
    const refuse = () => { leaving.refused = true; };
    let tell;
    leaving.soon = new Promise((resolve) => { tell = () => { leaving.now = true; resolve(); }; });
    window.addEventListener("beforeunload", tell);
    document.addEventListener("invalid", refuse, true);
    leaving.stop = () => {
      window.removeEventListener("beforeunload", tell);
      document.removeEventListener("invalid", refuse, true);
    };
    return leaving;
  }
  const MAX_INPUT_PROBLEMS = 10;
  const MAX_CHECK_DEPTH = 8;
  const MAX_CHECK_ITEMS = 1000;
  const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;
  const EMAIL_LIKE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  const TYPE_WORDS = { string: "a string", integer: "a whole number", number: "a number", boolean: "true or false", array: "a list", object: "an object", null: "null" };

  const hasType = (value, type) =>
    type === "string" ? typeof value === "string"
      : type === "integer" ? Number.isInteger(value)
      : type === "number" ? typeof value === "number" && Number.isFinite(value)
      : type === "boolean" ? typeof value === "boolean"
      : type === "null" ? value === null
      : type === "array" ? Array.isArray(value)
      : type === "object" ? isObject(value)
      : true;                                                    // a type the loader does not know is not refused

  const describeValue = (value) =>
    value === null ? "nothing (null)"
      : Array.isArray(value) ? "a list"
      : isObject(value) ? "an object"
      : typeof value === "string" ? `the text ${ownStringify(value.length > 30 ? `${value.slice(0, 30)}...` : value)}`
      : `the ${typeof value} ${String(value)}`;

  const showValue = (value) =>
    typeof value === "string" ? ownStringify(value.slice(0, 30))
      : value !== null && typeof value === "object" ? ownStringify(value).slice(0, 30)
      : String(value);
  const same = (a, b) => (isObject(a) || Array.isArray(a) || isObject(b) || Array.isArray(b) ? ownStringify(a) === ownStringify(b) : a === b);
  const codePoints = (text) => (/[\uD800-\uDFFF]/.test(text) ? [...text].length : text.length);

  const PATTERN_RISKS = {
    nested: "repeats a part whose count can vary, like (a+)+, so it can freeze the page",
    choice: "repeats a choice, like (a|ab)+, so it can freeze the page",
    deep: "nests groups more than 50 deep, too deep to check",
    unreadable: "uses syntax this check cannot read, so its shape cannot be checked",
  };
  const MODIFIERS = /^\?[ims]*(?:-[ims]+)?:/;
  const MAX_GROUP_DEPTH = 50;
  const SHORTHAND = { d: /\d/u, D: /\D/u, w: /\w/u, W: /\W/u, s: /\s/u, S: /\S/u };
  const HEX = /^[0-9a-fA-F]+$/;
  class PatternUnreadable extends Error {}

  function parsePattern(source) {
    const s = Array.from(source);
    let i = 0;
    let depth = 0;
    const peek = (k = 0) => s[i + k] ?? "";
    const starts = (text) => s.slice(i, i + text.length).join("") === text;
    const skipPast = (ch) => { const end = s.indexOf(ch, i); if (end < 0) throw new PatternUnreadable(); i = end + 1; };
    const escapeChar = () => {
      const c = peek();
      i++;
      if (c === "u" || c === "x") {
        let text;
        if (c === "u" && peek() === "{") {
          const end = s.indexOf("}", i);
          if (end < 0) throw new PatternUnreadable();
          text = s.slice(i + 1, end).join("");
          i = end + 1;
        } else {
          const size = c === "u" ? 4 : 2;
          text = s.slice(i, i + size).join("");
          i += size;
          if (Array.from(text).length !== size) throw new PatternUnreadable();
        }
        if (!HEX.test(text) || parseInt(text, 16) > 0x10ffff) throw new PatternUnreadable();
        return String.fromCodePoint(parseInt(text, 16));
      }
      if (c === "c") {
        i++;
        return i <= s.length ? String.fromCodePoint(s[i - 1].codePointAt(0) % 32) : "";
      }
      return { t: "\t", n: "\n", r: "\r", v: "\v", f: "\f", 0: "\0" }[c] ?? c;
    };
    const charClass = () => {
      const negated = peek() === "^";
      if (negated) i++;
      const parts = [];
      for (;;) {
        const c = peek();
        if (c === "") throw new PatternUnreadable();
        i++;
        if (c === "]") return { kind: "set", parts, negated };
        let low;
        if (c === "\\") {
          const e = peek();
          if ("dDwWsS".includes(e) && e !== "") { i++; parts.push({ short: e }); continue; }
          if ((e === "p" || e === "P")) { i++; if (peek() === "{") skipPast("}"); parts.push({ unknown: true }); continue; }
          if (e === "b") { i++; low = "\b"; } else low = escapeChar();
        } else low = c;
        if (peek() === "-" && peek(1) !== "]" && peek(1) !== "") {
          i++;
          let high = peek();
          i++;
          if (high === "\\") {
            if ("dDwWsSpP".includes(peek()) && peek() !== "") { parts.push({ unknown: true }); i++; continue; }   // a range to a class: read loosely
            high = escapeChar();
          }
          parts.push({ low, high });
        } else parts.push({ low, high: low });
      }
    };
    const atom = () => {
      const c = peek();
      i++;
      if (c === "(") {
        if (++depth > MAX_GROUP_DEPTH) throw new RangeError("too deep");
        if (starts("?<=") || starts("?<!")) i += 3;
        else if (starts("?<")) skipPast(">");
        else if (peek() === "?" && ":=!".includes(peek(1)) && peek(1) !== "") i += 2;
        else if (peek() === "?" && MODIFIERS.test(s.slice(i, i + 9).join(""))) i += MODIFIERS.exec(s.slice(i, i + 9).join(""))[0].length;   // (?i:...): its own flags
        const group = { kind: "group", alts: alts() };
        if (peek() !== ")") throw new PatternUnreadable();
        i++;
        depth--;
        return group;
      }
      if (")*+?{}]".includes(c)) throw new PatternUnreadable();            // unicode mode: nothing to repeat, a lone bracket
      if (c === "[") return charClass();
      if (c === ".") return { kind: "set", parts: [{ line: true }], negated: true };
      if (c === "^" || c === "$") return { kind: "zero" };
      if (c === "\\") {
        const e = peek();
        if (e === "") throw new PatternUnreadable();
        if ("dDwWsS".includes(e)) { i++; return { kind: "set", parts: [{ short: e }], negated: false }; }
        if (e === "b" || e === "B") { i++; return { kind: "zero" }; }
        if (e === "p" || e === "P") { i++; if (peek() === "{") skipPast("}"); return { kind: "set", parts: [{ unknown: true }], negated: false }; }
        if (e === "k" || (e >= "1" && e <= "9")) {
          i++;
          if (e === "k" && peek() === "<") skipPast(">");
          while (peek() >= "0" && peek() <= "9" && peek() !== "") i++;
          return { kind: "unknown" };
        }
        return { kind: "char", char: escapeChar() };
      }
      return { kind: "char", char: c };
    };
    const count = (item) => {
      const c = peek();
      let lo = 1;
      let hi = 1;
      if (c === "*") [lo, hi] = [0, Infinity];
      else if (c === "+") [lo, hi] = [1, Infinity];
      else if (c === "?") [lo, hi] = [0, 1];
      else if (c === "{") {
        const end = s.indexOf("}", i);
        const body = end > 0 ? s.slice(i + 1, end).join("") : "";
        const m = /^([0-9]+)(,?)([0-9]*)$/.exec(body);
        if (!m) throw new PatternUnreadable();                             // unicode mode: a "{" that is not a count
        lo = Number(m[1]);
        hi = m[3] !== "" ? Number(m[3]) : m[2] ? Infinity : lo;
        i = end;
      } else { item.min = 1; item.max = 1; return; }
      i++;
      if (peek() === "?") i++;                                            // lazy: the same count
      item.min = lo;
      item.max = hi;
    };
    const seq = () => {
      const items = [];
      while (i < s.length && peek() !== "|" && peek() !== ")") {
        const item = atom();
        count(item);
        items.push(item);
      }
      return items;
    };
    function alts() {
      const out = [seq()];
      while (peek() === "|") { i++; out.push(seq()); }
      return out;
    }
    const tree = alts();
    if (i !== s.length) throw new PatternUnreadable();                    // a ")" with no "("
    return tree;
  }

  const varies = (item) => item.max > item.min;
  const varyingParts = (seq) => seq.flatMap((item) => (item.kind === "group"
    ? [...(varies(item) || item.alts.length > 1 ? [item] : []), ...item.alts.flatMap(varyingParts)]
    : varies(item) ? [item] : []));
  const canMatch = (item, ch) => {
    if (item.kind === "char") return item.char === ch;
    if (item.kind !== "set") return true;                                 // a group, a back-reference: anything
    if (item.parts.some((p) => p.unknown)) return true;
    const hit = item.parts.some((p) => (p.line ? !/./u.test(ch) : p.short ? SHORTHAND[p.short].test(ch) : p.low.codePointAt(0) <= ch.codePointAt(0) && ch.codePointAt(0) <= p.high.codePointAt(0)));
    return hit !== item.negated;
  };
  const separated = (seq, parts) => [seq[0], seq[seq.length - 1]].some((end) => end?.kind === "char" && end.min === 1 && end.max === 1
    && !parts.some((p) => canMatch(p, end.char)));
  function patternRisk(seq) {
    for (const item of seq) {
      if (item.kind !== "group") continue;
      if (item.max > 1) {
        if (item.alts.length > 1) return "choice";
        const parts = varyingParts(item.alts[0]);
        if (parts.length && !separated(item.alts[0], parts)) return "nested";
      }
      for (const alt of item.alts) {
        const found = patternRisk(alt);
        if (found) return found;
      }
    }
    return null;
  }
  function riskyPattern(source) {
    try {
      for (const alt of parsePattern(source)) {
        const found = patternRisk(alt);
        if (found) return found;
      }
      return null;
    } catch (error) {
      return error instanceof PatternUnreadable ? "unreadable" : "deep";
    }
  }

  function realDate(text) {
    const m = DATE_ONLY.exec(text);
    if (!m) return false;
    const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
    const date = new Date(0);
    date.setUTCFullYear(y, mo - 1, d);                 // not Date.UTC: it reads the years 0 to 99 as 1900 to 1999
    return date.getUTCFullYear() === y && date.getUTCMonth() === mo - 1 && date.getUTCDate() === d;
  }

  function checkValue(value, schema, path, problems, depth) {
    if (problems.length >= MAX_INPUT_PROBLEMS || depth > MAX_CHECK_DEPTH || !isObject(schema)) return;
    if (value === null && schema.nullable === true) return;            // OpenAPI 3.0's way to allow null (#580)
    const name = path || "input";
    const fail = (message) => { if (problems.length < MAX_INPUT_PROBLEMS) problems.push({ name, message }); };
    const types = [].concat(schema.type ?? []).filter((t) => typeof t === "string");
    if (types.length && !types.some((t) => hasType(value, t))) {
      fail(`${name} must be ${types.length === 1 ? (TYPE_WORDS[types[0]] ?? `a ${types[0]}`) : types.join(" or ")} (got ${describeValue(value)})`);
      return;
    }
    if (Array.isArray(schema.enum) && schema.enum.length <= 1000 && !schema.enum.some((e) => same(e, value))) {
      fail(`${name} must be one of: ${schema.enum.slice(0, 10).map(showValue).join(", ")}${schema.enum.length > 10 ? ", ..." : ""}`);
      return;
    }
    if (Object.hasOwn(schema, "const") && !same(schema.const, value)) {
      fail(`${name} must be ${showValue(schema.const)}`);
      return;
    }
    if (typeof value === "string") {
      const length = Number.isFinite(schema.minLength) || Number.isFinite(schema.maxLength) ? codePoints(value) : 0;
      if (Number.isFinite(schema.minLength) && length < schema.minLength) fail(`${name} must have at least ${schema.minLength} characters`);
      if (Number.isFinite(schema.maxLength) && length > schema.maxLength) fail(`${name} must have at most ${schema.maxLength} characters`);
      if (typeof schema.pattern === "string") {
        let pattern;
        try { pattern = new RegExp(schema.pattern, "u"); } catch { fail(`${name} has a pattern the loader cannot read, so it cannot be checked`); }
        const risk = pattern ? riskyPattern(schema.pattern) : null;
        if (risk) fail(`${name} has a pattern the loader will not run: it ${PATTERN_RISKS[risk]}`);
        else if (pattern && !pattern.test(value)) fail(`${name} must match the pattern ${schema.pattern}`);
      }
      if (schema.format === "date" && !realDate(value)) fail(`${name} must be a date like 2026-10-31 (YYYY-MM-DD)`);
      if (schema.format === "email" && !EMAIL_LIKE.test(value)) fail(`${name} must be an email address`);
    } else if (typeof value === "number") {
      if (Number.isFinite(schema.minimum) && value < schema.minimum) fail(`${name} must be at least ${schema.minimum}`);
      if (Number.isFinite(schema.maximum) && value > schema.maximum) fail(`${name} must be at most ${schema.maximum}`);
      if (Number.isFinite(schema.exclusiveMinimum) && value <= schema.exclusiveMinimum) fail(`${name} must be more than ${schema.exclusiveMinimum}`);
      if (Number.isFinite(schema.exclusiveMaximum) && value >= schema.exclusiveMaximum) fail(`${name} must be less than ${schema.exclusiveMaximum}`);
    } else if (Array.isArray(value)) {
      if (Number.isFinite(schema.minItems) && value.length < schema.minItems) fail(`${name} must have at least ${schema.minItems} items`);
      if (Number.isFinite(schema.maxItems) && value.length > schema.maxItems) fail(`${name} must have at most ${schema.maxItems} items`);
      if (isObject(schema.items)) {
        for (let i = 0; i < Math.min(value.length, MAX_CHECK_ITEMS); i++) checkValue(value[i], schema.items, `${name}[${i}]`, problems, depth + 1);
      }
    } else if (isObject(value)) {
      const nullAllowed = (key) => allowsNull(schema.properties?.[key]);
      const missing = (key) => !Object.hasOwn(value, key) || value[key] === undefined || (value[key] === null && !nullAllowed(key));
      if (Array.isArray(schema.required)) {
        for (const key of schema.required) {
          if (typeof key !== "string" || !missing(key)) continue;
          const full = path ? `${path}.${key}` : key;
          if (problems.length < MAX_INPUT_PROBLEMS) problems.push({ name: full, message: `${full} is required` });
        }
      }
      if (isObject(schema.properties)) {
        for (const [key, sub] of Object.entries(schema.properties)) {
          if (!missing(key)) checkValue(value[key], sub, path ? `${path}.${key}` : key, problems, depth + 1);   // a null optional value counts as "not given"
        }
      }
    }
  }

  function allowsNull(sub, depth = 0) {
    if (!isObject(sub) || depth > MAX_CHECK_DEPTH) return false;
    if (sub.nullable === true) return true;
    const types = [].concat(sub.type ?? []).filter((t) => typeof t === "string");
    if ((types.length && !types.includes("null")) || (Array.isArray(sub.enum) && !sub.enum.includes(null))
        || (Object.hasOwn(sub, "const") && sub.const !== null)) return false;
    return types.includes("null") || Array.isArray(sub.enum) || Object.hasOwn(sub, "const")
      || [sub.anyOf, sub.oneOf].some((list) => Array.isArray(list) && list.some((branch) => allowsNull(branch, depth + 1)));
  }

  function withoutNulls(value, schema, depth = 0) {
    if (!isObject(schema) || depth > MAX_CHECK_DEPTH) return value;
    if (Array.isArray(value)) {
      if (!isObject(schema.items)) return value;
      const list = [];
      for (let i = 0; i < value.length; i++) list[i] = i < MAX_CHECK_ITEMS ? withoutNulls(value[i], schema.items, depth + 1) : value[i];
      return list;
    }
    if (!isObject(value) || !isObject(schema.properties)) return value;
    const { properties } = schema;
    const kept = [];
    for (const key of ownKeys(value)) {
      const listed = Object.hasOwn(properties, key);
      if (listed && value[key] === null && !allowsNull(properties[key])) continue;
      kept[kept.length] = [key, listed ? withoutNulls(value[key], properties[key], depth + 1) : value[key]];
    }
    if (depth > 0) return ownFromEntries(kept);              // fromEntries defines each key, so a "__proto__" key stays a key
    const out = ownCreate(null);                             // the input itself keeps no prototype (#128)
    for (const [key, v] of kept) out[key] = v;
    return out;
  }

  function inputProblems(schema, input) {
    if (!isObject(schema)) return [];
    if (!isObject(input)) return [{ name: "input", message: `input must be an object (got ${describeValue(input)})` }];
    const problems = [];
    try { checkValue(input, schema, "", problems, 0); } catch { return []; }
    return problems;
  }

  const READING_OPS = new Set(["wait_for", "extract", "navigate"]);

  function onlyReads(tool) {
    if (needsApproval(tool)) return false;
    const action = tool.action ?? {};
    if (action.type === "api_call") return String(action.request?.method ?? "").toUpperCase() === "GET";
    if (action.type === "dom_simulation") {
      return Array.isArray(action.steps) && action.steps.every((s) => isObject(s) && READING_OPS.has(s.op));
    }
    return false;
  }

  function returnsSiteText(tool) {
    const action = tool.action ?? {};
    if (action.type === "api_call" || action.type === "bridge_call") return true;
    return reportsChanges(tool) || (action.type === "dom_simulation" && Array.isArray(action.steps) && action.steps.some((s) => isObject(s) && s.op === "extract"));
  }

  function toolAnnotations(tool) {
    const annotations = isObject(tool.annotations) ? { ...tool.annotations } : {};
    if (returnsSiteText(tool)) annotations.untrustedContentHint = true;
    if (annotations.readOnlyHint === true && !onlyReads(tool)) annotations.readOnlyHint = false;
    if (needsApproval(tool) || riskOfTool(tool)) annotations.consequentialHint = true;
    return annotations;
  }

  const LIMITS_KEY = `webmcp-forge:limits:${siteId}`;
  const MAX_HOLD_MS = 60000;
  const limiter = {
    calls: 0,
    refused: 0,
    total: [],                          // start times (Date.now()) of the calls in the window, oldest first
    tools: new Map(),                   // key -> { name, starts, failures, pausedUntil, busy }
    warnedPage: false,
  };
  const limitKey = (tool) => ownStringify([tool.name, Array.isArray(tool.available_on) ? tool.available_on : null]);
  const nameOfKey = (key) => {
    try { const [name] = ownParse(key); return typeof name === "string" ? name : undefined; } catch { return undefined; }
  };
  const newState = (name) => ({ name, starts: [], failures: 0, pausedUntil: 0, busy: 0 });
  const toolState = (tool) => {
    const key = limitKey(tool);
    if (!limiter.tools.has(key)) limiter.tools.set(key, newState(tool.name));
    return limiter.tools.get(key);
  };

  const exclusiveOf = new WeakMap();
  function exclusive(tool) {
    if (!exclusiveOf.has(tool)) {
      const { action } = tool;
      const onPage = action?.type === "declarative_form"
        || (action?.type === "dom_simulation" && Array.isArray(action.steps) && action.steps.some((step) => step?.op === "click" || step?.op === "open"))
        || onlyNavigates(action);
      exclusiveOf.set(tool, needsApproval(tool) || Boolean(riskOfTool(tool)) || onPage);
    }
    return exclusiveOf.get(tool);
  }

  const usable = (v, [count, ms], now) =>
    (Array.isArray(v) ? v.filter((t) => Number.isFinite(t) && t <= now && t > now - ms).slice(-count) : []);
  const usablePause = (v, now) => (Number.isFinite(v) ? Math.min(v, now + LIMITS.pauseMs) : 0);

  function readLimits() {
    let saved;
    try { saved = ownParse(sessionStorage.getItem(LIMITS_KEY) ?? "null"); } catch { return; }
    if (!isObject(saved)) return;
    const now = Date.now();
    const merge = (mine, theirs, size) => {
      const counts = new Map();
      for (const list of [mine, usable(theirs, size, now)]) {
        const here = new Map();
        for (const t of list) here.set(t, (here.get(t) ?? 0) + 1);
        for (const [t, n] of here) counts.set(t, Math.max(counts.get(t) ?? 0, n));
      }
      return usable([...counts].flatMap(([t, n]) => Array(n).fill(t)).sort((a, b) => a - b), size, now);
    };
    limiter.total = merge(limiter.total, saved.total, LIMITS.total);
    if (!isObject(saved.tools)) return;
    for (const [key, v] of Object.entries(saved.tools)) {
      const name = nameOfKey(key);
      if (!isObject(v) || name === undefined) continue;
      if (!limiter.tools.has(key)) limiter.tools.set(key, newState(name));
      const state = limiter.tools.get(key);
      state.starts = merge(state.starts, v.starts, LIMITS.perTool);
      state.failures = Math.max(state.failures, whole(v.failures, 0) ? Math.min(v.failures, LIMITS.failures - 1) : 0);
      state.pausedUntil = Math.max(state.pausedUntil, usablePause(v.pausedUntil, now));
    }
  }
  function saveLimits() {
    const now = Date.now();
    const tools = {};
    for (const [key, state] of limiter.tools) {
      state.starts = usable(state.starts, LIMITS.perTool, now);
      if (!state.starts.length && !state.failures && state.pausedUntil <= now && !state.busy) {
        limiter.tools.delete(key);
        continue;
      }
      tools[key] = { starts: state.starts, failures: state.failures, pausedUntil: state.pausedUntil };
    }
    limiter.total = usable(limiter.total, LIMITS.total, now);
    try { sessionStorage.setItem(LIMITS_KEY, ownStringify({ total: limiter.total, tools })); } catch { /* no storage: limits per page */ }
  }
  readLimits();

  function waitFor(starts, size, now) {
    const kept = usable(starts, size, now);
    starts.splice(0, starts.length, ...kept);
    return kept.length < size[0] ? 0 : kept[0] + size[1] - now;
  }

  function admit(tool) {
    readLimits();
    const now = Date.now();
    const state = toolState(tool);
    const refuse = (result) => { limiter.refused++; return result; };
    if (limiter.calls >= LIMITS.perPage) {
      if (!limiter.warnedPage) console.warn(LOG, `${LIMITS.perPage} tool calls on this page; every tool is refused until the page is reloaded`);
      limiter.warnedPage = true;
      return refuse({ ok: false, error: "too many calls on this page; reload to continue" });
    }
    state.pausedUntil = usablePause(state.pausedUntil, now);
    if (state.pausedUntil > now) {
      return refuse({ ok: false, error: "tool paused after repeated failures", retry_after_ms: Math.ceil(state.pausedUntil - now) });
    }
    const wait = Math.max(waitFor(state.starts, LIMITS.perTool, now), waitFor(limiter.total, LIMITS.total, now));
    if (wait > 0) return refuse({ ok: false, error: "rate_limited", retry_after_ms: Math.ceil(wait) });
    if (exclusive(tool) && state.busy > 0) return refuse({ ok: false, error: "already running" });
    limiter.calls++;
    state.starts.push(now);
    limiter.total.push(now);
    saveLimits();
    return undefined;
  }

  function settle(tool, result) {
    if (!isObject(result) || result.cancelled === true || result.error === "cancelled" || result.sent === true) return;
    if (result.approval_unavailable === true) return;  // a box nobody saw says nothing about the tool (#33)
    if (result.opened !== undefined) return;            // a form tool that opened its own page (#467): it did not fail
    readLimits();
    const state = toolState(tool);
    if (state.pausedUntil > Date.now()) return;
    if (result.ok !== false) {
      state.failures = 0;
    } else if (++state.failures >= LIMITS.failures) {
      state.failures = 0;
      state.pausedUntil = Date.now() + LIMITS.pauseMs;
    }
    saveLimits();
  }

  function holdWhileLeaving(start) {
    let leaving = false;
    const onNavigate = () => { leaving = true; };
    window.navigation?.addEventListener?.("navigate", onNavigate);
    try { start(); } finally { window.navigation?.removeEventListener?.("navigate", onNavigate); }
    return leaving ? sleep(FETCH_TIMEOUT_MS) : Promise.resolve();
  }

  const leaveFor = (target, hold) => hold(sleep(NAVIGATE_DELAY_MS).then(() => holdWhileLeaving(() => location.assign(target))));

  const limitStats = () => {
    const now = Date.now();
    const paused = [...limiter.tools.values()].filter((state) => state.pausedUntil > now).map((state) => state.name);
    return { calls: limiter.calls, refused: limiter.refused, paused: [...new Set(paused)] };
  };

  function markSiteText(result) {
    if (!isObject(result) || !Object.hasOwn(result, "data")) return result;
    const { data, source, untrusted, ...ours } = result;
    return { ...ours, source: "site", untrusted: true, data };
  }

  function maskedSchema(schema) {
    if (!isObject(schema)) return schema;
    const out = { ...schema };
    if (isObject(schema.properties)) {
      out.properties = Object.fromEntries(Object.entries(schema.properties).map(([k, v]) => [k, isSecretKey(k) ? {} : maskedSchema(v)]));
    }
    if (isObject(schema.items)) out.items = maskedSchema(schema.items);
    for (const k of ["anyOf", "oneOf", "allOf"]) if (Array.isArray(schema[k])) out[k] = schema[k].map(maskedSchema);
    return out;
  }

  function outputSchema(tool) {
    const answer = {
      type: "object",
      properties: {
        ok: { type: "boolean" }, error: { type: "string" }, status: { type: "integer" },
        source: { const: "site" }, untrusted: { const: true }, truncated: { type: "boolean" },
        missing_fields: { type: "array", items: { type: "string" } }, data: {},
      },
    };
    if (isObject(tool.output_schema)) {
      answer.if = { required: ["ok"], properties: { ok: { const: true } }, not: { required: ["truncated"] } };
      answer.then = { properties: { data: { anyOf: [maskedSchema(ownParse(ownStringify(tool.output_schema))), { type: "string" }] } } };
    }
    return {
      type: "object",
      properties: {
        content: { type: "array", items: { type: "object", properties: { type: { const: "text" }, text: { type: "string" } } } },
        structuredContent: answer,
        _meta: { type: "object" },
      },
    };
  }

  function toWebMcpTool(tool, manifest, runtime) {
    const answer = (result) => {
      const clean = scrubShapes(withoutHidden(markSiteText(result)), readableCookies());
      const text = ownStringify(clean);
      return {
        content: [{ type: "text", text }],
        ...(isObject(clean) ? { structuredContent: ownParse(text) } : {}),
        _meta: { runtime, site_id: manifest.site_id },
      };
    };
    return {
      name: tool.name,
      description: tool.description,
      inputSchema: isObject(tool.input_schema) ? ownParse(ownStringify(tool.input_schema)) : tool.input_schema,
      outputSchema: outputSchema(tool),
      annotations: toolAnnotations(tool),
      execute: async (given = {}, client) => {
        if (wasCancelled(client)) return answer({ ok: false, error: "cancelled" });
        const refused = admit(tool);
        if (refused) return answer(refused);
        const state = toolState(tool);
        const once = exclusive(tool);
        const holds = [];
        const hold = (work) => { holds.push(work); };
        if (once) state.busy++;
        let result;
        try {
          const sent = given === null ? ownCreate(null) : isObject(given) ? NO_PROTOTYPE("", given) : given;
          const problems = inputProblems(tool.input_schema, sent);
          if (problems.length) {
            result = { ok: false, error: `input is not valid: ${problems[0].message}`, invalid: problems };
            return answer(result);
          }
          const input = withoutNulls(sent, tool.input_schema);
          const page = belongsHere(tool) ? undefined : fixedPage(tool);
          if (page === undefined && tool.action.type === "declarative_form") forgetArrival();   // it runs on its own page
          result = page === undefined ? await EXECUTORS[tool.action.type](tool, input, manifest, client, hold) : openFormPage(tool, page, hold);
          return answer(result);
        } catch (err) {
          const before = onlyReads(tool) ? "" : " It may have done something before that, so check before calling it again.";
          result = { ok: false, error: `the loader could not run ${tool.name}: something went wrong inside the loader (its message is under data).${before}` };
          try { result.data = shapeText(visible(String(err?.message ?? err)), readableCookies()).slice(0, 300); } catch { result.data = "(the error could not be read)"; }
          try { console.error(LOG, `${tool.name} failed:`, err); } catch { /* a page whose console throws: the answer still goes out */ }
          return answer(result);
        } finally {
          settle(tool, result);
          if (once && holds.length) Promise.race([Promise.allSettled(holds), sleep(MAX_HOLD_MS)]).then(() => { state.busy--; });
          else if (once) state.busy--;
        }
      },
    };
  }


  function segments(path) {
    const parts = path.split("/");
    if (parts.length > 2 && parts[parts.length - 1] === "") parts.pop();
    return parts;
  }

  function placeholderAt(s, i) {
    for (const [open, close] of [["{{", "}}"], ["{", "}"]]) {
      if (!s.startsWith(open, i)) continue;
      let j = i + open.length;
      while (j < s.length && s[j] !== "{" && s[j] !== "}" && s[j] !== "/") j++;
      if (j > i + open.length && s.startsWith(close, j)) return j + close.length - i;
    }
    return 0;
  }

  function segmentParts(segment) {
    const parts = [];
    let text = "";
    for (let i = 0; i < segment.length;) {
      const n = placeholderAt(segment, i);
      if (n === 0) { text += segment[i++]; continue; }
      if (text) parts.push(text);
      text = "";
      parts.push(null);
      i += n;
    }
    if (text) parts.push(text);
    return parts;
  }

  function segmentMatches(segment, actual) {
    const parts = segmentParts(segment);
    const failed = new Set();
    const match = (p, at) => {
      if (p === parts.length) return at === actual.length;
      const key = p * (actual.length + 1) + at;
      if (failed.has(key)) return false;
      const part = parts[p];
      let ok = false;
      if (part !== null) {
        ok = actual.startsWith(part, at) && match(p + 1, at + part.length);
      } else {
        for (let end = at + 1; end <= actual.length && !ok; end++) ok = match(p + 1, end);
      }
      if (!ok) failed.add(key);
      return ok;
    };
    return match(0, 0);
  }

  const MAX_ROUTE_CHARS = 2048;
  const MAX_ROUTE_SEGMENTS = 32;
  const MAX_SEGMENT_PLACEHOLDERS = 4;
  const warnedRoutes = new Set();

  function overLimits(template, pathname) {
    if (template.length > MAX_ROUTE_CHARS || pathname.length > MAX_ROUTE_CHARS) return true;
    const want = segments(template);
    if (want.length - 1 > MAX_ROUTE_SEGMENTS || segments(pathname).length - 1 > MAX_ROUTE_SEGMENTS) return true;
    return want.some((s) => segmentParts(s).filter((part) => part === null).length > MAX_SEGMENT_PLACEHOLDERS);
  }

  function routeMatches(template, pathname) {
    if (overLimits(template, pathname)) {
      if (!warnedRoutes.has(template)) {
        warnedRoutes.add(template);
        console.warn(LOG, `route ${template.slice(0, 100)} or this page's path is over the route limits; no match`);
      }
      return false;
    }
    const want = segments(template);
    const have = segments(pathname);
    return want.length === have.length && want.every((segment, i) => segmentMatches(segment, have[i]));
  }

  const belongsHere = ({ available_on: routes }) =>
    routes == null ||
    (Array.isArray(routes) &&
      routes.some((route) => typeof route === "string" && routeMatches(route, location.pathname)));

  function fixedPage(tool) {
    const routes = tool.action?.type === "declarative_form" && Array.isArray(tool.available_on) ? tool.available_on : [];
    return routes.find((route) => {
      if (typeof route !== "string" || !route.startsWith("/") || route.startsWith("//")) return false;
      if (!segments(route).every((segment) => segmentParts(segment).every((part) => part !== null))) return false;
      let url;
      try { url = new URL(route, location.origin); } catch { return false; }
      return url.origin === location.origin && url.search === "" && url.hash === "" && routeMatches(route, url.pathname);
    });
  }

  const openedKey = () => `webmcp-forge:opened:${siteId}`;
  const REOPEN_MS = 30_000;
  const lastOpened = () => {
    try { const saved = JSON.parse(sessionStorage.getItem(openedKey()) ?? "null"); return isObject(saved) ? saved : null; } catch { return null; }
  };
  const forgetOpened = () => { try { sessionStorage.removeItem(openedKey()); } catch { /* no storage: no guard */ } };
  function forgetArrival() {
    const last = lastOpened();
    if (last && typeof last.page === "string" && routeMatches(last.page, location.pathname)) forgetOpened();
  }

  function openFormPage(tool, page, hold) {
    const last = lastOpened();
    if (last && last.page === page && Date.now() - Number(last.at) < REOPEN_MS) {
      forgetOpened();                                    // the agent may try once more on purpose; then it is opened again
      return { ok: false, error: `${tool.name} works on ${page}, but opening it a moment ago led to ${location.pathname} instead (a redirect?), so it is not opened again` };
    }
    try { sessionStorage.setItem(openedKey(), JSON.stringify({ name: tool.name, page, at: Date.now() })); } catch { /* no storage: no guard */ }
    hold(sleep(SUBMIT_DELAY_MS).then(() => holdWhileLeaving(() => {
      try { location.assign(new URL(page, location.origin).href); } catch (err) { console.warn(LOG, `${tool.name}: could not open ${page}:`, err); }
    })));
    return { ok: false, opened: page, error: `${tool.name} works on ${page}: the loader is opening that page, call ${tool.name} again there` };
  }


  function frameRefusal(manifest) {
    if (window.top === window) return undefined;
    const parents = Array.from(location.ancestorOrigins ?? []);   // nearest parent first
    const why = (reason, hint = "") => `${reason}, so no tools were registered for ${siteId}.${hint}`;
    if (parents.length === 0) return why("this page is in a frame and this browser does not say which site framed it");
    const listed = Array.isArray(manifest.allow_in_frames_from) ? manifest.allow_in_frames_from : [];
    const allowed = new Set([...manifest.origins, ...listed].filter((origin) => typeof origin === "string"));
    const refused = parents.filter((origin) => origin === "null" || !allowed.has(origin));
    if (refused.length === 0) return undefined;
    const named = refused.map((origin) => (origin === "null" ? "a page with no origin (sandboxed, or a data: page; no list can allow it)" : origin));
    return why(
      `this page is framed by ${named.join(", ")}, which the manifest does not allow`,
      refused.some((origin) => origin !== "null") ? " A site that must show this one in a frame can be listed in the manifest's allow_in_frames_from." : "",
    );
  }

  function reportFramed(message) {
    console.info(LOG, message);
    document.documentElement.dataset.webmcpForgeMode = "framed";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "framed",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }


  function previewVisitor() {
    const key = `webmcp-forge:preview:${siteId}`;
    if (previewAsked) {
      try { sessionStorage.setItem(key, "1"); } catch { /* no storage: this page has the tools, the next one needs the flag again */ }
      return true;
    }
    try { if (sessionStorage.getItem(key) === "1") return true; } catch { /* no storage: only the flag and the cookie count */ }
    try { return document.cookie.split(";").some((pair) => pair.trim() === "webmcp_forge_preview=1"); } catch { return false; }
  }

  function reportPreview() {
    console.info(LOG, `preview mode: the tools of ${siteId} are shown only to visitors who opened a page of the site with ?webmcp-forge=preview (or have the cookie webmcp_forge_preview=1)`);
    document.documentElement.dataset.webmcpForgeMode = "preview";
    window.__webmcpForgeLoader = Object.freeze({
      mode: "preview",
      siteId,
      get tools() { return []; },
      unregisterAll: () => {},
    });
  }


  const NO_PROTOTYPE = (key, value) => {
    if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
    const bare = ownCreate(null);
    for (const k of ownKeys(value)) bare[k] = value[k];
    return bare;
  };
  function deepFreeze(value, depth = 0) {
    if (value === null || typeof value !== "object" || depth > 64) return value;
    for (const k of ownKeys(value)) deepFreeze(value[k], depth + 1);
    return ownFreeze(value);
  }

  (async () => {
    const found = await getModelContext();
    if (!found) return reportUnsupported();
    const { mc, runtime } = found;
    if (!toolsUrl) return console.error(LOG, `data-tools is not an address (${ownStringify(toolsAttr)}), so no tools were registered for ${siteId}`);
    const bytes = await ownFetch(toolsUrl, { credentials: "omit", cache: "no-cache" })
      .then((r) => (r.ok ? ownApply(ownArrayBuffer, r, []) : Promise.reject(new Error(`manifest HTTP ${r.status}`))));
    const manifest = deepFreeze(ownParse(ownDecode(bytes), NO_PROTOTYPE));

    if (!SCHEMA_VERSIONS.includes(manifest.schema_version)) {
      throw new Error(`unsupported manifest schema_version ${ownStringify(manifest.schema_version)}`);
    }
    if (manifest.site_id !== siteId) throw new Error(`manifest is for ${manifest.site_id}, not ${siteId}`);
    if (!manifest.origins.includes(location.origin)) throw new Error(`${location.origin} is not an allowed origin`);

    const framed = frameRefusal(manifest);
    if (framed) return reportFramed(framed);

    if (manifest.preview === true && !previewVisitor()) return reportPreview();

    if (REPLACED.includes("fetch")) {
      console.warn(LOG, "window.fetch is not the browser's own: another script replaced it before the loader ran, and the tools' requests go through it");
    }

    const authProblem = manifest.auth === undefined ? "the manifest has no auth block" : authDefinitionError(manifest.auth);
    if (manifest.auth !== undefined && authProblem) console.error(LOG, `auth block not usable: ${authProblem}`);
    authState.login = loginSources(manifest);

    const tools = manifest.tools.filter((tool) => {
      if (!Object.hasOwn(EXECUTORS, tool.action?.type)) {
        console.warn(LOG, `skipping ${tool.name}: action ${tool.action?.type} not supported yet`);
        return false;
      }
      if (tool.action.type === "api_call" && tool.action.request?.auth === true && authProblem) {
        console.warn(LOG, `skipping ${tool.name}: it needs a login pass, but ${authProblem}`);
        return false;
      }
      if (confirmReplaced && needsApproval(tool)) return false;
      return true;
    });
    if (confirmReplaced) {
      const skipped = manifest.tools.filter((tool) => needsApproval(tool)).map((tool) => tool.name);
      console.error(LOG, `window.confirm is not the browser's own: another script replaced it before the loader ran, so the "Allow?" box cannot be trusted. ` +
        `The tools that need the person's yes are not registered${skipped.length ? ` (${skipped.join(", ")})` : ""}, and no other call that would ask runs`);
    }

    const registered = new Map();
    let stopped = false;
    const conflicts = [];
    const letGo = new Map();      // name -> when this loader unregistered it
    const retried = new Set();    // names refused once and tried again
    const waiting = new Set();    // names whose one more try is still to come (a route check meanwhile leaves them)
    const stopAll = () => {
      stopped = true;
      for (const { controller } of registered.values()) controller.abort();
      registered.clear();
    };

    function register(tool) {
      if (stopped) return;   // a stolen name stopped everything while the others were being registered
      const controller = new AbortController();
      const failed = (err) => {
        if (registered.get(tool.name)?.controller === controller) registered.delete(tool.name);
        const saysTaken = /already|duplicate/i.test(String(err?.message ?? err));
        if (err?.name !== "InvalidStateError" && !saysTaken) return console.error(LOG, `could not register ${tool.name}:`, err);
        const justLetGo = Date.now() - (letGo.get(tool.name) ?? -Infinity) < 2000;
        if ((justLetGo || !saysTaken) && !retried.has(tool.name)) {
          retried.add(tool.name);
          waiting.add(tool.name);
          setTimeout(() => { waiting.delete(tool.name); resync(); }, 100);
          return;
        }
        retried.delete(tool.name);
        if (!conflicts.includes(tool.name)) conflicts.push(tool.name);
        console.error(LOG, `tool ${tool.name} was already registered by another script on this page: the agent would call that one, not ours`);
        if (needsApproval(tool) && !stopped) {
          stopAll();
          console.error(LOG, `${tool.name} needs the person's yes, so none of the tools of ${siteId} are registered on this page`);
        }
      };
      registered.set(tool.name, { tool, controller });
      try {
        Promise.resolve(mc.registerTool(toWebMcpTool(tool, manifest, runtime), { signal: controller.signal }))
          .then(() => { retried.delete(tool.name); }, failed);
      } catch (err) {
        failed(err);
      }
    }

    function syncTools() {
      if (stopped) return;
      const wanted = new Map(); // the first matching tool with a given name wins
      for (const tool of tools) {
        if (!wanted.has(tool.name) && !conflicts.includes(tool.name) && belongsHere(tool)) wanted.set(tool.name, tool);
      }
      for (const tool of tools) {
        if (!wanted.has(tool.name) && !conflicts.includes(tool.name) && fixedPage(tool) !== undefined) wanted.set(tool.name, tool);
      }
      for (const [name, entry] of registered) {
        if (wanted.get(name) !== entry.tool) {
          registered.delete(name);
          letGo.set(name, Date.now());
          entry.controller.abort();
        }
      }
      for (const [name, tool] of wanted) {
        if (!registered.has(name) && !waiting.has(name)) register(tool);
      }
    }

    const resync = () => {
      try { syncTools(); } catch (err) { console.error(LOG, err); }
    };

    syncTools();

    window.addEventListener("popstate", resync);
    if (window.__webmcpForgeHistoryWrapped) console.warn(LOG, "another script set window.__webmcpForgeHistoryWrapped before the loader ran; route changes are watched anyway");
    {
      try {
        Object.defineProperty(window, "__webmcpForgeHistoryWrapped", { value: true, writable: false, configurable: false, enumerable: true });
      } catch {
        try { window.__webmcpForgeHistoryWrapped = true; } catch { /* read-only already: the mark stays as it is */ }
      }
      for (const method of ["pushState", "replaceState"]) {
        const original = history[method];
        history[method] = function (...args) {
          const result = original.apply(this, args);
          resync();
          return result;
        };
      }
    }

    window.navigation?.addEventListener?.("currententrychange", resync);

    document.documentElement.dataset.webmcpForgeMode = runtime;
    window.__webmcpForgeLoader = Object.freeze({
      mode: runtime,
      siteId,
      get tools() { return [...registered.keys()]; },
      preflight: (name, input) => {
        const entry = registered.get(name);
        if (entry?.tool.action?.type !== "dom_simulation") return { ok: false, error: "not a registered dom_simulation tool" };
        const bare = withoutNulls(isObject(input) ? NO_PROTOTYPE("", input) : ownCreate(null), entry.tool.input_schema);
        return ownParse(ownStringify(scrubShapes(withoutHidden(preflightDom(entry.tool, bare, manifest)), readableCookies())));
      },
      get stats() { return limitStats(); },
      get conflicts() { return [...conflicts]; },
      replaced: REPLACED,
      unregisterAll: stopAll,
    });
    console.info(LOG, `${runtime}: ${registered.size} tools registered for ${siteId} on ${location.pathname}`);
  })().catch((err) => console.error(LOG, err));
})();
