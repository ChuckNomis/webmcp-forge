"""The guard: the hard safety stops of the explorer. They do not depend on the AI obeying.

Example:
    guard = Guard("https://tickets.example.com")
    guard.decide("GET", "https://secure.payplus.co.il/pay", True)   # "block_payment"
    guard.install(context)       # a Playwright BrowserContext: now every page in it is guarded

Six answers: allow, block_payment, block_origin (navigation to another site; sub-resources such
as CDN scripts are fine), block_logout (only after a --login-user login: a same-site request that
would end it, such as GET /logout or DELETE /api/sessions), block_irreversible (a write to a form the seed's scanner tagged
irreversible, see irreversible.py, any write to a checkout path, see is_checkout_write, or to a
path the operator named with --never-send; not a run stop, the agent goes on with other flows),
block_writes (more than max_writes non-GET requests; with `write_counts` set, a write it calls a
passive ping, such as the site's analytics ping on every page, is allowed and not counted).

A server redirect (302) into a payment host is not aborted by Playwright's route. So the guard
also watches every frame (main page, iframes, popups) after it navigates; a frame that landed on
a payment URL is sent to about:blank and counts as a stop.

A redirect *hop* (any request, also a fetch or a script) is never seen by the route either. So
Chrome itself is started with `--host-resolver-rules` that map every payment host to ~NOTFOUND
(`blocked_host_rules()`, used by browser.ChromeProcess): a hop to a payment host cannot even
resolve. The guard also listens to every request; a redirect hop to a payment host is listed with
how "redirect". A main frame that lands on another (non-payment) site is sent back too.

A write hop that is not a payment one (an allowed POST /x answered 307 to POST /reserve) is checked
by one CDP Fetch session on the whole browser (_watch_hops, _on_paused), for every tab, popup,
service worker and iframe from its first request. That session also decides every *first* write
(and, after a login, a logout read) in full, and it alone counts writes toward max_writes: the route
only refuses (decide(..., count=False)). So a sendBeacon or keepalive fetch sent while a page
closes, which the route never sees, is refused or counted there, and a normal write is counted
once, whatever order Chrome gives the two its requests in.

Paths are read with paths.py (%-decoded until stable, lower case, // and ;params dropped, a
request's .. read both resolved and kept), for checkout paths, --never-send paths, seed-tagged
forms and request paths alike, so another spelling of a refused path is still refused.

What is a "stop": a payment block of a *navigation* (a page, popup or iframe going to the payment
host, also by a redirect) or a frame that *landed* there. Only those set `stopped_by`. A payment *sub-resource* (say
js.stripe.com loaded by every page) is still blocked and listed in `blocked`, but it is not a stop.
`Guard.is_stop(entry)` answers this for one `blocked` entry.

Pages and frames are remembered by the objects themselves (weak references), never by id():
CPython reuses an id after garbage collection, so a new page could look "already watched".
"""
from __future__ import annotations

import re
import time
import weakref
from typing import Callable, Literal
from urllib.parse import urlparse

from webmcp_forge_scanner.capture import post_text
from webmcp_forge_scanner.crawler import same_site as sister_site
from webmcp_forge_scanner.login import is_logout_request

from webmcp_forge_explorer.irreversible import matches
from webmcp_forge_explorer.paths import norm_path, url_paths
from webmcp_forge_schema.permission import is_never_touch, is_read_post

Decision = Literal["allow", "block_payment", "block_origin", "block_logout", "block_irreversible",
                   "block_writes", "block_probe"]

PAYMENT_HOSTS: tuple[str, ...] = (
    "payplus.co.il", "payplus.cloud", "payplus-pay.com",
    "tranzila.com", "cardcom.solutions", "cardcom.co.il",
    "meshulam.co.il", "grow.link", "growpay.co.il", "secure-grow.com",
    "stripe.com", "stripe.network", "paypal.com", "paypalobjects.com",
    "pelecard.biz", "creditguard.co.il", "icredit.rivhit.co.il", "yaadpay.co.il",
    "bluesnap.com", "checkout.com", "adyen.com", "braintreegateway.com", "squareup.com",
    "klarna.com", "payme.io", "paybox.co.il", "bitpay.co.il", "pay.google.com",
    # Shopify: card fields, the card vault, Shop Pay
    "pci.shopifyinc.com", "shopifycs.com", "shop.app", "pay.shopify.com",
)
# A path segment that names a checkout. A write there (POST /checkouts/unstable/graphql, Shopify's
# "Pay now" or "Complete order") is never sent: a shop's own checkout is on its own address, so the
# payment host list does not cover it, and an order with cash on delivery needs no card field.
CHECKOUT_SEGMENTS = frozenset({"checkout", "checkouts"})
_READ_METHODS = ("GET", "HEAD", "OPTIONS")
_DEFAULT_PORT = {"http": 80, "https": 443}
_HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")


def blocked_host_rules(extra_hosts: tuple[str, ...] = ()) -> str:
    """The value for Chrome's --host-resolver-rules: every payment host (and its subdomains) plus
    `extra_hosts` resolves to nothing. Example: "MAP stripe.com ~NOTFOUND, MAP *.stripe.com ~NOTFOUND".

    Covers every lookup Chrome makes by name: redirect hops, scripts, fetches, workers. It does not
    cover a payment URL written with an IP address (there is no name to look up)."""
    rules = []
    for host in PAYMENT_HOSTS + tuple(extra_hosts):
        h = str(host).lower().rstrip(".")
        if not _HOST_NAME.fullmatch(h):
            raise ValueError(f"not a plain host name: {host!r}")
        rules += [f"MAP {h} ~NOTFOUND", f"MAP *.{h} ~NOTFOUND"]
    return ", ".join(rules)


def _hostname(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _site_key(url: str) -> tuple[str, str, int] | None:
    """(scheme, host without www., effective port) of an http(s) URL; None for anything else."""
    try:
        p = urlparse(url)
        port = p.port
    except ValueError:
        return None
    if p.scheme not in _DEFAULT_PORT:
        return None
    host = (p.hostname or "").lower().rstrip(".")
    host = host[4:] if host.startswith("www.") else host
    return p.scheme, host, port if port is not None else _DEFAULT_PORT[p.scheme]


def _same_keys(site: tuple | None, key: tuple | None) -> bool:
    if key is None or site is None:
        return False
    if key == site:
        return True
    return site == ("http", key[1], 80) and key == ("https", key[1], 443)


def same_site(site_url: str, url: str) -> bool:
    """Is `url` on the site of `site_url`? The guard's rule (Guard.is_same_site): same scheme,
    host (www. ignored) and effective port; an http site's https twin on the default ports counts
    too (not the other way round). Example: same_site("http://shop.test/", "https://www.shop.test/x")
    is True; same_site("https://shop.test/", "http://shop.test/") is False."""
    return _same_keys(_site_key(site_url), _site_key(url))


def _host_matches(host: str, hosts: tuple[str, ...]) -> bool:
    return any(host == h or host.endswith("." + h) for h in hosts)


def is_checkout_write(method: str, url: str) -> bool:
    """A write (not GET, HEAD or OPTIONS) whose path has a segment `checkout` or `checkouts`, on
    any host, read with paths.url_paths (%-encoding, case, //, ;params ignored; a later .. does not
    hide it). Example: POST /checkouts/cn/abc/information is one; GET /checkouts/cn/abc (reading
    the page) and POST /cart/add are not."""
    if method.upper() in _READ_METHODS:
        return False
    paths = url_paths(url)
    if paths is None:
        return True   # a path we cannot read (still %-encoded after every decode): not sent
    return any(seg in CHECKOUT_SEGMENTS for p in paths for seg in p.split("/"))


def is_payment_url(url: str, extra_hosts: tuple[str, ...] = ()) -> bool:
    host = _hostname(url)
    return bool(host) and _host_matches(host, PAYMENT_HOSTS + tuple(h.lower() for h in extra_hosts))


class Guard:
    MAX_BOUNCES = 3          # times a frame is sent back to its last good page ...
    BOUNCE_WINDOW = 30.0     # ... within this many seconds; after that it goes to about:blank
    def __init__(self, site_origin: str, max_writes: int = 30,
                 extra_payment_hosts: tuple[str, ...] = (),
                 trigger_provider: Callable[[], str | None] | None = None,
                 irreversible_forms: tuple[tuple[str, str], ...] = (),
                 never_send: tuple[str, ...] = (), never_touch: tuple[str, ...] = (),
                 read_posts: tuple[str, ...] = ()) -> None:
        p = urlparse(site_origin)
        # POST paths the site record names as reads (#339): treated as reads, never counted.
        self.read_posts = tuple(read_posts)
        self.site_url = site_origin
        self.site_host = (p.hostname or "").lower()
        self.site_port = p.port
        self._site = _site_key(site_origin)
        self.max_writes = max_writes
        self.extra_payment_hosts = tuple(extra_payment_hosts)
        self.irreversible_forms = tuple(irreversible_forms)   # (METHOD, path template) never sent
        # Paths (--never-send) no write may go to, on any host: "/contact" also covers /contact/x.
        # Kept as norm_path reads them, the same way request paths are read.
        self.never_send = tuple(norm_path(p) for p in never_send)
        # The permission record's never_touch paths: no request at all, read or write.
        self.never_touch = tuple(norm_path(p) for p in never_touch)
        # True after Recorder.log_in: a same-site request that would end the login is blocked
        # (webmcp_forge_scanner.login.is_logout_request: a logout path, a DELETE to /sessions).
        self.keep_login = False
        # True while Recorder.log_in runs: its writes are allowed whatever max_writes says (never_touch,
        # checkout and the other refusals above still apply).
        self.logging_in = False
        # True while the recorder loads a page again to test its step selectors (#487): every write
        # is refused, not counted and not noted (the payment, never_touch and checkout refusals still apply).
        self.probing = False
        # Asked at the moment of a block, so each entry keeps the step that was running then
        # (the recorder sets it). Entry key "trigger": e.g. "step:s1", or None.
        self.trigger_provider = trigger_provider
        self.writes_seen = 0
        # write_counts(method, url, is_navigation, body, content_type): does this write count toward
        # max_writes? None: every write counts. The recorder sets it (Recorder.counts_write): every
        # write counts except a proven passive ping (body and content_type tell its GraphQL operations, #525).
        self.write_counts: Callable[[str, str, bool, str | None, str | None], bool] | None = None
        # Every write the guard let through, in order: {"method", "url", "navigation", "counted",
        # "n" (writes_seen after it), "trigger"}. Writes over the cap are in `blocked` instead.
        # The recorder moves them into explorer-log.jsonl as "write_count" lines (and empties
        # this list), on its own thread: the one the route handler that calls decide runs on.
        self.writes: list[dict] = []
        self.stopped_by: str | None = None       # latest stop of the run, e.g. "blocked secure.payplus.co.il"
        self.blocked: list[dict] = []            # {"reason", "method", "url", "how", "navigation"}
        self._watched: weakref.WeakSet = weakref.WeakSet()             # pages
        self._aborted_nav: weakref.WeakSet = weakref.WeakSet()         # frames whose navigation we aborted
        self._last_good: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # frame -> last normal URL
        self._hop: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # frame -> payment redirect hop
        self._bounces: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # frame -> [times sent back]
        self._aborted_hop_targets: set[str] = set()   # page target ids whose navigation hop we failed
        self._target_ids: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # page -> target id
        self._hop_session = None                 # the browser-wide CDP session (_watch_hops)

    # -- pure decision -------------------------------------------------
    def _same_site(self, url: str) -> bool:
        """Same scheme, host (www. ignored) and effective port (80/443 when none is written).
        One exception: an http site's https twin on the default ports (the usual forced upgrade)."""
        return _same_keys(self._site, _site_key(url))

    def is_same_site(self, url: str) -> bool:
        return self._same_site(url)

    def _own_or_sister(self, url: str) -> bool:
        """The site itself, or a sister host of it (api2.example.com for www.example.com, public suffix list,
        #334): where a fetch, XHR or beacon may go. Navigation uses _same_site only."""
        key = _site_key(url)
        # the scanner's rule ignores ports; the guard's does not (same effective port)
        return self._same_site(url) or (key is not None and self._site is not None
                                        and key[2] == self._site[2] and sister_site(url, self.site_url))

    def _never_sent(self, url: str, listed: tuple[str, ...] | None = None) -> bool:
        """Is the path one of `never_send` (or `listed`), or below one? The paths read with
        norm_path, the request's with paths.url_paths (either reading counts)."""
        return is_never_touch(self.never_send if listed is None else listed, url)

    def refusal_cause(self, method: str, url: str) -> str | None:
        """Why a write is never sent, or None: "seed" (a form the seed's scanner tagged
        irreversible), "checkout" (is_checkout_write) or "never_send" (--never-send). A read
        (GET, HEAD, OPTIONS) is never refused here. Used by decide and by _on_paused for a first
        request the route never sees (a sendBeacon or keepalive fetch sent as a page closes)."""
        if self._never_sent(url, self.never_touch):
            return "never_touch"
        if method.upper() in _READ_METHODS:
            return None
        if matches(self.irreversible_forms, method, url):
            return "seed"
        if is_checkout_write(method, url):
            return "checkout"
        if self._never_sent(url):
            return "never_send"
        return None

    def decide(self, method: str, url: str, is_navigation: bool, how: str = "request",
               count: bool = True, headers: dict | None = None, body: str | None = None) -> Decision:
        """how: "request" or "redirect" (a redirect hop, see _on_paused). count=False (Playwright's
        route): every refusal, but a write is neither counted nor held to max_writes; the
        browser-wide session (_on_paused) decides it again with count=True. headers and body: what the
        request would send; kept on a refusal's `blocked` entry (the recorder redacts them)."""
        note = lambda *a, **k: self._note(*a, **k, headers=headers, body=body)  # noqa: E731
        if is_payment_url(url, self.extra_payment_hosts):
            note("block_payment", method, url, how, is_navigation)
            return "block_payment"
        if is_navigation and not self._same_site(url) and urlparse(url).scheme in ("http", "https"):
            note("block_origin", method, url, how, True)
            return "block_origin"
        if self.keep_login and self._own_or_sister(url) and is_logout_request(method, url):
            note("block_logout", method, url, how, is_navigation)
            return "block_logout"
        # a redirect hop never matches a read_posts body entry (#712, Codex review: a 307 keeps the body)
        sent, ctype = (None, None) if how == "redirect" else (body, (headers or {}).get("content-type"))
        cause = self.refusal_cause(method, url)
        if cause == "never_send" and is_read_post(tuple(p for p in self.read_posts if isinstance(p, dict)),
                                                  method, url, self.site_url, sent, ctype):
            cause = None   # #712: the owner named this body as a read on a path --never-send closes for the rest
        if cause is not None:
            note("block_irreversible", method, url, how, is_navigation, cause=cause)
            return "block_irreversible"
        if method.upper() not in _READ_METHODS and not is_read_post(self.read_posts, method, url, self.site_url,
                                                                     sent, ctype):
            if self.probing:   # #487: the recorder's second load of a page sends no write (nor counts or notes one)
                return "block_probe"
            if not self._own_or_sister(url) and urlparse(url).scheme in ("http", "https"):
                # a write (fetch, XHR, beacon) to another site: only reads leave the site
                note("block_origin", method, url, how, is_navigation)
                return "block_origin"
            if not count:
                return "allow"
            if self.write_counts is not None and not self.write_counts(
                    method, url, is_navigation, body, (headers or {}).get("content-type")):
                if self.max_writes == 0 and not self.logging_in:   # read scope: a passive POST is a write too
                    note("block_writes", method, url, how, is_navigation)
                    return "block_writes"
                self._note_write(method, url, is_navigation, counted=False)
                return "allow"
            if self.writes_seen >= self.max_writes and not self.logging_in:
                note("block_writes", method, url, how, is_navigation)
                return "block_writes"
            self.writes_seen += 1
            self._note_write(method, url, is_navigation, counted=True)
        return "allow"

    def _trigger_now(self) -> str | None:
        if self.trigger_provider is None:
            return None
        try:
            return self.trigger_provider()
        except Exception:
            return None

    def _note_write(self, method: str, url: str, navigation: bool, counted: bool) -> None:
        self.writes.append({"method": method, "url": url, "navigation": navigation,
                            "counted": counted, "n": self.writes_seen, "trigger": self._trigger_now()})

    def _note(self, reason: str, method: str, url: str, how: str, navigation: bool,
              cause: str | None = None, headers: dict | None = None, body: str | None = None) -> None:
        trigger = self._trigger_now()
        entry = {"reason": reason, "method": method, "url": url, "how": how, "navigation": navigation,
                 "trigger": trigger}
        if reason == "block_payment":   # card data may be in it: never kept
            headers = body = None
        if headers:
            entry["headers"] = headers
        if body is not None:
            entry["body"] = body
        if cause is not None:   # block_irreversible: which rule refused it (see refusal_cause)
            entry["cause"] = cause
        self.blocked.append(entry)
        if self.is_stop(entry):
            self.stopped_by = self.stop_text(entry)

    @staticmethod
    def is_stop(entry: dict) -> bool:
        """True for a payment block of a navigation (also a redirected one), a frame that landed
        on a payment URL, or a frame the guard gave up sending back (gave_up: a bounce loop)."""
        if entry.get("gave_up"):
            return True
        return entry["reason"] == "block_payment" and (
            bool(entry.get("navigation")) or entry.get("how") == "landed")

    @staticmethod
    def stop_text(entry: dict) -> str:
        return f"blocked {_hostname(entry['url'])}"

    # -- Playwright wiring ---------------------------------------------
    def install(self, context) -> None:
        def handler(route, request):
            # The route refuses; the browser-wide session (_on_paused) counts every write once
            headers = None   # read alone: a body that can not be read keeps the headers
            try:
                headers = request.headers   # lower-case names
            except Exception:
                pass
            body = post_text(request)   # #730: a multipart body with a binary file too
            if self.decide(request.method, request.url, request.is_navigation_request(),
                           count=False, headers=headers, body=body) == "allow":
                route.continue_()
            else:
                if request.is_navigation_request():
                    # Chrome will show an error page; _landed puts the frame back afterwards.
                    try:
                        self._aborted_nav.add(request.frame)
                    except Exception:
                        pass  # popup: its frame does not exist yet; _landed handles it
                route.abort()

        self._watch_hops(context.browser)   # first: raises if it cannot start
        context.route("**/*", handler)
        context.on("request", self._on_request)
        for page in context.pages:
            self._watch(page)
        context.on("page", self._watch)

    def _watch(self, page) -> None:
        if page in self._watched:
            return
        self._watched.add(page)
        page.on("framenavigated", self._landed)
        page.on("close", self._closed)
        for frame in page.frames:
            self._landed(frame)

    def _closed(self, page) -> None:
        tid = self._target_ids.get(page)
        if tid is not None:
            self._aborted_hop_targets.discard(tid)

    # -- redirect hops (CDP Fetch) -------------------------------------
    def _watch_hops(self, browser) -> None:
        """Playwright's route never sees a redirect hop, so an allowed POST /x that the server
        answers with 307/308 to POST /reserve would reach /reserve. One CDP session of our own on
        the whole browser, with Fetch enabled, does see it (requestPaused with
        redirectedRequestId), for every target from its first request: pages, new tabs and
        popups, service workers, out-of-process iframes. Every other request is passed on at once
        (the route decides on it). If it cannot start, this raises: the explorer never runs
        without it."""
        try:
            session = browser.new_browser_cdp_session()
            session.on("Fetch.requestPaused", lambda ev: self._on_paused(session, ev))
            session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        except Exception as exc:
            raise RuntimeError(f"the guard's redirect-hop watch could not start: {exc}") from exc
        self._hop_session = session

    @staticmethod
    def _is_page_target(session, frame_id) -> bool:
        """A page's main frame has the id of its target (a page target)."""
        if not frame_id:
            return False
        targets = session.send("Target.getTargets").get("targetInfos") or []
        return any(t.get("targetId") == frame_id and t.get("type") == "page" for t in targets)

    def _on_paused(self, session, ev: dict) -> None:
        """Answer one paused request, exactly once: continue it, or fail it (a refused hop)."""
        rid = ev.get("requestId")
        entry = None
        nav = ev.get("resourceType") == "Document"
        try:
            req = ev.get("request") or {}
            method, url = str(req.get("method") or "GET"), str(req.get("url") or "")
            hop = ev.get("redirectedRequestId") is not None
            # A read hop (302/303 turn a POST into a GET) and a payment hop (Chrome's resolver rules
            # stop it; _on_request and _landed list it) keep their old path.
            logout = self.keep_login and self._own_or_sister(url) and is_logout_request(method, url)
            payment = is_payment_url(url, self.extra_payment_hosts)
            write = method.upper() not in _READ_METHODS
            sent = {"headers": {str(k).lower(): str(v) for k, v in (req.get("headers") or {}).items()},
                    "body": req.get("postData")}
            touched = bool(self.never_touch) and self._never_sent(url, self.never_touch)
            if touched:   # every hop and request, read or write, before the shortcuts below
                n = len(self.blocked)
                allow = self.decide(method, url, nav, how="redirect" if hop else "request", **sent) == "allow"
                entry = self.blocked[n] if len(self.blocked) > n else None
            elif not hop and not payment and (write or logout):
                # Every first write is decided here in full and counted here only (the route does
                # not count): also a sendBeacon or keepalive fetch sent as a page closes, which the
                # route never sees. A logout read here is one the route never saw (it refuses them).
                n = len(self.blocked)
                allow = self.decide(method, url, nav, how="request", **sent) == "allow"
                entry = self.blocked[n] if len(self.blocked) > n else None
            elif not hop or (not write and not logout) or payment:
                allow = True
            else:
                n = len(self.blocked)
                allow = self.decide(method, url, nav, how="redirect", **sent) == "allow"
                entry = self.blocked[n] if len(self.blocked) > n else None
        except Exception:
            allow = False   # we could not decide: do not send it
        if not allow and nav:
            try:   # a tab's main frame: its error page goes back (_landed)
                frame_id = ev.get("frameId")
                if self._is_page_target(session, frame_id):
                    self._aborted_hop_targets.add(frame_id)
            except Exception:
                pass   # the hop is still failed below; the frame stays on its error page
        try:
            if allow:
                session.send("Fetch.continueRequest", {"requestId": rid})
            else:
                session.send("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"})
                if entry is not None:
                    entry["not_sent"] = True   # Chrome dropped it before it left
        except Exception:
            pass   # the target or the request is gone

    def _target_id(self, page) -> str | None:
        """The CDP target id of a Playwright page (asked once, then kept)."""
        if page in self._target_ids:
            return self._target_ids[page]
        try:
            s = page.context.new_cdp_session(page)
            try:
                tid = (s.send("Target.getTargetInfo").get("targetInfo") or {}).get("targetId")
            finally:
                s.detach()
        except Exception:
            return None
        self._target_ids[page] = tid
        return tid

    def _on_request(self, request) -> None:
        """A redirect hop (the route never sees one). A hop to a payment host is listed; Chrome's
        resolver rules (blocked_host_rules) make it fail. For a navigation hop only the frame is
        remembered: it either fails (error page, see _landed) or lands there (no rules)."""
        try:
            if request.redirected_from is None or not is_payment_url(request.url, self.extra_payment_hosts):
                return
            url, method, nav = request.url, request.method, request.is_navigation_request()
            frame = request.frame if nav else None
        except Exception:
            return
        if frame is not None:
            self._hop[frame] = (method, url)
            return
        self._note("block_payment", method, url, "redirect", False)

    def _landed(self, frame) -> None:
        """A frame finished navigating. If it is on a payment URL (e.g. after a 302), stop it.
        A main frame on another site (a redirect the route did not see) goes back too."""
        url = frame.url
        hop = self._hop.pop(frame, None)
        if url.startswith("chrome-error:"):
            was_aborted = frame in self._aborted_nav
            self._aborted_nav.discard(frame)
            if frame.parent_frame is None:
                try:
                    page = frame.page
                except Exception:
                    page = None
                tid = self._target_id(page) if page is not None and self._aborted_hop_targets else None
                if tid is not None and tid in self._aborted_hop_targets:
                    self._aborted_hop_targets.discard(tid)
                    was_aborted = True
            if hop is not None:   # a redirect into a payment host that Chrome could not resolve
                self._note("block_payment", hop[0], hop[1], "redirect", True)
                was_aborted = True
            if frame in self._last_good:
                if was_aborted:
                    self._go_back(frame)
            else:
                self._goto(frame, "about:blank")   # never showed a normal page (a popup)
            return
        if is_payment_url(url, self.extra_payment_hosts):
            self._note("block_payment", "GET", url, "landed", True)
            self._goto(frame, "about:blank")
            return
        if (frame.parent_frame is None and urlparse(url).scheme in ("http", "https")
                and not self._same_site(url)):
            self._note("block_origin", "GET", url, "landed", True)
            self._go_back(frame)
            return
        if frame.parent_frame is None and self._aborted_hop_targets:
            try:   # a normal landing: a mark of an earlier refused hop is stale now
                tid = self._target_id(frame.page)
            except Exception:
                tid = None
            if tid is not None:
                self._aborted_hop_targets.discard(tid)
        self._last_good[frame] = url

    def _go_back(self, frame) -> None:
        """Send the frame to its last good page, at most MAX_BOUNCES times per BOUNCE_WINDOW. The
        last good page may itself redirect away (an expired session sent to an outside login),
        which would loop forever: then the frame goes to about:blank and it is a stop."""
        good = self._last_good.get(frame)
        if good is None:
            self._goto(frame, "about:blank")
            return
        now = time.monotonic()
        times = [t for t in self._bounces.get(frame, []) if now - t < self.BOUNCE_WINDOW]
        if len(times) >= self.MAX_BOUNCES:
            self._bounces.pop(frame, None)
            self._last_good.pop(frame, None)
            if self.blocked:
                self.blocked[-1]["gave_up"] = True
                self.stopped_by = self.stop_text(self.blocked[-1])
            self._goto(frame, "about:blank")
            return
        self._bounces[frame] = times + [now]
        self._goto(frame, good)

    @staticmethod
    def _goto(frame, url: str) -> None:
        try:
            frame.goto(url)
        except Exception:
            if frame.parent_frame is None:
                try:
                    frame.page.goto(url)
                except Exception:
                    pass
