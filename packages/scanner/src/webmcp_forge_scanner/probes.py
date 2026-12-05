"""Probes (`_Probes`): learn a form's limits and messages. `probe_limits` sends an accepted write form again
with a short text (only with --probe-limits and --allow-mutations); `dry_probe` sends no write.
"""

from __future__ import annotations

import re

from playwright.sync_api import Error as PlaywrightError

from .extract import live_fields
from .payloads import looks_secret
from .crawl_shared import (_ACTION_TIMEOUT_MS, _HAS_PASSWORD_JS, _IS_PLAIN_BUTTON_JS, _PEEK_BLOCKS_JS,
                           _RAW_CARD, _not_for_a_dry_run)
from .guard import _BLOCK_LOG_KEY, _SAFE_METHODS, _strip_fragment


# Short texts a person can see that belong to the form: small text blocks inside it (not ones that
# hold a control), the elements its fields point to (aria-describedby, aria-errormessage), and
# role=alert anywhere (an alert that appears right after the submit). Not other status or live
# regions of the page. The probe compares this before and after its short submit (`probe_messages`).
_MESSAGES_JS = r"""(container) => {
  const out = new Set();
  const add = (el) => {
    if (!el || (el.checkVisibility ? !el.checkVisibility({ visibilityProperty: true }) : !el.getClientRects().length)) return;
    const t = (el.innerText || "").replace(/\s+/g, " ").trim();
    if (t && t.length <= 300) out.add(t);
  };
  document.querySelectorAll("[role=alert]").forEach(add);
  if (!container) return Array.from(out);
  // A form in a shadow root (#690): the alerts of that root too, and the ids its fields name are the root's own.
  const root = container.getRootNode();
  if (root !== document) root.querySelectorAll("[role=alert]").forEach(add);
  container.querySelectorAll("p, span, div, small, li, output, strong, em").forEach((el) => {
    if (!el.querySelector("input, select, textarea, button")) add(el);
  });
  container.querySelectorAll("input, select, textarea").forEach((field) => {
    for (const attr of ["aria-describedby", "aria-errormessage"]) {
      (field.getAttribute(attr) || "").split(/\s+/).filter(Boolean).forEach((id) => add(root.getElementById(id)));
    }
  });
  return Array.from(out);
}"""

_LONG_NUMBER = re.compile(r"\d{5,}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def _mask_message(text: str) -> str:
    """A page message as kept in `probe_messages`: numbers of 5 or more digits (a one-time code, an
    account number) and e-mail addresses are replaced, so private text is not written down. A limit
    such as "at least 3 characters" stays as it is."""
    return _EMAIL.sub("[email]", _LONG_NUMBER.sub("[number]", text))
# The probe keeps at most this many new messages, each cut to 200 characters.
_PROBE_MESSAGES = 5


class _Probes:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    def probe_limits(self, form: dict, container, submit, page_rec: dict, page_url: str, depth: int,
                     sent_ids: list[str]) -> None:
        """Submit an accepted mutating form once more with a one-character text, so a site that has
        a minimum length (only in its server code) answers with it; the rejection is recorded like
        any request. Only when the first submit was a write the site accepted (2xx), once per form,
        never when the browser's own validation would refuse the short text. A message the page
        shows only after the short submit (a limit its script checks, with no request) is kept as
        the form's `probe_messages`."""
        if not (self.opts.probe_limits and self.opts.allow_mutations) or form["risk"] != "mutating":
            return
        if not any((f["type"] or "text").lower() in ("text", "textarea", "search") for f in form["fields"]):
            return
        accepted = [r for r in self.result.requests if r["id"] in sent_ids
                    and r["method"].upper() not in _SAFE_METHODS and 200 <= r["status"] < 300]
        if not accepted:
            return
        try:
            if _strip_fragment(self.page.url) != page_url or container.count() != 1:
                return
        except PlaywrightError:
            return
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{form['id']}")
        before = self.messages(container)
        self.fill(form["fields"], container, short_text=True)
        self.settle()  # what typing the short text set off is not the probe's submit
        self.quiet()
        try:
            risk = self.live_form_risk(form["risk"], container, submit)
        except PlaywrightError:
            risk = "irreversible"
        if risk in ("irreversible", "auth") or risk != form["risk"] or self.action_changed(form, container, submit):
            # A multi-step form whose button became Pay or Confirm, or whose address is no longer
            # the one the site accepted (a script set form.action to /api/pay): never clicked as a probe.
            self.restore(page_url, page_rec["id"])
            return
        window = None
        if not (form["native"] and self.invalid_fields(container, submit)):
            try:
                window = self.click_submit(container, submit)
            except PlaywrightError:
                pass
        self.settle(late=True)
        in_window = self.end_submit(window, form) if window is not None else set()
        ids = self.take_requests(page_rec, f"form:{form['id']}")
        if window is not None:
            self.note_submit(form, [i for i in ids if i in in_window])
        shown = [_mask_message(m) for m in self.messages(container) if m not in before and not looks_secret(m)]
        if shown:
            form["probe_messages"] = [m[:200] for m in shown[:_PROBE_MESSAGES]]
        # Reload either way: the short text and any message the page showed would change the
        # controls the crawl looks at next.
        self.restore(page_url, page_rec["id"])

    def dry_probe(self, form: dict, risk: str, page_rec: dict, page_url: str, depth: int,
                  sig: tuple) -> None:
        """`probe_limits` for a form the scan does not send: fill it with the one-character text and
        click its submit while every write is refused (`protected`), then keep the new messages the
        page shows as `probe_messages` (masked and capped as in `probe_limits`). A request the click
        tries is refused and recorded as `not_sent`. Only with `probe_limits`; an `irreversible` form
        (Book now) only with `dry_run_irreversible` too; a `mutating` form only when the scan does not
        send it (no `allow_mutations`). Never for an `auth` form, a password form, a form with a
        sensitive or raw card field, a login or sign-up form (`kind_hint` login), one without a text
        field or a plain submit button, or while a WebSocket is open. Never clicked if, after
        filling, the form holds a password field, looks riskier than before, or its live fields
        (`live_fields`) now hold a card, password or login field.

        The messages are kept only when nothing had to be refused from the start of the fill until
        the messages are read (a write, a navigation, a beacon, a caught native submit, a send to
        another origin; one an input handler tries while the short text is typed counts too): then
        the page checked the short text itself. After a refused send, a message ("could not be
        reached", or the answer of a refused server check) is about the refusal, not a limit, so it
        is dropped (fail closed)."""
        if not self.opts.probe_limits or form.get("kind_hint") == "login":
            return
        if risk == "irreversible":
            if not self.opts.dry_run_irreversible:
                return
        elif risk != "mutating" or self.opts.allow_mutations:
            return  # auth is never probed; a mutating form the scan sends gets the real probe
        if not form["submit_selector"] or any(f["type"] == "password" for f in form["fields"]):
            return
        if any(f.get("sensitive") or _RAW_CARD.search(f"{f['name'] or ''} {f['label'] or ''} {f['placeholder'] or ''}")
               for f in form["fields"]):
            return
        if not any((f["type"] or "text").lower() in ("text", "textarea", "search") and not f.get("hidden")
                   for f in form["fields"]):
            return  # nothing for the short text to go into
        if sig in self._probed_before:  # taken before the look added fields (see explore_forms)
            return
        container = self.page.locator(form["selector"])
        submit = self.page.locator(form["submit_selector"])
        try:
            if container.count() != 1 or submit.count() != 1:
                return
            if not submit.evaluate(_IS_PLAIN_BUTTON_JS):
                return
            if container.evaluate(_HAS_PASSWORD_JS):
                return  # a password field the extract did not list
        except PlaywrightError:
            return
        if not self.dry_run_possible():
            return
        self._probed_before.add(sig)
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"form:{form['id']}")
        shown: list[str] = []

        def fill_and_click() -> None:
            before = self.messages(container)
            # Read BEFORE the fill: a send an input handler tries while the short text is typed (a
            # refused POST /api/check) counts too, and so does the message it shows.
            mark = self.refusals()
            self.fill(form["fields"], container, short_text=True)
            try:
                live = self.live_form_risk(risk, container, submit)
            except PlaywrightError:
                return
            if live != risk:
                return  # the button became Pay: never clicked
            try:
                if container.evaluate(_HAS_PASSWORD_JS):
                    return  # the fill revealed a password field: never clicked
            except PlaywrightError:
                return
            # The short text may have made the page add a field (a card number). The form may not
            # have been looked at on this page (it was on an earlier one), so read the fields again.
            now = live_fields(self.page, container)
            if now is None or _not_for_a_dry_run({**form, "fields": [*form["fields"], *now[0]]}):
                return  # the form is gone, or is now a card, password or login form: never clicked
            if form["native"] and self.invalid_fields(container, submit):
                return  # the browser would refuse the short text itself: nothing new to see
            self.mark_dry_click()
            submit.click(timeout=_ACTION_TIMEOUT_MS)
            self.settle(late=True)
            after = self.messages(container)
            if mark is None or self.refusals() != mark:
                return  # the page tried to send: what it shows now is about the refusal
            shown.extend(_mask_message(m) for m in after if m not in before and not looks_secret(m))

        self._dry_click = None
        self.protected(page_url, page_rec, fill_and_click)
        self.note_submit(form, self.keep_dry_runs(page_rec, self._dry_click), create=False)
        if shown:
            form["probe_messages"] = [m[:200] for m in shown[:_PROBE_MESSAGES]]

    def refusals(self) -> tuple | None:
        """What the dry run has refused so far: the guard's refused requests and navigations (after
        taking the native submits the page caught), the off-origin sends it refused (a fetch or XHR
        `_block` aborted, a caught form that posts to another site) and the in-page beacon log. Two equal readings
        mean nothing was refused between them. None when the page cannot be read (counts as a
        change: fail closed)."""
        self.forms_switch("take")
        try:
            log = self.page.evaluate(_PEEK_BLOCKS_JS, _BLOCK_LOG_KEY)
        except PlaywrightError:
            return None
        if log is None:
            return None  # the beacon log cannot be read: a refused beacon would not show
        return len(self.guard.dry_runs), len(self.guard.blocked), self.guard.refused_off_origin, log

    def messages(self, container) -> list[str]:
        """The texts `_MESSAGES_JS` finds now; empty when the page cannot be read."""
        try:
            if container.count() == 1:
                return list(container.evaluate(_MESSAGES_JS) or [])
            return list(self.page.evaluate(_MESSAGES_JS, None) or [])
        except PlaywrightError:
            return []
