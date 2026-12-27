"""The crawl loop (`_Crawler`): the queue, robots.txt and sitemaps, page loads and redirects, and
one page visit. Its other methods are in the parts it is built from (`_Waits`, `_Traffic`,
`_Presses`, `_DryRuns`, `_Forms`, `_Probes`).
"""

from __future__ import annotations

import secrets
import time
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from webmcp_forge_schema.permission import is_never_touch
from webmcp_forge_schema.sites import same_site

from .capture import (NetworkRecorder, find_bundle_endpoints, find_bundle_routes, find_bundle_templates,
                      find_url_config, slot_path)
from .login import LoginState, under_path
from .extract import IdAllocator, extract_page
from .payloads import redact_url
from .risk import request_risk
from .robots import SITEMAP_MAX_BYTES, fetch_text, parse_sitemap, robots_sitemaps
from .site_tools import read_site_tools
from .families import _LANGUAGE_CODE, FAMILY_SAME, Families
from .templating import dedupe_key
from .crawl_shared import _LIVE_JS, _ScanStopped, _first_line, _link_risk, _max_risk
from .dry_run import _DryRuns
from .forms import _Forms
from .guard import _OriginGuard, _get_link_risk, _origin, _strip_fragment
from .options import CrawlOptions, CrawlResult
from .presses import _Presses
from .probes import _Probes
from .traffic import _Traffic
from .waits import _Waits


_LINKS_JS = "() => Array.from(document.querySelectorAll('a[href]')).map(" + _LIVE_JS + ")"


def frame_policy(headers: dict[str, str]) -> dict[str, str | None]:
    """The frame headers of a page response (#224), header names in lower case. Two CSP headers
    arrive joined with ", " and both are enforced, so every frame-ancestors found is kept."""
    found = [d.strip()[len("frame-ancestors"):].strip()
             for policy in (headers.get("content-security-policy") or "").split(",")
             for d in policy.split(";") if d.lower().split()[:1] == ["frame-ancestors"]]
    xfo = headers.get("x-frame-options")
    return {"x_frame_options": xfo.strip() if xfo is not None else None,
            "frame_ancestors": ", ".join(found) if found else None}


RATE_LIMIT_MAX_WAIT_S = 30   # the longest Retry-After the scanner waits before its one retry (#275)
RATE_LIMIT_DEFAULT_WAIT_S = 5


def rate_limit_wait(status: int | None, headers: dict[str, str]) -> float | None:
    """Seconds to wait before loading a page once more, or None when it was not rate limited (#275):
    a 429, or a 503 that sends Retry-After. Retry-After in seconds or as a date, capped; missing or
    unreadable on a 429: a few seconds."""
    if not (status == 429 or (status == 503 and "retry-after" in headers)):
        return None
    after = (headers.get("retry-after") or "").strip()
    try:
        if after.isascii() and after.isdigit():  # not "²": str.isdigit takes it, float does not
            wait = float(after)
        else:
            wait = (parsedate_to_datetime(after) - datetime.now(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        wait = RATE_LIMIT_DEFAULT_WAIT_S
    return min(max(wait, 0), RATE_LIMIT_MAX_WAIT_S)


def why_no_page(result: CrawlResult, url: str) -> str | None:
    """Why a crawl that recorded no page did not load its first one, `url` (#289): the detail the
    crawler wrote for it (`rate limited (HTTP 429)`), or None. Picked by its target, the redacted
    URL, as `enqueue` and `visit` name it: an unrelated note (an abandoned fetch) may come first."""
    shown = redact_url(_strip_fragment(url))
    return next((n.get("detail") or n["reason"] for n in result.not_explored if n["target"] == shown), None)


# #370: pages of one family opened before a third page of any family is opened.
FAMILY_FIRST = 2
SITEMAP_MAX_URLS = 500   # page addresses read from robots.txt and sitemaps
SITEMAP_MAX_FILES = 10   # robots.txt's sitemaps, /sitemap.xml and the sitemaps an index names
ROUTE_TRIES = 3   # URLs of one route loaded at most when each fails (#605): a busy site is not hit with all of them


def _path_shape(url: str) -> tuple[str, list[str]]:
    parts = urlsplit(url)
    return (parts.netloc.lower(), [s for s in parts.path.split("/") if s])


def _same_family(a: tuple[str, list[str]], b: tuple[str, list[str]]) -> bool:
    """Same host, and: the same number of path segments with exactly one different, or both 3 or more segments
    deep under the same first one (a chain-store site's news, /article/a/b/c/ and /article/d/e/f/g/: each looked
    like a new family, so 13 articles went before its contact page). A language code first (/en/news/a/b/) does
    not count as that segment: the section after it does (/en/news/... and /en/contact/... are two)."""
    if a[0] != b[0]:
        return False
    k = 2 if a[1] and _LANGUAGE_CODE.fullmatch(a[1][0]) else 1
    if len(a[1]) >= k + 2 and len(b[1]) >= k + 2 and a[1][:k] == b[1][:k]:
        return True
    return len(a[1]) == len(b[1]) and sum(x != y for x, y in zip(a[1], b[1])) == 1


def next_by_family(queue: deque, opened: list[str], auth_first: bool = False) -> tuple[str, int]:
    """Take from `queue` the oldest (url, depth) of the smallest depth whose family has fewer than
    FAMILY_FIRST opened pages; when there is none, the one whose family has the fewest opened pages (the oldest
    of those). Example: `/profiles/anna` and
    `/profiles/dan` are one family, so `/events/1` is opened before a third profile. Only the
    smallest depth is ranked: the queue stays breadth-first, so a page is still reached by its
    shortest path (the depth limit and `claimed` rely on it). One exception (#656): before a third page
    of a family at the smallest depth, a deeper page of a family with no opened page (the oldest of the
    smallest such depth), so menu pages cannot use the whole budget before `/events/1`; `enqueue` gives
    a link found again by a shorter path its smaller depth. `auth_first` (--dry-auth, #528): before
    that, the oldest page whose path says log in or sign up (`/sign-in`, `/x/register`), at any depth."""
    if auth_first:
        for i, (url, depth) in enumerate(queue):
            if request_risk("POST", url) == "auth":   # the same path rule as a sign-up page's form (forms.py)
                del queue[i]
                return url, depth
    shapes = [_path_shape(u) for u in opened]
    low = min(depth for _, depth in queue)
    counts: list[tuple[int, int]] = []   # (opened pages of its family, queue index) of each URL at `low`, once
    for i, (url, depth) in enumerate(queue):
        if depth != low:
            continue
        n = sum(_same_family(_path_shape(url), s) for s in shapes)
        if n < FAMILY_FIRST:
            del queue[i]
            return url, depth
        counts.append((n, i))
    # #656: every fresh one is deeper (a fresh family at `low` was taken above); (depth, i) keeps the oldest
    fresh = min(((depth, i) for i, (url, depth) in enumerate(queue)
                 if not any(_same_family(_path_shape(url), s) for s in shapes)), default=None)
    if fresh is not None:
        entry = queue[fresh[1]]
        del queue[fresh[1]]
        return entry
    # of the smallest depth, the page whose family has the fewest opened pages, then the oldest (families take
    # turns: 13 news pages do not all go before a contact page); after auth_first the queue is not sorted by depth
    # (#528 Codex review)
    i = min(counts)[1]
    entry = queue[i]
    del queue[i]
    return entry


_STOPPED_DETAIL = "not visited: the scan stopped after a dry run whose clicked page could not be closed"


class _Crawler(_Waits, _Traffic, _Presses, _DryRuns, _Forms, _Probes):
    def __init__(self, page: Page, start_url: str, opts: CrawlOptions, guard: _OriginGuard,
                 login_state: LoginState | None = None) -> None:
        self.page = page
        # Set when the scan logged in: how to tell that the login ended (see login_ended).
        self.login_state = login_state
        self._login_wall = False  # the last page load was sent to the login page
        self.opts = opts
        self.origin = _origin(start_url)
        self.guard = guard
        self.stores_clean = True  # set by each dry run's clean-up (protected)
        self.fake_password = False  # --dry-auth: a dry run types a fake password (#459, forms.fill)
        # The IndexedDB copy taken just before a dry-run click (the site's data: in memory only,
        # dropped when the clean-up ends), and why a changed database could not be put back.
        self.idb_copy: dict | None = None
        self.idb_why: str | None = None
        self.risky_links: dict[str, str] = {}  # url -> auth/irreversible (from link text/href)
        self._site_tools_read = False  # a page's own WebMCP tools could be read at least once (#320)
        self._blocked_seen: set[tuple[str, str]] = set()
        # Every beacon and keepalive request the in-page blocker refused, as (METHOD, url), for the
        # whole scan: a dry press judges those it caused, also one sent as the pressed page unloaded (#367).
        self.in_page_blocks: list[tuple[str, str]] = []
        self.unload_blocks_at: int | None = None  # where a dry press's own entries end (see dry_press)
        self._static_kept: set[str] = set()  # static app files kept once in the scan (#368)
        # Controls already clicked on an earlier page: signature -> that click's result.
        self._clicked_before: dict[tuple, dict | None] = {}
        # Header/footer buttons without words that a look (or its guarded press) found risky on an
        # earlier page: signature -> (risk, not_explored detail). Not looked at again.
        self._look_verdicts: dict[tuple, tuple[str, str]] = {}
        # Forms already submitted on an earlier page (see _form_signature).
        self._submitted_before: set[tuple] = set()
        # Forms already filled by look_at_form (same signature): looked at once per scan.
        self._looked_before: set[tuple] = set()
        # Forms already dry-probed by dry_probe (same signature): probed once per scan.
        self._probed_before: set[tuple] = set()
        self.doc_headers: dict[str, str] = {}  # of the last page.goto response, for frame_policy (#224)
        self.doc_status: int | None = None  # its HTTP status (#276)
        # Where the current dry run's submit click starts in guard.dry_runs (mark_dry_click).
        self._dry_click: int | None = None
        # The submit clock (arm_submit_clock): when the page saw the armed click or submit event (the
        # page's Date.now(), ms), the page's Date.now() at arming and Python's monotonic time then (#507),
        # and whether the page function is exposed yet.
        self._submit_at: float | None = None
        self._armed_at: float | None = None   # the page's Date.now() at arming (#507)
        self._armed_mono: float | None = None  # Python's time.monotonic() at arming
        self._clock_exposed = False
        # The exposed function's name (random per scan) and the current attempt's token.
        self._clock_name = f"__webmcp_forge_{secrets.token_hex(8)}"
        self._clock_token: str | None = None
        self._field_step: dict | None = None  # the last field the fill changed, until its answers are read (#670)
        self._submitted_in: dict[int, dict] = {}  # submit window -> the form it submitted (end_submit, #670)
        self._late_seen: set[tuple[str, str]] = set()
        self._unrecorded_seen: set[tuple[str, str, str]] = set()
        self._page_load_logged: set[tuple[str, str, str]] = set()
        self.ids = IdAllocator()
        self.recorder = NetworkRecorder(page, self.ids, merge_repeats=True)
        self.result = CrawlResult()
        self.queue: deque[tuple[str, int]] = deque()
        self.claimed: dict[str, str] = {}  # dedupe_key -> url that claimed it
        # #605: for each route, the URLs tried so far, the next ones to try (with depth) when the
        # tried one fails to load, and the routes whose last try failed.
        self.tried: dict[str, list[str]] = {}
        self.spares: dict[str, list[tuple[str, int]]] = {}
        self.failed: set[str] = set()
        self.hops: list[str] = []  # every URL the page loads of the current visit went to (#605)
        self.families = Families()  # sibling pages with one shape: one route, the rest not opened (#593)
        self._skipped: set[tuple[str, str]] = set()

    # -- bookkeeping ---------------------------------------------------------
    def skip(self, target: str, reason: str, detail: str | None = None) -> None:
        if (target, reason) in self._skipped:
            return
        self._skipped.add((target, reason))
        item = {"target": target, "reason": reason}
        if detail:
            item["detail"] = detail
        self.result.not_explored.append(item)

    def unskip(self, target: str, reason: str) -> None:
        """Take back the note `skip(target, reason)` wrote, if any."""
        if (target, reason) in self._skipped:
            self._skipped.discard((target, reason))
            self.result.not_explored = [n for n in self.result.not_explored
                                        if (n["target"], n["reason"]) != (target, reason)]

    def same_origin(self, url: str) -> bool:
        return _origin(url) == self.origin

    def enqueue(self, url: str, depth: int) -> None:
        """Queue a raw (unredacted) http(s) URL for the BFS, or report why not."""
        url = _strip_fragment(url)
        shown = redact_url(url)
        if not self.same_origin(url):
            self.skip(shown, "off_origin")
            return
        if is_never_touch(self.opts.never_touch, url):
            self.skip(shown, "never_touch", "the site record says never to touch this path")
            return
        if not self.guard.robots_allow(url):   # also checked in the guard (#405); here for the report
            self.skip(shown, "robots_disallow", self.guard.robots_why)
            return
        if url in self.risky_links:
            return  # already reported with its reason
        risk = _get_link_risk(url)
        if risk:
            self.skip(shown, risk, "state-changing GET link not followed")
            return
        key = dedupe_key(url)
        if key in self.claimed:
            tried, spares = self.tried.setdefault(key, [self.claimed[key]]), self.spares.setdefault(key, [])
            if url == self.claimed[key] or url in tried or any(u == url for u, _ in spares):
                # #656: a page opened out of depth order can find a link first by a longer path.
                # shortcut: a page already opened keeps its depth (its links stay one deeper); fine until it bites.
                for entries in (self.queue, spares):   # a spare is queued later (next_try) with its depth
                    for i, (u, d) in enumerate(entries):
                        if u == url and depth < d:
                            entries[i] = (u, depth)
                return
            if depth <= self.opts.max_depth and len(tried) + len(spares) < ROUTE_TRIES:
                spares.append((url, depth))
            self.skip(shown, "duplicate_route", f"same route as {redact_url(self.claimed[key])}")
            self.next_try(key)
            return
        if depth > self.opts.max_depth:
            self.skip(shown, "limit_max_depth")
            return
        self.unskip(shown, "limit_max_depth")   # #656: first seen by a longer path, now in reach
        self.claimed[key] = url
        self.tried[key] = [url]
        self.queue.append((url, depth))

    def route_failed(self, url: str, hops: list[str] | None = None) -> None:
        """#605: the queued `url` did not give its route a page (a load error, or a risky link). `hops`:
        the URLs its loads went to; a redirect to another URL of the same route tried that URL too."""
        key = dedupe_key(url)
        if self.claimed.get(key) != url:
            return
        for hop in hops or []:
            if dedupe_key(hop) == key and hop not in self.tried[key]:
                self.tried[key].append(hop)
                self.spares[key] = [s for s in self.spares.get(key, []) if s[0] != hop]
        self.failed.add(key)
        self.next_try(key)

    def next_try(self, key: str) -> None:
        """#605: the last URL of route `key` failed to load: queue the next URL of that route, if a try
        is left. Its `duplicate_route` note goes (it gets its own), and the route's other duplicates now
        say "same route as" it, so `mark_cut_routes` (#447) still reads them."""
        spares = self.spares.get(key)
        if key not in self.failed or not spares or len(self.tried[key]) >= ROUTE_TRIES:
            return
        self.failed.discard(key)
        url, depth = spares.pop(0)
        old, new = f"same route as {redact_url(self.claimed[key])}", redact_url(url)
        self.unskip(new, "duplicate_route")
        self.unskip(new, "limit_max_depth")   # #656: seen too deep first, then in reach as a spare
        for n in self.result.not_explored:
            if n["reason"] == "duplicate_route" and n.get("detail") == old:
                n["detail"] = f"same route as {new}"
        self.claimed[key] = url
        self.tried[key].append(url)
        self.queue.append((url, depth))

    def note_site_tools(self, page_id: str) -> None:
        """Keep the tools this page registered itself (#320), each once, with the first page that
        showed it."""
        tools = read_site_tools(self.page)
        if tools is None:
            return
        self._site_tools_read = True
        known = {t["name"] for t in self.result.site_tools or []}
        for tool in tools:
            if tool["name"] not in known:
                known.add(tool["name"])
                self.result.site_tools.append({**tool, "page_id": page_id})

    def read_sitemaps(self) -> list[str]:
        """Page addresses from /sitemap.xml and the `Sitemap:` lines of robots.txt (#370), at most
        SITEMAP_MAX_URLS. A file is fetched only on the scan's origin, never at a `never_touch` path or
        a path that says log out or delete (the link rules), with no cookies and no redirect
        (`fetch_text`: this request does not pass the guard's routes)."""
        base = f"{self.origin[0]}://{self.origin[1]}"
        todo = deque([base + "/sitemap.xml", *robots_sitemaps(self.guard.robots_txt)])
        fetched: set[str] = set()
        pages: list[str] = []
        while todo and len(fetched) < SITEMAP_MAX_FILES and len(pages) < SITEMAP_MAX_URLS:
            try:
                url = _strip_fragment(urljoin(base + "/", todo.popleft()))
            except ValueError:  # a badly written address
                continue
            if url in fetched or not self._may_fetch(url):
                continue
            fetched.add(url)
            found, more = parse_sitemap(self._fetch_text(url))
            pages += found
            todo.extend(more)
        return pages[:SITEMAP_MAX_URLS]

    def _may_fetch(self, url: str) -> bool:
        try:
            return (_origin(url) == self.origin and not is_never_touch(self.opts.never_touch, url)
                    and not _get_link_risk(url))
        except ValueError:
            return False

    def _fetch_text(self, url: str) -> str:
        return fetch_text(url, SITEMAP_MAX_BYTES) if self._may_fetch(url) else ""

    def set_trigger(self, trigger: str) -> None:
        self.recorder.set_trigger(trigger)
        self.guard.trigger = trigger

    def reset_navigation(self) -> None:
        self.guard.blocked.clear()
        self.guard.nav_redirect = None

    def goto(self, url: str, trigger: str) -> tuple[PlaywrightError | None, str | None]:
        """Navigate, following same-origin redirects one routed hop at a time.

        Returns (error, redacted off-origin target if the load itself left the
        origin). Navigations the loaded page starts by itself while settling stay
        pending on the guard for `consume_pending_navigation`.
        """
        self.set_trigger(trigger)
        self.guard.open_sockets.clear()  # a new document starts without sockets
        error = None
        for _ in range(_OriginGuard.MAX_HOPS + 1):
            self.reset_navigation()
            self.guard.loading_url = _strip_fragment(url)
            self.hops.append(self.guard.loading_url)
            error = None
            self.doc_status = None
            try:
                response = self.page.goto(url, wait_until="load", timeout=max(self.opts.settle_timeout_ms, 10000))
                self.doc_headers = response.all_headers() if response is not None else {}
                self.doc_status = response.status if response is not None else None
            except PlaywrightError as exc:
                error = exc
            if self.guard.nav_redirect is None:
                break
            url = self.guard.nav_redirect  # verified same-origin by the guard
            if not self.guard.robots_allow(url):   # #387: a redirect of the page load is a page too
                self.skip(redact_url(url), "robots_disallow", f"a page load redirects here; {self.guard.robots_why}")
                self.guard.nav_redirect = None
                error = PlaywrightError("the page redirects to a path the site's robots.txt refuses")
                break
        else:
            error = PlaywrightError("too many redirects")
            self.guard.nav_redirect = None
        off = self.guard.blocked[-1] if self.guard.blocked else None
        self.guard.blocked.clear()
        if error is None:
            self.wait_late_timers()
        self.settle()
        return error, off

    def consume_pending_navigation(self, depth: int, source: str) -> None:
        """Handle navigations a page started on its own (e.g. a JS redirect after
        load that the guard cancelled): same-origin -> BFS, off-origin -> reported."""
        target = self.guard.nav_redirect
        if target:
            self.enqueue(target, depth + 1)
        for off in self.guard.blocked:
            self.skip(off, "off_origin", f"script navigation from {source}")
        self.reset_navigation()

    def restore(self, url: str, page_id: str) -> None:
        """Reload the page under exploration; its repeated page-load traffic is discarded."""
        self.goto(url, f"page_load:{page_id}")
        self.recorder.drain()

    def left_origin(self) -> str | None:
        """Redacted off-origin destination if the last step tried to leave the origin."""
        if self.guard.blocked:
            return self.guard.blocked[-1]
        current = self.page.url
        if current.startswith(("http:", "https:")) and not self.same_origin(current):
            return redact_url(current)
        return None

    def moved_to(self, page_url: str) -> str | None:
        """Raw same-origin URL the last click/submit navigated (or redirected) to."""
        if self.guard.nav_redirect:
            return self.guard.nav_redirect
        current = _strip_fragment(self.page.url)
        if current != page_url and current.startswith(("http:", "https:")):
            return current
        return None

    # -- crawl ---------------------------------------------------------------
    def run(self, start_url: str) -> CrawlResult:
        self.enqueue(start_url, 0)
        if self.opts.max_depth >= 1 and not (self.opts.inspect_only or self.opts.only_form):
            for url in self.read_sitemaps():
                try:
                    self.enqueue(url, 1)  # the usual link rules: origin, never_touch, risky GET, duplicates
                except ValueError:  # an address the site wrote badly (`http://[bad`)
                    continue
        first = True
        while self.queue:
            if len(self.result.pages) >= self.opts.max_pages:   # #656: nothing more opens, so no ranking
                url, depth = self.queue.popleft()
            else:
                url, depth = next_by_family(self.queue, [p["url"] for p in self.result.pages], self.opts.dry_auth)
            if url in self.risky_links:  # a risky anchor to it was found after queueing
                self.skip(redact_url(url), self.risky_links[url], "state-changing GET link not followed")
                self.route_failed(url)
                continue
            if (route := self.families.route_of(url)) is not None:
                self.skip(redact_url(url), "duplicate_route",
                          f"same route as {route} ({FAMILY_SAME} of its pages had the same forms and requests)")
                continue
            if len(self.result.pages) >= self.opts.max_pages:
                self.skip(redact_url(url), "limit_max_pages")
                continue
            try:
                if not first:
                    time.sleep(self.opts.page_delay_ms / 1000)
                first = False
                opened = len(self.result.pages)
                if self.visit(url, depth):
                    self.route_failed(url, self.hops)
                if len(self.result.pages) > opened:
                    self.families.add(self.result.pages[-1], self.result.pages, {f["id"]: f for f in self.result.forms},
                                      {r["id"]: r for r in self.result.requests})
                self.flush_logout_blocks()
                if self.login_state and (why := self.login_ended()):
                    self.stop_for_lost_login(url, why)
                    break
            except _ScanStopped:
                # A clicked page is still open and may still navigate: nothing more is loaded or
                # clicked. What was recorded so far is kept; the pages left are reported.
                for rest, _ in self.queue:
                    self.skip(redact_url(rest), "error", _STOPPED_DETAIL)
                self.queue.clear()
                break
        self.flush_logout_blocks()
        self.mark_cut_routes()
        if not self._site_tools_read:
            self.result.site_tools = None  # never recorded: the map says nothing, not "none"
        self.collect_bundle_endpoints()
        self.result.auth_facts = self.recorder.auth.facts({r["id"] for r in self.result.requests})
        return self.result

    def mark_cut_routes(self) -> None:
        """#447: a `duplicate_route` of a URL the page limit cut was not opened either: say so."""
        cut = {n["target"] for n in self.result.not_explored if n["reason"] == "limit_max_pages"}
        for n in self.result.not_explored:
            first = (n.get("detail") or "").removeprefix("same route as ")
            if n["reason"] == "duplicate_route" and first != n.get("detail") and first in cut:
                n["reason"], n["detail"] = "limit_max_pages", f"same route as {first}, which the page limit cut"

    def login_ended(self) -> str | None:
        """Why the login has ended, or None. Checked after every page of a logged-in scan."""
        try:
            jar = self.page.context.cookies()
        except PlaywrightError:
            return None
        self.login_state.note_values(jar)  # memory only, for scrub_login
        now = {(c["name"], c["domain"], c["path"]) for c in jar}
        gone = self.login_state.cookies - now
        # A click or a restore may also have left the page on the login path.
        on_wall = self._login_wall or under_path(self.page.url, self.login_state.login_path)
        if not gone and not on_wall:
            return None
        # Only a sign, never proof: a cookie can be short-lived (a flash message) and a page can send
        # only this user to the login (a role it lacks). So load the page the login landed on once
        # more, as restore() does (its repeated traffic is not kept): sent to the login too = ended.
        self._login_wall = False
        self.goto(self.login_state.landing_url, "page_load:login-check")
        self.recorder.drain()
        if under_path(self.page.url, self.login_state.login_path):
            return ("a cookie the login set is gone and " if gone else "") + \
                "the page the login landed on now sends the scanner to the login page"
        # Still logged in: a cookie that went away was not the login's (do not check it again).
        self.login_state.cookies -= gone
        return None

    def stop_for_lost_login(self, url: str, why: str) -> None:
        """Keep what was found, report every page left, and end the crawl (the CLI exits 5)."""
        self.result.login_lost = True
        self.skip(redact_url(url), "login_lost", f"the login ended after this page: {why}")
        for rest, _ in self.queue:
            self.skip(redact_url(rest), "login_lost", "not visited: the login ended during the scan")
        self.queue.clear()

    def flush_logout_blocks(self) -> None:
        """Report the requests the guard refused because they would end the login."""
        for method, url in self.guard.logout_blocked:
            path = urlsplit(url).path or "/"
            self.skip(url, "auth", f"blocked {method} {path} to keep the login")
        self.guard.logout_blocked.clear()
        for url in self.guard.touch_blocked:
            self.skip(url, "never_touch", "the site record says never to touch this path")
        self.guard.touch_blocked.clear()
        for url in self.guard.robots_refused:   # a page the browser opened by itself (#405)
            self.skip(url, "robots_disallow", self.guard.robots_why)
        self.guard.robots_refused.clear()

    def visit(self, url: str, depth: int) -> bool | None:
        """Load and read one page. True when it failed to load (an `error` note), for #605."""
        shown = redact_url(url)
        page_id = self.ids.peek("p")
        self.hops = []
        error, off = self.goto(url, f"page_load:{page_id}")
        wait = None if error or off else rate_limit_wait(self.doc_status, self.doc_headers)
        if wait is not None:  # #275: the site said "too many requests": wait, then try once more
            self.recorder.drain()  # the error page's own traffic
            time.sleep(wait)
            error, off = self.goto(url, f"page_load:{page_id}")
            if not (error or off) and rate_limit_wait(self.doc_status, self.doc_headers) is not None:
                self.recorder.drain()
                self.skip(shown, "error", f"rate limited (HTTP {self.doc_status})")
                return True
        if off:
            self.recorder.drain()
            self.skip(shown, "off_origin", f"redirected to {off}")
            return
        if error is None:
            self.wait_drawn(shown)  # before the final URL is read: a page may route itself while it draws
        final = self.page.url
        if self.login_state and under_path(final, self.login_state.login_path) \
                and not under_path(url, self.login_state.login_path):
            self._login_wall = True  # checked by login_ended once this page is done
        if error is not None or not final.startswith(("http:", "https:")):
            self.recorder.drain()
            self.skip(shown, "error", _first_line(error) if error else f"landed on {final[:100]}")
            return True
        final = _strip_fragment(final)
        final_key = dedupe_key(final)
        queued = None
        if final_key != dedupe_key(url):
            # #446: landed on a URL that is queued, not opened: keep this load and take it off the queue.
            queued = next((e for e in self.queue if dedupe_key(e[0]) == final_key), None)
            if queued is not None and queued[0] in self.risky_links:  # a risky one stays for run()'s skip
                queued = None
            if queued is None and final_key in self.claimed and final_key not in self.failed:   # #605: a failed route takes it
                self.recorder.drain()
                self.skip(shown, "duplicate_route", f"redirected to {redact_url(final)}")
                return
            if (route := self.families.route_of(final)) is not None:   # landed on a sibling of a found family (#593)
                self.recorder.drain()
                self.skip(shown, "duplicate_route", f"redirected to {redact_url(final)} (same route as {route})")
                return
        try:
            extract = extract_page(self.page, self.ids)
        except PlaywrightError as exc:
            self.recorder.drain()
            self.skip(shown, "error", _first_line(exc))
            return True
        # Only now: a failed read above leaves the queue and the claims as they were (#446, #447).
        if queued is not None:
            self.queue.remove(queued)
            depth = min(depth, queued[1])   # #656: a deeper page opened early can land on a shallower queued one
        if final_key != dedupe_key(url):
            self.claimed[final_key] = final
            self.failed.discard(final_key)   # #605: that route has its page now
        page_rec = extract.page
        page_rec["frame_policy"] = frame_policy(self.doc_headers)
        if self.doc_status is not None:
            page_rec["status"] = self.doc_status  # #276: an error page says so
        if page_rec["id"] != page_id:  # never expected; keep attribution truthful
            for r in self.recorder.drain():
                r["triggered_by"] = f"page_load:{page_rec['id']}"
                self.result.requests.append(r)
                page_rec["request_ids"].append(r["id"])
        self.result.pages.append(page_rec)
        self.note_site_tools(page_rec["id"])
        self.result.forms.extend(extract.forms)
        self.result.actions.extend(extract.actions)
        self.result.csrf_sightings.extend({**c, "page_id": page_rec["id"]} for c in extract.csrf)
        self.scroll_through()  # #388: after the page is read, so the record is the page as loaded
        self.take_requests(page_rec)
        moved = _strip_fragment(self.page.url)
        self.consume_pending_navigation(depth, page_rec["url"])
        if moved != final:  # the scroll moved the page: visit the new address later, and bring this page back now
            if moved.startswith(("http:", "https:")):
                self.enqueue(moved, depth + 1)
            self.restore(final, page_rec["id"])
        try:
            links = self.page.evaluate(_LINKS_JS)
        except PlaywrightError:
            links = []
        page_url = final
        budget = [self.opts.max_actions_per_page]
        # Forms first: a page with many tabs or menu buttons must not spend the whole
        # budget before its search or contact form is tried.
        self.explore_forms(extract, page_rec, page_url, depth, budget)
        if not (self.opts.inspect_only or self.opts.only_form):  # a rescan clicks nothing (#56)
            self.explore_actions(extract, page_rec, page_url, depth, budget)
        self.consume_pending_navigation(depth, page_rec["url"])
        # Only http(s) links are followed: javascript:, mailto:, tel:, data: ... are
        # not navigable pages and are skipped silently; fragment-only links are this page.
        targets = []
        for info in links:
            href = _strip_fragment(info.get("abs_href") or "")
            if not href.startswith(("http:", "https:")) or href == page_url:
                continue
            risk = _link_risk(info)
            if risk:
                # A state-changing-by-GET link (logout, delete...): never fetched.
                self.risky_links[href] = _max_risk(risk, self.risky_links.get(href, "safe"))
                self.skip(redact_url(href), risk, "state-changing GET link not followed")
            else:
                targets.append(href)
        for href in targets:
            self.enqueue(href, depth + 1)

    # -- bundles -------------------------------------------------------------
    def collect_bundle_endpoints(self) -> None:
        """The API paths and the route patterns named in the site's own scripts (hints, never proof).
        An API template on another host of the site (#327) keeps its full URL; one on another site is
        dropped (#371). A template that matches a recorded route goes to `bundle_endpoints` (it joins
        that route's agent unit); the others go to `bundle_templates`, which makes no agent unit (one
        unit per hint would be one more paid model conversation each: 66 on Lakeside)."""
        scripts = self.recorder.scripts()
        config = find_url_config([body for _, body in scripts])
        recorded = {slot_path(r["path_template"]) for r in self.result.requests}
        seen: set[str] = set()
        routes: set[str] = set()
        for source_url, body in scripts:  # the quoted paths of every script first: a template never hides one
            for path in find_bundle_endpoints(body):
                if path not in seen:
                    seen.add(path)
                    self.result.bundle_endpoints.append({"path": path, "source_url": source_url})
        for source_url, body in scripts:
            for path in filter(None, (self._site_address(t) for t in find_bundle_templates(body, config))):
                if path not in seen:
                    seen.add(path)
                    # The validator's own equality, not the wider unit match (`/api/orders/` is not
                    # `/api/orders/{id}`): a template never adds a path that only a script shows.
                    known = slot_path(path) in recorded
                    (self.result.bundle_endpoints if known else self.result.bundle_templates).append(
                        {"path": path, "source_url": source_url})
            for route in find_bundle_routes(body):
                if route not in routes:
                    routes.add(route)
                    self.result.bundle_routes.append({"pattern": route, "source_url": source_url})

    def _site_address(self, address: str) -> str | None:
        """A path as it is; a full URL on the scan's origin as its path; on another host of the site
        as it is (the tool's request.path is then the full URL); on another site None."""
        if address.startswith("/"):
            return address
        parts = urlsplit(address)
        if _origin(address) == self.origin:
            return parts.path + (f"?{parts.query}" if parts.query else "")
        return address if same_site(address, f"{self.origin[0]}://{self.origin[1]}") else None
