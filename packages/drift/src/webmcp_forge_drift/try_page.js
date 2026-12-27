// Runs in every page of `webmcp-forge-try`, after page_stub.js (Playwright add_init_script). Top page only.
//
// Three small jobs, all behind `window.__try`:
// 1. WATCH: a MutationObserver and a snapshot of the field values. `watchStart()` begins, `watchStop()` returns the raw
//    changes (text that appeared or went away per element, attribute flips, field values before -> after). Python
//    (try_changes.py) turns them into sentences.
// 2. TOUCHES: capture listeners for focus, input, change and click. They note what a tool touched ("fill: 2", "click")
//    and, in live mode, draw a red box with a short label around it.
// 3. PANEL: a small box ("tool 3 of 12: add_to_cart {...} -> running") and the red boxes. Both live inside ONE element
//    with a closed shadow root and `pointer-events: none`: the site's CSS cannot reach into it, a selector such as
//    `div` or `button` (the loader's, or a tool's) cannot match anything in it, and a click never lands on it. Only the
//    "Next" button of --step takes clicks.
(() => {
  if (window !== window.top || window.__try) return;
  const HOST_TAG = "webmcp-forge-try-panel";
  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "LINK", "META", "TEMPLATE"]);
  const ATTRS = ["aria-expanded", "aria-hidden", "aria-pressed", "aria-selected", "aria-checked", "hidden", "disabled", "open", "checked"];
  const MAX_TEXT = 90;
  const MAX_RECORDS = 4000;
  const MOVE_MARK = "__webmcp_forge_try_move__ ";       // MOVE_MARK in try_run.py
  // Our own copy, taken before any script of the site runs: a site that switches console.debug off cannot hide the marks
  const debug = console.debug.bind(console);

  const T = (window.__try = { live: !!window.__tryLive, nextClicked: false, touches: [], state: null, doc: Math.random().toString(36).slice(2), ttl: window.__tryTtl || 1800 });
  let host = null;
  let root = null;
  let panel = null;
  let layer = null;

  const cut = (text, n = MAX_TEXT) => (text.length > n ? text.slice(0, n - 1) + "…" : text);
  const clean = (text) => String(text == null ? "" : text).replace(/\s+/g, " ").trim();

  function label(el) {
    if (!el || el.nodeType !== 1) return "page";
    if (el.id) return "#" + el.id;
    const aria = el.getAttribute("aria-label");
    const classes = [...el.classList].filter((c) => /^[a-z][\w-]{0,30}$/i.test(c)).slice(0, 2).map((c) => "." + c).join("");
    return el.tagName.toLowerCase() + classes + (aria ? ` "${cut(clean(aria), 24)}"` : "");
  }

  // ---- the panel and the boxes ----

  function ensureHost() {
    if (host && host.isConnected) return true;
    if (!document.documentElement) return false;
    host = document.createElement(HOST_TAG);
    host.style.cssText = "all:initial;position:fixed;top:0;left:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483647;";
    root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `<style>
      :host { all: initial; }
      * { box-sizing: border-box; pointer-events: none; }
      .panel { position: fixed; top: 8px; right: 8px; max-width: 360px; background: #111c; color: #fff; font: 12px/1.4 system-ui, sans-serif;
               padding: 6px 10px; border-radius: 6px; direction: ltr; text-align: left; border-left: 4px solid #888; }
      .panel.running { border-left-color: #e0a000; } .panel.ok { border-left-color: #2da44e; } .panel.error { border-left-color: #d1242f; }
      .panel.hidden { display: none; }
      .panel code { font: 11px ui-monospace, monospace; word-break: break-all; }
      .panel button { pointer-events: auto; margin-top: 4px; font: inherit; padding: 2px 10px; cursor: pointer; }
      .box { position: fixed; border: 2px solid #e5181b; border-radius: 3px; background: #e5181b14; }
      .tag { position: absolute; left: -2px; top: -18px; background: #e5181b; color: #fff; font: 11px/16px system-ui, sans-serif;
             padding: 0 5px; border-radius: 3px; white-space: nowrap; direction: ltr; }
    </style><div class="panel hidden"></div><div class="layer"></div>`;
    panel = root.querySelector(".panel");
    layer = root.querySelector(".layer");
    document.documentElement.append(host);
    if (T.state) render();
    return true;
  }

  function render() {
    const s = T.state;
    if (!s || !panel) return;
    panel.className = "panel " + s.status;
    panel.textContent = "";
    const line = document.createElement("div");
    const where = s.total ? `tool ${s.index} of ${s.total}: ` : "";
    line.append(where);
    const name = document.createElement("b");
    name.textContent = s.name;
    line.append(name, " ");
    if (s.args) { const code = document.createElement("code"); code.textContent = cut(s.args, 120); line.append(code, " "); }
    line.append("→ " + s.status + (s.detail ? ` (${cut(s.detail, 80)})` : ""));
    panel.append(line);
    if (s.waiting) {
      const next = document.createElement("button");
      next.textContent = "Next";
      next.addEventListener("click", (e) => { e.stopPropagation(); T.nextClicked = true; });
      panel.append(next);
    }
  }

  T.setPanel = (state) => { T.state = state; if (ensureHost()) render(); };
  T.hidePanel = (hidden) => { if (ensureHost()) panel.classList.toggle("hidden", hidden); };

  function showBox(rect, text, ttl) {
    if (!ensureHost() || !(rect.width > 0 && rect.height > 0)) return;
    const box = document.createElement("div");
    box.className = "box";
    box.style.cssText = `left:${rect.left - 2}px;top:${rect.top - 2}px;width:${rect.width + 4}px;height:${rect.height + 4}px;`;
    if (text) { const tag = document.createElement("span"); tag.className = "tag"; tag.textContent = text; box.append(tag); }
    layer.append(box);
    if (ttl) setTimeout(() => box.remove(), ttl);
  }
  T.drawBoxes = (rects) => { for (const r of rects) showBox({ left: r.x, top: r.y, width: r.w, height: r.h }, r.label || "", 0); };
  T.clearBoxes = () => { if (layer) layer.textContent = ""; };

  // ---- touches ----

  const touched = new Map();      // element -> the entry in T.touches, so ten keystrokes in one field are one line
  function isSecret(el) { return el instanceof HTMLInputElement && el.type === "password"; }
  function note(el, kind, extra) {
    const name = label(el);
    const text = extra ? `${kind}: ${cut(extra, 24)}` : kind;
    let entry = touched.get(el);
    if (entry && (kind === "fill" || kind === "select" || kind === "check")) { entry.text = text; entry.what = name; }
    else if (!entry || kind === "click") { entry = { what: name, text, kind }; T.touches.push(entry); touched.set(el, entry); }
    if (T.live) {
      const r = el.getBoundingClientRect();
      showBox(r, text, T.ttl);
    }
  }
  const press = (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el || (host && (e.composedPath()[0] === host))) return;
    if (e.type === "click") {
      note(el.closest("button,a,input,select,textarea,summary,label,[role=button],[role=tab],[role=link]") || el, "click");
      // During a tool call, remember which click step this click is (#337), only while the loader's `el.click()` runs:
      // a link starts its page load inside that call, so the `navigate` handler below sees it; the next microtask (the
      // loader's next await) forgets it, so a later select or timer that moves the page is not blamed on this click.
      if (observer) {
        const step = clickedStep(e);
        if (step !== null) { clicking = step; queueMicrotask(() => { if (clicking === step) clicking = null; }); }
      }
    }
    else if (e.type === "input" && /^(INPUT|TEXTAREA)$/.test(el.tagName) && !/^(checkbox|radio)$/.test(el.type)) note(el, "fill", isSecret(el) ? "***" : el.value);
    else if (e.type === "change" && el.tagName === "SELECT") note(el, "select", el.selectedOptions[0] ? clean(el.selectedOptions[0].text) : el.value);
    else if (e.type === "change" && /^(checkbox|radio)$/.test(el.type)) note(el, el.checked ? "check" : "uncheck");
    else if (e.type === "focusin" && T.live) { const r = el.getBoundingClientRect(); showBox(r, "focus", T.ttl); }
  };
  for (const type of ["click", "input", "change", "focusin"]) window.addEventListener(type, press, true);

  // ---- watching the page ----

  let observer = null;
  let stepSelectors = [];      // [[step index, selector], ...] of the running tool's click steps
  let lastStep = -1;
  let clicking = null;         // the click step whose click is being handled right now, or null
  let submitting = null;       // {step, event, action}: a click step's click sent a form (its page load starts later)
  let moveSent = false;
  // The click step this click was on: the loader clicks the very element its selector found, so only the element the
  // event was sent to counts (not one around it: a label's second click on its box, a click inside a panel, match
  // nothing). Steps after the last one seen come first, so two click steps with the same selector are told apart.
  function clickedStep(e) {
    const el = e.composedPath()[0];
    if (!(el instanceof Element)) return null;
    const hit = ([, selector]) => { try { return el.matches(selector); } catch { return false; } };
    const found = stepSelectors.find((s) => s[0] > lastStep && hit(s)) || stepSelectors.find(hit);
    if (!found) return null;
    lastStep = found[0];
    return found[0];
  }
  // The page starts to leave (a link, a form submit, a script that sets the address): one console line, the first time
  // in a call, with the click step being handled at that moment or "none". It reaches Python even though this document
  // is about to go. A change inside the page (pushState, a #hash) and a download (the page stays) do not count.
  // A submit button: the form's submit event fires inside the click, but Chromium starts the page load later. The submit
  // is named only for a page load to the form's own address (its action, path only) and only if no handler of the page
  // cancelled it (checked when the page leaves, when every handler has run). A later select or timer that sends the
  // page elsewhere is not blamed on it.
  const formAction = Object.getOwnPropertyDescriptor(HTMLFormElement.prototype, "action").get;
  const buttonAction = Object.getOwnPropertyDescriptor(HTMLButtonElement.prototype, "formAction").get;
  const where = (url) => { try { const u = new URL(url, location.href); return u.origin + u.pathname; } catch { return null; } };
  window.addEventListener("submit", (e) => {
    if (!observer || clicking === null || !(e.target instanceof HTMLFormElement)) return;
    const button = e.submitter instanceof HTMLButtonElement && e.submitter.hasAttribute("formaction") ? e.submitter : null;
    submitting = { step: clicking, event: e, action: where(button ? buttonAction.call(button) : formAction.call(e.target)) };
  }, true);
  window.navigation?.addEventListener?.("navigate", (e) => {
    if (!observer || moveSent || e.destination?.sameDocument || e.downloadRequest != null) return;
    moveSent = true;
    const sent = submitting && !submitting.event.defaultPrevented && submitting.action === where(e.destination?.url);
    const step = clicking !== null ? clicking : sent ? submitting.step : null;
    debug(MOVE_MARK + (step === null ? "none" : step));
  });
  let records = [];
  let before = new Map();
  const fields = () => [...document.querySelectorAll("input,textarea,select")].slice(0, 600);
  const valueOf = (el) => (isSecret(el) ? "***" : el.type === "checkbox" || el.type === "radio" ? String(el.checked) : el.value);

  T.watchStart = (selectors) => {
    stepSelectors = Array.isArray(selectors) ? selectors : []; lastStep = -1; clicking = null; submitting = null; moveSent = false;
    T.touches.length = 0; touched.clear();
    records = []; before = new Map();
    if (observer) observer.disconnect();
    for (const el of fields()) before.set(el, valueOf(el));
    observer = new MutationObserver((list) => { if (records.length < MAX_RECORDS) records.push(...list); });
    observer.observe(document, { subtree: true, childList: true, characterData: true, characterDataOldValue: true,
                                 attributes: true, attributeOldValue: true, attributeFilter: ATTRS });
    return T.doc;      // names this document: a page that loaded again has another one
  };

  T.watchStop = () => {
    if (!observer) return { elements: [], fields: [], touches: [...T.touches], doc: T.doc };
    records.push(...observer.takeRecords());
    observer.disconnect();
    observer = null;
    const by = new Map();      // element -> {added, removed, attrs}
    const slot = (el) => { if (!by.has(el)) by.set(el, { el, added: [], removed: [], attrs: [], boxes: new Set() }); return by.get(el); };
    const textOf = (node) => (node === host ? "" : node.nodeType === 3 ? clean(node.data) : node.nodeType === 1 && !SKIP_TAGS.has(node.tagName) ? clean(node.textContent) : "");
    for (const r of records) {
      if (r.target === host) continue;
      if (r.type === "childList") {
        const parent = r.target.nodeType === 1 ? r.target : r.target.parentElement;
        if (!parent || SKIP_TAGS.has(parent.tagName)) continue;
        const s = slot(parent);
        for (const n of r.addedNodes) {
          const t = textOf(n);
          if (!t) continue;
          // a new element is named by itself (div.popup), a new piece of text by the element it is in
          const owner = n.nodeType === 1 ? slot(n) : s;
          owner.added.push(cut(t));
          if (n.nodeType === 1) owner.boxes.add(n);
        }
        for (const n of r.removedNodes) { const t = textOf(n); if (t) s.removed.push(cut(t)); }
      } else if (r.type === "characterData") {
        const parent = r.target.parentElement;
        if (!parent || SKIP_TAGS.has(parent.tagName)) continue;
        const s = slot(parent);
        const was = clean(r.oldValue), now = clean(r.target.data);
        if (was !== now) { if (was) s.removed.push(cut(was)); if (now) s.added.push(cut(now)); }
      } else if (r.type === "attributes" && r.target.nodeType === 1) {
        const now = r.target.getAttribute(r.attributeName);
        if (now !== r.oldValue) slot(r.target).attrs.push(`${r.attributeName}: ${r.oldValue === null ? "(none)" : cut(r.oldValue, 30)} -> ${now === null ? "(none)" : cut(now, 30)}`);
      }
    }
    const out = { elements: [], fields: [], touches: [...T.touches], doc: T.doc };
    const view = { w: innerWidth, h: innerHeight };
    const rectOf = (el) => {
      if (!el.isConnected) return null;
      const r = el.getBoundingClientRect();
      if (!(r.width > 0 && r.height > 0)) return null;
      if (r.bottom < 0 || r.right < 0 || r.top > view.h || r.left > view.w) return { off: true };
      return { x: Math.max(0, r.left), y: Math.max(0, r.top), w: Math.min(r.width, view.w), h: Math.min(r.height, view.h) };
    };
    for (const s of by.values()) {
      if (!s.added.length && !s.removed.length && !s.attrs.length) continue;
      const boxes = [...s.boxes].map(rectOf).filter(Boolean);
      out.elements.push({ label: label(s.el), added: s.added.slice(0, 6), removed: s.removed.slice(0, 6), attrs: s.attrs.slice(0, 4),
                          rects: (boxes.length ? boxes : [rectOf(s.el)].filter(Boolean)).slice(0, 3) });
      if (out.elements.length >= 80) break;
    }
    const filled = new Set([...touched.keys()].map((el) => el.id).filter(Boolean));
    for (const el of fields()) {
      const known = before.has(el), was = known ? before.get(el) : "(none)", now = valueOf(el);
      // a field that came during the call (the email box of "No account") counts only when the tool filled it, or filled
      // the one with its id that the page has replaced
      if (known ? was !== now : touched.has(el) || filled.has(el.id)) out.fields.push({ label: label(el), before: cut(was, 40), after: cut(now, 40), rect: rectOf(el) });
    }
    return out;
  };

  document.addEventListener("DOMContentLoaded", () => { ensureHost(); }, { once: true });
})();
