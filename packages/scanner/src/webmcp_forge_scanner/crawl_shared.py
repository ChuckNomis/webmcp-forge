"""Helpers and in-page scripts that more than one part of the crawl uses.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from webmcp_forge_schema.get_verbs import get_verb_risk as _verb_risk

from .elements import ElementInfo
from .extract import CODE_NAMES_JS, RAW_CARD
from .payloads import redact_url
from .risk import classify_action, code_names_get_risk, is_wordless, says_auth, says_irreversible, says_logout
from .risk import kind_hint as _kind_hint
from .guard import _get_link_risk


_RISK_ORDER = ("safe", "mutating", "auth", "irreversible")
_ACTION_TIMEOUT_MS = 3000

# Live re-read of one control right before acting on it (read-only).
_OPEN_DIALOG_JS = r"""
() => Array.from(document.querySelectorAll(
  "[role=dialog], [role=alertdialog], [aria-modal=true], dialog[open], .modal.show"
)).some((el) => el.checkVisibility ? el.checkVisibility() : el.getClientRects().length > 0)
"""

_IN_LANDMARK_JS = (
    "(el) => !!el.closest('header, nav, footer, [role=navigation], [role=banner], "
    "[role=contentinfo]')"
)

_LIVE_JS = r"""
(el) => {
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const codeNames = __CODE_NAMES_JS__;
  const parts = [el.innerText, el.textContent];
  for (const k of ["aria-label", "title", "alt", "value"]) parts.push(el.getAttribute(k));
  if (el.localName === "input") parts.push(el.value);
  el.querySelectorAll("[aria-label], [title], [alt]").forEach((d) => {
    for (const k of ["aria-label", "title", "alt"]) parts.push(d.getAttribute(k));
  });
  const ids = el.getAttribute("aria-labelledby");
  if (ids) ids.split(/\s+/).forEach((id) => {
    const n = el.getRootNode().getElementById(id);   // a shadow root has its own ids (#690)
    if (n) parts.push(n.textContent);
  });
  const attrs = {};
  for (const a of el.attributes) attrs[a.name] = a.value;
  const form = el.form || el.closest("form");
  let method = null, pw = false;
  if (form) {
    // Same rule as extraction: only an explicit method counts (method-less -> null).
    method = (el.getAttribute("formmethod") || "").trim().toLowerCase()
      || (form.getAttribute("method") || "").trim().toLowerCase() || null;
    pw = Array.from(form.elements || []).some((f) => f.localName === "input" && f.type === "password");
  }
  const isA = el.localName === "a" && el.hasAttribute("href");
  return {
    tag: el.localName,
    text: el.localName === "input" ? (el.value || "") : clean(el.innerText).slice(0, 200),
    hint: clean(parts.filter(Boolean).join(" | ")),
    attrs, role: el.getAttribute("role"),
    href: isA ? el.getAttribute("href") : null,
    abs_href: isA ? el.href : null,
    method, pw, code_names: codeNames(el),
  };
}
""".replace("__CODE_NAMES_JS__", CODE_NAMES_JS.strip())
_HAS_PASSWORD_JS = (
    "(el) => !!el.querySelector('input[type=password]') || "
    "Array.from(el.elements || []).some((f) => f.type === 'password')"
)
_DOM_SIG_JS = r"""
() => {
  const s = document.documentElement ? document.documentElement.outerHTML : "";
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return s.length + ":" + h;
}
"""
# The in-page beacon log as it is now, without clearing it (see `refusals`).
_PEEK_BLOCKS_JS = """(key) => { try { return sessionStorage.getItem(key) || ""; } catch (e) { return null; } }"""
# A dry run clicks only a real button: <button>, or <input type=button|submit>, never an element that
# is (or acts as) a link: no href attribute, and no role=link/menuitem/tab/option. The link around it is looked for
# also across shadow roots, up through the <slot> and from a root to its host (#690).
_IS_PLAIN_BUTTON_JS = """(e) => {
  const tag = e.localName, type = (e.getAttribute("type") || "").toLowerCase();
  const role = (e.getAttribute("role") || "").toLowerCase();
  const button = tag === "button" || (tag === "input" && (type === "button" || type === "submit"));
  const up = (n) => n.assignedSlot || n.parentElement || (n.getRootNode() instanceof ShadowRoot ? n.getRootNode().host : null);
  let inLink = false;
  for (let n = e; n && !inLink; n = up(n)) inLink = n.localName === "a" && n.hasAttribute("href");
  return button && !e.hasAttribute("href") && !inLink && (role === "" || role === "button");
}"""


def _max_risk(*risks: str) -> str:
    known = [r if r in _RISK_ORDER else "mutating" for r in risks]  # unknown -> not safe
    return max(known, key=_RISK_ORDER.index)


def _link_risk(info: dict) -> str | None:
    """State-changing-by-GET verb in a link's text/aria-label/title or its path, or a log-out or
    trash icon in its code names (`<a href="/u/7"><i class="fa-sign-out-alt"></i></a>`)."""
    by_text = _verb_risk(info.get("hint") or "")
    by_path = _get_link_risk(info.get("abs_href") or "")
    by_names = code_names_get_risk(info.get("code_names") or "")
    found = [r for r in (by_text, by_path, by_names) if r]
    return _max_risk(*found) if found else None


_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>]+")


def _risk_of(live: dict) -> str:
    risk = classify_action(ElementInfo(
        tag=live["tag"], text=live["hint"], attrs=live["attrs"], role=live["role"],
        href=live["href"], form_method=live["method"], form_has_password=bool(live["pw"]),
        code_names=live.get("code_names") or "",
    ))
    # Only a control about to be clicked comes here, so a link to its own page reads its full
    # text like a button: the short-label rule is for links opened by GET (#366).
    return _max_risk(risk, "auth") if says_auth(live["hint"]) else risk


def _shown_path(url: str) -> str:
    """The redacted path of a URL, for a not_explored detail (`/api/orders/quick`)."""
    return urlsplit(redact_url(url)).path or "/"


def _first_line(exc: BaseException) -> str:
    """First line of an error, with any URL in it redacted."""
    line = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    return _URL_IN_TEXT.sub(lambda m: redact_url(m.group(0)), line)[:300]


class _ScanStopped(Exception):
    """Raised by `protected` when the clicked page could not be closed: the scan ends at once."""


# --dry-auth only (#459): a form whose `card` names are an ID card (Springfield's `cardId` and
# `cardIssueDate`). Proof is positive: a label says ID number, and no field is a card field and no
# label or placeholder (what a person reads) says card, credit or expiry. Every other scan keeps
# reading such a form as a card form.
_ID_LABEL = re.compile(r"תעודת זהות|(?<![a-z])(?:id number|identity number|national id)(?![a-z])", re.I)
_PAY_SEEN = re.compile(r"אשראי|כרטיס|תוקף", re.I)


def auth_press_ok(live: dict) -> bool:
    """--dry-auth (#459): the live control (`_LIVE_JS`) may be pressed: it has words, and neither its
    words nor its icon (`fa-sign-out`, a trash can) say log out, order, pay or delete."""
    hint = live.get("hint") or ""
    return not (is_wordless(hint) or says_logout(hint) or says_irreversible(hint)
                or code_names_get_risk(live.get("code_names") or ""))


def identity_form(form: dict) -> bool:
    fields = form["fields"]
    if not any(_ID_LABEL.search(f.get("label") or "") for f in fields):
        return False
    return not any(f.get("sensitive") or _PAY_SEEN.search(seen := f"{f.get('label') or ''} {f.get('placeholder') or ''}")
                   or _RAW_CARD.search(seen) for f in fields)


def _not_for_a_dry_run(form: dict, auth: bool = False) -> bool:
    """True when the form's fields (also those branching found for another choice and that may
    be gone from the page again) hold a password, a sensitive or card-like field, or make it a
    login or sign-up form: such a form is never clicked in a dry run. With `auth` (--dry-auth,
    #459) only a sensitive or card-like field counts, and a card-like NAME not in an
    `identity_form`."""
    fields = form["fields"]
    if not auth and any((f["type"] or "").lower() == "password" for f in fields):
        return True
    id_card = auth and identity_form(form)
    if any(f.get("sensitive") or (not id_card and _RAW_CARD.search(f"{f['name'] or ''} {f['label'] or ''} {f['placeholder'] or ''}"))
           for f in fields):
        return True
    if auth:
        return False
    hint = _kind_hint(tuple(f["name"] or "" for f in fields), tuple(f["type"] or "" for f in fields),
                      "", form.get("method"))
    return form.get("kind_hint") == "login" or hint in ("login", "register")
# Anything that might be a card entry (wide): a form with one is never dry-run or filled.
_RAW_CARD = RAW_CARD
