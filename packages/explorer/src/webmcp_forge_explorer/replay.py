"""Replays each safe `dom_simulation` tool of a draft through the real loader before it is proposed.

Example: the draft proposes `add_to_cart` (clicks `button[name="add"]`, which matches 9 buttons on
the laptop layout). `replay_draft(draft, "http://localhost:8090", browser)` opens a fresh desktop
tab, loads the real `webmcp-forge-loader.js` with a stub `document.modelContext`, calls the tool once and
gets the loader's own answer: "selector matches 9 elements". Every outcome becomes one line in
`review_notes` (a tool is never removed, its evidence stays):

    <name>: replay passed on <page>
    <name>: replay failed on <page>: <the loader's message> - fix or remove
    <name>: not verified on <page>: <why the replay could not judge it>
    <name>: not replayed, check by hand (it is consequential)
    <name>: not replayed fully on <page>: it tried to send <METHOD path>; check by hand

<page> is the path the replay opened (#620), so a too-wide `available_on` shows which page failed.

Before that, every tool (a consequential one too) gets a preflight line: the loader looks at the
steps (`__webmcpForgeLoader.preflight`) and clicks, fills and sends nothing.

Safety: a consequential tool (or one that asks for approval) is never replayed. A safe-looking tool
runs in a tab where a Playwright route ABORTS every request that is not a plain GET, every GET whose
path or query has a risk word (`webmcp_forge_schema.get_verbs`: delete, cancel, log out ...), every GET the
site map records as a write (a request with role "write", a form with a risk other than safe: a
Shopify `GET /cart/add`), every WebSocket and every page load on another host; service workers are
off. Chrome sends every allowed request itself, with its own cookie, SameSite and `credentials`
rules (#392). Playwright's route never sees a redirect hop (#391), so a DevTools (CDP) `Fetch` guard on
the browser judges each hop by the same rules and fails a refused one: nothing was sent, and the
tool is not judged.
"""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, unquote_plus, urlencode, urljoin, urlsplit

from jsonschema import validate
from webmcp_forge_schema.get_verbs import get_verb_risk
from webmcp_forge_schema.permission import PATH_AS_SENT, is_never_touch, is_read_post
from webmcp_forge_schema.rescan import site_map_sha256
from webmcp_forge_schema.sites import split_target
from webmcp_forge_schema.units import site_host
from webmcp_forge_schema.templating import path_template
from webmcp_forge_drafter.validate.api import recorded_requests

from .identity import make_identity
from .recorder import analytics_host
from .redact import CARD, TYPED

LOADER_JS = Path(__file__).resolve().parents[4] / "loader" / "webmcp-forge-loader.js"
VIEWPORT = {"width": 1366, "height": 768}   # a laptop; the loader's tools are written for it
SITE_ID = "replay"
BASE = "/__webmcp-forge/"

# Like Chrome: registerTool keeps the tool where the replay can call it.
STUB = "window.__tools = {}; document.modelContext = { registerTool(t) { window.__tools[t.name] = t; } };"
LOAD = """() => new Promise((ok, fail) => {
  const s = document.createElement("script");
  s.src = "%sloader/webmcp-forge-loader.js"; s.dataset.siteId = "%s";
  s.onload = ok; s.onerror = () => fail(new Error("the loader did not load (blocked by the page?)"));
  document.head.append(s);
})""" % (BASE, SITE_ID)
CALL = """async ([name, input]) => {
  const out = await window.__tools[name].execute(input);
  return JSON.parse(out.content[0].text);
}"""
# How the loader's answer begins when the network or the loader itself failed, not the tool (#579): not verified
NOT_THE_TOOL = ("the request did not reach the site", "the loader could not run ")
# The loader's own planning, no click, fill or request (#213)
PREFLIGHT = "([name, input]) => window.__webmcpForgeLoader.preflight(name, input)"
PLACEHOLDER = re.compile(r"\{\{[^}]*\}\}|\{[^}]*\}")
# After a call: wait until no request has reached the route for QUIET_S, at most CAP_S (#389). The
# loader returns right after a click, and the page's request reaches the route a moment later.
QUIET_S, CAP_S = 0.5, 3.0


def _readings(text: str) -> list[str]:
    """The text as written and each step of undoing its percent-encoding, up to 3 times: /api/%2564elete
    is also read as /api/delete. The raw text stays in the list, because a decode can also lose a word
    (/api/%cancel: %ca is not UTF-8, so the decoded text no longer says cancel)."""
    out = [text]
    for _ in range(3):
        plain = unquote_plus(text)
        if plain == text:
            break
        out.append(plain)
        text = plain
    return out


# #619: a site can check the ID's check digit, so these fields get the explorer's fake identity, not "xxxxxx"
_FAKE = make_identity("replay")
# Read on whole words of the key and of the description: "id number" only at the start, so order_id_number is not one
_ID_FIELD = re.compile(r"^id ?(number|no)\b|\b(identity (number|no|card)|national id|israeli id|teudat)\b"
                       r"|\b(תעודת זהות|מספר זהות|ת[.\"״']?ז)\b")
_PHONE_FIELD = re.compile(r"\b(phone|telephone|cellphone|mobile|tel|טלפון|נייד|פלאפון|סלולרי)\b")


def _words(text: str) -> str:
    """phoneNumber, phone_number, phone-number, nationalIDNumber and phone2 read as separate words: "phone number"."""
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])([A-Z])|([A-Za-z])(\d)", lambda m: " ".join(g for g in m.groups() if g), text)
    return text.replace("_", " ").replace("-", " ").lower()


def _identity_sample(key: str, p: dict) -> str | None:
    """The fake ID number or phone for a field that asks for one (by its key or description), when it fits the length limits."""
    texts = (_words(key), _words(p.get("description") or ""))
    value = (_FAKE["id_number"] if any(_ID_FIELD.search(t) for t in texts)
             else _FAKE["phone"] if any(_PHONE_FIELD.search(t) for t in texts) else None)
    return value if value and p.get("minLength", 0) <= len(value) <= p.get("maxLength", len(value)) else None


def sample_input(schema: dict) -> dict | None:
    """A value for every required field that satisfies the schema, or None when one cannot be built
    (a pattern, an object, an array of free text ...): then the tool is "not verified"."""
    props = schema.get("properties") or {}
    out = {}
    for key in schema.get("required") or []:
        p = props.get(key) or {}
        t = p.get("type")
        if p.get("enum"):
            out[key] = p["enum"][0]
        elif t in ("integer", "number") and "exclusiveMinimum" not in p and "exclusiveMaximum" not in p:
            out[key] = min(max(1, p.get("minimum", 1)), p.get("maximum", 10**9))
        elif t == "boolean":
            out[key] = False
        elif t == "string" and "pattern" not in p:
            text = {"email": "sample@example.com", "date": "2026-01-01",
                    "date-time": "2026-01-01T00:00:00Z"}.get(p.get("format")) or _identity_sample(key, p) or "x" * max(6, p.get("minLength", 0))
            out[key] = text[:p["maxLength"]] if "maxLength" in p else text
        elif t == "array" and (p.get("items") or {}).get("enum"):
            out[key] = [p["items"]["enum"][0]]
        else:
            return None
    try:
        validate(out, schema)
    except Exception:   # not valid, or the schema itself is broken: no sample
        return None
    return out


def concrete_route(tool: dict, pages: tuple[str, ...]) -> str | None:
    """A path to open the tool on: a route without {placeholders}, else a page of the site map that
    fits one (`/product/{id}` fits `/product/12`), else None."""
    routes = tool.get("available_on") or ["/"]
    for r in routes:
        if "{" not in r:
            return r
    for r in routes:
        rx = re.compile("^" + "[^/]+".join(re.escape(x) for x in PLACEHOLDER.split(r)) + "/?$")
        for url in pages:
            u = urlsplit(url)
            if rx.match(u.path):
                return u.path + (f"?{u.query}" if u.query else "")
    return None


def written_gets(site_map: dict | None) -> set[tuple[str, str]]:
    """(METHOD, path template) of what the site map records as changing something: a request with role
    "write", or a form with a risk other than "safe". Only the GET ones matter to the route (other
    methods are aborted anyway), e.g. ("GET", "/cart/add")."""
    out = set()
    pages = {p["id"]: p["url"] for p in (site_map or {}).get("pages", [])}
    for r in (site_map or {}).get("requests", []):
        if r.get("role") == "write":
            out.add((str(r["method"]).upper(), r["path_template"]))
    for f in (site_map or {}).get("forms", []):
        if f.get("risk") not in (None, "safe") and f.get("action") is not None:
            out.add((str(f.get("method") or "GET").upper(), path_template(urljoin(pages.get(f.get("page_id"), ""), f["action"]))))
    return out


def page_noise(site_map: dict | None) -> frozenset[tuple[str, str, str]]:
    """(METHOD, host, path template) of what a page sends by itself (#543): a request the site map records only from page
    loads (the chat bot's history POST on every Springfield page, the map's GetViewportInfo), never from a step, a form or
    a click, and never as a write. A step's record that the explorer's recorder marked `passive_ping` (#551) does not
    count against it. Like a beacon (#464): still refused, but not the tool's. Never a GET or HEAD: one is
    refused only for a risk word, a never_touch path or a known write, and that stays the tool's."""
    loads, other = set(), set()
    for r in (site_map or {}).get("requests", []):
        if str(r["method"]).upper() in ("GET", "HEAD"):
            continue
        key = (str(r["method"]).upper(), urlsplit(r.get("url") or "").netloc.lower(), r.get("path_template") or "")
        page_load = str(r.get("triggered_by") or "").startswith("page_load:") and r.get("role") != "write"
        if r.get("passive_ping") is True and str(r.get("triggered_by") or "").startswith("step:"):
            continue  # #551: the recorder proved it the page's own before the step (a click that opened a new page)
        (loads if page_load else other).add(key)
    return frozenset(loads - other)


def page_ping(url: str) -> bool:
    """A request to an analytics host (the scanner's telemetry lists, as the explorer's recorder reads them, #313):
    the page's own ping (the Dynatrace beacon `*.bf.dynatrace.com/bf`), not a write of the tool (#464). Still refused."""
    return analytics_host(url)


def _body(req) -> str | None:
    """A request's body as text. Playwright's `post_data` fails on a body that is not UTF-8 (#527): then the raw bytes,
    decoded with `errors="replace"`, so the risk words in it still count."""
    try:
        return req.post_data
    except Exception:
        return (req.post_data_buffer or b"").decode("utf-8", errors="replace")


def replay_manifest(manifest: dict, tool: dict, base: str) -> dict:
    """The one-tool manifest a replay serves: on the replay's own site id and origin, and never in preview (#319: a
    draft that carries "preview": true, a hand edit, would give the replay no tools)."""
    return {**{k: v for k, v in manifest.items() if k != "preview"}, "schema_version": manifest.get("schema_version", "2"),
            "site_id": SITE_ID, "origins": [base], "tools": [tool]}


def replay_tool(browser, site_url: str, tool: dict, manifest: dict, pages: tuple[str, ...] = (),
                writes: set[tuple[str, str]] = frozenset(), preflight: bool = False,
                args: dict | None = None, answer: dict | None = None,
                never_touch: tuple[str, ...] = (), read_posts: tuple[str, ...] = (),
                pings: list | None = None, settle_ms: int = 0, noise: frozenset = frozenset()) -> tuple[str, str]:
    """Call `tool` once through the loader on a fresh tab, `settle_ms` after the loader registered it (#529: a slow
    page draws meanwhile; what it sends then is the page load's, not the tool's). Returns (status, text): "passed",
    "failed" (the loader's message), "unverified" (the replay could not judge it, why) or
    "blocked" (the tool tried to send "METHOD path"; the request was aborted).
    With `preflight` the loader only looks (no click, fill or request) and "passed" carries a
    note about how many steps could be looked at. `args`: the input (default: sample_input);
    `answer` gets the loader's result (an api_call's `ok`, `status` and `data`). `never_touch`: the permission
    file's paths (#483); a request or a redirect hop to one of them is aborted like a write. `read_posts` (#484): a
    POST the file lists as a read goes (not as a page load; never_touch is checked first), like in webmcp-forge-try.
    `pings` (#464) gets the refused requests to an analytics host ("POST host/path"): they are still aborted, but
    they are the page's, so they do not make the tool "blocked". Only those sent while the tool ran: the page load's
    traffic is not the tool's either. `noise` (#543, `page_noise`): the requests the scan saw only on page loads count
    as the page's own in the same way."""
    pings = pings if pings is not None else []
    seen_pings: list[str] = []
    noisy: set = set()   # the requests refused as the page's own (#543): their end never moves the quiet timer
    parts = urlsplit(site_url)
    base = f"{parts.scheme}://{parts.netloc}"
    one = replay_manifest(manifest, tool, base)
    route = concrete_route(tool, pages)
    if route is None:
        return "unverified", "no concrete page for its route"
    args = sample_input(tool["input_schema"]) if args is None else args
    if args is None:
        return "unverified", "no sample input"
    blocked: list[str] = []
    opening = True   # true until the page is open and the loader is in: then only the tool sends
    last = time.monotonic()   # when the last request reached the route or the guard, or got its answer
    tracked: set = set()      # the tool's requests and their redirect hops (#391)
    pending: set = set()      # the ones of them still without an answer
    hop_from: dict[str, str] = {}   # a paused request's id -> its URL, to name where a hop came from
    first_load = True         # only the very first page load is exempt from the site map's write rule
    lost_scripts: list[str] = []   # scripts of the page stopped at a redirect while it loaded

    def refused(method: str, url: str, top: bool, own_load: bool, body: str | None = None, preflight: bool = False,
                ctype: str | None = None) -> str | None:
        """"METHOD path" when the request may not leave the browser, else None. `body`: a POST's body (its risk words
        count too); `preflight`: an OPTIONS the browser sends before a CORS request (Access-Control-Request-Method);
        `ctype`: its Content-Type, for a read_posts entry that names a body field (#712; a redirect hop gives none)."""
        u = urlsplit(url)
        leaves = top and u.netloc != parts.netloc
        blocked_text = f"{method} {u.netloc if leaves else ''}{u.path}"
        # the owner's "never go there", on any host, like the other guards (#483): first, whatever the method
        if is_never_touch(never_touch, url):
            return blocked_text
        # shortcut: a read is judged by its path and query words only, not by what the site does with it
        if risky(url, body):
            return blocked_text
        if method == "OPTIONS" and preflight:   # a CORS preflight (a JSON POST to a sister host) changes nothing
            return None
        if not top and is_read_post(read_posts, method, url, site_url, body if ctype else None, ctype):
            return None   # the owner's "this POST only reads" (#484), after never_touch and the risk words
        if (method != "GET" or leaves or (not own_load and ("GET", path_template(url)) in writes)):
            return blocked_text
        return None

    def handle(r):
        nonlocal last, first_load
        before = last
        last = time.monotonic()
        req = r.request
        u = urlsplit(req.url)
        if req.url.startswith(f"{base}{BASE}"):
            if req.url.endswith("webmcp-forge-loader.js"):
                # charset: the loader's Hebrew risk words and its "…" must not be read as windows-1252 (#688)
                return r.fulfill(body=LOADER_JS.read_text(encoding="utf-8"), content_type="text/javascript; charset=utf-8")
            return r.fulfill(body=json.dumps(one), content_type="application/json")
        top = req.resource_type == "document" and req.frame.parent_frame is None
        # The replay opens the tool's page itself (`page.goto`, #281): that load is not the tool's
        # request, so the site map's "this form writes GET <path>" guess must not abort it (a filter
        # form that sends to its own collection page). Risk words in the path, other methods and
        # other hosts still abort it. After the page is open every request is judged as always.
        # Only once: a redirect Chrome reads back to this path (/a/%2e%2e/shop) is judged in full (#391).
        own_load = first_load and top and opening and u.path.rstrip("/") == urlsplit(route).path.rstrip("/")
        first_load = first_load and not top
        preflight = req.method == "OPTIONS" and any(k.lower() == "access-control-request-method" for k in req.headers)
        body = _body(req) if req.method == "POST" else None
        if text := refused(req.method, req.url, top, own_load, body, preflight, req.headers.get("content-type")):
            # the page's analytics beacon (#464): refused, but not the tool's. Never the tool's own page load (a click
            # through an ad-tracker link), never a never_touch path; it does not keep the page from being quiet either
            if is_ping(req.method, req.url, req.resource_type == "document", body):
                seen_pings.append(f"{req.method} {u.netloc}{u.path}")
                noisy.add(req)
                last = before
                return r.abort()
            blocked.append(text)
            if opening and req.resource_type == "script":   # the page may lack the button's script (a never_touch CDN path)
                lost_scripts.append(text)
            return r.abort()
        if not opening:   # a long request of the page load (a long-poll) is not the tool's
            tracked.add(req)
            pending.add(req)
        try:
            r.continue_()   # Chrome sends it: its own cookie, SameSite and credentials rules (#392)
        except Exception:   # the page closed
            pending.discard(req)

    def risky(url: str, body: str | None) -> bool:
        """Risk words in the path, the query or a POST's body (`get_verb_risk`)."""
        u = urlsplit(url)
        return any(get_verb_risk(x) for x in _readings(u.path + " " + u.query + " " + (body or "")[:5000]))

    def own(method: str, url: str, body: str | None = None) -> bool:
        """The page's own request: an analytics host (#464), or one the scan saw only on page loads (#543) with no risk
        word in it (a `do=delete` body to the chat bot's path stays the tool's, Codex review)."""
        return page_ping(url) or ((method.upper(), urlsplit(url).netloc.lower(), path_template(url)) in noise
                                  and not risky(url, body))

    def is_ping(method: str, url: str, document: bool, body: str | None = None) -> bool:
        """The page's own request (`own`): a sub-request (never a document: the tool's own page load), not on a
        never_touch path. Refused, but not the tool's, and it never moves the quiet timer."""
        return not document and own(method, url, body) and not is_never_touch(never_touch, url)

    def answered(req):
        nonlocal last
        pending.discard(req)
        # an analytics request, or a refused one of the page's own (#543), ending is not the page getting busy (#464);
        # a read_posts POST that went is the page's work, even on a page-load path (Codex review)
        if not page_ping(req.url) and req not in noisy:
            last = time.monotonic()

    def hop_seen(req):   # a redirect hop of a tracked request also waits for its answer
        if req.redirected_from in tracked:
            tracked.add(req)
            pending.add(req)

    def paused(session, ev):
        """The redirect guard (#391): a first request goes on (the route judges it), a hop is judged here."""
        nonlocal last
        before = last
        last = time.monotonic()
        rid, req = ev["requestId"], ev.get("request") or {}
        url = str(req.get("url") or "")
        hop_from[rid] = url
        came = ev.get("redirectedRequestId")
        text = None
        top = ev.get("resourceType") == "Document"   # until Chrome says which frame: a document counts as the page
        if came is not None:
            try:
                top = ev.get("resourceType") == "Document" and any(   # a page's main frame has its target's id
                    t.get("targetId") == ev.get("frameId") and t.get("type") == "page"
                    for t in session.send("Target.getTargets").get("targetInfos") or [])
                head = {str(k).lower() for k in (req.get("headers") or {})}
                text = refused(str(req.get("method") or "GET"), url, top, False, req.get("postData"),
                               str(req.get("method")) == "OPTIONS" and "access-control-request-method" in head)
            except Exception:   # not decided: not sent
                text = f"GET {urlsplit(url).path}"
        try:
            if text is None:
                return session.send("Fetch.continueRequest", {"requestId": rid})
            entry = f"{text} (a redirect from {urlsplit(hop_from.get(came, '')).path})"
            if is_ping(str(req.get("method") or "GET"), url, ev.get("resourceType") == "Document", req.get("postData")):   # a hop to the page's own (#464)
                seen_pings.append(f"{req.get('method') or 'GET'} {urlsplit(url).netloc}{urlsplit(url).path}")
                last = before
            else:
                blocked.append(entry)
                if opening and ev.get("resourceType") == "Script":   # the page may lack the button's script
                    lost_scripts.append(entry)
            session.send("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"})
        except Exception:   # the request or its page is gone
            pass

    # shortcut: the guard sees the hops of every tab in the browser; the replay runs one tool at a time
    hops = None
    try:
        try:
            hops = browser.new_browser_cdp_session()
            hops.on("Fetch.requestPaused", lambda ev: paused(hops, ev))
            hops.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        except Exception as exc:   # never replay without it
            return "unverified", f"the redirect guard could not start: {type(exc).__name__}"
        context = browser.new_context(viewport=VIEWPORT, service_workers="block")   # a worker would skip the route
        try:
            context.route("**/*", handle)
            context.route_web_socket("**/*", lambda ws: None)   # a mocked socket never reaches the site
            context.add_init_script(STUB)
            context.on("request", hop_seen)
            context.on("requestfinished", answered)
            context.on("requestfailed", answered)
            page = context.new_page()
            asked = []
            page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
            try:
                page.goto(base + route, wait_until="load")   # Chrome follows a redirect the guard lets go
                if page.evaluate("window.__webmcpForgeLoaderLoaded === true || window.__webmcpLoaderLoaded === true"):
                    return "unverified", "the page already has the loader"
                page.evaluate(LOAD)
                page.wait_for_function("(n) => n in window.__tools", arg=tool["name"], timeout=5000)
                if settle_ms:   # 0: the call comes right after the registration, as before #529
                    page.wait_for_timeout(settle_ms)
            except Exception as exc:   # the page or the harness, not the tool
                return "unverified", f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
            opening = False
            blocked.clear()   # traffic of the page load (analytics) is not the tool's
            seen_pings.clear()
            try:
                result = page.evaluate(PREFLIGHT if preflight else CALL, [tool["name"], args])
                if answer is not None and isinstance(result, dict):
                    answer.update(result)
                if not preflight:   # a preflight clicks nothing
                    last = time.monotonic()
                    cap = last + CAP_S
                    while not blocked and time.monotonic() < cap and (pending or time.monotonic() - last < QUIET_S):
                        page.wait_for_timeout(50)   # Playwright runs the route handler during this wait
            except Exception as exc:   # e.g. the page navigated away or closed under the run: nothing was proven
                return ("blocked", blocked[0]) if blocked else ("unverified", f"{type(exc).__name__}: {str(exc).splitlines()[0]}")
            if blocked:
                return "blocked", blocked[0]
            if lost_scripts:   # a pass or a failure of a page that did not load fully proves nothing
                how = "redirects" if "a redirect from" in lost_scripts[0] else "was blocked"   # a never_touch path (#483)
                return "unverified", f"a script of its page {how} ({lost_scripts[0]}); it was not loaded"
            if pending:   # an answer did not come: its redirect (if any) was not judged
                return "unverified", f"a request it sent got no answer within {CAP_S:g} s"
            if asked:
                return "unverified", "the loader asked for a yes (it saw a risk word); earlier steps may have run"
            if result.get("approval_unavailable"):   # the page was hidden: the loader opened no "Allow?" box (#33)
                return "unverified", "the loader would ask for a yes, but the page was not shown, so it opened no box"
            if result.get("ok") is False:
                if result.get("invalid"):
                    return "unverified", "the loader refused the sample input"
                error = str(result.get("error") or "the tool failed")
                # The network or the loader itself, not the tool: once a throw (not verified above), an answer since #579
                if error.startswith(NOT_THE_TOOL):
                    return "unverified", error
                return "failed", error
            if preflight:
                n, total = result["checked"], result["total"]
                return "passed", (f"all {total} steps" if n == total else
                                  f"{n} of {total} steps; the rest depend on an earlier click") + "".join(f"; {x}" for x in result["notes"])
            return "passed", ""
        finally:
            context.close()
    finally:   # every path, an error too: the guard must not outlive the replay
        if not opening:   # only what was sent while the tool ran: a page that never got that far reports none
            pings.extend(p for p in seen_pings if p not in pings)
        if hops is not None:
            try:
                hops.detach()
            except Exception:
                pass


# The check of each tool (#374): two calls or two page loads, written to the draft's `checks`.
PASSED, FAILED, NOT_CHECKED = "passed", "failed", "not checked"
_INPUT = re.compile(r"\{\{(\w+)\}\}")
_WHOLE_INPUT = re.compile(r"^\{\{(\w+)\}\}$")
_URL_SAFE = "/:@!$&'()*+,;=-._~%[]"   # what Chrome leaves as it is in a path (RFC 3986, and [ ])
REDACTED_MARKS = (TYPED, CARD, "{token}", "REDACTED", "<file>")   # what redact.py (and the scanner, a file part) writes in place of a value
SAMPLE_LIMIT = 2000   # the scanner cuts a request_body_sample here: a sample this long may be cut
FORM_TYPE = "application/x-www-form-urlencoded;charset=UTF-8"   # what the loader's form body is sent as


def _as_text(value) -> str:
    """A value as the loader (JavaScript) writes it into a URL or compares it: true, null, 2 (not 2.0)."""
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":")) if isinstance(value, (dict, list)) else str(value)


def plain_read(tool: dict, read_posts: tuple[str, ...], site_url: str) -> bool:
    """A plain GET (`plain_get`), or an api_call POST the permission file lists in `read_posts` as a POST that
    only reads (#484, `is_read_post`: the exact path, on the site or a sister host), that asks nobody and needs
    no login. A form tool on a body entry (#712) counts when its body fixes the named field (#749). The check calls it
    like a GET; the route lets that one POST go and still aborts every other write."""
    if plain_get(tool):
        return True
    request = tool["action"].get("request") or {}
    if not _asks_nobody(tool) or str(request.get("method") or "").upper() != "POST":
        return False
    origin, path = split_target(str(request.get("path") or ""))
    site = urlsplit(site_url)
    sent = quote(path.split("?", 1)[0], safe=PATH_AS_SENT)    # as the browser sends it, spelled as the list is (a Hebrew path %-encoded)
    url = (origin or f"{site.scheme}://{site.netloc}") + sent
    if "{" in path:
        return False
    if request.get("encoding") != "form" or not isinstance(request.get("body"), dict):
        return is_read_post(read_posts, "POST", url, site_url)
    # #749: a body entry (#712) reads the form body the loader sends (null left out, as formBody and buildUrl do). An
    # input is a probe longer than every entry value, so a field an input can fill never matches; the query and a
    # csrf field go in too (a server may read either as the field).
    if any(isinstance(v, (dict, list)) for v in request["body"].values()):
        return False   # the loader refuses a form body that is not flat
    probe = "0" * (max((len(v) for e in read_posts if isinstance(e, dict) for v in e["body"].values()), default=0) + 1)
    csrf = request.get("csrf") or {}
    extra = [(csrf["key"], probe)] if csrf.get("send_as") == "field" and csrf.get("key") else []
    body = [(k, _form_value(v, probe)) for k, v in request["body"].items() if v is not None] + extra
    query = parse_qsl(urlsplit(path).query, keep_blank_values=True) + [
        (k, _form_value(v, probe)) for k, v in (request.get("query") or {}).items() if v is not None and v != ""]
    return is_read_post(read_posts, "POST", url + ("?" + urlencode(query) if query else ""), site_url, urlencode(body), FORM_TYPE)


def _form_value(value, probe: str) -> str:
    """A fixed form value as the loader writes it (String(v)), or the probe for an input. A number JavaScript may
    write another way (1e-7, past 2**53) is the probe too: it never matches (#749 review)."""
    if isinstance(value, str):
        return probe if _INPUT.search(value) else value
    if isinstance(value, bool) or (isinstance(value, (int, float)) and abs(value) < 2**53 and float(value).is_integer()):
        return _as_text(value)
    return probe


def _asks_nobody(tool: dict) -> bool:
    """An api_call that needs no login pass and that neither the manifest nor the visitor must approve."""
    action = tool["action"]
    return (action["type"] == "api_call" and not (action.get("request") or {}).get("auth")
            and not tool.get("consequential") and not tool.get("requires_end_user_approval"))


def _body_fits(template, sent, put) -> bool:
    """Read a recorded JSON body back against the tool's body template: a whole "{{input}}" value is that input,
    a fixed value must be the same, an input inside a longer string cannot be read back (#484)."""
    if isinstance(template, str):
        whole = _WHOLE_INPUT.match(template)
        if whole:
            put(whole.group(1), sent)
            return True
        return not _INPUT.search(template) and template == sent
    if isinstance(template, dict):
        return isinstance(sent, dict) and all(key in sent and _body_fits(value, sent[key], put)
                                              for key, value in template.items())
    if isinstance(template, list):
        return isinstance(sent, list) and len(sent) == len(template) and all(map(lambda a, b: _body_fits(a, b, put), template, sent))
    return template == sent


def plain_get(tool: dict) -> bool:
    """An api_call GET that asks nobody: the check may call it (the route still aborts any write)."""
    return _asks_nobody(tool) and str((tool["action"].get("request") or {}).get("method") or "").upper() == "GET"


def _typed(value: str, schema: dict):
    kind = schema.get("type")
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "boolean":
        return {"true": True, "false": False}[value.lower()]
    if kind in ("string", None):
        return value
    raise ValueError(f"cannot read a {kind} from a URL")


def scan_inputs(tool: dict, site_map: dict | None, site_url: str) -> list[dict]:
    """The inputs the scan's own GETs to this endpoint sent, each set once: `/api/events/{{id}}` with
    `{"city": "{{city}}"}` and a recorded `/api/events/7?city=haifa` give {"id": 7, "city": "haifa"}
    (typed and checked by the input schema). A request whose fixed query value differs is another call;
    a request the scan did not see come back (not sent, blocked, status 0) or a value the recorder
    redacted (<typed>, {token}, REDACTED ...) is no input; an input used twice must have one value in
    each place the loader fills it. Only the requests the validator counts for this very call are read
    (#662, `recorded_requests`): `/api/shows/find` is another endpoint, not the id "find" of `/api/shows/{{id}}`."""
    request = tool["action"]["request"]
    method = str(request.get("method") or "GET").upper()   # GET, or a read_posts POST (#484)
    origin, path = split_target(request["path"])
    if not origin:
        site = urlsplit(site_url)
        origin = f"{site.scheme}://{site.netloc}"
    pieces = _INPUT.split(path)   # text, input name, text, ...
    names = pieces[1::2]
    uses = names + [w.group(1) for v in (request.get("query") or {}).values()
                    if isinstance(v, str) and (w := _WHOLE_INPUT.match(v))] + (
        _INPUT.findall(json.dumps(request.get("body"))) if method == "POST" else [])   # a body use counts too (#484)
    # The text as the browser sends it (a Hebrew segment is percent-encoded); one group per input, by position.
    route = re.compile("".join(re.escape(quote(x, safe=_URL_SAFE)) if i % 2 == 0 else "([^/]+)"
                               for i, x in enumerate(pieces)))
    props = tool["input_schema"].get("properties") or {}
    out, seen = [], set()
    site_host_ = site_host(site_url)   # the replay's own site; the recorded URLs must be its answers
    for r in recorded_requests(request, site_map, site=site_host_, exact_call=True) if site_map else []:   # #662
        u = urlsplit(r.get("url") or "")
        if (str(r.get("method") or "").upper() != method or f"{u.scheme}://{u.netloc}" != origin
                or r.get("not_sent") or r.get("status") == 0 or r.get("role") == "blocked"):
            continue
        m = route.fullmatch(u.path)
        if not m:
            continue
        values: dict = {}
        fits = True

        def put(name: str, value) -> None:
            nonlocal fits
            # one input in the query ("2") and in a JSON body (2) is one value: compared as the text it is sent as
            if (name in values and _as_text(values[name]) != _as_text(value)) or (
                    isinstance(value, str) and any(mark in value for mark in REDACTED_MARKS)):
                fits = False   # two values for one input, or a value the scan never kept
            values[name] = value

        for name, value in zip(names, m.groups()):
            put(name, unquote(value))
        sent = dict(parse_qsl(u.query, keep_blank_values=True))
        for key, value in (request.get("query") or {}).items():
            if value is None or value == "":
                continue       # the loader leaves it out of the address (buildUrl)
            whole = _WHOLE_INPUT.match(value) if isinstance(value, str) else None
            if whole:
                if key in sent:
                    put(whole.group(1), sent[key])
                elif uses.count(whole.group(1)) > 1:
                    fits = False   # the loader fills this key from the other place too: a call the scan never sent
            elif isinstance(value, str) and _INPUT.search(value):
                fits = False   # an input that is only part of a query value is not read back
            elif sent.get(key) != _as_text(value):
                fits = False
        if method == "POST" and request.get("encoding") == "form" and "body" in request:   # a form body (#749), as the scanner keeps it: k=v&...
            sample = r.get("request_body_sample") or ""
            pairs = parse_qsl(sample, keep_blank_values=True)
            template = request.get("body")
            if (len(sample) >= SAMPLE_LIMIT or len({k for k, _ in pairs}) != len(pairs) or not isinstance(template, dict)
                    or not _body_fits({k: v if isinstance(v, str) else _as_text(v) for k, v in template.items() if v is not None},
                                     dict(pairs), put)):   # the loader leaves a null field out
                continue       # cut by the scanner, a field twice, or another call
        elif method == "POST" and "body" in request:   # a read_posts POST (#484): its JSON body too (null is a body)
            try:
                body = json.loads(r.get("request_body_sample") or "")
            except ValueError:
                continue       # not JSON (a form body is not read), or cut at 2000 characters: no input
            if not _body_fits(request["body"], body, put):
                continue
        elif method == "POST" and r.get("request_body_sample"):
            continue           # the tool sends no body: a recorded call with one is another call
        if not fits:
            continue
        try:
            args = {k: _typed(v, props.get(k) or {}) if isinstance(v, str) else v for k, v in values.items()}
            validate(args, tool["input_schema"])
        except Exception:   # not this tool's input (a word for a number, a missing required input)
            continue
        key = json.dumps(args, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(args)
    return out


def _text(args: dict) -> str:
    return json.dumps(args, ensure_ascii=False, sort_keys=True)


def _sent(status: str, text: str) -> str:
    return text if status == "unverified" else f"it tried to send {text}"


def api_check(browser, site_url: str, tool: dict, manifest: dict, pages: tuple[str, ...], writes: set,
              site_map: dict | None, never_touch: tuple[str, ...] = (), read_posts: tuple[str, ...] = (),
              pings: list | None = None, settle_ms: int = 0, noise: frozenset = frozenset()) -> dict:
    """Two calls with two different inputs from the scan: each answers 200 with data, not a web page (#688), and
    the answers differ (the input reached the site). A tool with no inputs is called once and must answer 200."""
    if not tool["input_schema"].get("properties"):
        inputs = [{}]
    else:
        inputs = scan_inputs(tool, site_map, site_url)[:2]
        if len(inputs) < 2:
            sent = "no input" if not inputs else "only one input"
            return {"status": NOT_CHECKED, "reason": f"the scan sent {sent} to it; two different inputs are needed"}
    answers = []
    for args in inputs:
        answer: dict = {}
        status, text = replay_tool(browser, site_url, tool, manifest, pages, writes, args=args, answer=answer,
                                   never_touch=never_touch, read_posts=read_posts, pings=pings, settle_ms=settle_ms,
                                   noise=noise)
        if status == "failed" or (status == "passed" and answer.get("status") != 200):
            got = f"answered {answer['status']}" if "status" in answer else text
            return {"status": FAILED, "reason": f"the call with {_text(args)} {got}"}
        if status != "passed":
            return {"status": NOT_CHECKED, "reason": _sent(status, text)}
        if answer.get("web_page"):   # #688: a web page where data was expected (#581): a login page, or a path the site lost
            sent = f", after a redirect to {answer['redirected_to']}" if answer.get("redirected_to") else ""
            return {"status": FAILED, "reason": f"the call with {_text(args)} answered with a web page, not data{sent}"}
        answers.append(json.dumps(answer.get("data"), sort_keys=True))
    if len(answers) == 1:
        return {"status": PASSED, "reason": "one call (it has no inputs) answered 200"}
    if answers[0] == answers[1]:
        return {"status": FAILED, "reason": f"the calls with {_text(inputs[0])} and {_text(inputs[1])} got the same "
                                            "answer, so the input may not reach the site"}
    return {"status": PASSED, "reason": f"two calls with inputs from the scan ({_text(inputs[0])}, {_text(inputs[1])}) "
                                        "got two different 200 answers"}


def dom_check(first: tuple[str, str], second: tuple[str, str] | None, route: str | None = None) -> dict:
    """Two replays, each on a new page load: a selector that differs between loads fails the second (#364).
    `route`: the page both replays opened; the reason starts with it (#620: "on /show/history: page load 1: ...")."""
    check = _dom_check(first, second)
    if route:
        check["reason"] = f"on {route}: {check['reason']}"
    return check


def _dom_check(first: tuple[str, str], second: tuple[str, str] | None) -> dict:
    status, text = first
    if status == "failed":
        return {"status": FAILED, "reason": f"page load 1: {text}"}
    if status != "passed" or second is None:
        return {"status": NOT_CHECKED, "reason": _sent(status, text)}
    status, text = second
    if status == "passed":
        return {"status": PASSED, "reason": "passed on two new page loads"}
    if status == "failed":
        return {"status": FAILED, "reason": "passed on page load 1, failed on page load 2 (does a selector change "
                                            f"between loads?): {text}"}
    return {"status": NOT_CHECKED, "reason": f"page load 2: {_sent(status, text)}"}


def _not_run_reason(tool: dict) -> str:
    action = tool["action"]
    if tool.get("consequential") or tool.get("requires_end_user_approval"):
        return "it is consequential, so the check never runs it"
    if action["type"] == "api_call" and action["request"].get("auth"):
        return "it sends the visitor's login pass, and the check has no login"
    if action["type"] == "api_call":
        method = str(action["request"].get("method") or "").upper()
        tip = (" (a POST that only reads can be listed in the permission file's read_posts, by its exact path,"
               " with no placeholder in it)") if method == "POST" else ""
        return f"it sends a {action['request'].get('method')}, so the check never runs it{tip}"
    if action["type"] == "declarative_form":
        return "a form tool sends its form, so the check never runs it"
    return f"the check does not run a {action['type']}"


def _fixed_start(path: str) -> str:
    """The part of a route or request path no input can change: without its ?query and #hash, cut before the
    first {placeholder} (`/personal-area/{id}` -> `/personal-area/`, `/{lang}/events` -> `/`)."""
    path = path.split("#", 1)[0].split("?", 1)[0] or "/"
    return path.split("{", 1)[0] or "/"


def never_touch_reason(tool: dict, never_touch: tuple[str, ...]) -> str | None:
    """Why the replay must not run `tool` at all (#483), or None: the fixed start of one of its pages
    (`available_on`, or `/` without it) or of its own request path (on a sister host too, by its path) is
    under a `never_touch` path. Only "under": `/{lang}/events` is not kept out because an input could make it
    /personal-area; the page and the requests the replay really opens are judged by the route guard."""
    if not never_touch:
        return None
    for route in tool.get("available_on") or ["/"]:
        if isinstance(route, str) and is_never_touch(never_touch, "http://site" + _fixed_start(route)):
            return f"it is on a never_touch path ({route})"
    action = tool.get("action") or {}
    if action.get("type") == "api_call":
        _, path = split_target(str((action.get("request") or {}).get("path") or ""))
        if path and is_never_touch(never_touch, "http://site" + _fixed_start(path)):
            return f"it sends to a never_touch path ({path})"
    return None


# The starts of the notes replay_draft writes after a tool's name (#486: a new replay replaces them).
_REPLAY_NOTES = (": preflight ", ": replay ", ": not verified: ", ": not verified on ", ": not replayed", ": the page also sent ")


def drop_replay_notes(notes: list[str], names: set[str]) -> list[str]:
    """`notes` without the replay notes of the tools in `names` (an earlier round's results)."""
    return [n for n in notes if not any(n.startswith(name + tail) for name in names for tail in _REPLAY_NOTES)]


def _note_pings(notes: list, name: str, pings: list[str]) -> None:
    """One line for the page's own requests (#464, #543): refused, and not counted as the tool's write."""
    if pings:
        shown = ", ".join(pings[:3]) + (f" and {len(pings) - 3} more" if len(pings) > 3 else "")
        notes.append(f"{name}: the page also sent {shown} (an analytics host, or a request the scan saw only on page "
                     "loads); refused, not the tool's")


def replay_draft(draft: dict, site_url: str, browser, site_map: dict | None = None,
                 never_touch: tuple[str, ...] = (), read_posts: tuple[str, ...] = (), settle_ms: int = 0) -> dict:
    """A copy of the draft with one review note per `dom_simulation` tool, and a `checks` entry for every
    tool (#374): passed, failed or not checked, with the reason. The site map (optional) gives real pages
    for routes with {placeholders}, the GETs that write, and the inputs the scan sent to an API.
    `never_touch` (the permission file's paths, #483): a tool whose page is on one is never opened, and no
    request or redirect hop of the replay may reach one. `read_posts` (#484): a POST the file lists as a read
    is checked like a plain GET (`plain_read`). `settle_ms` (#529): every page the replay opens waits that long
    before the call (`replay_tool`)."""
    pages = tuple(p["url"] for p in (site_map or {}).get("pages", []))
    writes = written_gets(site_map)
    noise = page_noise(site_map)
    out = copy.deepcopy(draft)
    # Every tool is replayed again: an earlier replay's notes would contradict this one (#486)
    notes = out["review_notes"] = drop_replay_notes(out.get("review_notes", []),
                                                    {t["name"] for t in out["manifest"]["tools"]})
    checks = {}
    for tool in out["manifest"]["tools"]:
        name = tool["name"]
        if why := never_touch_reason(tool, never_touch):
            checks[name] = {"status": NOT_CHECKED, "reason": why}
            notes.append(f"{name}: not replayed: {why}")
            continue
        pings: list[str] = []   # the page's own analytics beacons while this tool ran (#464)
        if plain_read(tool, read_posts, site_url):
            checks[name] = api_check(browser, site_url, tool, out["manifest"], pages, writes, site_map, never_touch, read_posts,
                                     pings, settle_ms, noise)
            _note_pings(notes, name, pings)
            continue
        if tool["action"]["type"] != "dom_simulation":
            checks[name] = {"status": NOT_CHECKED, "reason": _not_run_reason(tool)}
            continue
        route = concrete_route(tool, pages)   # the page every replay below opens (#620: the notes name it)
        on = f" on {route}" if route else ""
        # Side-effect free, so also for consequential tools
        status, text = replay_tool(browser, site_url, tool, out["manifest"], pages, writes, preflight=True,
                                   never_touch=never_touch, settle_ms=settle_ms, noise=noise)   # the preflight clicks nothing: its pings are the page's timers
        consequential = tool.get("consequential") or tool.get("requires_end_user_approval")
        notes.append({"passed": f"{name}: preflight passed{on} ({text})",
                      "failed": f"{name}: preflight failed{on}: {text} - fix or remove",
                      "unverified": f"{name}: preflight not verified{on}: {text}",
                      "blocked": f"{name}: preflight{on} tried to send {text}; check by hand"}[status])
        if consequential:
            notes.append(f"{name}: not replayed, check by hand (it is consequential)")
            checks[name] = {"status": NOT_CHECKED, "reason": _not_run_reason(tool)}
            continue
        first = replay_tool(browser, site_url, tool, out["manifest"], pages, writes, never_touch=never_touch, pings=pings,
                             settle_ms=settle_ms, noise=noise)
        status, text = first
        notes.append({"passed": f"{name}: replay passed{on}",
                      "failed": f"{name}: replay failed{on}: {text} - fix or remove",
                      "unverified": f"{name}: not verified{on}: {text}",
                      "blocked": f"{name}: not replayed fully{on}: it tried to send {text}; check by hand"}[status])
        second = (replay_tool(browser, site_url, tool, out["manifest"], pages, writes, never_touch=never_touch, pings=pings,
                             settle_ms=settle_ms, noise=noise)
                  if status == "passed" else None)
        checks[name] = dom_check(first, second, route)
        _note_pings(notes, name, pings)
    out["checks"] = checks
    out["checks_manifest_sha256"] = site_map_sha256(out["manifest"])   # #485: publish calls the checks old after an edit
    return out
