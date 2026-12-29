"""Read-only extraction of one rendered page into site-map shaped records.

`extract_page` pulls every raw fact it needs with a single `page.evaluate`
(which only reads the DOM), then builds `ElementInfo`/`FormInfo` in Python,
classifies every control with the fail-closed rules in `risk.py`, and resolves
a selector for each record that matches exactly one element on the page. It
never clicks, types or submits anything.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from webmcp_forge_schema.csrf import CSRF_NAME
from webmcp_forge_schema.selectors import is_pure_css, split_shadow

from .elements import ElementInfo, FormInfo
from .payloads import looks_secret, redact_url, truncate
from .risk import classify_action, classify_form, has_guest_option, kind_hint
from .selectors import candidate_selectors, quote
from .templating import path_template

IdPrefix = Literal["p", "f", "a", "r"]
_PREFIXES = frozenset({"p", "f", "a", "r"})
# site-map kind_hint enum; risk.kind_hint can also say "register" (an auth form).
_KIND_HINTS = frozenset({"search", "contact", "login", "checkout", "unknown"})
_TEXT_LIMIT = 200
_RISK_ORDER = ("safe", "mutating", "auth", "irreversible")


class IdAllocator:
    """Hands out `p1`, `f1`, `a1`, `r1`, ... with an independent counter per prefix."""

    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def next(self, prefix: IdPrefix) -> str:
        if prefix not in _PREFIXES:
            raise ValueError(f"unknown id prefix {prefix!r}")
        n = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = n
        return f"{prefix}{n}"

    def peek(self, prefix: IdPrefix) -> str:
        """The id the next `next(prefix)` call will return, without consuming it."""
        if prefix not in _PREFIXES:
            raise ValueError(f"unknown id prefix {prefix!r}")
        return f"{prefix}{self._counters.get(prefix, 0) + 1}"


@dataclass
class PageExtract:
    page: dict
    forms: list[dict] = field(default_factory=list)
    actions: list[dict] = field(default_factory=list)
    action_handles: dict[str, str] = field(default_factory=dict)
    # CSRF token sources seen on this page: [{"from": "cookie"|"meta"|"input", "name": ...}].
    csrf: list[dict] = field(default_factory=list)


# The names developers gave a control and its children, for the second opinion in risk.py only
# (`code_names_risk`): class, id, name, test ids, data-action/icon and an SVG <use href="#icon-x">.
# Shared with the crawler's live re-check. Read-only.
CODE_NAMES_JS = r"""
(el) => {
  const KEYS = ["class", "id", "name", "data-testid", "data-test", "data-cy", "data-qa",
                "data-action", "data-icon", "data-lucide", "data-feather"];
  const out = [];
  const add = (n) => {
    for (const k of KEYS) { const v = n.getAttribute(k); if (v) out.push(v); }
    if (n.localName === "use") {
      const h = n.getAttribute("href") || n.getAttribute("xlink:href");
      if (h) out.push(h);
    }
  };
  add(el);
  Array.from(el.querySelectorAll("*")).slice(0, 50).forEach(add);
  return out.join(" | ").slice(0, 2000);
}
"""


# One read-only pass over the DOM. Nothing here mutates the document. Given one element (the
# argument `locator.evaluate` passes), it returns only that field's raw facts (see `live_field`).
_EXTRACT_JS = r"""
(only) => {
  const FIELD_Q = "input, select, textarea";
  const SKIP_INPUT = new Set(["hidden", "submit", "button", "reset", "image"]);
  const BUTTON_Q = "button, input[type=submit], input[type=button], input[type=image], [role=button]";
  const ACTION_Q = [
    "a[href]", "button", "input[type=submit]", "input[type=button]", "input[type=reset]",
    "input[type=image]", "summary", "[role=button]", "[role=link]", "[role=tab]",
    "[role=menuitem]", "[role=menuitemcheckbox]", "[role=menuitemradio]", "[role=switch]",
    "[role=checkbox]", "[role=radio]", "[role=option]", "[onclick]",
  ].join(", ");

  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const codeNames = __CODE_NAMES_JS__;
  const visible = (el) => el.checkVisibility
    ? el.checkVisibility({ visibilityProperty: true })
    : el.getClientRects().length > 0;
  const attrsOf = (el) => {
    const out = {};
    for (const a of el.attributes) out[a.name] = a.value;
    return out;
  };
  // #690: an element inside a shadow root: its host's path, " >>> ", then its path inside the root (`find` in
  // _SHADOW_JS reads it back).
  const domPath = (el) => {
    const parts = [];
    for (let n = el; n && n !== document.documentElement; n = n.parentElement) {
      let i = 1;
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) i++;
      parts.unshift(`${n.localName}:nth-child(${i})`);
    }
    const root = el.getRootNode();
    return root instanceof ShadowRoot ? `${domPath(root.host)} >>> ${parts.join(" > ")}` : ["html", ...parts].join(" > ");
  };
  // The element a person sees around this one: up through the <slot> it is shown in, and from the top of a shadow
  // root to its host (#690).
  const up = (n) => n.assignedSlot || n.parentElement || (n.getRootNode() instanceof ShadowRoot ? n.getRootNode().host : null);
  const isInput = (el) => el.localName === "input";
  const isField = (el) => !isInput(el) || !SKIP_INPUT.has((el.type || "text").toLowerCase());
  const ownForm = (el) => el.form || el.closest("form");
  const visibleText = (el) => isInput(el) ? (el.value || "") : clean(el.innerText).slice(0, 200);

  // Everything that could name the control, for risk classification only.
  // More text can only make the classifier more conservative.
  const hintText = (el) => {
    const parts = [el.innerText, el.textContent];
    for (const k of ["aria-label", "title", "alt", "value"]) parts.push(el.getAttribute(k));
    if (isInput(el)) parts.push(el.value);
    el.querySelectorAll("[aria-label], [title], [alt]").forEach((d) => {
      for (const k of ["aria-label", "title", "alt"]) parts.push(d.getAttribute(k));
    });
    const ids = el.getAttribute("aria-labelledby");
    if (ids) ids.split(/\s+/).forEach((id) => {
      const n = el.getRootNode().getElementById(id);   // the ids of a shadow root are its own (#690)
      if (n) parts.push(n.textContent);
    });
    return clean(parts.filter(Boolean).join(" | "));
  };

  // Named descendants (icon <img alt>, <svg aria-label>) for `tag:has([alt=...])` selectors.
  const innerNames = (el) => {
    const out = [];
    el.querySelectorAll("[alt], [title], [aria-label]").forEach((d) => {
      for (const k of ["aria-label", "alt", "title"]) {
        const v = d.getAttribute(k);
        if (v && out.length < 5) out.push([k, v]);
      }
    });
    return out;
  };

  const labelText = (label) => {
    const copy = label.cloneNode(true);  // detached copy; the document is untouched
    copy.querySelectorAll(FIELD_Q).forEach((n) => n.remove());
    return clean(copy.textContent);
  };
  const labelOf = (el) => {
    const root = el.getRootNode();   // a <label for> names a field of its own document or shadow root (#690)
    if (el.id) {
      for (const l of root.querySelectorAll("label")) {
        if (l.htmlFor === el.id) {
          const t = labelText(l);
          if (t) return t;
        }
      }
    }
    const wrap = el.closest("label");
    if (wrap && labelText(wrap)) return labelText(wrap);
    if (clean(el.getAttribute("aria-label"))) return clean(el.getAttribute("aria-label"));
    const ids = el.getAttribute("aria-labelledby");
    if (ids) {
      const t = clean(ids.split(/\s+/).map((id) => {
        const n = root.getElementById(id);
        return n ? n.textContent : "";
      }).join(" "));
      if (t) return t;
    }
    return clean(el.getAttribute("placeholder"));
  };

  // A text box that is on the page but placed where a person cannot see it: off screen, no size,
  // transparent, or under aria-hidden. That is how a spam trap ("honeypot") is hidden. Only text
  // boxes: a styled checkbox or radio is often an invisible real input under its label. A field a
  // closed section hides (display:none) is not this either: the page may show it later.
  const TEXT_LIKE = new Set(["text", "email", "url", "tel", "search", "number", "textarea"]);
  // The wrappers count up through shadow roots to their hosts too (#690).
  const concealed = (el, type) => {
    if (!TEXT_LIKE.has(type) || !visible(el)) return false;
    for (let n = el; n; n = up(n)) if (n.getAttribute("aria-hidden") === "true") return true;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return true;
    if (r.right + window.scrollX <= 0 || r.bottom + window.scrollY <= 0) return true;
    for (let n = el; n; n = up(n)) {
      if (parseFloat(getComputedStyle(n).opacity) === 0) return true;
    }
    return false;
  };

  // #608: the heading a person reads for a form: a shown one inside it before its first field (a
  // legend), else the nearest shown one before it (up to 5 levels up). What the form is for, in words.
  const HEADINGS = "h1, h2, h3, h4, h5, h6, legend, [role=heading]";
  const headingOf = (form, fields) => {
    const shown = (h) => visible(h) && clean(h.textContent);
    // A heading inside counts only before the first field (a legend, a title); one after it is part of the form.
    const first = fields[0];
    const inside = Array.from(form.querySelectorAll(HEADINGS)).find((h) => shown(h)
      && (!first || (h.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING)));
    if (inside) return clean(inside.textContent).slice(0, 120);
    for (let a = form, i = 0; a.parentElement && a !== document.body && i < 5; a = a.parentElement, i++) {
      const before = Array.from(a.parentElement.querySelectorAll(HEADINGS)).filter((h) => shown(h)
        && !h.contains(form) && (h.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING));
      if (before.length) return clean(before[before.length - 1].textContent).slice(0, 120);
    }
    return "";
  };
  const fieldRaw = (el) => {
    const tag = el.localName;
    const type = tag === "input" ? (el.type || "text").toLowerCase() : tag;
    let options = [], optionLabels = [];
    if (tag === "select") {
      options = Array.from(el.options).map((o) => o.value);
      optionLabels = Array.from(el.options).map((o) => clean(o.label || o.textContent));
    } else if (el.list) {
      options = Array.from(el.list.options).map((o) => o.value);
      optionLabels = Array.from(el.list.options).map((o) => clean(o.label) || o.value);
    } else if (type === "radio" || type === "checkbox") {
      options = [el.value];
      optionLabels = [type === "radio" ? labelOf(el) : el.value];  // a checkbox's label is its field label
    }
    return {
      tag, attrs: attrsOf(el), text: "", path: domPath(el), type,
      name: el.getAttribute("name") || el.id || "",
      label: labelOf(el),
      required: el.required === true,
      placeholder: el.getAttribute("placeholder") || "",
      options, option_labels: optionLabels,
      hidden: concealed(el, type),
      shown: visible(el),
      disabled: el.matches(":disabled"),
    };
  };

  if (only instanceof Element) return fieldRaw(only);

  const elementRaw = (el, formMethod, formHasPassword) => {
    const explicitRole = el.getAttribute("role");
    const tag = el.localName;
    let role = explicitRole;
    if (!role) role = tag === "a" ? "link" : (["button", "input", "summary"].includes(tag) ? "button" : tag);
    return {
      tag, attrs: attrsOf(el), text: visibleText(el), hint: hintText(el), path: domPath(el),
      inner_names: innerNames(el), code_names: codeNames(el), explicit_role: explicitRole, role,
      href: tag === "a" ? el.getAttribute("href") : null,
      form_method: formMethod, form_has_password: formHasPassword,
    };
  };

  // Only an explicit method counts: a method-less form is usually a JS form whose
  // onsubmit does anything (often a fetch POST), so it is null -> mutating, not "get".
  const methodOf = (form) => (form.getAttribute("method") || "").trim().toLowerCase() || null;
  // A submit's formmethod overrides the form's method.
  const buttonMethod = (b, formMethod) => (b.getAttribute("formmethod") || "").trim().toLowerCase() || formMethod;
  const absUrl = (u) => {
    try { return new URL(u || "", document.baseURI).href; } catch (e) { return u || null; }
  };
  // Where a native submit sends (the HTML form submission rule): a missing or empty action is the
  // page's own URL (document.URL), never the <base> one; any other action is read against <base>.
  // Chromium trims spaces first, so a blank action (" ") is empty too (the spec would read it
  // against <base>); we follow Chromium, the browser the scanner and the loader run in.
  const formUrl = (u) => ((u || "").trim() ? absUrl(u.trim()) : document.URL);
  // The method a native submit really uses: post, dialog (closes its <dialog>, sends nothing) or,
  // for anything else (none, "put", "delete", ...), GET. Matched in any case, as the browser does.
  const sentMethod = (m) => {
    const v = (m || "").toLowerCase();
    return v === "post" ? "POST" : v === "dialog" ? "DIALOG" : "GET";
  };
  const hasPassword = (fields) => fields.some((f) => isInput(f) && f.type === "password");
  // A dismiss button only empties or closes something ("x", "Clear search", type=reset). It is
  // never a form's submit. Every naming part must be a dismiss phrase, so "Close account" or
  // "Cancel subscription" are NOT dismiss buttons and keep deciding the form's risk.
  const DISMISS_PART = /^(?:[×✕✖x]|clear|reset|close|cancel|dismiss)(?:\s+(?:search|filters?|field|input|text|query|all filters))?$/i;
  // An icon font glyph (Material Icons' private-use "") is not a word: it names nothing.
  const WORDLIKE = /[\p{L}\p{N}×✕✖]/u;
  const explicitSubmit = (b) => {
    const t = (b.getAttribute("type") || "").toLowerCase();
    return b.localName === "button" ? t === "submit" : (b.localName === "input" && (t === "submit" || t === "image"));
  };
  const isDismiss = (b) => {
    if ((b.getAttribute("type") || "").toLowerCase() === "reset") return true;
    // An explicit submit really submits the form when clicked ("Reset" may mean "reset all my
    // settings"), so it is the submit and its words decide the form's risk.
    if (explicitSubmit(b)) return false;
    const parts = hintText(b).split(" | ").map((p) => p.trim()).filter((p) => WORDLIKE.test(p));
    return parts.length > 0 && parts.every((p) => DISMISS_PART.test(p));
  };
  // Shopify's dynamic checkout ("Buy now") sits inside the product form, in `.shopify-payment-button`
  // (Dawn: `shopify-payment-button__button` in that div). It is its own action, never the form's
  // submit, so it does not make the "Add to cart" form irreversible. Everything else stays fail-closed.
  const inCheckoutWidget = (b) => b.closest(".shopify-payment-button") !== null
    || /(?:^|\s)shopify-payment-button/.test(b.getAttribute("class") || "");
  // Explicit submit, else a button with no type (the browser treats it as submit), else any
  // other button (a JS-handled form); never a dismiss button or Shopify's checkout widget.
  const pickSubmit = (buttons) => {
    const all = buttons.filter((b) => !isDismiss(b));
    // The widget is skipped only when another button remains: a form whose only button is
    // "Buy now" keeps it as its submit (fail-closed).
    const others = all.filter((b) => !inCheckoutWidget(b));
    const usable = others.length ? others : all;
    return usable.find(explicitSubmit)
      || usable.find((b) => b.localName === "button" && !b.hasAttribute("type"))
      || usable[0] || null;
  };
  // The <summary> that opens the closed <details> a form sits in: its fields stay hidden until a
  // person opens it. `outer` lists the summaries of closed <details> around that one, outermost first
  // (open them before it). shortcut: only <details> drawers, not aria-expanded buttons; upgrade when
  // a site needs them.
  // A field tied to the form by form="id" from outside the drawer is visible, so then no opener.
  const openerOf = (el, fields) => {
    const d = el.closest("details:not([open])");
    const s = d && fields.every((f) => d.contains(f))
      && Array.from(d.children).find((c) => c.localName === "summary");
    if (!s) return null;
    const outer = [];
    for (let o = d.parentElement && d.parentElement.closest("details:not([open])"); o;
         o = o.parentElement && o.parentElement.closest("details:not([open])")) {
      const os = Array.from(o.children).find((c) => c.localName === "summary");
      if (!os) break;
      outer.unshift(elementRaw(os, null, false));
    }
    return { ...elementRaw(s, null, false), outer };
  };
  // The same for ONE field: the closed <details> between the field and its form (or group). The
  // form's own drawer is the form's opener, not this one. `opener` is the nearest, `outer` the
  // others outermost first. A field in the <summary> itself, or in a drawer with no <summary>, gets none.
  const fieldWithOpener = (f, container) => {
    const raw = fieldRaw(f);
    if (!container.contains(f)) return raw;
    const chain = [];
    for (let n = f.parentElement; n && n !== container; n = n.parentElement) {
      if (n.localName !== "details" || n.open) continue;
      const s = Array.from(n.children).find((c) => c.localName === "summary");
      if (!s || s.contains(f)) return raw;
      chain.push({ s, id: n.getAttribute("id") || "" });
    }
    if (!chain.length) return raw;
    raw.opener = { ...elementRaw(chain[0].s, null, false), details_id: chain[0].id,
                   outer: chain.slice(1).reverse().map((c) => elementRaw(c.s, null, false)) };
    return raw;
  };
  const forms = [];
  const submitEls = new Set();
  const memberOf = new Map();  // control -> {method, hasPassword}

  // #690: the document, then each open shadow root (also one inside another), each with the index of its host in
  // `hosts` (-1: the document). A closed root has no shadowRoot to read, so it stays out of reach.
  const scopes = [{ root: document, host: -1 }];
  const hosts = [];
  for (let i = 0; i < scopes.length; i++) {
    for (const el of scopes[i].root.querySelectorAll("*")) {
      if (!el.shadowRoot) continue;
      hosts.push({ tag: el.localName, attrs: attrsOf(el), text: "", path: domPath(el), parent: scopes[i].host });
      scopes.push({ root: el.shadowRoot, host: hosts.length - 1 });
    }
  }

  for (const { root, host } of scopes) for (const form of root.querySelectorAll("form")) {
    const fields = Array.from(root.querySelectorAll(FIELD_Q)).filter((f) => f.form === form && isField(f));
    const buttons = Array.from(root.querySelectorAll(BUTTON_Q))
      .filter((b) => (("form" in b) ? b.form === form : form.contains(b)));
    const submit = pickSubmit(buttons);
    const formMethod = methodOf(form);
    const method = submit ? buttonMethod(submit, formMethod) : formMethod;
    const pw = hasPassword(fields);
    for (const b of buttons) memberOf.set(b, { method: buttonMethod(b, formMethod), pw });
    if (submit) submitEls.add(submit);
    const rawAction = form.getAttribute("action");
    const formAction = submit ? submit.getAttribute("formaction") : null;
    forms.push({
      native: true, tag: "form", attrs: attrsOf(form), text: clean(form.innerText).slice(0, 200),
      path: domPath(form), method, scope: host,
      // A button's formaction, once present, replaces the form's action, even when it is empty
      // or blank: the click then sends to the page, not to the form's action.
      action: formUrl(formAction !== null ? formAction : rawAction),
      action_urls: [rawAction, formAction].filter(Boolean),
      // The form's own method and action: what requestSubmit() with no submitter sends (the loader).
      own_method: sentMethod(form.getAttribute("method")), own_action: formUrl(rawAction),
      form_hint: clean([form.getAttribute("aria-label"), form.getAttribute("title")].filter(Boolean).join(" | ")),
      heading: headingOf(form, fields),
      fields: fields.map((f) => fieldWithOpener(f, form)), opener: openerOf(form, fields),
      submit: submit ? elementRaw(submit, method, pw) : null,
      submit_shown: submit ? visible(submit) : null,
      // Dismiss-labelled <button>s with no type still submit the form when clicked; their words
      // feed the risk of a non-GET form (a lone "Reset" may mean "reset all my settings").
      dismiss_submits: buttons.filter((b) => b.localName === "button" && !b.hasAttribute("type") && isDismiss(b))
        .map((b) => elementRaw(b, buttonMethod(b, formMethod), pw)),
    });
  }

  // JS-driven forms: loose (form-less) fields grouped under their nearest
  // ancestor that also contains a loose, visible button.
  const looseButtons = scopes.flatMap(({ root }) => Array.from(root.querySelectorAll(BUTTON_Q)))
    .filter((b) => !ownForm(b) && visible(b));
  const groups = new Map();
  const groupScope = new Map();
  for (const { root, host } of scopes) for (const f of root.querySelectorAll(FIELD_Q)) {
    if (ownForm(f) || !isField(f)) continue;
    // In a shadow root the walk ends at the root's top: a group needs an element around it inside the root.
    for (let n = f.parentElement; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
      if (looseButtons.some((b) => n.contains(b))) {
        if (!groups.has(n)) groups.set(n, []);
        groups.get(n).push(f);
        groupScope.set(n, host);
        break;
      }
    }
  }
  for (const [container, fields] of groups) {
    const buttons = looseButtons.filter((b) => container.contains(b));
    const all = buttons.filter((b) => !isDismiss(b));
    // Same fail-closed widget rule as pickSubmit: skipped only when another button remains.
    const others = all.filter((b) => !inCheckoutWidget(b));
    const usable = others.length ? others : all;
    const candidates = usable.filter((b) => !b.hasAttribute("aria-expanded") && b.getAttribute("role") !== "tab");
    const submit = usable.find((b) => b.type === "submit") || candidates[candidates.length - 1]
      || usable[usable.length - 1] || null;
    const pw = hasPassword(fields);
    for (const b of buttons) if (!memberOf.has(b)) memberOf.set(b, { method: null, pw });
    if (submit) submitEls.add(submit);
    forms.push({
      native: false, tag: container.localName, attrs: attrsOf(container),
      text: clean(container.innerText).slice(0, 200), path: domPath(container), scope: groupScope.get(container),
      method: null, action: null, action_urls: [], own_method: null, own_action: null,
      form_hint: clean([container.getAttribute("aria-label"), container.getAttribute("title")].filter(Boolean).join(" | ")),
      heading: headingOf(container, fields),
      fields: fields.map((f) => fieldWithOpener(f, container)), opener: openerOf(container, fields),
      submit: submit ? elementRaw(submit, null, pw) : null,
    });
  }

  const actions = [];
  const seen = new Set();
  for (const { root, host } of scopes) for (const el of root.querySelectorAll(ACTION_Q)) {
    if (seen.has(el) || submitEls.has(el) || !visible(el)) continue;
    seen.add(el);
    let m = memberOf.get(el);
    if (!m) {
      const form = ownForm(el);
      m = form
        ? { method: methodOf(form), pw: hasPassword(Array.from(root.querySelectorAll(FIELD_Q)).filter((f) => f.form === form)) }
        : { method: null, pw: false };
    }
    actions.push({ ...elementRaw(el, m.method, m.pw), scope: host });
  }
  // A radio or checkbox in no form and in no loose group (no button near it) acts by itself: a filter that
  // changes the list when it is picked (a region of a branch list). Two or more radios of one name are one
  // choice: a loose form with no submit around them, its field the group, so a tool chooses one by value.
  // A lone radio or checkbox is an action, so a tool can click it.
  const grouped = new Set([...groups.values()].flat());
  const choices = new Map();   // "<scope index> <name>" -> {host, els}
  scopes.forEach(({ root, host }, i) => { for (const el of root.querySelectorAll("input[type=radio], input[type=checkbox]")) {
    if (seen.has(el) || ownForm(el) || grouped.has(el) || !visible(el)) continue;
    seen.add(el);
    const key = el.type === "radio" && el.name ? `${i} ${el.name}` : `${i} #${choices.size}`;
    if (!choices.has(key)) choices.set(key, { host, els: [] });
    choices.get(key).els.push(el);
  } });
  for (const { host, els } of choices.values()) {
    // the nearest element around all of them (inside a shadow root the walk ends at the root's top)
    let container = els.length > 1 ? els[0].parentElement : null;
    while (container && !els.every((el) => container.contains(el))) container = container.parentElement;
    // radios with one value twice (no value at all: each is "on") can not be told apart by value: actions
    const distinct = new Set(els.map((el) => el.value)).size === els.length;
    if (!distinct || !container || container === document.body || container === document.documentElement) {
      for (const el of els) actions.push({ ...elementRaw(el, null, false), scope: host });
      continue;
    }
    forms.push({
      native: false, tag: container.localName, attrs: attrsOf(container),
      text: clean(container.innerText).slice(0, 200), path: domPath(container), scope: host,
      method: null, action: null, action_urls: [], own_method: null, own_action: null,
      form_hint: clean([container.getAttribute("aria-label"), container.getAttribute("title")].filter(Boolean).join(" | ")),
      heading: headingOf(container, els),
      fields: els.map((f) => fieldWithOpener(f, container)), opener: openerOf(container, els),
      submit: null,
    });
  }

  const links = [];
  for (const a of document.querySelectorAll("a[href]")) {
    const href = a.href;
    if (/^https?:/i.test(href) && !links.includes(href)) links.push(href);
  }
  // CSRF token sources: names only. The `content`/`value` is never read here.
  const namesOf = (els) => els.map((el) => el.getAttribute("name") || "").filter(Boolean);
  const body = document.body;
  return {
    meta_names: namesOf(Array.from(document.querySelectorAll("meta[name]"))),
    hidden_input_names: namesOf(Array.from(document.querySelectorAll("input[name]"))
      .filter((el) => el.type === "hidden")),
    url: location.href,
    title: document.title || "",
    headings: Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, h6"))
      .filter(visible).map((h) => clean(h.innerText)).filter(Boolean).slice(0, 50),
    text: body ? body.innerText : "",
    links,
    forms,
    actions,
    hosts,
  };
}
"""
_EXTRACT_JS = _EXTRACT_JS.replace("__CODE_NAMES_JS__", CODE_NAMES_JS.strip())


# #690: the page helpers for a selector or a path that goes into open shadow roots. `queryAll(selector)` runs a
# selector as the loader does (#560): the first part in the document, each part after a `>>>` in the open shadow root
# of what the part before it found (`parts` is a copy of the loader's `shadowParts`; a node test keeps them equal).
# `find(path)` reads back a `domPath` of _EXTRACT_JS: the host's path, " >>> ", then the element's place in the root,
# step by step from the root's top. Paste it at the start of a function body.
_SHADOW_JS = r"""
  const parts = (selector) => {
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
  };
  const queryAll = (selector) => {
    const [first, ...inside] = parts(selector);
    let found = Array.from(document.querySelectorAll(first));
    for (const part of inside) found = found.flatMap((h) => h.shadowRoot ? Array.from(h.shadowRoot.querySelectorAll(part)) : []);
    return found;
  };
  const find = (path) => {
    const [first, ...inside] = path.split(" >>> ");
    let el = document.querySelector(first);
    for (const part of inside) {
      let node = el && el.shadowRoot;
      for (const step of part.split(" > ")) {
        const m = node && /^([^:]+):nth-child\((\d+)\)$/.exec(step);
        const next = m && node.children[Number(m[2]) - 1];
        node = next && next.localName === m[1] ? next : null;
      }
      el = node;
    }
    return el;
  };
"""


def _count(page: Page, selector: str) -> int:
    try:
        return page.locator(selector).count()
    except PlaywrightError:
        return -1


def _index_of(page: Page, selector: str, path: str) -> int:
    """Index of the element at `path` among the matches of `selector` (-1 if absent)."""
    try:
        return page.locator(selector).evaluate_all("(els, p) => {" + _SHADOW_JS + "return els.indexOf(find(p)); }", path)
    except PlaywrightError:
        return -1


def _playwright_path(path: str) -> str:
    """A `domPath` as a Playwright selector: Playwright's `>>` looks inside the element before it, open shadow roots
    included (#690)."""
    return path.replace(" >>> ", " >> ")


def unique_selector(page: Page, el: ElementInfo) -> str | None:
    """First selector-ladder candidate that matches exactly one element on the page."""
    for sel in candidate_selectors(el):
        if _count(page, sel) == 1:
            return sel
    return None


def _element(raw: dict[str, Any], text: str | None = None) -> ElementInfo:
    return ElementInfo(
        tag=raw["tag"],
        text=raw.get("text", "") if text is None else text,
        attrs=dict(raw["attrs"]),
        role=raw.get("explicit_role"),
        href=raw.get("href"),
        form_method=raw.get("form_method"),
        form_has_password=bool(raw.get("form_has_password")),
        code_names=raw.get("code_names") or "",
    )


def _has_userinfo(url: str) -> bool:
    """True for `scheme://user:pw@host/` (or `//user@host/`): credentials in the URL."""
    try:
        return "@" in urlsplit(url).netloc
    except ValueError:
        return True


def _extra_rungs(raw: dict[str, Any]) -> list[str]:
    """Stable, non-class, non-id attributes tried after the ladder."""
    tag, attrs = raw["tag"], raw["attrs"]
    out = []
    href = attrs.get("href")
    # Only an href that redaction leaves untouched may appear in a selector.
    if tag == "a" and href and redact_url(href) == href and not _has_userinfo(href):
        out.append(f"a[href={quote(href)}]")
    # A value that looks like a credential never becomes part of a selector.
    if tag == "input" and attrs.get("value") and attrs.get("type") in ("submit", "button", "reset", "image")             and not looks_secret(attrs["value"]):
        out.append(f"input[value={quote(attrs['value'])}]")
    for attr in ("title", "placeholder", "alt"):
        if attrs.get(attr) and not looks_secret(attrs[attr]):
            out.append(f"{tag}[{attr}={quote(attrs[attr])}]")
    for attr, value in raw.get("inner_names") or ():
        if looks_secret(value):
            continue
        out.append(f"{tag}:has([{attr}={quote(value)}])")
    return out


def _resolve(page: Page, raw: dict[str, Any], rungs: list[str]) -> str:
    """First unique rung; else a positional `>> nth=` on a named rung; else the DOM path.

    Never returns a class-based or generated-id selector. Every control gets a
    selector so that no (risky) control is silently dropped from the site map.
    """
    for sel in rungs:
        if _count(page, sel) == 1:
            return sel
    for base in rungs:
        idx = _index_of(page, base, raw["path"])
        if idx >= 0:
            return f"{base} >> nth={idx}"
    path = _playwright_path(raw["path"])
    if path != raw["path"] and _count(page, path) != 1:
        # Playwright's `>>` also looks into the roots inside the host's root, so the path can find more (#690)
        idx = _index_of(page, path, raw["path"])
        if idx >= 0:
            return f"{path} >> nth={idx}"
    return path


def _css_count(page: Page, selector: str) -> int:
    """How many elements `document.querySelectorAll` finds (what the agent will run), also through `>>>` (#690)."""
    try:
        return page.evaluate("(s) => {" + _SHADOW_JS + "return queryAll(s).length; }", selector)
    except PlaywrightError:
        return -1


def _first_unique_css(page: Page, rungs: list[str]) -> str | None:
    for sel in rungs:
        if is_pure_css(sel) and _css_count(page, sel) == 1:
            return sel
    return None


def _in_root(raw: dict[str, Any], rungs: list[str]) -> list[str]:
    """#690: the rungs of an element in a shadow root start with its hosts' selectors (`promo-widget >>> `, the
    `css_prefix` `_scope_raws` gives it); in the document they stay as they are. A host that no selector names alone
    leaves the element with no plain-CSS rung."""
    prefix = raw.get("css_prefix", "")
    return [] if prefix is None else [prefix + r for r in rungs]


def _inside_root(raw: dict[str, Any], selectors: list[str]) -> list[str]:
    """The element selectors of the same root as `raw`, without its hosts' part (for a `:has()` around them)."""
    prefix = raw.get("css_prefix", "")
    if prefix is None:
        return []
    inner = [s[len(prefix):] for s in selectors if s and s.startswith(prefix)]
    return [s for s in inner if is_pure_css(s) and len(split_shadow(s)) == 1]


def _host_prefix(page: Page, hosts: list[dict[str, Any]], index: int, known: dict[int, str | None]) -> str | None:
    """#690: the selector part that goes into the shadow root of host `index` (-1: the document, ""): its parents'
    part, its own plain-CSS selector (the ladder, then its tag: a custom element's name such as `promo-widget` is
    often its only name), then ` >>> `. None when no selector names it alone. Only the hosts of what is recorded are
    looked at; `known` keeps each one found."""
    if index < 0:
        return ""
    if index not in known:
        host = hosts[index]
        above = _host_prefix(page, hosts, host["parent"], known)
        css = None if above is None else _first_unique_css(
            page, [above + r for r in candidate_selectors(_element(host)) + _extra_rungs(host) + [host["tag"]]])
        known[index] = f"{css} >>> " if css else None
    return known[index]


def _scope_raws(page: Page, raw: dict[str, Any]) -> None:
    """#690: in place, give every raw form, field, control and action of a shadow root the `css_prefix` of its root."""
    known: dict[int, str | None] = {}

    def prefix_of(item: dict[str, Any]) -> str | None:
        return _host_prefix(page, raw.get("hosts") or [], item.get("scope", -1), known)

    def mark(item: dict[str, Any] | None, prefix: str | None) -> None:
        if item:
            item["css_prefix"] = prefix
            for outer in (item.get("opener") or {}).get("outer") or ():
                outer["css_prefix"] = prefix
            if item.get("opener"):
                item["opener"]["css_prefix"] = prefix

    for rf in raw["forms"]:
        prefix = prefix_of(rf)
        mark(rf, prefix)
        mark(rf.get("submit"), prefix)
        for item in rf["fields"] + (rf.get("dismiss_submits") or []):
            mark(item, prefix)
    for ra in raw["actions"]:
        mark(ra, prefix_of(ra))


def _css_rungs(raw: dict[str, Any]) -> list[str]:
    return _in_root(raw, candidate_selectors(_element(raw)) + _extra_rungs(raw))


def _css_selector(page: Page, raw: dict[str, Any]) -> str | None:
    """A plain-CSS selector unique on the page, or None. `selector` is left to the crawler."""
    return _first_unique_css(page, _css_rungs(raw))


_MAX_FALLBACKS = 3
_SAME_ELEMENT_JS = """([sels, path]) => {""" + _SHADOW_JS + """
  const el = find(path);
  return sels.map((s) => {
    try { const found = queryAll(s); return found.length === 1 && found[0] === el; }
    catch (e) { return false; }
  });
}"""
# True when the selector finds exactly one element and it is the one at the path (both also through `>>>`, #690).
_IS_ONLY_JS = "([s, p]) => {" + _SHADOW_JS + "const found = queryAll(s); return found.length === 1 && found[0] === find(p); }"


def _fallback_css(page: Page, raw: dict[str, Any], rungs: list[str], primary: str | None) -> list[str]:
    """#497: the other plain-CSS rungs that find exactly this element too, in ladder order, at most 3.
    The rungs never hold a position path or :has-text, so a fallback names the element, not its place."""
    if not primary:
        return []
    others = list(dict.fromkeys(s for s in rungs if s != primary and is_pure_css(s)))
    if not others:
        return []
    try:
        same = page.evaluate(_SAME_ELEMENT_JS, [others, raw["path"]])
    except PlaywrightError:
        return []
    return [s for s, ok in zip(others, same) if ok][:_MAX_FALLBACKS]


def _scoped_submit_css(page: Page, submit: dict[str, Any], form_css: str | None) -> str | None:
    """A plain-CSS selector for a form's submit control, written relative to the form's own selector.

    Used when the control has no unique CSS of its own (a button known only by its text), so a
    "Save address" button in `fieldset:has([name="street"])` becomes
    `fieldset:has([name="street"]) button`. It is not positional (no :nth-*) and is checked to
    select exactly this control. Returns None if no such selector exists.
    """
    if not form_css or not is_pure_css(form_css):
        return None
    tag = submit["tag"]
    typ = (submit["attrs"].get("type") or "").strip().lower()
    rungs = ([f"{form_css} {tag}[type={quote(typ)}]"] if typ and re.fullmatch(r"[a-z]+", typ) else [])
    rungs.append(f"{form_css} {tag}")
    if (name := submit["attrs"].get("name")) and not looks_secret(name):   # the second list of a form: `form select` finds two
        rungs.append(f"{form_css} {tag}[name={quote(name)}]")
    for sel in rungs:
        if not is_pure_css(sel):
            continue
        try:
            same = page.evaluate(_IS_ONLY_JS, [sel, submit["path"]])
        except PlaywrightError:
            same = False
        if same:
            return sel
    return None


def _field_opener(page: Page, opener: dict[str, Any], field_css: str | None) -> dict[str, Any]:
    """The opener keys of one field in a closed drawer inside its form (same names as a form's).
    The plain-CSS selector is the summary's own, else `details[id=...] > summary`, else
    `details:has(<field>) > summary`, else its position path (checked unique by construction)."""
    out: dict[str, Any] = {"opener_selector": _control_selector(page, opener)}
    css = _css_selector(page, opener)
    if css is None and opener.get("details_id"):
        css = _first_unique_css(page, _in_root(opener, [f"details[id={quote(opener['details_id'])}] > summary"]))
    if css is None:
        css = _opener_css_from_form(page, opener, [field_css])
    out["opener_css_selector"] = css or opener["path"]
    if opener["outer"]:
        out["outer_opener_selectors"] = [_css_selector(page, o) or o["path"] for o in opener["outer"]]
    return out


def _opener_css_from_form(page: Page, opener: dict[str, Any], css: list[str | None]) -> str | None:
    """A text-only <summary> has no CSS of its own: `details:has(<css>) > summary`, with `css` the
    form's or one of its fields' selectors (a :has() inside :has() is invalid CSS, so those are
    skipped). Kept only when it selects exactly this summary. In a shadow root, `:has()` holds the part inside the
    root, and the hosts' part comes first (#690)."""
    for inner in _inside_root(opener, [s for s in css if s]):
        if ":has(" in inner:
            continue
        [sel] = _in_root(opener, [f"details:has({inner}) > summary"])
        try:
            same = page.evaluate(_IS_ONLY_JS, [sel, opener["path"]])
        except PlaywrightError:
            same = False
        if same:
            return sel
    return None


def _container_css_rungs(raw: dict[str, Any], inner_css: list[str]) -> list[str]:
    return _in_root(raw, candidate_selectors(_element(raw)) + [f"{raw['tag']}:has({s})" for s in _inside_root(raw, inner_css)])


def _container_css_selector(page: Page, raw: dict[str, Any], inner_css: list[str]) -> str | None:
    return _first_unique_css(page, _container_css_rungs(raw, inner_css))


def _control_selector(page: Page, raw: dict[str, Any]) -> str:
    return _resolve(page, raw, candidate_selectors(_element(raw)) + _extra_rungs(raw))


def _container_selector(page: Page, raw: dict[str, Any], inner: list[str]) -> str:
    ladder = candidate_selectors(_element(raw))
    by_attr = [s for s in ladder if ":has-text(" not in s]
    by_text = [s for s in ladder if ":has-text(" in s]
    has_inner = [f"{raw['tag']}:has({s})" for s in inner if ">>" not in s and " > " not in s]
    return _resolve(page, raw, by_attr + has_inner + by_text)


def _url_risk(url: str) -> str:
    """Risk implied by a URL's words, using the same href rules as links."""
    return classify_action(ElementInfo("a", "", {"href": url}, href=url))


def _max_risk(*risks: str) -> str:
    return max(risks, key=_RISK_ORDER.index)


def _length_limit(attrs: dict, name: str) -> int | None:
    """The HTML `minlength`/`maxlength`, else the same limit written as `data-minlength`,
    `data-min-length` (and the max forms): pages whose script checks the length itself often
    keep the number there. The real attribute wins."""
    for key in (name, "data-" + name, "data-" + name.replace("length", "-length")):
        value = _int_or_none(attrs.get(key))
        if value is not None:
            return value
    return None


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


# Anything that might be a card entry. Read wide on purpose (a "Gift card note" counts too): a form
# with such a field is never dry-run or filled by the scanner (crawler.py).
RAW_CARD = re.compile(r"(?<![a-z])(?:card|credit|debit)|\bcc[-_ ]|cvv|cvc|csc|iban|expir|\bexp\b|\bpan\b", re.I)
# A field that IS a card entry (the `sensitive` mark): narrow, so a "Gift card code" on a balance
# form stays a normal input. The name, label and placeholder are split into words (camelCase too);
# a word, or two or three words written together, must be one of these ("card number" ->
# "cardnumber"; "Gift card note" and "Discard notes" match nothing).
_CARD_WORDS = frozenset({
    "cardnumber", "cardnum", "cardno", "creditcard", "debitcard", "ccnum", "ccnumber", "cvv", "cvv2",
    "cvc", "csc", "securitycode", "cardexp", "cardexpiry", "ccexp", "expiry", "expiration", "expdate",
    "expmonth", "expyear", "iban", "pan", "exp", "mmyy",
})


def is_card_field(f: dict, autocomplete: str | None = None) -> bool:
    """True for a field where a person types card data (marked `sensitive`): its `autocomplete` is a
    card one (`cc-number`, `cc-csc`, `cc-exp` ...), or its name, label or placeholder is a card
    number, security code, expiry or IBAN. Narrower than RAW_CARD on purpose."""
    if f.get("sensitive"):
        return True
    if autocomplete and any(t.startswith("cc-") for t in autocomplete.lower().split()):
        return True
    for text in (f.get("name"), f.get("label"), f.get("placeholder")):
        words = [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", text or "")]
        joined = {"".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
        if joined & _CARD_WORDS:
            return True
    return False


def _webmcp_attrs(attrs: dict[str, Any], keys: tuple[str, ...]) -> dict[str, str]:
    """#495: the WebMCP attributes the site owner set (toolname, toolparamtitle, ...), the empty ones left out."""
    return {k: attrs[k].strip() for k in keys if (attrs.get(k) or "").strip()}


def _fields(page: Page, raws: list[dict[str, Any]], shown: dict[str, bool] | None = None) -> list[dict]:
    """The site-map fields of one form. When `shown` is a dict, it also gets each field name ->
    whether it is on screen now (the fill loop uses it; it is not written to the site-map), and a field that
    is off now (a radio group: each radio) gets `disabled` (`note_disabled` decides what the site map says)."""
    out: list[dict] = []
    radios: dict[str, dict] = {}
    for raw in raws:
        if raw["type"] == "radio" and raw["name"] in radios:
            radio = radios[raw["name"]]
            radio["options"].extend(raw["options"])
            radio["option_labels"].extend(_labels(raw))
            if shown is not None:
                shown[raw["name"]] = shown.get(raw["name"], False) or bool(raw.get("shown", True))
                if not raw.get("disabled"):
                    radio.pop("disabled", None)
            continue
        attrs = raw["attrs"]
        item = {
            "name": raw["name"],
            "label": raw["label"],
            "type": raw["type"],
            "required": raw["required"],
            "constraints": {
                "minlength": _length_limit(attrs, "minlength"),
                "maxlength": _length_limit(attrs, "maxlength"),
                "min": attrs.get("min"),
                "max": attrs.get("max"),
                "pattern": attrs.get("pattern"),
                "step": attrs.get("step"),
            },
            "options": list(raw["options"]),
            "option_labels": _labels(raw),
            "placeholder": raw["placeholder"],
            "selector": _control_selector(page, raw),
            "css_selector": _css_selector(page, raw),
        }
        if fallbacks := _fallback_css(page, raw, _css_rungs(raw), item["css_selector"]):
            item["fallback_css_selectors"] = fallbacks
        item.update(_webmcp_attrs(attrs, ("toolparamtitle", "toolparamdescription")))
        if raw.get("hidden"):
            item["hidden"] = True
        if raw.get("shown") is False and raw["type"] not in ("radio", "checkbox"):
            item["shown"] = False  # not on screen when read (a closed popup): a tool must first open it
        if raw.get("opener"):
            item.update(_field_opener(page, raw["opener"], item["css_selector"]))
        if is_card_field(item, attrs.get("autocomplete")):
            item["sensitive"] = True
        if shown is not None:
            shown[raw["name"]] = bool(raw.get("shown", True))
            if raw.get("disabled"):
                item["disabled"] = True
        if raw["type"] == "radio":
            radios[raw["name"]] = item
        out.append(item)
    for item in out:
        # Only kept when a label says more than the value (`tel-aviv` shown as `Tel Aviv`).
        if item["option_labels"] == item["options"] or not any(item["option_labels"]):
            del item["option_labels"]
    return out


def _scope_field_css(page: Page, rf: dict[str, Any], fields: list[dict], form_css: str | None) -> None:
    """#608: in place, a field with no unique CSS of its own gets one inside its form
    (`form:has(#wait-radio-new) select`, the same checks as a scoped submit), when there is one."""
    radios: set[str] = set()  # _fields joins the radios of one name into one item, on the first
    firsts = [r for r in rf["fields"] if r["type"] != "radio" or not (r["name"] in radios or radios.add(r["name"]))]
    for raw_field, item in zip(firsts, fields):
        if item["css_selector"] is None and raw_field.get("path"):
            item["css_selector"] = _scoped_submit_css(page, raw_field, form_css)


_GROUP_JS = """([sel, paths]) => {""" + _SHADOW_JS + """
  try {
    const got = queryAll(sel);
    const want = paths.map((p) => find(p));
    return got.length === want.length && want.every((w) => w && w.type === "radio" && got.includes(w));
  } catch (e) { return false; }
}"""


def _group_css(page: Page, raws: list[dict[str, Any]], fields: list[dict]) -> None:
    """In place: a radio group of a lone choice (radios of one name, no form, no submit) gets the selector of the
    whole group, `[name="region"]`, when it finds exactly the group's own radios (by their DOM paths, as
    _MATCHES_EXACTLY_JS does for boxes): the loader chooses a radio by value among the radios its selector finds,
    so the first radio's own selector could choose only it.
    shortcut: a radio group of a real form keeps its first radio's selector; give it the group's when a DOM tool needs one."""
    for item in fields:
        if item["type"] != "radio" or not item["name"]:
            continue
        group = [r for r in raws if r["type"] == "radio" and r["name"] == item["name"]]
        # in a shadow root the selector starts with its hosts' (`#widget >>> [name="region"]`)
        sels = _in_root(group[0], ['[name="%s"]' % item["name"].replace("\\", "\\\\").replace('"', '\\"')])
        if not sels:
            continue
        sel, paths = sels[0], [r["path"] for r in group]
        try:
            ok = page.evaluate(_GROUP_JS, [sel, paths])
        except PlaywrightError:
            ok = False
        if ok:
            item["css_selector"] = sel
            item.pop("fallback_css_selectors", None)   # they were the first radio's


def live_fields(page: Page, container) -> tuple[list[dict], dict[str, bool]] | None:
    """The fields of one form as they are now (after the page changed it), and which are on screen.
    `container` is the form's locator. None when the form is no longer on the page."""
    try:
        raw = page.evaluate(_EXTRACT_JS)
        paths = [rf["path"] for rf in raw["forms"]]
        idx = container.evaluate("(c, paths) => {" + _SHADOW_JS + "return paths.findIndex((p) => find(p) === c); }", paths)
    except PlaywrightError:
        return None
    if idx is None or idx < 0:
        return None
    _scope_raws(page, raw)
    shown: dict[str, bool] = {}
    rf = raw["forms"][idx]
    fields = _fields(page, rf["fields"], shown)
    if any(f["css_selector"] is None for f in fields):  # the same form selector as extract_page makes
        inner_css = [f["css_selector"] for f in fields if f["css_selector"]]
        _scope_field_css(page, rf, fields, _container_css_selector(page, rf, inner_css))
    return fields, shown


def live_field(locator) -> dict[str, Any] | None:
    """One field as it is right now, read with the extractor's own code (`fieldRaw`,
    `is_card_field`): its `type`, `hidden` (placed where a person cannot see it: a spam trap) and
    `sensitive` (a card field, also by a `cc-` autocomplete the page set later). The fill calls it
    just before typing, because choosing in a list can turn the next box into a password or
    card-number box. None when the field is gone or the selector does not match exactly one element."""
    try:
        if locator.count() != 1:
            return None
        raw = locator.evaluate(_EXTRACT_JS)
    except PlaywrightError:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("attrs"), dict):
        return None
    return {"type": raw.get("type") or "text", "hidden": bool(raw.get("hidden")),
            "sensitive": is_card_field(raw, raw["attrs"].get("autocomplete"))}


# True when `sel` matches exactly the boxes at `boxes` ([DOM path, value]), no more and no fewer, and
# each is still that box (a checkbox of this form with this name and value: the page may have replaced it).
_MATCHES_EXACTLY_JS = """([formSel, sel, name, boxes]) => {""" + _SHADOW_JS + """
  try {
    const form = queryAll(formSel)[0] || null;
    const got = queryAll(sel);
    const want = boxes.map(([p, v]) => {
      const w = find(p);
      const mine = w && (w.form ? w.form === form : !!form && form.contains(w));
      return mine && w.type === "checkbox" && w.getAttribute("name") === name && w.value === v ? w : null;
    });
    return got.length === want.length && want.every((w) => w && got.includes(w));
  } catch (e) { return false; }
}"""


def _checkbox_groups(page: Page, form_css: str | None, raws: list[dict[str, Any]]) -> list[dict] | None:
    """Each group of checkboxes with one name in a form (#261), as the selector a DOM `select` step
    sets it with: `<form css_selector> [name="<name>"]`, kept only when it matches exactly this
    form's boxes of that name on the live page. [] when it has none (or none matched: a box with only an
    id, or one of another form inside this one), so the agent never builds one for it; None only when
    the form has no plain-CSS selector."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for raw in raws:
        by_name.setdefault(raw["name"], []).append(raw)
    tried = [(n, rs) for n, rs in by_name.items()
             if n and '"' not in n and "\\" not in n and all(r["type"] == "checkbox" for r in rs)]
    if not form_css:
        return None
    out = []
    for name, rs in tried:
        selector = f'{form_css} [name="{name}"]'
        try:
            ok = page.evaluate(_MATCHES_EXACTLY_JS, [form_css, selector, name, [[r["path"], r["options"][0]] for r in rs]])
        except PlaywrightError:
            ok = False
        if ok:
            out.append({"name": name, "css_selector": selector, "values": [v for r in rs for v in r["options"]]})
    return out


def _labels(raw: dict[str, Any]) -> list[str]:
    labels = list(raw.get("option_labels") or ())
    return labels if len(labels) == len(raw["options"]) else list(raw["options"])


def _csrf_cookie_names(page: Page) -> list[str]:
    """Names of the CSRF cookies the page's script can read (`document.cookie`).

    Only names leave this function; cookie values are never kept. HttpOnly cookies are
    left out: page script (and so a generated tool) cannot read them.
    """
    url = page.url
    if not url.startswith(("http:", "https:")):
        return []
    try:
        cookies = page.context.cookies(url)
    except PlaywrightError:
        return []
    return [c["name"] for c in cookies if not c.get("httpOnly") and CSRF_NAME.search(c["name"])]


def _csrf_sources(page: Page, raw: dict[str, Any]) -> list[dict]:
    """Where this page offers a CSRF token, by name only, de-duplicated by (from, name)."""
    found = [("cookie", n) for n in _csrf_cookie_names(page)]
    found += [("meta", n) for n in raw.get("meta_names", ()) if CSRF_NAME.search(n)]
    found += [("input", n) for n in raw.get("hidden_input_names", ()) if CSRF_NAME.search(n)]
    return [{"from": src, "name": name} for src, name in dict.fromkeys(found)]


def _text_excerpt(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.splitlines())
    return truncate("\n".join(line for line in lines if line)) or ""


def _own_page_get(rf: dict[str, Any], page_url: str) -> bool:
    """A native form with no `method`, an explicit `action` that is the page's own path and no
    submit `formmethod`: a filter or sort of the same collection, the browser sends a GET to the same
    page. A blank action does not count (a JS form often leaves it blank and posts in onsubmit)."""
    if "onsubmit" in {k.lower() for k in (rf.get("attrs") or {})}:
        return False   # a script handles the submit: it may post
    if not (rf["native"] and rf["method"] is None and rf.get("own_method") == "GET" and rf["action_urls"]):
        return False
    try:
        return urlsplit(rf["action"] or "").path.rstrip("/") == urlsplit(page_url).path.rstrip("/")
    except ValueError:
        return False


def extract_page(page: Page, ids: IdAllocator) -> PageExtract:
    raw = page.evaluate(_EXTRACT_JS)
    _scope_raws(page, raw)
    page_id = ids.next("p")
    forms: list[dict] = []
    actions: list[dict] = []
    handles: dict[str, str] = {}

    for rf in raw["forms"]:
        fields = _fields(page, rf["fields"])
        types = tuple(f["type"] for f in fields)
        names = tuple(f["name"] for f in fields)
        submit = rf["submit"]
        submit_text = " | ".join(t for t in ((submit or {}).get("hint", ""), rf["form_hint"]) if t)
        hint = kind_hint(names, types, submit_text, rf["method"])
        heading = rf.get("heading") or ""
        if hint in ("login", "register") and has_guest_option(fields):
            hint = "unknown"  # #608: usable with no account (ticketshop's waitlist); a password still makes it auth
        # Max over the form rules, the submit control itself and the form's
        # action/formaction URL words, so a form is never safer than its submit.
        # A non-GET form also takes the words of a typeless dismiss-labelled button: submitting the
        # form any other way (requestSubmit, Enter) sends the same request that button would.
        # A filter or sort on the same page reads like a GET form (#281): judged as one.
        own_page_get = _own_page_get(rf, page.url)
        # a choice of radios with no form and no submit (a region filter); its risk is a script form's: a change
        # handler may post (a saved setting), which the scan can not see without choosing
        lone_choice = not rf["native"] and submit is None and set(types) == {"radio"}
        risk_method = "get" if own_page_get else rf["method"]
        dismiss = rf.get("dismiss_submits", []) if risk_method != "get" else []
        if own_page_get and submit:
            submit = {**submit, "form_method": "get"}
        risk = _max_risk(
            classify_form(FormInfo(risk_method, rf["native"], types, names, submit_text, hint)),
            *([classify_action(_element(submit, text=submit["hint"]))] if submit else []),
            *(classify_action(_element(d, text=d["hint"])) for d in dismiss),
            *(_url_risk(u) for u in rf["action_urls"]),
        )
        submit_selector = _control_selector(page, submit) if submit else None
        inner = [f["selector"] for f in fields] + ([submit_selector] if submit_selector else [])
        submit_css = _css_selector(page, submit) if submit else None
        inner_css = [f["css_selector"] for f in fields if f["css_selector"]] + ([submit_css] if submit_css else [])
        form_css = _container_css_selector(page, rf, inner_css)
        if submit and submit_css is None:
            submit_css = _scoped_submit_css(page, submit, form_css)
        _scope_field_css(page, rf, fields, form_css)
        if lone_choice:
            _group_css(page, rf["fields"], fields)
        forms.append({
            "id": ids.next("f"),
            "page_id": page_id,
            "selector": _container_selector(page, rf, inner),
            "css_selector": form_css,
            "native": rf["native"],
            "method": rf["method"],
            "action": redact_url(rf["action"]) if rf["action"] else None,
            # The form's own method and action (method/action above may be the submit button's
            # formmethod/formaction): what requestSubmit() with no submitter sends.
            "own_method": rf.get("own_method"),
            "own_action": redact_url(rf["own_action"]) if rf.get("own_action") else None,
            **({"heading": heading} if heading else {}),
            "fields": fields,
            "submit_selector": submit_selector,
            "submit_css_selector": submit_css,
            "kind_hint": hint if hint in _KIND_HINTS else ("login" if hint == "register" else "unknown"),
            "risk": risk,
            "submitted": False,
        })
        if fallbacks := _fallback_css(page, rf, _container_css_rungs(rf, inner_css), form_css):   # #497
            forms[-1]["fallback_css_selectors"] = fallbacks
        if submit and (fallbacks := _fallback_css(page, submit, _css_rungs(submit), submit_css)):
            forms[-1]["submit_fallback_css_selectors"] = fallbacks
        if rf["native"]:  # #495: a <form> the owner already made a WebMCP tool
            forms[-1].update(_webmcp_attrs(rf["attrs"], ("toolname", "tooldescription")))
            if "toolname" in forms[-1] and "toolautosubmit" in rf["attrs"]:
                forms[-1]["toolautosubmit"] = True
        if rf.get("submit_shown") is False:  # #292: hidden on page load (a "Remove all" shown once a filter is set)
            forms[-1]["submit_shown"] = False
        groups = _checkbox_groups(page, form_css, rf["fields"])
        if groups is not None:
            forms[-1]["checkbox_groups"] = groups
        if rf.get("opener"):
            forms[-1]["opener_selector"] = _control_selector(page, rf["opener"])
            forms[-1]["opener_css_selector"] = (
                _css_selector(page, rf["opener"]) or _opener_css_from_form(
                    page, rf["opener"], [form_css, *(f["css_selector"] for f in fields)]))
            if rf["opener"]["outer"]:
                # shortcut: plain CSS only (own selector, else the positional path), so the loader can run it
                forms[-1]["outer_opener_selectors"] = [_css_selector(page, o) or o["path"] for o in rf["opener"]["outer"]]

    for ra in raw["actions"]:
        action_id = ids.next("a")
        selector = _control_selector(page, ra)
        css = _css_selector(page, ra)
        actions.append({
            "id": action_id,
            "page_id": page_id,
            "selector": selector,
            "css_selector": css,
            "role": ra["role"],
            "text": ra["text"],
            # classify on every naming hint (descendant alt/title/aria-label, hidden text)
            "risk": classify_action(_element(ra, text=ra["hint"])),
            "clicked": False,
            "result": None,
        })
        if fallbacks := _fallback_css(page, ra, _css_rungs(ra), css):   # #497
            actions[-1]["fallback_css_selectors"] = fallbacks
        handles[action_id] = selector

    page_record = {
        "id": page_id,
        "url": redact_url(raw["url"]),
        "route_template": path_template(raw["url"]),
        "title": raw["title"],
        "headings": raw["headings"],
        "text_excerpt": _text_excerpt(raw["text"]),
        "links": list(dict.fromkeys(redact_url(u) for u in raw["links"])),
        "form_ids": [f["id"] for f in forms],
        "action_ids": [a["id"] for a in actions],
        "request_ids": [],
    }
    return PageExtract(page=page_record, forms=forms, actions=actions, action_handles=handles,
                       csrf=_csrf_sources(page, raw))
