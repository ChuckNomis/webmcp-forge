"""Presses (`_Presses`): click the controls of a page, the dry press, and the look before pressing a
button without words.
"""

from __future__ import annotations

import json
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError

from .extract import PageExtract
from .payloads import redact_url
from .login import is_logout_request
from .risk import is_wordless, request_risk
from .crawl_shared import (_ACTION_TIMEOUT_MS, _DOM_SIG_JS, _IN_LANDMARK_JS, _IS_PLAIN_BUTTON_JS, _LIVE_JS,
                           _OPEN_DIALOG_JS, _PEEK_BLOCKS_JS, _first_line, _max_risk, _risk_of, _shown_path,
                           auth_press_ok)
from .guard import _BLOCK_LOG_KEY, _get_link_risk, _strip_fragment


# How not_explored names the look in its details.
_LOOK = "look before pressing (a button without words)"
# A control's own HTML, compared before the look and after its reload: the same button is pressed.
_SHAPE_JS = "(el) => el.isConnected ? el.outerHTML.slice(0, 20000) : null"


def _new_beacons(before: object, after: object) -> list[tuple[str, str]] | None:
    """The beacons and keepalive requests the in-page blocker refused between two readings of its
    log (`_PEEK_BLOCKS_JS`), as (method, absolute url). None when a reading is missing or cannot be
    understood: a refused beacon would not show (fail closed)."""
    if not isinstance(before, str) or not isinstance(after, str):
        return None
    try:
        old, new = json.loads(before or "[]"), json.loads(after or "[]")
    except ValueError:
        return None
    if not isinstance(old, list) or not isinstance(new, list):
        return None
    fresh = new[len(old):] if new[:len(old)] == old else new  # the log keeps the last 100 entries
    out = []
    for entry in fresh:
        try:
            doc, method, url = (str(x) for x in entry)
        except (TypeError, ValueError):
            return None
        out.append((method.upper(), urljoin(doc, url)))
    return out


class _Presses:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    # -- actions -------------------------------------------------------------
    def explore_actions(self, extract: PageExtract, page_rec: dict, page_url: str,
                        depth: int, budget: list[int]) -> None:
        for action in extract.actions:
            risk = action["risk"]
            if risk in ("irreversible", "auth"):
                if risk == "irreversible" and self.opts.dry_run_irreversible:
                    self.dry_run_click(action, extract, page_rec, page_url, depth)
                elif risk == "auth" and self.opts.dry_auth:
                    self.dry_auth_press(action, extract, page_rec, page_url, depth, budget)
                    if action["clicked"]:
                        continue
                self.skip(action["id"], risk, f"{action['selector']} on {page_rec['url']}")
                continue
            locator = self.page.locator(extract.action_handles.get(action["id"], action["selector"]))
            try:
                if locator.count() != 1:
                    raise PlaywrightError("selector no longer matches exactly one element")
                live = locator.evaluate(_LIVE_JS)
            except PlaywrightError as exc:
                self.skip(action["id"], "error", _first_line(exc))
                continue
            if live["abs_href"] and live["abs_href"].startswith(("http:", "https:")) \
                    and _strip_fragment(live["abs_href"]) != page_url:
                # A real link: explored by the BFS as a GET navigation, not clicked.
                continue
            if live["href"] is not None and not live["abs_href"].startswith(("http:", "https:")) \
                    and not live["href"].strip().lower().startswith("javascript:"):
                continue  # mailto:, tel:, ... would hand off to another app
            risk = _max_risk(risk, _risk_of(live))
            if risk in ("irreversible", "auth"):
                action["risk"] = risk
                self.skip(action["id"], risk, f"{action['selector']} on {page_rec['url']}")
                continue
            if not self.in_view(locator):
                self.skip(action["id"], "not_visible",
                          "visually hidden (about 1 px, or outside the page); a user cannot click it")
                continue
            if live["text"] != action["text"]:
                self.skip(action["id"], "error", "element changed since extraction")
                continue
            dry = risk != "safe" and not self.opts.allow_mutations
            if dry and not (self.opts.dry_press and risk == "mutating"):
                self.skip(action["id"], "mutation_not_allowed")
                continue
            sig = (action["text"].lower(), action["selector"], risk, action["role"])
            try:
                shared = bool(locator.evaluate(_IN_LANDMARK_JS))
            except PlaywrightError:
                shared = False
            if shared and sig in self._look_verdicts:
                # A header button without words that a look on an earlier page found risky.
                action["risk"], detail = self._look_verdicts[sig]
                self.skip(action["id"], action["risk"], detail)
                continue
            if shared and sig in self._clicked_before:
                # Same header/menu control as on an earlier page: keep its result, spend no budget.
                action["result"] = self._clicked_before[sig]
                continue
            if budget[0] <= 0:
                self.skip(action["id"], "limit_max_actions")
                continue
            budget[0] -= 1
            if dry:  # safe mode with --dry-press (#367): pressed with every write refused
                self.dry_press(action, locator, page_rec, page_url, depth, sig if shared else None)
                if shared and action["clicked"]:
                    self._clicked_before[sig] = action["result"]
                continue
            # No words to read (only an icon): look at what it does before pressing it (#103).
            look = risk == "mutating" and is_wordless(live["hint"])
            if look and not self.look_first(action, locator, page_rec, page_url, depth, sig if shared else None):
                continue
            refused = self.click(action, locator, page_rec, page_url, depth, guarded=look)
            if shared and refused:
                self._look_verdicts[sig] = (action["risk"], refused)
            elif shared and action["clicked"]:
                self._clicked_before[sig] = action["result"]

    def dry_run_click(self, action: dict, extract: PageExtract, page_rec: dict, page_url: str,
                      depth: int) -> None:
        """Click an irreversible BUTTON while the guard refuses every write, and keep the write the
        page tried to make (`not_sent: true`, status 0). The site never receives it, so nothing is
        ordered, paid or deleted. Links are never clicked (a GET could do the damage itself), and
        the action stays `clicked: false` and in `not_explored` as `irreversible`."""
        locator = self.page.locator(extract.action_handles.get(action["id"], action["selector"]))
        try:
            if locator.count() != 1:
                return
            live = locator.evaluate(_LIVE_JS)
            if live["href"] is not None or live["text"] != action["text"] or not self.in_view(locator):
                return
            if not locator.evaluate(_IS_PLAIN_BUTTON_JS):
                return
        except PlaywrightError:
            return
        if not self.dry_run_possible():
            return
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"action:{action['id']}")
        def click() -> None:
            locator.click(timeout=_ACTION_TIMEOUT_MS)
            self.settle(late=True)

        self.protected(page_url, page_rec, click)
        self.keep_dry_runs(page_rec)

    def dry_auth_press(self, action: dict, extract: PageExtract, page_rec: dict, page_url: str,
                       depth: int, budget: list[int]) -> None:
        """--dry-auth (#459): press an `auth` plain button (log in, get a code, sign up) as a dry
        press while EVERY request is refused (`guard.dry_auth`), and record it (`result.dry_auth`).
        Never a link (the BFS opens it by GET), a button without words, or one that says log out."""
        locator = self.page.locator(extract.action_handles.get(action["id"], action["selector"]))
        try:
            if locator.count() != 1:
                return
            live = locator.evaluate(_LIVE_JS)
        except PlaywrightError:
            return
        if live["href"] is not None or live["text"] != action["text"] or not auth_press_ok(live) \
                or not self.in_view(locator) or budget[0] <= 0:
            return
        budget[0] -= 1
        self.guard.dry_auth = True
        try:
            self.dry_press(action, locator, page_rec, page_url, depth, None, auth=True)
        finally:
            self.guard.dry_auth = self.guard.click_window  # stays on when the pressed page could not be closed

    def dry_press(self, action: dict, locator, page_rec: dict, page_url: str, depth: int,
                  remember: tuple | None, auth: bool = False) -> None:
        """Press a `mutating` plain button in safe mode with every write refused (`protected`: the
        page is put back after), and record what it did as a click (`result.dry_press: true`). The
        writes it tried are kept as `not_sent` requests with their bodies. A write (or a refused
        beacon, or a log-out) that says order, pay, delete, log in or log out makes the button
        irreversible or auth (`request_risk`), as a look does: then it has no result and stays
        `clicked: false`. `remember` (a header button's signature) keeps that verdict."""
        aid = action["id"]
        try:
            plain = bool(locator.evaluate(_IS_PLAIN_BUTTON_JS))
        except PlaywrightError:
            plain = False
        why = None if plain else "it is not a plain button"
        if why is None and not self.dry_run_possible():
            why = "a WebSocket is open"
        if why:
            self.skip(aid, "auth" if auth else "mutation_not_allowed", f"dry press could not run: {why}")
            return
        try:
            before = self.page.evaluate(_DOM_SIG_JS)
            dialog_before = bool(self.page.evaluate(_OPEN_DIALOG_JS))
        except PlaywrightError:
            before, dialog_before = None, False
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"action:{aid}")
        mark, logout_mark = len(self.guard.dry_runs), len(self.guard.logout_blocked)
        self.collect_in_page_blocks()  # what earlier pages left in the log is not this press's
        block_mark, nav_mark = len(self.in_page_blocks), len(self.guard.nav_refused)
        self.unload_blocks_at = None  # set in the clean-up page, before the real page loads again
        seen: dict = {}

        def press() -> None:
            if auth:  # read again right before the click: the snapshot above gave the page time (#459)
                try:
                    ok = auth_press_ok(locator.evaluate(_LIVE_JS))
                except PlaywrightError:
                    ok = False
                if not ok:
                    seen["changed"] = True
                    return
            try:
                locator.click(timeout=_ACTION_TIMEOUT_MS)
            except PlaywrightError as exc:
                seen["error"] = exc
                return
            self.settle(late=True)
            self.note_click(action, page_rec, page_url, depth, before, dialog_before, restore=False)
            self.collect_in_page_blocks()
            seen["click_end"] = len(self.in_page_blocks)  # what follows is the page unloading

        self.protected(page_url, page_rec, press)
        tried = [(m, u) for m, u, _h, _b, _t in self.guard.dry_runs[mark:]]
        navs = self.guard.nav_refused[nav_mark:]
        end, self.unload_blocks_at = self.unload_blocks_at, None
        self.keep_dry_runs(page_rec)
        # The press's own: from the click to the clean-up page, never what the page loaded again
        # sent on start-up. Those of the click are kept as not_sent (same origin; method and URL
        # only); those sent as the clicked page unloaded are only judged: a site's "page leave"
        # beacon follows every press and is not the button's write.
        click_end = seen.get("click_end", block_mark)
        beacons = self.in_page_blocks[block_mark:end if end is not None else len(self.in_page_blocks)]
        for method, url in self.in_page_blocks[block_mark:click_end]:
            if self.same_origin(url):
                self.recorder.record_not_sent(method, url, {}, None, f"action:{aid}")
        self.take_requests(page_rec)
        tried += self.guard.logout_blocked[logout_mark:] + beacons
        # --dry-auth: the log-in or sign-up request is what the press is for; a log-out is not
        found = [(r, m, u) for m, u in tried if (r := request_risk(m, u))
                 and not (auth and r == "auth" and not is_logout_request(m, u))]
        if "changed" in seen:
            self.skip(aid, "auth", "dry press: just before the click the control said pay, delete or log out "
                                   "(or could not be read); never pressed")
        elif found:
            risk = _max_risk(*(r for r, _, _ in found))
            _, method, url = next(f for f in found if f[0] == risk)
            detail = f"dry press: it tried {method.upper()} {_shown_path(url)}; never pressed for real"
            action.update(risk=risk, clicked=False, result=None)
            self.skip(aid, risk, detail)
            if remember is not None:
                self._look_verdicts[remember] = (risk, detail)
        elif "error" in seen:
            self.skip(aid, "error", f"dry press: the click failed: {_first_line(seen['error'])}")
        elif action.get("result") is not None:
            action["result"]["dry_auth" if auth else "dry_press"] = True
            # where it wanted to go: the first same-origin GET navigation that was refused
            dest = next((u for m, u in navs if m.upper() == "GET" and self.same_origin(u)
                         and not _get_link_risk(u)), None)
            if dest and action["result"]["navigated_to"] is None:
                action["result"]["navigated_to"] = redact_url(dest)
                if not auth:  # an auth press's GET may itself send the code: never opened
                    self.enqueue(dest, depth + 1)
            # the writes it tried (not_sent) belong to it too: the agent must see that it writes
            tried_ids = [r["id"] for r in self.result.requests
                         if r.get("not_sent") and r["triggered_by"] == f"action:{aid}"]
            action["result"]["request_ids"] += [i for i in tried_ids if i not in action["result"]["request_ids"]]

    def look_first(self, action: dict, locator, page_rec: dict, page_url: str, depth: int,
                   remember: tuple | None) -> bool:
        """Look before pressing a `mutating` button without words (`is_wordless`; only with
        allow_mutations, right before its real press). It is clicked once as a dry run (`protected`)
        in which every request is refused, reads too (`guard.look`), so nothing reaches the site,
        and the requests it tried are judged by `request_risk`. True when it may be pressed for real:
        then the page has been loaded again and the same button is there (the press itself is
        guarded too, see `click`). Otherwise the reason is in not_explored and False is returned:

        - a write that says order, pay or delete (or any DELETE), or log in or log out, a refused
          beacon too: the button becomes irreversible (or auth) and is never pressed; the writes it
          tried are kept as `not_sent` requests. `remember` (a header button's signature) keeps the
          verdict, so the same button on a later page is not looked at again;
        - no clean look, no press (fail closed): not a plain button, a WebSocket open, the click
          failed, the in-page beacon log could not be read, or the look turned writes off;
        - after the reload, the selector must match one visible element with the same HTML as
          before the look."""
        aid = action["id"]
        try:
            plain = bool(locator.evaluate(_IS_PLAIN_BUTTON_JS))
            shape = locator.evaluate(_SHAPE_JS)
        except PlaywrightError:
            plain, shape = False, None
        why = None
        if shape is None:
            why = "the button could not be read"
        elif not plain:
            why = "it is not a plain button"
        elif not self.dry_run_possible():
            why = "a WebSocket is open"
        if why:
            self.skip(aid, "mutation_not_allowed", f"{_LOOK} could not run: {why}; not pressed")
            return False
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"action:{aid}")
        mark, logout_mark = len(self.guard.dry_runs), len(self.guard.logout_blocked)
        writes_were_off = self.guard.writes_off
        seen: dict = {}

        def click_and_read() -> None:
            seen["before"] = self.page.evaluate(_PEEK_BLOCKS_JS, _BLOCK_LOG_KEY)
            try:
                locator.click(timeout=_ACTION_TIMEOUT_MS)
            except PlaywrightError as exc:
                seen["error"] = exc
                return
            self.settle(late=True)
            seen["after"] = self.page.evaluate(_PEEK_BLOCKS_JS, _BLOCK_LOG_KEY)

        self.guard.look_reads.clear()
        self.guard.look = True
        try:
            self.protected(page_url, page_rec, click_and_read)
        finally:
            self.guard.look = False
        reads, self.guard.look_reads = self.guard.look_reads, []
        beacons = _new_beacons(seen.get("before"), seen.get("after"))
        offsite = []
        for method, url in beacons or []:  # refused writes too: kept as `not_sent` unless pressed
            if self.same_origin(url):
                self.guard.dry_runs.append((method, url, {}, None, f"action:{aid}"))
            else:
                offsite.append((method, url))  # judged, never recorded
        tried = [(m, u) for m, u, _h, _b, _t in self.guard.dry_runs[mark:]]
        tried += self.guard.logout_blocked[logout_mark:] + offsite + reads
        found = [(r, m, u) for m, u in tried if (r := request_risk(m, u))]
        if found:
            risk = _max_risk(*(r for r, _, _ in found))
            _, method, url = next(f for f in found if f[0] == risk)
            detail = f"{_LOOK}: it tried {method.upper()} {_shown_path(url)}; never pressed"
            action["risk"] = risk
            self.keep_dry_runs(page_rec)
            self.skip(aid, risk, detail)
            if remember is not None:
                self._look_verdicts[remember] = (risk, detail)
            return False
        if "error" in seen:
            self.keep_dry_runs(page_rec)
            self.skip(aid, "error", f"{_LOOK}: the click failed: {_first_line(seen['error'])}")
            return False
        why = None
        if beacons is None:
            why = "the page's beacon log could not be read"
        elif self.guard.writes_off and not writes_were_off:
            why = "it changed IndexedDB or Cache Storage, so every write is now refused"
        if why:
            self.keep_dry_runs(page_rec)
            self.skip(aid, "mutation_not_allowed", f"{_LOOK} could not run: {why}; not pressed")
            return False
        del self.guard.dry_runs[mark:]  # harmless: the real press records what it really sends
        try:
            same = locator.count() == 1 and locator.evaluate(_SHAPE_JS) == shape and self.in_view(locator)
        except PlaywrightError:
            same = False
        if not same:
            self.skip(aid, "error", f"{_LOOK}: the button changed when the page was loaded again; not pressed")
            return False
        return True

    @staticmethod
    def in_view(locator) -> bool:
        """False for visually-hidden controls (a 1 px clipped skip link) that Playwright
        calls "visible" but can never scroll into the viewport."""
        try:
            if not locator.is_visible():
                return False  # display:none, e.g. a touch-only variant of a hover button
            box = locator.bounding_box()
        except PlaywrightError:
            return True  # let the click report its own error
        return box is not None and box["width"] > 2 and box["height"] > 2

    def click(self, action: dict, locator, page_rec: dict, page_url: str, depth: int,
              guarded: bool = False) -> str | None:
        """Press a control for real and record what happened.

        `guarded` (a button that was looked at first, see `look_first`): from the click until the
        pressed page is gone, the guard refuses any request whose method or path says order, pay,
        delete, log in or log out, and the in-page blocker refuses every beacon and keepalive
        request (one sent as a page unloads does not pass the router; the guard also puts the
        blocker's "on" tag in every page it serves then). After the settle the pressed page is
        replaced by about:blank, still under both, so a beacon its `pagehide` handler sends is
        refused and its timers end; then the page is loaded again for the next control. Returns the
        not_explored detail when a refused request was risky, or the login guard refused a log-out
        (the button is then irreversible or auth)."""
        try:
            before = self.page.evaluate(_DOM_SIG_JS)
            dialog_before = bool(self.page.evaluate(_OPEN_DIALOG_JS))
        except PlaywrightError:
            before = None
            dialog_before = False
        self.consume_pending_navigation(depth, page_rec["url"])
        self.set_trigger(f"action:{action['id']}")
        error = None
        refused: list[tuple[str, str]] = []
        dropped = False
        self.guard.press_refused.clear()
        logout_mark = len(self.guard.logout_blocked)
        log_before = self.peek_block_log() if guarded else None
        if guarded:
            self.arm(True)
        self.guard.press_guard = guarded
        try:
            try:
                locator.click(timeout=_ACTION_TIMEOUT_MS)
            except PlaywrightError as exc:
                error = exc
            self.settle(late=True)
            if guarded:
                refused += self.keep_press_refused()  # before the drain below: they join the result
            if error is not None:
                self.take_requests(page_rec)
                self.skip(action["id"], "error", _first_line(error))
                if not guarded:
                    self.restore_if_moved(page_url, page_rec["id"])
            else:
                self.note_click(action, page_rec, page_url, depth, before, dialog_before, restore=not guarded)
            if guarded:
                dropped = self.drop_pressed_page()
                if not dropped:
                    # The pressed page is still open and may still write (a timer). Fail closed, as
                    # when a dry run cannot close its clicked page: every write is refused from now
                    # on (set before the guard on the press goes off, so there is no gap), and the
                    # in-page blocker stays on.
                    self.guard.writes_off = True
                    self.skip(page_rec["url"], "error",
                              f"{_LOOK}: the pressed page could not be closed; every write is refused "
                              "for the rest of the scan")
        finally:
            self.guard.press_guard = False
        if not guarded:
            return None
        self.restore(page_url, page_rec["id"])
        refused += self.keep_press_refused()
        beacons = _new_beacons(log_before, self.peek_block_log()) or []
        if dropped and not self.guard.writes_off:
            # Off again. It stays on when the pressed page could not be closed (it may still send
            # something as it unloads), and after a dry run's clean-up failed (writes_off).
            self.arm(False)
        return self.judge_press(action, page_rec, refused, beacons, self.guard.logout_blocked[logout_mark:])

    def note_click(self, action: dict, page_rec: dict, page_url: str, depth: int, before: str | None,
                   dialog_before: bool, restore: bool) -> None:
        """After a click that worked: keep its requests and what it did (`result`). With `restore`,
        load the page again when the click left it or opened a dialog (a guarded press always loads
        it again, after closing the pressed page)."""
        action["clicked"] = True
        request_ids = self.take_requests(page_rec, f"action:{action['id']}")
        navigated_to = None
        moved = False
        off = self.left_origin()
        target = self.moved_to(page_url)
        if off:
            moved = True
            self.skip(action["id"], "off_origin", f"navigated to {off}")
        elif target:
            moved = True
            navigated_to = redact_url(target)
            if not self.guard.dry_auth:  # #459: an auth press's pushState URL may send the code: never opened
                self.enqueue(target, depth + 1)
        elif _strip_fragment(self.page.url) != page_url:
            moved = True  # e.g. an error page
        if moved:
            dom_changed = True
            if restore:
                self.restore(page_url, page_rec["id"])
        else:
            try:
                dom_changed = before is None or self.page.evaluate(_DOM_SIG_JS) != before
                dialog_open = (dom_changed and not dialog_before
                           and bool(self.page.evaluate(_OPEN_DIALOG_JS)))
            except PlaywrightError:
                dom_changed = True
                dialog_open = False
            if dialog_open and restore:
                # An open modal covers the page and would block every later control.
                self.restore(page_url, page_rec["id"])
        action["result"] = {"navigated_to": navigated_to, "request_ids": request_ids,
                            "dom_changed": dom_changed}

    def drop_pressed_page(self) -> bool:
        """Replace the page a guarded press left with about:blank while the guard and the in-page
        blocker are still on: what its unload handlers send (a `pagehide` beacon) is refused, and
        its timers end with it. True when about:blank really replaced it."""
        self.arm(True)  # a page the press loaded, or one that cleared sessionStorage, gets it too
        try:
            self.page.goto("about:blank", wait_until="load", timeout=max(self.opts.settle_timeout_ms, 10000))
        except PlaywrightError:
            pass
        return self.page.url == "about:blank"

    def peek_block_log(self) -> str | None:
        """The in-page blocker's log of refused beacons and keepalive requests, without clearing
        it; None when the page cannot be read."""
        try:
            return self.page.evaluate(_PEEK_BLOCKS_JS, _BLOCK_LOG_KEY)
        except PlaywrightError:
            return None

    def keep_press_refused(self) -> list[tuple[str, str]]:
        """Keep each request the guard refused in a guarded press so far as a `not_sent` request;
        return them as (method, url)."""
        refused, self.guard.press_refused = self.guard.press_refused, []
        for m, u, headers, body, trigger in refused:
            self.recorder.record_not_sent(m, u, headers, body, trigger)
        return [(m, u) for m, u, *_ in refused]

    def judge_press(self, action: dict, page_rec: dict, refused: list[tuple[str, str]],
                    beacons: list[tuple[str, str]], logouts: list[tuple[str, str]]) -> str | None:
        """After a guarded press: keep each same-origin beacon or keepalive request the in-page
        blocker refused as a `not_sent` request of this action (added to its result). When one of
        those, a request the guard refused (`refused`) or a log-out the login guard refused
        (`logouts`) is risky, raise the action to the highest risk and note it in not_explored.
        Returns that note, or None."""
        trigger = f"action:{action['id']}"
        for m, u in beacons:
            if self.same_origin(u):
                self.recorder.record_not_sent(m, u, {}, None, trigger)
        ids = self.take_requests(page_rec, trigger)
        if ids and isinstance(action.get("result"), dict):
            action["result"]["request_ids"].extend(ids)
        found = [(r, m, u) for m, u in refused + beacons + logouts if (r := request_risk(m, u))]
        if not found:
            return None  # e.g. a harmless beacon, refused in the page: kept as `not_sent` above
        risk = _max_risk(*(r for r, _, _ in found))
        _, method, url = next(f for f in found if f[0] == risk)
        action["risk"] = risk
        detail = (f"{_LOOK}: the press tried {method.upper()} {_shown_path(url)}, which the look did "
                  "not show; refused, not sent")
        self.skip(action["id"], risk, detail)
        return detail

    def restore_if_moved(self, page_url: str, page_id: str) -> None:
        if self.guard.blocked or self.guard.nav_redirect or _strip_fragment(self.page.url) != page_url:
            self.restore(page_url, page_id)
