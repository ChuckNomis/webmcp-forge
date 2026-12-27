"""Forms (`_Forms`): fill, branch out, submit and retry a form.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import time
from contextlib import contextmanager
from datetime import date as _date
from datetime import timedelta as _timedelta

from playwright.sync_api import Error as PlaywrightError

from .extract import PageExtract, live_field, live_fields
from .payloads import redact_url
from .retry import RETRY_STATUSES, field_named, retry_value
from .risk import has_guest_option, request_risk, says_auth
from .crawl_shared import (_ACTION_TIMEOUT_MS, _HAS_PASSWORD_JS, _IN_LANDMARK_JS, _LIVE_JS, _RAW_CARD,
                           _first_line, _max_risk, _not_for_a_dry_run, _risk_of, auth_press_ok, identity_form)
from .guard import _SAFE_METHODS, _get_link_risk, _strip_fragment


# In the page, right before a submit click: note when the page really sees the click on the form's
# control or the form's submit event (after Playwright waited for the button), in wall-clock ms.
# `el` is the submit control (or the form, for requestSubmit). Only a trusted event (not a script's
# el.click()) on the control, inside its form, or the form's own submit counts. The report goes to
# a function exposed under a random per-scan name, captured here (a page script that replaces it
# later is not called), with a random token per armed attempt kept only in this closure.
# A control in a shadow root (#690): at the window a click names the host, so every element on the click's path counts
# (also when it lands in a root inside the control, an icon); and a submit event does not leave the root, so it is
# heard at the form's root.
_ARM_SUBMIT_CLOCK_JS = r"""
(el, [name, token]) => {
  const report = window[name];
  if (typeof report !== "function") return false;
  const form = el.form || el.closest("form") || (el.localName === "form" ? el : null);
  const inside = (t) => t instanceof Node && (t === el || el.contains(t) || (form && form.contains(t)));
  const formRoot = form && form.getRootNode() instanceof ShadowRoot ? form.getRootNode() : window;
  const done = () => {
    window.removeEventListener("click", onClick, true);
    formRoot.removeEventListener("submit", onSubmit, true);
  };
  const onClick = (e) => {
    if (e.isTrusted && (inside(e.target) || e.composedPath().some(inside))) { done(); report(token, Date.now()); }
  };
  const onSubmit = (e) => { if (e.isTrusted && form && e.target === form) { done(); report(token, Date.now()); } };
  window.addEventListener("click", onClick, true);
  formRoot.addEventListener("submit", onSubmit, true);
  return Date.now();     // the page's own time at arming: the report is checked against the page's clock (#507)
}
"""
# Rounding room for the submit clock (#507): Date.now() is whole ms. The click time is checked against the page's
# own clock (its time at arming plus the time Python measured since), never against Python's clock, which can
# differ from the page's by any amount (a few ms on Windows).
_CLOCK_SLACK_MS = 5
# A page time at arming further than this from Python's clock is not used (the window alone decides): a page that
# changed Date.now() (a fake timer, a "server time" shim, a hostile script) must not move the submit window. A real
# difference between the two clocks is a few ms.
_CLOCK_TRUST_MS = 1000
_KIND_RISK = {"login": "auth", "checkout": "irreversible"}
# The password a --dry-auth dry run types (#459): never sent, and the recorder hides password values.
FAKE_PASSWORD = "WebMCP Forge-fake-1"
# An ID-number field (the Israeli תעודת זהות, `cardId`) gets a fake number with a correct check
# digit, so the page's own check lets the form send (#459). It is a known test number.
FAKE_ID_NUMBER = "000000018"
_DATE_MASK = re.compile(r"(dd|mm|yyyy)([/.-])(dd|mm|yyyy)\2(dd|mm|yyyy)", re.I)
_MASK_PARTS = {"dd": "15", "mm": "01", "yyyy": "1990"}


def _masked_date(placeholder: str | None) -> str | None:
    """A text box whose placeholder is a date format (`DD/MM/YYYY`) gets 15 January 1990 in that
    format (#459: Lakeside's birth date): a page that checks the format lets the form send."""
    m = _DATE_MASK.fullmatch((placeholder or "").strip())
    if not m or {m[1].lower(), m[3].lower(), m[4].lower()} != set(_MASK_PARTS):
        return None
    return m[2].join(_MASK_PARTS[m[i].lower()] for i in (1, 3, 4))


_ID_NUMBER = re.compile(r"תעודת זהות|(?<![a-z])(?:id[ _-]?(?:number|no|card)|card[ _-]?id|teudat)(?![a-z])", re.I)
# The browser's own check before it sends a native form (required, pattern, type=email ...):
# the names of the fields it refuses. Off with `novalidate` on the form or `formnovalidate` on
# the button (`skip`), as in the browser.
# `formnovalidate` counts only on a real submit button (button type=submit, input type=submit or
# image): a type="button" reflects it but can never be the submitter, so the browser ignores it.
_SKIPS_VALIDATION_JS = (
    "(b) => !!b.formNoValidate && (b.type === 'submit' || b.type === 'image')"
)
_INVALID_FIELDS_JS = r"""
(f, skip) => {
  if (skip || f.noValidate || typeof f.checkValidity !== "function" || f.checkValidity()) return [];
  const names = Array.from(f.elements)
    .filter((el) => el.willValidate && !el.validity.valid)
    .map((el) => el.name || el.id || el.type);
  return [...new Set(names)];
}
"""
# A form's `action` (or a button's `formaction`) as an absolute URL, or null when it has none. A
# native form without one (or with an empty or blank one, as Chromium trims spaces) sends to its own
# page, document.URL and not the <base> URL, as extraction records it. A formaction that is present
# but empty or blank also sends to the page (it replaces the form's action); a missing one is null.
_ACTION_ATTR_JS = """(e, name) => {
  const raw = e.getAttribute ? e.getAttribute(name) : null;
  const v = (raw || "").trim();
  if (!v) return (name === "action" && e.localName === "form") || (name === "formaction" && raw !== null) ? document.URL : null;
  try { return new URL(v, document.baseURI).href; } catch (err) { return v; }
}"""


def _form_signature(form: dict, risk: str) -> tuple:
    """What makes two forms on different pages "the same form"."""
    fields = tuple((f["name"], f["type"]) for f in form["fields"])
    return (form["kind_hint"], form["method"], form["native"], risk, form["action"], fields,
            form["selector"])


def _refresh(old: dict, new: dict) -> dict:
    """Give a known field what the page shows now (the page may have re-rendered it: new options,
    labels, selectors). Keys the new reading leaves out (option_labels equal to the values, hidden)
    are dropped. The same dict is kept, so the form's list still holds it."""
    keep = old.get("loaded_by_page")
    old.clear()
    old.update(new)
    if keep is not None:
        old["loaded_by_page"] = keep
    return old


# Empties every element a selector matches (branch_out's clean-up), and tells the page.
_CLEAR_FIELD_JS = """(els) => {
  for (const el of els) {
    if (el.type === "checkbox" || el.type === "radio") el.checked = false;
    else if (el.tagName === "SELECT") el.selectedIndex = -1;
    else el.value = "";
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
}"""
# #670: the options ([value, text]) of every list of the form `root`, by the list's name, and which document it is.
# A group without a form takes a loose list inside it, unless an element between them holds a loose, visible button
# (a group in it), as the extractor groups loose fields (extract.py).
_LISTS_JS = """(root) => {
  const loose = (el) => !el.form && !el.closest("form");
  const button = (b) => loose(b) && (b.checkVisibility ? b.checkVisibility({visibilityProperty: true}) : b.getClientRects().length);
  const mine = (s) => {
    if (root.localName === "form") return s.form === root;
    if (!loose(s) || !root.contains(s)) return false;
    for (let n = s.parentElement; n !== root; n = n.parentElement)
      if (Array.from(n.querySelectorAll("button, input[type=submit], input[type=button], input[type=image], [role=button]"))
        .some(button)) return false;
    return true;
  };
  const lists = Object.create(null);
  for (const s of root.getRootNode().querySelectorAll("select")) {   // a form in a shadow root: that root's lists (#690)
    const name = mine(s) && (s.getAttribute("name") || s.id);
    if (name) (lists[name] ||= []).push(...Array.from(s.options, (o) => [o.value, o.text]));
  }
  return {page: performance.timeOrigin, lists};
}"""
# #670: after a field is changed, the pause for the call it sends at once, and the longest wait for a delayed
# call (a suggestion 300 ms after typing) and its answer. Only a page that reacts costs more than the pause.
_FIELD_GRACE_MS = 50
_FIELD_CAP_MS = 1000


def _json_texts(body: str) -> set[str]:
    """The texts and numbers of a JSON answer, with their spaces joined (as HTMLOptionElement.text does)."""
    try:
        stack = [json.loads(body)]
    except (ValueError, RecursionError):
        return set()
    texts = set()
    while stack:
        v = stack.pop()
        if isinstance(v, (dict, list)):
            stack.extend(v.values() if isinstance(v, dict) else v)
        elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
            texts.add(" ".join(str(v).split()))
    return texts


def filled_lists(before: dict, now: dict, body: str) -> list[str]:
    """The lists (`_LISTS_JS`) that the answer `body` filled: each option that is new (with a value) has its value or
    its text in the JSON answer. An autosave sent at the same moment as the list load does not hold the options."""
    texts = _json_texts(body)
    filled = []
    for name, options in now.items():
        new = [o for o in options if o[0] and o not in before.get(name, [])]
        if new and all(value in texts or text in texts for value, text in new):
            filled.append(name)
    return filled


# The fill loop (fill_dependent): at most this many looks after the first fill.
_FILL_ROUNDS = 4
# Fields whose value often makes the page change others (load options, show a field).
_DRIVER_TYPES = frozenset({"select", "checkbox", "radio", "date", "datetime-local", "time", "month", "week"})
# A textarea is where messages go, and sites commonly demand a minimum there (for example 20
# characters), so it gets a longer value. Single-line text stays short: sites often cap names.
_TEXTAREA_MIN_LEN = 30
_PAD = "-scan-sample-value"


def _positive_int(value: object) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _pad(value: str, length: int) -> str:
    while len(value) < length:
        value += _PAD
    return value


def _sentinel(ftype: str, name: str, constraints: dict) -> str:
    """A fake value of the right shape that also respects minlength/maxlength/min/max.

    `pattern` is not understood (nothing sensible can be generated from a regex); rules that live
    only in the site's own code are learned from the site's error answer instead.
    """
    min_len = _positive_int(constraints.get("minlength"))
    max_len = _positive_int(constraints.get("maxlength"))

    if ftype == "number":
        low, high = constraints.get("min"), constraints.get("max")
        if low not in (None, ""):
            return str(low)
        try:
            if high not in (None, "") and float(high) < 7:
                return str(high)
        except (TypeError, ValueError):
            pass
        return "7"
    if ftype == "date":
        return "2030-01-15"
    if ftype == "url":
        return "https://example.com/"

    if ftype == "email":
        # Only [a-z0-9] of the name: "scan+contact[email]@..." is not an email, and the browser
        # would refuse to send the form.
        tag = re.sub(r"[^a-z0-9]", "", name.lower())
        value = f"scan+{tag}@example.com" if tag else "scan@example.com"
        if max_len and len(value) > max_len:
            value = "s@e.co"[:max_len] if max_len < 6 else "s@e.co"
        if min_len and len(value) < min_len:
            local, domain = value.split("@", 1)
            value = _pad(local, min_len - len(domain) - 1) + "@" + domain
    elif ftype == "tel":
        value = "+972500000000"
        if min_len and len(value) < min_len:
            value = value + "0" * (min_len - len(value))
    else:
        value = f"sample-{name}"
        if ftype == "textarea":
            value = _pad(value, _TEXTAREA_MIN_LEN)
        if min_len:
            value = _pad(value, min_len)

    if max_len:
        value = value[:max_len]
    return value


# The value chosen in the form's radio group `name`; with `v`, choose that radio first. The form's own radios
# (`elements`: also one outside its tag, form="f"), because the field's selector is only the first radio's.
_RADIO_JS = """(c, [name, v]) => {
  const own = [...(c instanceof HTMLFormElement ? c.elements : c.querySelectorAll("input"))]
    .filter((el) => el.type === "radio" && el.name === name);
  if (v !== null) own.find((el) => el.value === v)?.click();
  return own.find((el) => el.checked)?.value ?? null;
}"""


class _Forms:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    # -- forms ---------------------------------------------------------------
    def explore_forms(self, extract: PageExtract, page_rec: dict, page_url: str,
                      depth: int, budget: list[int]) -> None:
        for form in extract.forms:
            fid = form["id"]
            if self.opts.only_form is not None and form["selector"] != self.opts.only_form:
                continue  # a rescan of one form leaves the others alone (#56)
            risk = _max_risk(form["risk"], _KIND_RISK.get(form["kind_hint"], "safe"))
            if any(f["type"] == "password" for f in form["fields"]):
                risk = _max_risk(risk, "auth")
            if self.opts.dry_auth and request_risk("POST", page_url) == "auth":
                risk = _max_risk(risk, "auth")  # the form of a /sign-up or /sign-in page (#459: "המשך" says nothing)
            if self.opts.dry_auth and risk == "irreversible" and identity_form(form) and self.identity_auth(form, page_url):
                risk = "auth"  # #459: only the ID card's NAME (`cardId`) made it a checkout
            if self.opts.inspect_only:
                # Only look (#56): read the lists with every write refused (needs fill_dependent), never submit.
                self.look_at_form(form, risk, page_rec, page_url, depth, _form_signature(form, risk))
                continue
            if risk in ("irreversible", "auth"):
                form["risk"] = risk
                # Taken once, before the look adds fields it found, so the same form on the next
                # page (not looked at again) has the same signature for the look and the probe.
                sig = _form_signature(form, risk)
                self.look_at_form(form, risk, page_rec, page_url, depth, sig)
                self.dry_run_form(form, risk, page_rec, page_url, depth)
                self.dry_probe(form, risk, page_rec, page_url, depth, sig)
                self.skip(fid, risk, f"{form['selector']} on {page_rec['url']}")
                continue
            container = self.page.locator(form["selector"])
            submit = self.page.locator(form["submit_selector"]) if form["submit_selector"] else None
            try:
                risk = self.live_form_risk(risk, container, submit)
            except PlaywrightError as exc:
                self.skip(fid, "error", _first_line(exc))
                continue
            if risk in ("irreversible", "auth"):
                form["risk"] = risk
                sig = _form_signature(form, risk)
                self.look_at_form(form, risk, page_rec, page_url, depth, sig)
                self.dry_probe(form, risk, page_rec, page_url, depth, sig)
                self.skip(fid, risk, f"{form['selector']} on {page_rec['url']}")
                continue
            if submit is None and not form["native"]:
                self.skip(fid, "error", "no submit control")
                continue
            if risk != "safe" and not self.opts.allow_mutations:
                sig = _form_signature(form, risk)
                self.look_at_form(form, risk, page_rec, page_url, depth, sig)
                self.dry_probe(form, risk, page_rec, page_url, depth, sig)
                self.skip(fid, "mutation_not_allowed")
                continue
            sig = _form_signature(form, risk)
            try:
                shared = bool(container.evaluate(_IN_LANDMARK_JS))
            except PlaywrightError:
                shared = False
            if sig in self._submitted_before and (shared or (form["native"] and form["action"])):
                # The same header/footer form (or the same native form posting to the same
                # place) was submitted on an earlier page: once is enough, spend no budget.
                continue
            if budget[0] <= 0:
                self.skip(fid, "limit_max_actions")
                continue
            budget[0] -= 1
            self.submit(form, container, submit, page_rec, page_url, depth)
            if form["submitted"]:
                self._submitted_before.add(sig)

    def identity_auth(self, form: dict, page_url: str) -> bool:
        """--dry-auth (#459): the submit of an `identity_form` asks for a log-in or sign-up (its words,
        or a /sign-in or /sign-up page) and is no order, pay, delete or log-out control."""
        if not form["submit_selector"]:
            return False
        try:
            live = self.page.locator(form["submit_selector"]).evaluate(_LIVE_JS)
        except PlaywrightError:
            return False
        return auth_press_ok(live) and (says_auth(live["hint"]) or request_risk("POST", page_url) == "auth")

    def live_form_risk(self, risk: str, container, submit) -> str:
        """Re-check a form against the live DOM; can only raise its risk."""
        for what, loc in (("form", container), ("submit control", submit)):
            if loc is not None and loc.count() != 1:
                raise PlaywrightError(
                    f"{what} selector matches {loc.count()} elements, not exactly one")
        if container.evaluate(_HAS_PASSWORD_JS):
            return _max_risk(risk, "auth")
        # The address it would send to now: a script may have changed form.action (or the button's
        # formaction) to /api/pay after the first submit.
        urls = [container.evaluate(_ACTION_ATTR_JS, "action")]
        if submit is not None:
            urls.append(submit.evaluate(_ACTION_ATTR_JS, "formaction"))
            risk = _max_risk(risk, _risk_of(submit.evaluate(_LIVE_JS)))
        return _max_risk(risk, *(_get_link_risk(u) or "safe" for u in urls if u))

    @staticmethod
    def action_changed(form: dict, container, submit) -> bool:
        """True when the form would now send to another address than the one the scan recorded
        (the button's formaction, else the form's action). Unknown counts as changed."""
        try:
            live = (submit.evaluate(_ACTION_ATTR_JS, "formaction") if submit is not None else None) \
                or container.evaluate(_ACTION_ATTR_JS, "action")
        except PlaywrightError:
            return True
        return (redact_url(live) if live else None) != form["action"]

    @staticmethod
    def invalid_fields(container, submit) -> list[str]:
        """Fields the browser's validation refuses in a native form; empty when it may be sent
        (or when the check cannot run: then the submit goes ahead as before).
        A JS-driven submit (`type="button"`) is checked too; its `formnovalidate` is ignored,
        as in the browser, where only a submit button can turn the check off."""
        try:
            skip = submit is not None and bool(submit.evaluate(_SKIPS_VALIDATION_JS))
            return [str(n) for n in container.evaluate(_INVALID_FIELDS_JS, skip) or []]
        except PlaywrightError:
            return []

    def lists(self, container) -> dict | None:
        """The lists of a form now (`_LISTS_JS`); None when they cannot be read."""
        try:
            return container.evaluate(_LISTS_JS) if container.count() == 1 else None
        except PlaywrightError:
            return None

    @contextmanager
    def changing(self, f: dict, container):
        """Around the change of one field of the form `container` (#670): a request that starts before it
        ends gets `fill_source: {"field": ...}`. The end waits for what the page does about it (a call, or a
        timer it set: a suggestion a moment after typing), so the next field's requests are the next field's."""
        self.note_filled()  # the field before this one: its lists are read before this one is changed
        old = self.late_timers()
        step = {"field": f["name"], "container": container, "before": self.lists(container)}
        self.recorder.fill_step = self._field_step = step
        try:
            yield
        finally:  # after a failed action too: it may have changed the field
            try:
                end = time.monotonic() + min(_FIELD_CAP_MS, self.opts.settle_timeout_ms) / 1000
                self.page.wait_for_timeout(_FIELD_GRACE_MS)
                new = self.late_timers() - old
                while time.monotonic() < end:
                    now = self.late_timers()  # a page's own loop has as many timers as before: not waited for
                    if not (self.recorder.has_pending() or new & now or len(now) > len(old)):
                        break
                    self.page.wait_for_timeout(50)
            finally:
                self.recorder.fill_step = None

    def note_filled(self) -> None:
        """Before the next field is changed, or after the page settled: write which lists of the form each
        answer of the last field filled (#670). An answer that comes after that proves nothing: what the next
        field changed would count for it."""
        answers, self.recorder.fill_answers = self.recorder.fill_answers, []
        step, self._field_step = self._field_step, None
        mine = [(item, body) for item, of, body in answers if of is step]
        if not mine:
            return
        try:
            self.page.wait_for_timeout(_FIELD_GRACE_MS)  # the page puts the answer in its list
        except PlaywrightError:
            return
        now = self.lists(step["container"])
        if now is None or step["before"] is None or now["page"] != step["before"]["page"]:
            return
        for item, body in mine:
            filled = [n for n in filled_lists(step["before"]["lists"], now["lists"], body) if n != step["field"]]
            if filled:
                item["fill_source"]["filled"] = filled

    def fill(self, fields: list[dict], container, short_text: bool = False) -> list[str]:
        """Type sample values; returns the names of the fields it could not fill.

        Right before each field the live field is read again (`live_field`, the extractor's own
        code): choosing in a list above may have turned it into a password box, a card box (a
        `cc-` autocomplete) or a hidden one, or removed it. Such a field is never typed into, and
        its record says what it became (`type: password`, `sensitive: true`), so the site-map and
        the dry-run checks that follow see it."""
        missed: list[str] = []
        # --dry-auth (#459): a dry run of a log-in form types a fake password (every request is refused)
        never = ("hidden", "file") if self.fake_password else ("password", "hidden", "file")
        for f in fields:
            ftype = (f["type"] or "text").lower()
            if ftype in never or f.get("hidden") or f.get("sensitive"):
                continue  # never fill passwords, card data or a spam trap; nothing sensible for the rest
            name = f["name"] or "field"
            loc = self.page.locator(f["selector"])
            now = live_field(loc)
            if now is None:
                missed.append(f["name"])  # gone, or no longer one element: nothing is typed
                continue
            if now["type"] in never or now["hidden"] or now["sensitive"]:
                if now["type"] == "password":
                    f["type"] = "password"
                if now["sensitive"]:
                    f["sensitive"] = True
                missed.append(f["name"])  # never typed into
                continue
            ftype = now["type"]
            first = next((o for o in f["options"] if o), None)
            if ftype == "select" and first is None:
                missed.append(f["name"])  # an empty list: nothing to pick (yet)
                continue
            if ftype in ("color", "range", "image"):
                continue
            try:
                with self.changing(f, container):
                    if ftype == "checkbox" or ftype == "radio":
                        loc.check(timeout=_ACTION_TIMEOUT_MS)
                    elif ftype == "select":
                        loc.select_option(first, timeout=_ACTION_TIMEOUT_MS)
                    elif ftype == "password":  # only with fake_password (see `never`)
                        loc.fill(FAKE_PASSWORD, timeout=_ACTION_TIMEOUT_MS)
                    else:
                        text_like = ftype in ("text", "textarea", "search")
                        is_id = ftype in ("text", "tel", "number") and _ID_NUMBER.search(f"{name} {f.get('label') or ''}") \
                            and (_positive_int(f["constraints"].get("maxlength")) or 9) >= 9
                        masked = _masked_date(f.get("placeholder")) if ftype == "text" else None
                        loc.fill("x" if short_text and text_like else FAKE_ID_NUMBER if is_id else masked
                                 or _sentinel(ftype, name, f["constraints"]), timeout=_ACTION_TIMEOUT_MS)
            except PlaywrightError:
                missed.append(f["name"])  # a field we cannot fill is left as is
        return missed

    def fill_form(self, form: dict, container, page_rec: dict) -> None:
        """Fill the form. With `fill_dependent`, then look at it again and fill what the page added
        after the last round (a select that got options, a field that appeared or became visible),
        up to _FILL_ROUNDS rounds, until nothing changes. What was added is written on the field as
        `loaded_by_page` with the fields filled before it and the reads the page made for it."""
        if not self.opts.fill_dependent:
            self.fill(form["fields"], container)
            return
        self.fill_rounds(form, container, page_rec)
        self.branch_out(form, container, page_rec)
        self.note_disabled(form, container)

    def note_disabled(self, form: dict, container) -> None:
        """After the fill: `disabled: true` on each field the page still keeps off (the loader refuses such a
        field). Not in a form with a choice that is on (a list, a radio, a box, a date): another choice than
        the one the fill made may turn the field on, and the scan does not try them all."""
        now = live_fields(self.page, container)
        fields = now[0] if now else []
        off = {(f["name"], f["selector"]) for f in fields if f.get("disabled")}
        if any((f["type"] or "").lower() in _DRIVER_TYPES and not f.get("disabled") for f in fields):
            off = set()
        for f in form["fields"]:
            f.pop("disabled", None)
            if (f["name"], f["selector"]) in off:
                f["disabled"] = True

    def reads(self, ids: set[str]) -> list[str]:
        """The reads (GET, HEAD, ...) among the requests just taken (`take_requests` ids)."""
        if not ids:
            return []
        return [r["id"] for r in self.result.requests[-len(ids):]
                if r["id"] in ids and r["method"].upper() in _SAFE_METHODS]

    def branch_out(self, form: dict, container, page_rec: dict) -> None:
        """After the fill loop: try the other options of each list (or date) that may drive the
        form, so the scan sees it for more than the first choice:

        - Each list the page refills gets a `loaded_by_page.more` entry: what was chosen (`when`),
          the options it got, and the reads the page made for them.
        - A field that appears only for another choice (Delivery shows Address) is added to the
          form with `loaded_by_page = {"what": "field", "after": [driver], "when": {driver: value}}`.
          It is marked `sensitive` by the extractor's own rule (`live_fields`) and never filled
          when it is sensitive, hidden, a password, or looks like any card entry (`_RAW_CARD`), and
          only filled at all while every write is refused (`guard.dry_run`).

        The drivers, in this order and at most `opts.branch_lists` of them: (1) a select with 2 or
        more options in the `after` of a list the page loaded; (2) a `date` in such an `after`,
        tried with its value plus 1 and plus 7 days; (3) only while every write is refused, each
        radio group, then any other visible select, with 2 or more options (it may show a field). At most
        `opts.branch_options` values each (the first one included); a list whose second option
        changes nothing is not tried further. A field that goes away for every other choice gets the first
        choice as its `when` (`note_gone`). Then every list, radio group and driving date is set back to the
        value it had before, top to bottom, so the form ends as the fill loop left it (a submit that
        follows sends the same thing as before), even when the page reset a list without changing
        its options."""
        loaded = [f for f in form["fields"] if (f.get("loaded_by_page") or {}).get("what") == "options"]
        after = {n for f in loaded for n in f["loaded_by_page"]["after"]}

        def usable(f: dict, ftype: str) -> bool:
            return (f["type"] or "").lower() == ftype and not f.get("hidden") and not f.get("sensitive")

        lists = [f for f in form["fields"] if usable(f, "select")]
        many = [f for f in lists if f["name"] and len([o for o in f["options"] if o]) >= 2]
        dates = [f for f in form["fields"] if usable(f, "date") and f["name"] and f["name"] in after]
        # (radios of one value twice, "on" and "on", can not be told apart)
        radios = [f for f in form["fields"] if self.guard.dry_run and usable(f, "radio") and f["name"]
                  and len(set(f["options"])) == len(f["options"]) >= 2]
        drivers = [f for f in many if f["name"] in after] + dates + radios
        if self.guard.dry_run:
            drivers += [f for f in many if f["name"] not in after]
        drivers = drivers[:max(1, self.opts.branch_lists)]
        if not drivers:
            return
        start = live_fields(self.page, container)
        if start is None:
            return
        shown_at_start = {n for n, on in start[1].items() if on}
        self._branch_typed: dict[str, dict] = {}  # fields `choose` typed into (appeared ones), by name
        back = [f for f in form["fields"] if any(f is x for x in lists + dates + radios)]  # top to bottom
        was = {f["name"]: self.value_of(f, container) for f in back}
        for driver in drivers:
            values = self.values_to_try(driver, was.get(driver["name"]))
            is_date = (driver["type"] or "").lower() == "date"
            gone = set(shown_at_start)  # the fields that are there for the first value and for no other one
            for value in values[1:]:
                changed = self.choose(form, driver, value, container, page_rec, record=True,
                                      shown_at_start=shown_at_start)
                if not changed and not is_date:
                    gone = set()
                    break  # picking another value changed nothing: it drives nothing
                now = live_fields(self.page, container) if gone else None
                gone -= {n for n, on in now[1].items() if on} if now else gone
            # only when every option was tried, and the fields at the start were the first one's
            if len(values) > 1 and len(values) == len([o for o in driver["options"] if o]) and was.get(driver["name"]) == values[0]:
                self.note_gone(form, driver, values[0], gone)
            if values:
                self.choose(form, driver, values[0], container, page_rec, record=False,
                            shown_at_start=shown_at_start)
        for f in back:  # top to bottom: a list higher up may reload the ones below it
            if was[f["name"]] is not None and self.value_of(f, container) != was[f["name"]]:
                try:
                    self.set_value(f, was[f["name"]], container)
                except PlaywrightError:
                    continue
                self.settle()
                self.take_requests(page_rec)
        self.clear_branch_typed(page_rec)

    def clear_branch_typed(self, page_rec: dict) -> None:
        """Empty every field `choose` typed into for another choice (Address for Delivery). A page
        that only hides it (`display: none`) still sends its value, so without this a dry run that
        follows would record `mode=pickup&address=...`. Fields the fill loop typed are left alone.
        A text box gets an empty value, a checkbox or radio is unchecked, a select gets no choice."""
        typed, self._branch_typed = self._branch_typed, {}
        for f in typed.values():
            try:
                self.page.locator(f["selector"]).evaluate_all(_CLEAR_FIELD_JS)
            except PlaywrightError:
                continue
        if typed:
            self.settle()
            self.take_requests(page_rec)

    def values_to_try(self, driver: dict, now: str | None) -> list[str]:
        """The values `branch_out` tries for one driver, the first one first, at most
        `opts.branch_options`: a list's options; a radio group's, the one chosen now first; for a date, its
        value now plus 1 and plus 7 days (inside its min/max). Empty when a date or a radio group has no value
        it can read."""
        cap = max(1, self.opts.branch_options)
        if (driver["type"] or "").lower() == "radio":
            return [now, *(o for o in driver["options"] if o != now)][:cap] if now is not None else []
        if (driver["type"] or "").lower() != "date":
            return [o for o in driver["options"] if o][:cap]
        try:
            first = _date.fromisoformat(now or "")
        except ValueError:
            return []
        low, high = driver["constraints"].get("min"), driver["constraints"].get("max")
        values = [first.isoformat()]
        for days in (1, 7):
            day = (first + _timedelta(days=days)).isoformat()
            if (isinstance(low, str) and low and day < low) or (isinstance(high, str) and high and day > high):
                continue
            values.append(day)
        return values[:cap]

    def set_value(self, f: dict, value: str, container) -> None:
        """Pick `value` in a select or a radio group, or type it into a date field (each fires `change`). A
        field that is now a password, card, hidden or other box (`live_field`) is never typed into."""
        loc = self.page.locator(f["selector"])
        if (f["type"] or "").lower() == "radio":
            with self.changing(f, container):  # a click in the page: a styled radio is often invisible under its label
                container.evaluate(_RADIO_JS, [f["name"], value])
        elif (f["type"] or "").lower() == "select":
            with self.changing(f, container):
                loc.select_option(value, timeout=_ACTION_TIMEOUT_MS)
        else:
            now = live_field(loc)
            if now is None or now["type"] != (f["type"] or "").lower() or now["hidden"] or now["sensitive"]:
                raise PlaywrightError("the field changed; not typed into")
            with self.changing(f, container):
                loc.fill(value, timeout=_ACTION_TIMEOUT_MS)

    def value_of(self, f: dict, container) -> str | None:
        """The value a select, a radio group (or a date field) has now; None when it cannot be read."""
        try:
            if (f["type"] or "").lower() == "radio":
                return container.evaluate(_RADIO_JS, [f["name"], None])
            return self.page.locator(f["selector"]).input_value(timeout=_ACTION_TIMEOUT_MS)
        except PlaywrightError:
            return None

    def choose(self, form: dict, driver: dict, value: str, container, page_rec: dict,
               record: bool, shown_at_start: set[str] | None = None) -> bool:
        """Pick `value` in the list (or date) `driver`, then follow the chain round by round: a list
        the page refilled takes its first option, so the next list is loaded too. With `record`,
        each refilled list gets a `loaded_by_page.more` entry, and a field that was not on screen
        when branching started and is now gets `loaded_by_page.when` (see `branch_out`).
        True when some list changed or some field appeared or went away."""
        known = {f["name"]: f for f in form["fields"]
                 if (f.get("loaded_by_page") or {}).get("what") == "options" and f["name"] != driver["name"]}
        before = live_fields(self.page, container)
        if before is None:
            return False
        seen = {f["name"]: f["options"] for f in before[0]}
        on_screen = {n for n, on in before[1].items() if on}
        start = on_screen if shown_at_start is None else shown_at_start
        try:
            self.set_value(driver, value, container)
        except PlaywrightError:
            return False
        changed_any = False
        handled: set[str] = set()
        for _ in range(_FILL_ROUNDS):
            self.settle()
            reads = self.reads(set(self.take_requests(page_rec)))
            now = live_fields(self.page, container)
            if now is None:
                break
            live = {f["name"]: f for f in now[0]}
            shown = {n for n, on in now[1].items() if on}
            changed = [f for f in now[0] if f["name"] in known and f["options"] != seen.get(f["name"])]
            appeared = [f for f in now[0] if f["name"] and f["name"] in shown and f["name"] not in start
                        and f["name"] != driver["name"] and f["name"] not in handled]
            if shown != on_screen:
                changed_any = True  # a field appeared or went away
            on_screen = shown
            if not changed and not appeared:
                break
            changed_any = True
            for f in changed:
                seen[f["name"]] = f["options"]
                if record:
                    self.note_more(known[f["name"]], f, live, reads)
            handled |= {f["name"] for f in appeared}
            if record:
                self.note_field(form, driver, value, appeared, reads)
            to_fill = [f for f in changed if any(f["options"])]
            if self.guard.dry_run:  # typed only while every write is refused (a submit may follow otherwise)
                extra = [f for f in appeared if not _RAW_CARD.search(
                    f"{f['name'] or ''} {f['label'] or ''} {f['placeholder'] or ''}")]
                to_fill += extra
                typed = getattr(self, "_branch_typed", None)
                if typed is not None:
                    typed.update((f["name"], f) for f in extra)  # emptied again at the end of branch_out
            self.fill(to_fill, container)  # fill() itself skips sensitive, hidden, password and file fields
        return changed_any

    @staticmethod
    def note_field(form: dict, driver: dict, value: str, appeared: list[dict], reads: list[str]) -> None:
        """Write down the fields that appeared for `driver = value`: a new one is added to the form,
        a known one (on the page but not on screen before) gets `loaded_by_page`. The first choice
        a field appears for is kept; a field the fill loop already explained is left as it is."""
        by_name = {f["name"]: f for f in form["fields"]}
        for f in appeared:
            mark = {"what": "field", "after": [driver["name"]], "request_ids": list(reads),
                    "when": {driver["name"]: value}}
            old = by_name.get(f["name"])
            if old is None:
                f["loaded_by_page"] = mark
                form["fields"].append(f)
                by_name[f["name"]] = f
            elif "loaded_by_page" not in old:
                _refresh(old, f)["loaded_by_page"] = mark

    @staticmethod
    def note_gone(form: dict, driver: dict, first: str, gone: set[str]) -> None:
        """The other half of `note_field`: a field that was on screen for the first choice of `driver` and for no
        other one gets `when: {driver: first}` (the email box of "Existing customer" is not there for
        "No account"). A field that has a `when`, or a list the page fills, is left as it is."""
        for f in form["fields"]:
            old = f.get("loaded_by_page") or {}
            if f["name"] in gone - {"", driver["name"]} and "when" not in old and old.get("what") != "options":
                f["loaded_by_page"] = {"what": "field", "after": [driver["name"]],
                                       "request_ids": old.get("request_ids", []), "when": {driver["name"]: first}}

    def note_more(self, field_rec: dict, now: dict, live: dict[str, dict], reads: list[str]) -> None:
        """Add one `loaded_by_page.more` entry: the values of the lists and dates in `after` right
        now (`when`), the options the page gave this list, and the reads it made."""
        when = {}
        for name in field_rec["loaded_by_page"]["after"]:
            other = live.get(name)
            if other is None or (other["type"] or "").lower() not in ("select", "date"):
                continue
            try:
                when[name] = self.page.locator(other["selector"]).input_value(timeout=_ACTION_TIMEOUT_MS)
            except PlaywrightError:
                continue
        entry = {"when": when, "options": list(now["options"]), "request_ids": reads}
        if now.get("option_labels"):
            entry["option_labels"] = list(now["option_labels"])
        more = field_rec["loaded_by_page"].setdefault("more", [])
        # The same choice again replaces the entry: a list is first emptied (the city changed) and
        # filled a round later (the branch was picked), and the last state is the one to keep.
        more[:] = [m for m in more if m["when"] != when] + [entry]

    def fill_rounds(self, form: dict, container, page_rec: dict) -> None:
        """The fill loop of `fill_form` (fill, look again, fill what the page added)."""
        start = live_fields(self.page, container)
        hidden_at_start = {n for n, on in (start[1] if start else {}).items() if not on}
        missed = set(self.fill(form["fields"], container))
        filled = [f["name"] for f in form["fields"] if f["name"] not in missed and not f.get("hidden")]
        for _ in range(_FILL_ROUNDS):
            self.settle()
            reads = self.reads(set(self.take_requests(page_rec)))  # what the last round's fill made the page ask for
            now = live_fields(self.page, container)
            if now is None:
                return
            fields, shown = now
            known = {f["name"]: f for f in form["fields"]}
            added: list[dict] = []
            for f in fields:
                old = known.get(f["name"])
                if old is not None and (old["type"] != f["type"] or (f.get("sensitive") and not old.get("sensitive"))):
                    # The same field changed what it is (a list turned the box into a password or
                    # card box): the record says what it is now. `sensitive` is never taken away.
                    old["type"] = f["type"]
                    if f.get("sensitive"):
                        old["sensitive"] = True
                if old is None:
                    what = "field"
                    form["fields"].append(f)
                    target = f
                elif not any(old["options"]) and any(f["options"]):
                    what = "options"
                    target = _refresh(old, f)
                elif old.get("hidden") and not f.get("hidden"):
                    what = "field"  # looked like a trap (transparent, 0 px) and is a real field now
                    target = _refresh(old, f)
                elif f["name"] in missed and f["name"] in hidden_at_start and shown.get(f["name"]):
                    what = "field"  # hidden when the fill reached it, visible now (not: read-only)
                    hidden_at_start.discard(f["name"])
                    target = _refresh(old, f)
                elif f["name"] in hidden_at_start and shown.get(f["name"]) and "loaded_by_page" not in old:
                    # Shown by an earlier field of this same fill (a checkbox above it), and already
                    # filled: only written down, not filled again.
                    hidden_at_start.discard(f["name"])
                    old["loaded_by_page"] = {
                        "what": "field", "request_ids": reads,
                        "after": [n for n in filled[:filled.index(f["name"])] if n != f["name"]]
                        if f["name"] in filled else list(filled)}
                    continue
                else:
                    continue
                target["loaded_by_page"] = {"what": what, "after": list(filled), "request_ids": reads}
                added.append(target)
            if not added:
                return
            missed = (missed - {f["name"] for f in added}) | set(self.fill(added, container))
            filled += [f["name"] for f in added if f["name"] not in missed and not f.get("hidden")]

    def look_at_form(self, form: dict, risk: str, page_rec: dict, page_url: str, depth: int,
                     sig: tuple) -> None:
        """For a form the scan does not submit: fill it round by round (see `fill_form`) with every
        write refused, never click its submit, then load the page again. Only with `fill_dependent`,
        only when a field could change others (a select, a checkbox, a radio, a date), and never for
        a login form, a password form or a form with a raw card field. A form that a person can use with no
        account (`has_guest_option`: a waitlist for guests and customers) is no login form, so it is looked at;
        its password box stays empty (`fill`). `sig` is the form's
        signature taken by `explore_forms` before any look (one form, one signature)."""
        guest = has_guest_option(form["fields"])
        if not self.opts.fill_dependent or (risk == "auth" and not guest):
            return
        if not any((f["type"] or "").lower() in _DRIVER_TYPES for f in form["fields"]):
            return
        if any(f["type"] == "password" for f in form["fields"]) and not guest:
            return
        if any(f.get("sensitive") or _RAW_CARD.search(f"{f['name'] or ''} {f['label'] or ''} {f['placeholder'] or ''}")
               for f in form["fields"]):
            return
        if sig in self._looked_before:
            return  # the same form (a footer form on every page) was looked at on an earlier page
        container = self.page.locator(form["selector"])
        try:
            if container.count() != 1:
                return
        except PlaywrightError:
            return
        if not self.dry_run_possible():
            return
        self._looked_before.add(sig)
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{form['id']}")
        self.protected(page_url, page_rec, lambda: self.fill_form(form, container, page_rec))
        self.keep_dry_runs(page_rec)

    @staticmethod
    def note_submit(form: dict, ids: list[str], create: bool = True) -> None:
        """Add the ids of requests a submit of `form` sent to its `submit_request_ids` (each once,
        in order). A real submit writes the list even when it is empty (`create`: the submit was a
        page load); a dry run's click adds to it, and writes it only when it tried a request."""
        if "submit_request_ids" in form:
            form["submit_request_ids"] += [i for i in ids if i not in form["submit_request_ids"]]
        elif create or ids:
            form["submit_request_ids"] = list(dict.fromkeys(ids))

    def _on_submit_clock(self, token=None, at=None, *_rest) -> None:
        """The page saw the armed click or submit event at `at` (Date.now()). Counts only with the
        current attempt's token (kept in the listener's closure, never readable by the page), only
        the first one after arming, and only a time between arming and now, both in the page's own
        clock: `_armed_at` is the page's Date.now() at arming, and "now" is that plus the time Python
        measured since (`time.monotonic`, taken before the arming call, so the bound also holds the arming
        round trip, a few ms: a real click is never refused), with `_CLOCK_SLACK_MS` of rounding (#507). A
        forged later time beyond that would leave the real submit out. The page time is used only when it
        is within `_CLOCK_TRUST_MS` of Python's clock (see `arm_submit_clock`)."""
        try:
            at = float(at)
        except (TypeError, ValueError):
            return
        if (self._clock_token is None or token != self._clock_token or self._submit_at is not None
                or self._armed_at is None or self._armed_mono is None):
            return
        page_now = self._armed_at + (time.monotonic() - self._armed_mono) * 1000
        if self._armed_at - _CLOCK_SLACK_MS <= at <= page_now + _CLOCK_SLACK_MS:
            self._submit_at = at

    def arm_submit_clock(self, control) -> None:
        """Right before a submit click: listen (in the page) for the real click on `control` (the
        submit button, or the form for requestSubmit) or its form's submit event, and report when it
        happened. Playwright's click first waits for the button (visible, enabled, still), so the
        window it opens is earlier than the real click; this time is not. See _ARM_SUBMIT_CLOCK_JS."""
        self._submit_at = None
        self._armed_at = None                      # the page's Date.now() at arming, from the arming script
        self._armed_mono = time.monotonic()
        self._clock_token = secrets.token_hex(16)
        try:
            if not self._clock_exposed:
                self.page.expose_function(self._clock_name, self._on_submit_clock)
                self._clock_exposed = True
            page_time = control.evaluate(_ARM_SUBMIT_CLOCK_JS, [self._clock_name, self._clock_token], timeout=_ACTION_TIMEOUT_MS)
        except PlaywrightError:
            return  # no time from the page: the window alone decides
        if (isinstance(page_time, (int, float)) and not isinstance(page_time, bool) and math.isfinite(page_time)
                and abs(page_time - time.time() * 1000) <= _CLOCK_TRUST_MS):
            self._armed_at = float(page_time)

    def click_submit(self, container, submit) -> int:
        """Click the form's submit control (or call requestSubmit) inside a submit window: the API
        calls that start from the real click on are the submit's (`NetworkRecorder.open_submit_window`,
        `arm_submit_clock`; close it with `end_submit`). The caller waits for a quiet page first
        (`quiet`), so what filling the fields set off (a list the page loads, a suggestion a moment
        after typing) is done. Returns the window; on an error the window is closed and the error
        raised again."""
        self.arm_submit_clock(submit if submit is not None else container)
        window = self.recorder.open_submit_window()
        try:
            if submit is not None:
                submit.click(timeout=_ACTION_TIMEOUT_MS)
            else:
                container.evaluate("(f) => f.requestSubmit()")
        except PlaywrightError:
            self.end_submit(window)
            raise
        return window

    def end_submit(self, window: int, form: dict | None = None) -> set[str]:
        """Close the submit window (after the page settled): the ids of the API calls that started
        in it, at or after the moment the page saw the click (when the page told it). One that is
        answered later is added to `form`'s list when it is taken (`take_requests`, #670)."""
        if form is not None:
            self._submitted_in[window] = form
        ids = self.recorder.close_submit_window(window, since=self._submit_at)
        self._armed_at = None
        self._armed_mono = None
        self._clock_token = None
        return ids

    def submit(self, form: dict, container, submit, page_rec: dict, page_url: str,
               depth: int) -> None:
        fid = form["id"]
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{fid}")  # before fill: filling can fire handlers
        self.fill_form(form, container, page_rec)
        # Let what the fill set off start and finish (a suggestion fired a moment after typing)
        # before the click, so it is not taken for the submit's request (`submit_request_ids`).
        self.settle()
        self.quiet()
        # Re-verify right before submitting: still on the page, still one element,
        # still not gated (filling may have re-rendered the form).
        try:
            if _strip_fragment(self.page.url) != page_url or self.guard.nav_redirect:
                raise PlaywrightError("page changed while filling the form")
            risk = self.live_form_risk(form["risk"], container, submit)
        except PlaywrightError as exc:
            self.settle()
            self.take_requests(page_rec)
            self.skip(fid, "error", _first_line(exc))
            self.restore_if_moved(page_url, page_rec["id"])
            return
        if risk in ("irreversible", "auth") or (risk != "safe" and not self.opts.allow_mutations):
            form["risk"] = risk
            self.settle()
            self.take_requests(page_rec)
            self.skip(fid, risk if risk in ("irreversible", "auth") else "mutation_not_allowed")
            self.restore_if_moved(page_url, page_rec["id"])
            return
        invalid = self.invalid_fields(container, submit) if form["native"] else []
        if invalid:
            # The browser would refuse to send it: clicking would change nothing, so the form
            # stays `submitted: false` and the reason is recorded.
            self.settle()
            self.take_requests(page_rec)
            self.skip(fid, "error", "browser validation blocked the submit: " + ", ".join(invalid))
            self.restore_if_moved(page_url, page_rec["id"])
            return
        try:
            window = self.click_submit(container, submit)
        except PlaywrightError as exc:
            self.settle()
            self.take_requests(page_rec)
            self.skip(fid, "error", _first_line(exc))
            self.restore_if_moved(page_url, page_rec["id"])
            return
        form["submitted"] = True
        self.settle(late=True)
        in_window = self.end_submit(window, form)
        sent_ids = self.take_requests(page_rec, f"form:{fid}")
        self.note_submit(form, [i for i in sent_ids if i in in_window])
        off = self.left_origin()
        target = self.moved_to(page_url)
        if off:
            self.skip(fid, "off_origin", f"navigated to {off}")
        elif target:
            self.enqueue(target, depth + 1)
        self.restore_if_moved(page_url, page_rec["id"])
        self.retry_rejected(form, risk, container, submit, page_rec, page_url, depth, sent_ids)
        self.probe_limits(form, container, submit, page_rec, page_url, depth, sent_ids)

    def retry_rejected(self, form: dict, risk: str, container, submit, page_rec: dict, page_url: str,
                       depth: int, sent_ids: list[str]) -> None:
        """Send a rejected form ONCE more with another value for the one field the site named.

        Only with `retry_rejected` and `allow_mutations`, only when no write the submit sent was
        accepted (2xx), and only when a write it sent was answered 400 or 422 and that answer's
        (already redacted) sample names exactly one visible field of the form
        (`retry.field_named`) whose type has a value in `retry.RETRY_VALUES`. A refused read (a GET
        check) never counts. The page is loaded again, the form filled as before, that one field
        set to the listed value, and the form sent if it is still what it was: the same page
        address, no card, password or login field (also one the reload added), the same risk, the
        same action, and the browser accepts it. The result is written on the form as `retry`, from
        the answer of the same method and endpoint that refused it. Only fetch/XHR answers are
        recorded, so a native form post is never retried."""
        if not (self.opts.retry_rejected and self.opts.allow_mutations):
            return
        writes = [r for r in self.result.requests
                  if r["id"] in sent_ids and r["method"].upper() not in _SAFE_METHODS]
        if any(200 <= r["status"] < 300 for r in writes):
            return  # the site accepted the form: sending it again would only add a second entry
        named = refused = None
        for r in writes:
            if r["status"] in RETRY_STATUSES:
                named = field_named(r.get("response_sample"), form["fields"])
                if named is not None:
                    refused = r
                    break
        if named is None or refused is None:
            return
        value = retry_value(named, _sentinel((named["type"] or "text").lower(), named["name"] or "field",
                                             named["constraints"]))
        if value is None:
            return
        self.restore(page_url, page_rec["id"])
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{form['id']}")
        if self.opts.fill_dependent:
            self.fill_rounds(form, container, page_rec)  # lists the page fills need their rounds again
        else:
            self.fill(form["fields"], container)
        target = self.page.locator(named["selector"])
        now = live_field(target)
        if now is None or now["type"] != (named["type"] or "text").lower() or now["hidden"] or now["sensitive"]:
            self.restore(page_url, page_rec["id"])
            return  # the field changed what it is, or is gone: nothing is typed or sent
        try:
            with self.changing(named, container):
                target.fill(value, timeout=_ACTION_TIMEOUT_MS)
            self.settle()
            moved = _strip_fragment(self.page.url) != page_url or bool(self.guard.nav_redirect)
            live = self.live_form_risk(risk, container, submit)
            now_fields = live_fields(self.page, container)
        except PlaywrightError:
            self.restore(page_url, page_rec["id"])
            return
        if (moved or now_fields is None or _not_for_a_dry_run({**form, "fields": [*form["fields"], *now_fields[0]]})
                or live != risk or self.action_changed(form, container, submit)
                or (form["native"] and self.invalid_fields(container, submit))):
            # The page moved, the reload added a card, password or login field, the button became
            # Pay, the form now sends elsewhere, or the browser refuses the value: nothing is sent.
            self.restore(page_url, page_rec["id"])
            return
        try:
            self.quiet()  # the page settled after the fill above; a debounce may still be due
            window = self.click_submit(container, submit)
        except PlaywrightError:
            self.restore(page_url, page_rec["id"])
            return
        self.settle(late=True)
        in_window = self.end_submit(window, form)
        ids = self.take_requests(page_rec, f"form:{form['id']}")
        self.note_submit(form, [i for i in ids if i in in_window])
        # The answer of the same method and endpoint that refused the form, not another write (a log).
        again = [r for r in self.result.requests if r["id"] in ids and r["method"] == refused["method"]
                 and r["path_template"] == refused["path_template"]]
        form["retry"] = {"field": named["name"], "value": value,
                         "status": again[0]["status"] if again else None, "request_ids": ids,
                         "accepted": bool(again) and 200 <= again[0]["status"] < 300}
        off = self.left_origin()
        target_url = self.moved_to(page_url)
        if off:
            self.skip(form["id"], "off_origin", f"navigated to {off}")
        elif target_url:
            self.enqueue(target_url, depth + 1)
        # Reload either way: the probe that may follow expects the page as it was loaded.
        self.restore(page_url, page_rec["id"])
