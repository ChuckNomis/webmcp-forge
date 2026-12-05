"""Page waits (`_Waits`): settle a page, wait until a slow app has drawn it, wait for late timers,
wait for quiet.
"""

from __future__ import annotations

import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from .templating import path_template


_SETTLE_GRACE_MS = 300
# Before a form's submit click: wait until no API call has started for this long (a suggestion a
# moment after typing is usually debounced by 300 to 500 ms), at most _QUIET_CAP_MS.
_QUIET_MS = 600
_QUIET_CAP_MS = 3000
# #331: a slow app draws its page seconds after load. Before a page is read, wait until no API call
# is pending and (text length, headings, links) has not changed for _DRAWN_QUIET_MS, and the page
# is not bare. Bare = no heading, no link and under _BARE_TEXT_CHARS of text (a loading screen).
_DRAWN_QUIET_MS = 600
_BARE_TEXT_CHARS = 80
_DRAWN_JS = """() => [(document.body ? document.body.innerText : "").trim().length,
  document.querySelectorAll("h1,h2,h3,h4,h5,h6").length, document.querySelectorAll("a[href]").length]"""
# Timers a page sets for up to this long are waited for after a page load, so a popup form that a
# script adds 2 s after load is in the page when it is read. A page with no such timer costs 0 ms.
_LATE_TIMER_MAX_MS = 3000
# Init script: the page's pending setTimeout calls of at most _LATE_TIMER_MAX_MS. The set
# stays in this closure; the page gets only a read-only function (the ids) under a per-scan name. A
# fired or cleared timer leaves the set. Function callbacks only.
_LATE_TIMERS_JS = """
(() => {
  // A null-prototype object and captured Object.keys: page code cannot reach the state through
  // Set.prototype or Object.prototype.
  const pending = Object.create(null), keys = Object.keys, apply = Reflect.apply;
  const st = window.setTimeout, ct = window.clearTimeout, ci = window.clearInterval;
  Object.defineProperty(window, "__LATE_NAME__", { value: () => keys(pending) });
  window.setTimeout = function (fn, ms, ...rest) {
    if (typeof fn !== "function") return st.call(this, fn, ms, ...rest);
    const delay = +ms;  // converted once, and this number goes to the native call
    if (!(delay <= __LATE_MAX__)) return st.call(this, fn, delay, ...rest);
    const id = st.call(this, function (...a) { delete pending[id]; return apply(fn, this, a); }, delay, ...rest);
    pending[id] = 1;
    return id;
  };
  const forget = (cancel) => function (id) {
    const n = Number(id);  // converted once, and this number goes to the native call
    delete pending[n];
    return cancel.call(this, n);
  };
  window.clearTimeout = forget(ct);
  window.clearInterval = forget(ci);  // browsers let clearInterval cancel a timeout too
})();
""".replace("__LATE_MAX__", str(_LATE_TIMER_MAX_MS))


class _Waits:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    def settle(self, late: bool = False) -> None:
        if late:  # after a click or submit: a script may add a form a moment later
            self.wait_late_timers()
        if not self.recorder.has_abandoned():  # an open long-poll keeps "networkidle" from firing
            try:
                self.page.wait_for_load_state("networkidle", timeout=self.opts.settle_timeout_ms)
            except PlaywrightError:
                pass  # a busy page is not an error
        self.page.wait_for_timeout(_SETTLE_GRACE_MS)
        for late in self.recorder.wait_idle(self.opts.settle_timeout_ms):
            method, url = late.split(" ", 1)
            if not (self.same_origin(url) or self.guard.sister_read(method, url)):
                continue  # refused by the guard, not unanswered: report_unrecorded says so (#327)
            key = (method, urlsplit(url).netloc + path_template(url))
            if key in self._late_seen:  # one entry per endpoint, not one per page
                continue
            self._late_seen.add(key)
            self.result.not_explored.append({
                "target": url, "reason": "error",
                "detail": f"{late} had no answer after {self.opts.settle_timeout_ms} ms; not recorded",
            })
        self.note_filled()  # what a fill set off has finished

    def scroll_through(self) -> None:
        """#388: content a page fetches only after the visitor scrolls (reviews on scroll, the next part of a long list)
        is fetched here, so it is recorded with the page load: scroll to the bottom, settle (short timers too: a debounced
        fetch), scroll back to the top, settle. One scroll gesture, never a loop. Called after the page is read.
        The scroll is our action, so it is guarded like a press: a request whose method or path says order, pay, delete,
        log in or log out is refused and kept as `not_sent`."""
        self.guard.loading_url = None  # a write our scroll starts is not a write of the page load (localhost exception)
        self.guard.press_refused.clear()
        self.guard.press_guard = True
        try:
            self.page.evaluate("() => window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'instant'})")
            self.settle(late=True)
            self.page.evaluate("() => window.scrollTo({top: 0, behavior: 'instant'})")
            self.settle(late=True)
        except PlaywrightError:
            pass  # the page went away or moved: the caller sees it
        finally:
            self.guard.press_guard = False
        self.keep_press_refused()

    def wait_drawn(self, shown: str) -> None:
        """Wait (at most `drawn_timeout_ms`) until a slow app has drawn the page; at the cap the
        page is read as it is and `not_explored` says so. Page visits only, not clicks (#331)."""
        if self.opts.drawn_timeout_ms <= 0:
            return
        cap = self.opts.drawn_timeout_ms / 1000
        start = since = time.monotonic()
        last = None
        while True:
            try:
                sig = self.page.evaluate(_DRAWN_JS)
            except PlaywrightError:
                return  # a page that moved on: the extraction deals with it
            now = time.monotonic()
            if sig != last or self.recorder.has_pending():
                last, since = sig, now
            elif now - since >= _DRAWN_QUIET_MS / 1000 and (sig[1] or sig[2] or sig[0] >= _BARE_TEXT_CHARS):
                return
            if now - start >= cap:
                self.result.not_explored.append({
                    "target": shown, "reason": "error",
                    "detail": f"page had not drawn after {self.opts.drawn_timeout_ms} ms; recorded as it was"})
                return
            self.page.wait_for_timeout(100)

    def wait_late_timers(self) -> None:
        """Wait until the page's short timers (see `_LATE_TIMERS_JS`) have fired, at most
        `_LATE_TIMER_MAX_MS` and never longer than the settle limit."""
        end = time.monotonic() + min(_LATE_TIMER_MAX_MS, self.opts.settle_timeout_ms) / 1000
        try:
            while time.monotonic() < end and self.late_timers():
                self.page.wait_for_timeout(max(0, min(100, (end - time.monotonic()) * 1000)))
        except PlaywrightError:
            pass  # a page that moved on: the settle below deals with it

    def late_timers(self) -> set[str]:
        """The page's short timers (see `_LATE_TIMERS_JS`) that wait now; none when they cannot be read."""
        try:
            return set(self.page.evaluate(f"() => window.{self.guard.late_name}()"))
        except (PlaywrightError, TypeError):
            return set()

    def quiet(self) -> None:
        """After filling, before a submit click: wait until no API call has started for _QUIET_MS
        and none is in flight (at most _QUIET_CAP_MS; see NetworkRecorder.wait_quiet)."""
        self.recorder.wait_quiet(_QUIET_MS, max(_QUIET_MS, min(self.opts.settle_timeout_ms, _QUIET_CAP_MS)))
