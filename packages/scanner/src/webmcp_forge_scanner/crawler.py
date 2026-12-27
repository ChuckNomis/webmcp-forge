"""Fail-closed breadth-first crawler.

One headless Chromium context per crawl. Every request that leaves the start
URL's origin is aborted at the context level, so the scanner never contacts a
third party (an off-origin navigation, including a same-origin redirect to a
payment host, is reported as `off_origin`, and so is an API call it refused).
The one exception is a read (GET, HEAD, OPTIONS) that loads no document, sent to
another host of the same site (`api2.lakeside.example.com` for
`www.lakeside.example.com`, by the public suffix list, #327). Controls are only interacted with
when their risk -- re-checked against the live element right before acting,
and never lowered below the extracted risk -- allows it:

* `irreversible` / `auth` actions and forms: never clicked / submitted.
* `mutating` actions and forms: only with `allow_mutations`.
* `safe` actions are clicked, `safe` forms are filled with sentinels and submitted.
* password fields are never filled.

Without `allow_mutations`, any non-GET/HEAD/OPTIONS request is aborted by the
router as well (belt and braces against "safe"-looking controls that POST from
JavaScript, and against unload beacons), except page-load requests issued by the
document being loaded.

Requests are attributed by `NetworkRecorder` to the trigger that was active when
they started, so the trigger is always set *before* the navigation/click/submit
and the page is settled before every `drain()`.

This file is the entry point (`crawl`). The crawl loop is `_Crawler` in crawl_loop.py, built from one
part for each subject (waits.py, traffic.py, presses.py, dry_run.py, forms.py, probes.py); the request
guard is in guard.py and the options in options.py (#404).
"""
from __future__ import annotations

import json
import re
import threading
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from webmcp_forge_schema.paths import norm_path
from webmcp_forge_schema.permission import LOCAL_HOSTS
from webmcp_forge_schema.sites import same_site  # noqa: F401  (the #327 rule now lives in schema)

from .login import (NO_DETACHED_LOGOUT_JS, LoginState, log_in,
                    scrub_login)
from .site_tools import SITE_TOOLS_JS
from .crawl_loop import _Crawler
# The crawl's public names stay importable from here (cli.py, rescan.py, the tests).
from .crawl_loop import (SITEMAP_MAX_BYTES, frame_policy, next_by_family, rate_limit_wait,  # noqa: F401
                         why_no_page)
from .guard import (_GATED_DETACHED_POSTS_JS, _LOOK_ONLY_DETACHED_JS, _NO_DETACHED_POSTS_JS, _OriginGuard,
                    _close_popup, _dismiss, _origin, _strip_fragment)
from .options import CrawlOptions, CrawlResult
from .waits import _LATE_TIMERS_JS, _SETTLE_GRACE_MS


def crawl(start_url: str, opts: CrawlOptions) -> CrawlResult:
    """Crawl `start_url`'s origin. Runs on its own thread so that it works even
    when the caller's thread already hosts a Playwright sync session/event loop."""
    if not start_url.startswith(("http:", "https:")):
        raise ValueError(f"start_url must be http(s): {start_url!r}")
    out: dict[str, object] = {}

    def work() -> None:
        try:
            out["result"] = _crawl(start_url, opts)
        except BaseException as exc:  # re-raised on the caller's thread
            out["error"] = exc

    worker = threading.Thread(target=work, name="webmcp-forge-crawl", daemon=True)
    worker.start()
    worker.join()
    if "error" in out:
        raise out["error"]  # type: ignore[misc]
    return out["result"]  # type: ignore[return-value]


def _crawl(start_url: str, opts: CrawlOptions) -> CrawlResult:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chromium")  # new headless, not the old shell (Shopify refuses it)
        try:
            # Service workers would bypass request routing: blocked.
            context = browser.new_context(accept_downloads=False, service_workers="block")
            guard = _OriginGuard(context, _origin(start_url), opts.allow_mutations, opts.never_touch,
                                 opts.read_posts, opts.ignore_robots)
            if not opts.ignore_robots:
                guard.robots  # read robots.txt now, before the login and the first page (#405)
            guard.read_scope = not opts.allow_mutations and urlsplit(start_url).hostname not in LOCAL_HOSTS
            # A read rescan (#56) runs fail closed from the first request: every write is refused (start-up
            # POSTs too, even on localhost), a GET whose path says it changes something too, and every
            # document gets the in-page blocker armed (beacons, keepalive fetches).
            guard.writes_off = opts.inspect_only
            context.route("**/*", guard.http)
            context.route_web_socket(re.compile(r".*"), guard.websocket)
            # Keepalive requests (sendBeacon, fetch keepalive) sent while a document unloads are
            # detached from the page and are NOT seen by request routing; they are refused in-page
            # (always without allow_mutations, else while a dry run or a protected fill is on).
            script = (_LOOK_ONLY_DETACHED_JS if opts.inspect_only
                      else _NO_DETACHED_POSTS_JS if not opts.allow_mutations else _GATED_DETACHED_POSTS_JS)
            if opts.login:
                # A logout sent as a beacon or keepalive fetch while a page unloads is not routed:
                # refused in the page itself (login.py). Appended to the same script, so it always
                # wraps the blocker above (two init scripts have no fixed order).
                script = script + "\n" + NO_DETACHED_LOGOUT_JS
            script += _LATE_TIMERS_JS.replace("__LATE_NAME__", guard.late_name)
            script += SITE_TOOLS_JS  # records the site's own WebMCP tools, never runs one (#320)
            context.add_init_script(script.replace("__FORMS_TOKEN__", guard.forms_token)
                                   .replace("__NEVER__", json.dumps([norm_path(p) for p in opts.never_touch])))
            page = context.new_page()
            context.on("page", lambda popup: _close_popup(popup, guard))  # registered after our own page exists
            page.on("dialog", _dismiss)
            # The login runs before the crawler (and its network recorder) exists: the login
            # request, with the password in it, is never recorded.
            login_state = _log_in(page, guard, opts) if opts.login else None
            guard.keep_login = login_state is not None
            crawler = _Crawler(page, start_url, opts, guard, login_state)
            result = crawler.run(start_url)
            crawler.flush_blocked_mutations()
            crawler.report_unrecorded()  # e.g. from the last page's restore
            crawler.flush_logout_blocks()  # refusals of the steps after the last page (#405)
            if login_state is not None:  # last: nothing is added to the result after it
                scrub_login(result, opts.login, login_state, context)
            return result
        finally:
            browser.close()


def _log_in(page: Page, guard: "_OriginGuard", opts: CrawlOptions) -> LoginState:
    """Log in with opts.login on `page`, before anything records its traffic. Raises LoginFailed."""
    timeout = max(opts.settle_timeout_ms, 10000)

    def settle() -> None:
        try:
            page.wait_for_load_state("networkidle", timeout=opts.settle_timeout_ms)
        except PlaywrightError:
            pass
        page.wait_for_timeout(_SETTLE_GRACE_MS)

    def goto(url: str) -> PlaywrightError | None:
        # Same-origin redirects one routed hop at a time, as _Crawler.goto does.
        for _ in range(_OriginGuard.MAX_HOPS + 1):
            guard.nav_redirect = None
            guard.trigger = "page_load:login"
            guard.loading_url = _strip_fragment(url)
            error = None
            try:
                page.goto(url, wait_until="load", timeout=timeout)
            except PlaywrightError as exc:
                error = exc
            if guard.nav_redirect is None:
                break
            url = guard.nav_redirect
        else:
            guard.nav_redirect = None
            return PlaywrightError("too many redirects")
        if guard.blocked:
            guard.blocked.clear()
            return PlaywrightError("left the site")
        settle()
        return error

    try:
        return log_in(page, guard, opts.login, goto, settle)
    finally:
        # Nothing from the login step is reported: it is not part of the scan.
        guard.blocked.clear()
        guard.blocked_mutations.clear()
        guard.allowed_mutations.clear()
        guard.refused_calls.clear()
        guard.nav_redirect = None
