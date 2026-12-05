"""The request guard (`_OriginGuard`): every request of the crawl's browser passes it, and it applies the
origin and method rules of the crawl's options (what leaves the site is refused; a write only goes
through when the options allow it). Also the in-page blocker of beacons and keepalive fetches, and the
handlers of popups and dialogs.
"""

from __future__ import annotations

import re
import secrets
from functools import cached_property
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from webmcp_forge_schema.get_verbs import get_verb_risk as _verb_risk
from webmcp_forge_schema.permission import is_never_touch, is_read_post
from webmcp_forge_schema.sites import same_site

from .capture import post_text, redact_full_url
from .filters import is_noise
from .login import is_logout_request
from .payloads import redact_url
from .risk import request_risk
from .robots import SITEMAP_MAX_BYTES, fetch_robots, robots_allows, robots_path, robots_rules


# GET link policy: a GET page load is read-only, so links are followed by
# default -- including commerce/auth *pages* (checkout, login, book now, pay...);
# mutation stays blocked by the method gate and by never clicking/submitting
# irreversible/auth controls. Only links whose text/aria-label or URL *path*
# (camelCase-split; host and query string excluded) names a state-changing-by-GET
# verb are never fetched. The verb rules live in webmcp_forge_schema.get_verbs, shared
# with the agent's validator.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# What a look before pressing (`_Crawler.look_first`) still lets the page load: what it needs to
# show and run itself. Every other request (fetch, XHR, beacons, event streams) is refused.
_LOOK_LOADS = frozenset({"image", "font", "stylesheet", "media", "script", "manifest", "texttrack"})
# A static file a --dry-auth press refuses but does not keep (#459). Not .json: an API can end in it.
_STATIC_FILE = re.compile(r"\.(?:svg|png|jpe?g|gif|webp|ico|woff2?|ttf|otf|css|js|map|mp4|webm|mp3)$", re.I)
# Tells the in-page beacon/keepalive blocker (see _DETACHED_BLOCKER_JS) a dry run is on: the
# switch in this document, and the sessionStorage copy a document started next reads.
_SET_DRY_FLAG_JS = """(on) => {
  try { if (on && typeof window.__webmcpForgeDry === "function") window.__webmcpForgeDry(true); } catch (e) {}
  try { on ? sessionStorage.setItem("__webmcp_forge_dry", "1") : sessionStorage.removeItem("__webmcp_forge_dry"); } catch (e) {}
}"""


def _origin(url: str) -> tuple[str, str]:
    p = urlsplit(url)
    return (p.scheme.lower(), p.netloc.lower())


def _strip_fragment(url: str) -> str:
    return urlunsplit(urlsplit(url)._replace(fragment=""))


def _get_link_risk(url: str) -> str | None:
    """State-changing-by-GET verb in the URL *path* (never the host or query)."""
    return _verb_risk(unquote(urlsplit(url).path))


# Installed in every document before its own scripts. sendBeacon is always a POST and keepalive
# fetches outlive the document; both escape Playwright routing when sent during pagehide/unload,
# so they are refused in the page itself:
#
# * without allow_mutations (ALWAYS = true): every beacon and every non-GET keepalive fetch;
# * during a dry run or a protected fill (any mode): every beacon and EVERY keepalive fetch, a GET
#   too (`GET /delete-account` sent on unload never reaches the router either).
#
# The dry-run switch lives in this closure. The crawler turns it on and off in each open frame with
# `window.__webmcpForgeDry(on)`, so a page that calls sessionStorage.clear() cannot turn it off. A
# document that starts during the dry run reads the sessionStorage copy once at start; unreadable
# storage counts as on. Blocked attempts are logged synchronously to sessionStorage (it survives the
# same-origin navigation, unlike a binding call made while unloading) and collected by the crawler
# from the next document.
_BLOCK_LOG_KEY = "__webmcp_forge_blocked"
_DETACHED_BLOCKER_JS = r"""
(() => {
  const ALWAYS = __ALWAYS__;
  const stored = () => { try { return sessionStorage.getItem("__webmcp_forge_dry") === "1"; } catch (e) { return true; } };
  let on = stored();
  try {
    // One way: it turns on, never off, in this document (#367: page code in a pagehide handler must
    // not turn it off, and no secret passed into the page can be kept from page code). A new
    // document starts from the sessionStorage flag, which the crawler clears when the dry run ends.
    Object.defineProperty(window, "__webmcpForgeDry", {
      value: (v) => { if (v) on = true; },
      writable: false, configurable: false });
  } catch (e) {}
  const report = (method, url) => {
    try {
      const log = JSON.parse(sessionStorage.getItem("__webmcp_forge_blocked") || "[]");
      log.push([location.href, String(method), String(url)]);
      sessionStorage.setItem("__webmcp_forge_blocked", JSON.stringify(log.slice(-100)));
    } catch (e) {}
  };
  // never_touch paths (already read by paths.norm_path): a detached request to one is refused too.
  const NEVER = __NEVER__;
  const touched = (u) => {
    if (!NEVER.length) return false;
    try {
      let p = new URL(String(u), location.href).pathname;
      let n = 0; for (; n < 5; n++) { const d = decodeURIComponent(p); if (d === p) break; p = d; }
      if (n === 5 && decodeURIComponent(p) !== p) return true;  // unreadable: refused, like paths.py
      const segs = p.toLowerCase().split("\\").join("/").split("/").map((s) => s.split(";")[0]).filter((s) => s !== "" && s !== ".");
      const res = []; for (const s of segs) { if (s !== "..") res.push(s); else res.pop(); }
      return [res, segs].some((a) => { const q = "/" + a.join("/"); return NEVER.some((n) => n === "/" || q === n || q.startsWith(n + "/")); });
    } catch (e) { return true; }
  };
  const realBeacon = Navigator.prototype.sendBeacon;
  const beacon = function sendBeacon(url) {
    // a beacon follows redirects in the browser, unchecked: with a never_touch list none is sent
    if (NEVER.length || touched(url)) { report("POST", url); return false; }
    if (!ALWAYS && !on && typeof realBeacon === "function") return realBeacon.apply(this, arguments);
    report("POST", url);
    return false;
  };
  try {
    Object.defineProperty(Navigator.prototype, "sendBeacon",
      { value: beacon, writable: true, configurable: true });
  } catch (e) {}
  // Native-form dry run (see _Crawler.protected). While `forms` is on, a form the browser would
  // send itself (a submit event the page did not cancel, or form.submit() called by a script) is
  // not sent: the would-be request is kept here and handed to the crawler by
  // __webmcpForgeForms(token, "take"). The submit listener is added to window when the switch turns on,
  // after the page's own listeners, so a page that sends the form itself (preventDefault + fetch)
  // is left to the guard. Only the scanner knows TOKEN (one per scan, written into this script),
  // so page code cannot turn the switch off or empty the list. Once on, it stays on in that
  // document (a new document starts with it off). The DOM functions it needs are taken here, before
  // any page script can replace them.
  const TOKEN = "__FORMS_TOKEN__";
  const ET = EventTarget.prototype, EP = Event.prototype;
  const addListener = ET.addEventListener, removeListener = ET.removeEventListener;
  const cancel = EP.preventDefault;
  const evGetter = (name) => { const d = Object.getOwnPropertyDescriptor(EP, name); return d && d.get; };
  const isCancelled = evGetter("defaultPrevented"), targetOf = evGetter("target");
  const submitterGet = (typeof SubmitEvent === "function")
    ? (Object.getOwnPropertyDescriptor(SubmitEvent.prototype, "submitter") || {}).get : null;
  let forms = false;
  let taken = [];
  const FP = HTMLFormElement.prototype;
  const getter = (name) => { const d = Object.getOwnPropertyDescriptor(FP, name); return d && d.get; };
  const formAction = getter("action"), formMethod = getter("method"), formEnctype = getter("enctype");
  const RealFormData = window.FormData, RealParams = window.URLSearchParams, RealURL = window.URL;
  const realSubmit = FP.submit, rand = Math.random;
  // {method, url, enctype, body, doc} of the request the browser would make; null for method=dialog
  // (it closes a dialog, nothing is sent). Read through the prototype getters, so a field named
  // "action" or "method" cannot hide the real ones.
  const encode = (form, submitter) => {
    let action = formAction.call(form), method = formMethod.call(form), enctype = formEnctype.call(form);
    if (submitter) {
      if (submitter.hasAttribute("formaction")) action = submitter.formAction;
      if (submitter.hasAttribute("formmethod")) method = submitter.formMethod;
      if (submitter.hasAttribute("formenctype")) enctype = submitter.formEnctype;
    }
    method = String(method || "get").toUpperCase();
    if (method === "DIALOG") return null;
    let data;
    try { data = submitter ? new RealFormData(form, submitter) : new RealFormData(form); }
    catch (e) { data = new RealFormData(form); }
    const pairs = [];
    for (const [k, v] of data.entries()) pairs.push([k, typeof v === "string" ? v : ((v && v.name) || "")]);
    let url = String(action), body = null;
    if (method === "GET") {
      const u = new RealURL(url, document.baseURI);
      u.search = new RealParams(pairs).toString();
      url = u.href;
      enctype = null;
    } else if (enctype === "text/plain") {
      body = pairs.map(([k, v]) => k + "=" + v).join("\r\n");
    } else if (enctype === "multipart/form-data") {
      // #730: the text fields as the browser sends them; a file field is a part with an empty file name and no
      // content (the file is never read), so the scanner keeps the text fields and only the name of a file field.
      const b = "----webmcp-forge" + rand().toString(36).slice(2) + rand().toString(36).slice(2);
      const crlf = (s) => s.replace(/\r\n|\r|\n/g, "\r\n");  // every line end as CR LF, as Chrome sends it
      const esc = (s) => crlf(s).replace(/"/g, "%22").replace(/\r/g, "%0D").replace(/\n/g, "%0A");
      body = "";
      for (const [k, v] of data.entries()) {
        body += "--" + b + '\r\nContent-Disposition: form-data; name="' + esc(k) + '"'
          + (typeof v === "string" ? "\r\n\r\n" + crlf(v) : '; filename=""\r\n\r\n') + "\r\n";
      }
      body += "--" + b + "--\r\n";
      enctype += "; boundary=" + b;
    } else {
      enctype = "application/x-www-form-urlencoded";
      body = new RealParams(pairs).toString();
    }
    return { method: method, url: url, enctype: enctype, body: body, doc: location.href };
  };
  const onSubmit = (e) => {
    if (!forms || isCancelled.call(e) || !e.isTrusted) return;  // the page sends it itself, or a fake event
    const form = targetOf.call(e);
    if (!(form instanceof HTMLFormElement)) return;
    let rec;
    try { rec = encode(form, (submitterGet && submitterGet.call(e)) || null); } catch (err) { rec = undefined; }
    if (rec === null) return;  // method=dialog
    cancel.call(e);  // fail closed: not sent, even when it could not be encoded
    if (rec) taken.push(rec);
  };
  const submit = function submit() {
    if (!forms) return realSubmit.apply(this, arguments);
    let rec;
    try { rec = encode(this, null); } catch (err) { return; }  // not sent
    if (rec === null) return realSubmit.apply(this, arguments);  // method=dialog
    taken.push(rec);
  };
  try {
    Object.defineProperty(FP, "submit", { value: submit, writable: true, configurable: true });
  } catch (e) {}
  try {
    Object.defineProperty(window, "__webmcpForgeForms", { value: (token, cmd) => {
      if (token !== TOKEN) return [];  // page code: no effect
      if (cmd === "on") {
        removeListener.call(window, "submit", onSubmit);
        forms = true;
        addListener.call(window, "submit", onSubmit);  // added last: after the page's own
      }
      const out = taken.slice(0, 100);  // "take": hand over what was kept, the switch stays as it is
      taken = [];
      return out;
    }, writable: false, configurable: false });
  } catch (e) {}
  const realFetch = window.fetch;
  // The browser's own Request and its getters, taken before the page runs: a page cannot swap in a
  // fake or redefine Request.prototype.keepalive (or Function.prototype.call) to hide a keepalive.
  const RealRequest = window.Request;
  const apply = Reflect.apply;
  const nativeGet = (name) => { const d = RealRequest && Object.getOwnPropertyDescriptor(RealRequest.prototype, name); return d && d.get; };
  const getMethod = nativeGet("method"), getUrl = nativeGet("url"), getKeepalive = nativeGet("keepalive");
  if (typeof realFetch === "function" && getMethod && getUrl && getKeepalive) {
    const guarded = function fetch(input, init) {
      if (arguments.length === 0) return apply(realFetch, this, []);  // the browser's own TypeError, nothing sent
      // One native Request, read once and sent as is (#271): an init whose getters change their
      // answer between reads cannot look plain here and be sent as keepalive by the browser.
      let req;
      try { req = new RealRequest(input, init); } catch (e) { return Promise.reject(e); }
      const method = apply(getMethod, req, []);  // GET, HEAD, POST ... come upper case from the browser
      const url = apply(getUrl, req, []);
      const keepalive = apply(getKeepalive, req, []);
      const safe = method === "GET" || method === "HEAD" || method === "OPTIONS";
      if (keepalive && (on || (ALWAYS && !safe) || touched(url))) {
        report(method, url);
        return Promise.reject(new TypeError("blocked by scanner: keepalive " + method));
      }
      // A keepalive request is not routed, so a redirect it follows could land on a never_touch path: not
      // followed. The init has no prototype, so nothing a page put on Object.prototype changes the request.
      if (keepalive && NEVER.length) req = new RealRequest(req, { __proto__: null, redirect: "error" });
      return apply(realFetch, this, [req]);
    };
    try {
      Object.defineProperty(window, "fetch", { value: guarded, writable: true, configurable: true });
    } catch (e) {}
  }
})();
"""
_NO_DETACHED_POSTS_JS = _DETACHED_BLOCKER_JS.replace("__ALWAYS__", "true")
# A read rescan (#56): the switch is on from the first moment and cannot be turned off, so it never
# depends on the armed copy the guard writes into a document (a site's CSP can block that inline script).
_LOOK_ONLY_DETACHED_JS = _NO_DETACHED_POSTS_JS.replace("let on = stored();", "let on = true;")
# The switch has no off (#367), so a read rescan's blocker, on from the start, stays on.
assert (_LOOK_ONLY_DETACHED_JS.count("let on = true;") == 1 and "on = false" not in _DETACHED_BLOCKER_JS
        and "value: (v) => { if (v) on = true; }," in _DETACHED_BLOCKER_JS)
_GATED_DETACHED_POSTS_JS = _DETACHED_BLOCKER_JS.replace("__ALWAYS__", "false")


_ARM_TAG = b'<script>try{window.__webmcpForgeDry&&window.__webmcpForgeDry(true)}catch(e){}</script>'
_DOCTYPE = re.compile(rb"^\s*(?:\xef\xbb\xbf)?\s*<!doctype[^>]*>", re.I)


def _resource_type(request) -> str:
    """The request's resource type (`fetch`, `image` ...); empty when it cannot be read."""
    try:
        return request.resource_type
    except PlaywrightError:
        return ""


def _is_html_document(request, response) -> bool:
    try:
        kind = request.resource_type
    except PlaywrightError:
        return False
    return kind == "document" and "html" in (response.headers.get("content-type") or "").lower()


def _arm_document(body: bytes) -> bytes:
    """The page with a first script that turns the in-page blocker on (after the doctype, so the
    page keeps its standards mode). The blocker itself was installed by the init script."""
    m = _DOCTYPE.match(body)
    return body[:m.end()] + _ARM_TAG + body[m.end():] if m else _ARM_TAG + body


class _OriginGuard:
    """Context-level router: nothing off the start origin is ever contacted.

    Playwright routes only the *first* request of a redirect chain; the browser
    follows redirects (even those of a fulfilled 3xx) without routing them
    again. So no 3xx is ever handed to the browser:

    * Every same-origin request is fetched here with redirects disabled.
    * A main-frame navigation answered with a same-origin 3xx is cancelled (the
      browser gets a 204 instead) and its `Location` is recorded in `nav_redirect`; the crawler then navigates there
      itself, so that next hop is a fresh, routed request (checked again).
    * Any other request answered with a same-origin 3xx is followed here hop by
      hop (each hop checked before it is requested, each fetched once) and the
      browser receives the final non-redirect response. A 307/308 of a request
      with a body is not replayed: aborted.
    * A redirect hop leaving the origin is aborted before it is requested.
    * "The origin" above also lets through a read (GET, HEAD, OPTIONS) that loads no
      document, sent to another host of the same site (`sister_read`, #327). Writes,
      page loads and WebSockets there are refused, with `allow_mutations` too; every
      other rule below applies to those reads as to same-origin ones.

    Without `allow_mutations`, every non-GET/HEAD/OPTIONS request is aborted and
    reported unless it is a page-load request of the document being loaded (see
    `_page_load_of_loading_document`).

    A request that loads a document (any frame, any method) to a path the site's
    robots.txt refuses is never sent, unless `ignore_robots` (#405).
    """

    MAX_HOPS = 10

    def __init__(self, context, origin: tuple[str, str], allow_mutations: bool,
                 never_touch: tuple[str, ...] = (), read_posts: tuple[str, ...] = (),
                 ignore_robots: bool = False) -> None:
        self.context = context
        self.never_touch = never_touch
        self.read_posts = read_posts
        self.touch_blocked: list[str] = []  # redacted URLs refused for the site record's never_touch
        self.ignore_robots = ignore_robots
        self.robots_refused: list[str] = []  # redacted page loads refused by robots.txt (#405)
        self.origin = origin
        self.start = f"{origin[0]}://{origin[1]}"
        # API calls (fetch, XHR; not analytics noise) refused for leaving the origin, as (method,
        # redacted url): reported as `off_origin` by the crawler (`report_unrecorded`), never recorded.
        self.refused_calls: list[tuple[str, str]] = []
        self.allow_mutations = allow_mutations
        self.trigger = "page_load:p1"
        self.loading_url: str | None = None  # document the crawler is loading
        self.blocked: list[str] = []  # redacted off-origin main-frame navigation targets
        self.nav_redirect: str | None = None  # same-origin target of an aborted main-frame 3xx
        self.blocked_mutations: list[tuple[str, str]] = []  # (control id, detail)
        # non-GET page-load requests let through without allow_mutations: (method, url, page url)
        self.allowed_mutations: list[tuple[str, str, str]] = []
        # dry run: while True every write is refused and kept here as
        # (method, url, headers, body, trigger) instead of being sent
        self.dry_run = False
        self.dry_runs: list[tuple[str, str, dict, str | None, str]] = []
        # Off-origin sends refused during a dry run (a fetch, XHR or navigation `_block` aborted, a
        # standard form caught in the page that posts to another site): never recorded as requests,
        # only counted, so a dry probe knows the page tried to send (see `_Crawler.refusals`).
        self.refused_off_origin = 0
        # same-origin WebSockets connected by the current document (a dry run is skipped while any exists)
        self.open_sockets: set = set()
        # True when a dry run could not throw away the page it clicked: from then on every write is
        # refused as if --allow-mutations was not given (fail closed), until the scan ends
        self.writes_off = False
        # Read scope on a real (not localhost) site: even the page's own start-up POST is refused.
        self.read_scope = False
        # the URL a protected step loads as an empty, script-free page (see _Crawler.replace_document)
        self.blank_url: str | None = None
        # From the dry-run click until about:blank replaced the clicked document: EVERY navigation
        # (any frame, any method, any path) is refused and kept as a dry-run request. A click has no
        # reason to load a new document, and a GET with a harmless path is otherwise let through.
        self.click_window = False
        # The main-frame navigations refused in a dry run, as (method, url): a dry press reads where
        # the button wanted to go (#367).
        self.nav_refused: list[tuple[str, str]] = []
        # the secret the crawler passes to the in-page form switch (window.__webmcpForgeForms)
        self.forms_token = secrets.token_hex(16)
        self.late_name = "__webmcp_forge_late_" + secrets.token_hex(8)
        # Look before pressing a wordless button (`_Crawler.look_first`): while `look` is on, during a
        # dry run's click window every request is refused, reads too (only the page's own loads of
        # images, styles, fonts and scripts go through), so nothing the click asks for reaches the
        # site. Each refused read is kept here as (method, url), only to be judged, never recorded.
        self.look = False
        self.look_reads: list[tuple[str, str]] = []
        # A dry press or dry run of a log-in or sign-up control (#459): during the click window EVERY
        # request is refused, the page's own images, styles and scripts too (a site can send the SMS
        # with a GET). Each one that is not such a load is kept in `dry_runs` (it becomes `not_sent`).
        self.dry_auth = False
        # The real press of a button that was looked at: a request whose method or path says order,
        # pay, delete, log in or log out (`request_risk`) is refused and kept here as
        # (method, url, headers, body, trigger), a redirect hop too.
        self.press_guard = False
        self.press_refused: list[tuple[str, str, dict, str | None, str]] = []
        # While the login step submits its form: writes go through in every mode (login.py).
        self.login_window = False
        # After a login: every request that would end it is refused and kept here as (method, url).
        self.keep_login = False
        self.logout_blocked: list[tuple[str, str]] = []

    @cached_property
    def robots_txt(self) -> str | None:
        """The site's /robots.txt, fetched once: its Sitemap lines (#370) and its page rules (#387).
        "" when there is none, None when it cannot be read (`fetch_robots`)."""
        url = self.start + "/robots.txt"
        return "" if is_never_touch(self.never_touch, url) else fetch_robots(url, SITEMAP_MAX_BYTES)

    @cached_property
    def robots(self) -> list[tuple[bool, str]]:
        # A file that cannot be read refuses every page (RFC 9309 2.3.1.4): "" matches every path.
        return [(False, "")] if self.robots_txt is None else robots_rules(self.robots_txt)

    @property
    def robots_why(self) -> str:
        return ("the site's robots.txt could not be read (a 5xx or no answer), so every page counts as refused"
                if self.robots_txt is None else "the site's robots.txt asks robots not to visit this path")

    def robots_allow(self, url: str) -> bool:
        return self.ignore_robots or robots_allows(self.robots, robots_path(url))

    def _same(self, url: str) -> bool:
        return _origin(url) == self.origin

    def read_post(self, method: str, url: str, request=None) -> bool:
        """A POST the site record names as a read (`read_posts`, #339). An entry that names a body field (#712)
        matches only the body of `request`; with none (a redirect hop) it does not."""
        body = ctype = None
        if request is not None and self.read_posts:
            body, ctype = post_text(request), request.headers.get("content-type")
        return is_read_post(self.read_posts, method, url, self.start, body, ctype)

    def sister_read(self, method: str, url: str, request=None) -> bool:
        """A read sent to another host of the same site (#327): let through unless it loads a document.
        A POST the site record names as a read counts (#339)."""
        return (method.upper() in _SAFE_METHODS or self.read_post(method, url, request)) and same_site(url, self.start)

    def _may_reach(self, url: str, request, hop: bool = False) -> bool:
        """hop: `url` is where a redirect of `request` goes, so its body is not checked against read_posts."""
        return self._same(url) or (self.sister_read(request.method, url, None if hop else request)
                                   and not self._navigation(request))

    @staticmethod
    def _main_navigation(request) -> bool:
        try:
            return request.is_navigation_request() and request.frame.parent_frame is None
        except PlaywrightError:
            return False

    @staticmethod
    def _navigation(request) -> bool:
        """A request that loads a document (in any frame); True when unsure (fail closed)."""
        try:
            return request.is_navigation_request()
        except PlaywrightError:
            return True

    def _note_refused(self, request, target: str) -> None:
        """A request (or one of its redirect hops) refused for leaving the origin, not a page load."""
        if self.dry_run:
            self.refused_off_origin += 1
        if _resource_type(request) in ("xhr", "fetch") and not is_noise(target, "fetch"):
            self.refused_calls.append((request.method.upper(), redact_full_url(target)))

    def _block(self, route, request, target: str) -> None:
        if self._main_navigation(request):
            if self.dry_run:
                self.refused_off_origin += 1
            self.blocked.append(redact_url(target))
            route.fulfill(status=204, body="")  # cancels the navigation, no error page
            return
        self._note_refused(request, target)
        route.abort()

    @staticmethod
    def _referer(request) -> str | None:
        try:
            return request.header_value("referer")
        except PlaywrightError:
            return None

    def _page_load_of_loading_document(self, referer: str | None) -> bool:
        """A non-GET request is allowed without `allow_mutations` only while a page
        load is the trigger AND it was issued by the document being loaded (its
        Referer is that document's URL). Requests of the previous document during
        navigate-away (pagehide/unload beacons, keepalive fetches), of other
        documents, without a Referer, or under an action/form trigger are not."""
        return (
            self.trigger.startswith("page_load:")
            and referer is not None
            and self.loading_url is not None
            and _strip_fragment(referer) == self.loading_url
        )

    def _follow(self, request, status: int, url: str):
        """Final same-origin response of a subresource redirect chain, else None."""
        for _ in range(self.MAX_HOPS):
            if status in (307, 308) and request.method not in ("GET", "HEAD"):
                return None  # would replay a body: not verified, fail closed
            if not self._may_reach(url, request, hop=True):
                self._note_refused(request, url)
                return None
            if is_never_touch(self.never_touch, url):
                self.touch_blocked.append(redact_url(url))
                return None
            if (self.dry_run or self.writes_off) and _get_link_risk(url):
                if self.dry_run:  # kept (not_sent) and judged, as a direct GET /delete-account is (#367)
                    self.dry_runs.append(("GET", url, {}, None, self.trigger))
                return None  # a redirect to GET /delete-account during a dry run: not followed
            if self.press_guard and request_risk("GET", url):
                self.press_refused.append(("GET", url, {}, None, self.trigger))
                return None  # the press of a looked-at button: a hop to /cart/delete is refused too
            if self.keep_login and is_logout_request("GET", url):
                self.logout_blocked.append(("GET", redact_url(url)))
                return None  # a redirect to /logout would end the login
            # A frame's redirect hop (#405), after the checks above so that a dry run keeps its record.
            if self._navigation(request) and not self.robots_allow(url):
                self.robots_refused.append(redact_url(url))
                return None
            hop = self.context.request.get(url, max_redirects=0)
            location = hop.headers.get("location")
            if not (300 <= hop.status < 400 and location):
                return hop
            status, url = hop.status, urljoin(url, location)
        return None

    def http(self, route) -> None:
        request = route.request
        try:
            if self.dry_run and self.dry_auth and self.click_window:
                # #459: nothing leaves the browser. A request to this site (its sister hosts too: a log-in
                # often posts to an api host) is kept; a page load of an image, style or script is not,
                # nor a fetch of a static file (Angular reads its .svg icons with an XHR).
                if (self._same(request.url) or same_site(request.url, self.start)) \
                        and _resource_type(request) not in _LOOK_LOADS \
                        and not (request.method.upper() == "GET" and _STATIC_FILE.search(urlsplit(request.url).path)) \
                        and not is_never_touch(self.never_touch, request.url):
                    body = post_text(request)
                    self.dry_runs.append((request.method.upper(), request.url, dict(request.headers), body,
                                          self.trigger))
                if self._main_navigation(request):
                    self.nav_refused.append((request.method.upper(), request.url))
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            if not self._may_reach(request.url, request):
                self._block(route, request, request.url)  # the scanner never contacts a third party
                return
            method = request.method.upper()
            if is_never_touch(self.never_touch, request.url):
                self.touch_blocked.append(redact_url(request.url))
                if self._main_navigation(request):
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            if self.blank_url and self._main_navigation(request) and _strip_fragment(request.url) == self.blank_url:
                # A same-origin page with no scripts, made here (the site is not asked): the crawler
                # puts the Web Storage back in it before the real page loads again.
                route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>webmcp-forge</title>")
                return
            if self.keep_login and is_logout_request(method, request.url):
                # Logged in: nothing that would end the session leaves the browser, in any mode.
                self.logout_blocked.append((method, redact_url(request.url)))
                if self._main_navigation(request):
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            risky_get = bool(_get_link_risk(request.url))
            navigation = self._navigation(request)
            writes = method not in _SAFE_METHODS and not self.read_post(method, request.url, request)  # #339
            if self.dry_run and (writes or risky_get or (self.click_window and navigation)):
                # Fail closed: nothing but a read leaves the browser during a dry run, and not a
                # read whose path says it changes something either (GET /delete-account).
                body = post_text(request)
                self.dry_runs.append((method, request.url, dict(request.headers), body, self.trigger))
                if self._main_navigation(request):
                    self.nav_refused.append((method, request.url))
                    route.fulfill(status=204, body="")  # cancels the navigation, no error page
                else:
                    route.abort()
                return
            if self.dry_run and self.look and self.click_window and _resource_type(request) not in _LOOK_LOADS:
                # Look before pressing: a read is refused too (a GET can book, and the real press
                # would send it again). Navigations were refused just above.
                self.look_reads.append((method, request.url))
                route.abort()
                return
            if self.press_guard and request_risk(method, request.url):
                body = post_text(request)
                self.press_refused.append((method, request.url, dict(request.headers), body, self.trigger))
                if self._main_navigation(request):
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            if self.writes_off and risky_get:  # fail closed: a GET that deletes too
                if self._main_navigation(request):
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            if navigation and not self.robots_allow(request.url):
                # A page or frame the browser opens by itself (a click, a form, a login submit, a script):
                # robots.txt is obeyed for it too, in every mode (#405). A dry run's refusals come first.
                self.robots_refused.append(redact_url(request.url))
                if self._main_navigation(request):
                    route.fulfill(status=204, body="")
                else:
                    route.abort()
                return
            # A POST the site record names as a read (#339) goes through, but not once writes are off.
            if (not self.allow_mutations or self.writes_off) and method not in _SAFE_METHODS \
                    and not self.login_window and (self.writes_off or not self.read_post(method, request.url, request)):
                referer = self._referer(request)
                # writes_off and read scope refuse page-load writes too (a page that sends a queued order at start-up).
                if self.writes_off or self.read_scope or not self._page_load_of_loading_document(referer):
                    path = urlsplit(redact_url(request.url)).path or "/"
                    if self.trigger.startswith(("action:", "form:")):
                        target = self.trigger.split(":", 1)[1]
                    else:  # e.g. an unload beacon of the previous document
                        target = redact_url(referer) if referer else "unknown document"
                    self.blocked_mutations.append((target, f"blocked {method} {path}"))
                    route.abort()
                    return
                # Allowed (read-only GraphQL-style POSTs are common), but logged.
                self.allowed_mutations.append((method, request.url, referer or ""))
            response = route.fetch(max_redirects=0)
            location = response.headers.get("location")
            if 300 <= response.status < 400 and location:
                target = urljoin(request.url, location)
                if not self._may_reach(target, request, hop=True):
                    self._block(route, request, target)
                    return
                if self._main_navigation(request):
                    self.nav_redirect = target
                    # 204 cancels the navigation without an error page that
                    # would race the crawler's own navigation to `target`.
                    route.fulfill(status=204, body="")
                    return
                final = self._follow(request, response.status, target)
                if final is None:
                    route.abort()
                    return
                response = final
            if (self.dry_run or self.writes_off or self.press_guard) and _is_html_document(request, response):
                # A page the click went to may start after the page cleared sessionStorage, so its
                # blocker would start off: turn it on from the document itself, before its scripts.
                # (The guarded press of a looked-at button too: it has the blocker on as well.)
                headers = {k: v for k, v in response.headers.items()
                           if k.lower() not in ("content-encoding", "content-length")}  # the body is decoded and longer
                route.fulfill(response=response, headers=headers, body=_arm_document(response.body()))
                return
            route.fulfill(response=response)
        except PlaywrightError:
            try:
                route.abort()
            except PlaywrightError:
                pass

    def websocket(self, ws) -> None:
        parts = urlsplit(ws.url)
        # Messages a page sends cannot be checked, so without allow_mutations a
        # socket is never connected (a "safe" control could send a write).
        if parts.netloc.lower() == self.origin[1] and self.allow_mutations and not (self.dry_run or self.writes_off) \
                and not is_never_touch(self.never_touch, ws.url):
            ws.connect_to_server()
            self.open_sockets.add(ws)  # emptied when the crawler loads a page (a document's sockets die with it)
        # Otherwise the handler does nothing: a WebSocket route that never calls connect_to_server()
        # stays mocked by Playwright, so nothing reaches the server (a third party included). It is
        # not closed: ws.close() called from this handler can block the crawl forever (a safe-mode
        # scan of the golden site hung here, 2026-10-17).


def _dismiss(dialog) -> None:
    try:
        dialog.dismiss()  # confirm()/beforeunload: always the cautious answer
    except PlaywrightError:
        pass


def _close_popup(popup, guard: "_OriginGuard | None" = None) -> None:
    # Any page other than the crawler's own is a popup/new tab opened by a
    # click: closed unexplored. During a dry run its beacon/keepalive blocker is
    # turned on first (a noopener popup has its own sessionStorage, so it would
    # not know), then it is closed without running its beforeunload handlers.
    if guard is not None and (guard.dry_run or guard.press_guard):
        try:
            popup.evaluate(_SET_DRY_FLAG_JS, True)
        except PlaywrightError:
            pass
    try:
        popup.close()
    except PlaywrightError:
        pass
