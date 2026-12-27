"""The recorder: writes down every step (click, fill, select, check) and every API request in our
Chrome, and which step caused which request. It works on pages that another program (DevTools
MCP) opened and drives.

Example:
    rec = Recorder(cdp_url, guard, Path("out/x/explorer-log.jsonl"), identity=make_identity("t1"))
    rec.start()
    rec.mark_flow_start("order_tickets")
    ...the agent selects 2 and clicks send through DevTools MCP...
    flow = rec.mark_flow_end()
    print(flow.summary_text())
    #   s1 select form select.ticket-quantity "2" -> GET /api/price (read)
    #   s2 click button.send "Send" -> POST /api/order (write)
    #   background: GET /api/status
    rec.stop()

Playwright runs on the recorder's own thread (the caller's thread holds async MCP code). Its sync
callbacks only fire while that thread is inside a Playwright call, so the thread loop waits with
page.wait_for_timeout, never time.sleep alone. Public methods send a command to that thread.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import weakref
from collections import Counter
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from webmcp_forge_scanner.capture import NetworkRecorder
from webmcp_forge_scanner.crawler import frame_policy
from webmcp_forge_scanner.extract import IdAllocator
from webmcp_forge_scanner.filters import is_noise
from webmcp_forge_scanner.graphql import _MAX_CALLS, graphql_operations
from webmcp_forge_scanner.templating import path_template
from webmcp_forge_schema.permission import is_read_post
from webmcp_forge_schema.telemetry import analytics_host  # also used by webmcp-forge-replay (#464)
from webmcp_forge_schema.units import graphql_label, graphql_ops

from . import read_script_path, step_script_path
from .guard import Guard, is_payment_url
from .identity import is_identity_value
from .redact import TYPED, TypedValues, redact_sample, redact_url

__all__ = ["FlowRecording", "Recorder", "redact_url"]

IDLE_SECONDS = 1.5        # a step's trigger ends after this long with no new request ...
NAV_WAIT_SECONDS = 30.0   # ... but not while the step's own page load waits for its answer (at most this
                          # long from its first request; redirect hops neither restart nor extend it)
FLOW_END_WAIT_SECONDS = 20.0   # mark_flow_end waits at most this long in all (a page load, then calls);
                               # its caller (Recorder._call) gives up after 30 s
BACKGROUND_REPEATS = 3    # same method + path template this often with no step -> background
_READ_METHODS = ("GET", "HEAD", "OPTIONS")


def _passive_key(method: str, url: str, ops: tuple = ()) -> tuple:
    """(METHOD, scheme://host:port, exact path, GraphQL operations): no query, no template. #525: a `query cart`
    poll on POST /graphql never makes a `mutation cartLinesAdd` there a passive ping."""
    parts = urlsplit(url)
    return method.upper(), f"{parts.scheme}://{parts.netloc}".lower(), parts.path or "/", ops


_TICK_MS = 50
_READ_METHODS = ("GET", "HEAD", "OPTIONS")


def _key(item: dict) -> tuple:
    # #523: one GraphQL path, many operations: a cart poll on POST /graphql is not a click's cartLinesAdd
    return (item["method"].upper(), item["path_template"], graphql_ops(item))


def _sent_ops(method: str, url: str, body: str | None, content_type: str | None) -> tuple:
    """graphql_ops of a request as it is sent, read the same way the recorder reads its `graphql`; () when unknown."""
    try:
        return graphql_ops({"graphql": graphql_operations(method, url, body, content_type)})
    except Exception:
        return ()


def _cut_batch(body: str | None) -> bool:
    """A JSON batch longer than the parser reads (_MAX_CALLS entries): the calls after them are never seen."""
    if not (body and body.lstrip().startswith("[")):
        return False
    try:
        parsed = json.loads(body)
    except (ValueError, RecursionError):
        return False
    return isinstance(parsed, list) and len(parsed) > _MAX_CALLS


def _passive_ops(method: str, url: str, body: str | None, content_type: str | None) -> tuple | None:
    """_sent_ops as part of a _passive_key; None when its calls can not be told apart (a call with no name nor type,
    such as a persisted query sent by its hash only, or a batch cut by the parser): never a passive ping."""
    ops = _sent_ops(method, url, body, content_type)
    return None if (None, None) in ops or _cut_batch(body) else ops


def _request_body(request) -> tuple[str | None, str | None]:
    """(body, content-type) of a Playwright request; (None, None) when it can not be read."""
    try:
        return request.post_data, request.headers.get("content-type")
    except Exception:
        return None, None


def _live_key(request, method: str, url: str) -> tuple:
    """_key of a request as it is sent."""
    # shortcut: a name the recorder later scrubs (looks secret, typed text) keys apart here; rare, revisit if polls leak into steps.
    return (method, path_template(url), _sent_ops(method, url, *_request_body(request)))


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or url
    except ValueError:
        return url


def _no_fragment(url: str) -> str:
    return url.split("#", 1)[0]


_HREF = re.compile(r'\[href="((?:\\.|[^"\\])*)"\]')   # the step script's a[href="..."], quotes escaped


def _css_unescaped(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)   # q() and CSS.escape: \" \\ \@ \.


def _hrefs_safe(selector: str) -> bool:
    found = _HREF.findall(selector)
    # an href the regex can not read (a page's own call: another quote style) fails closed
    return (len(found) == len(re.findall("href", selector, re.IGNORECASE))
            and all(_safe_href(_css_unescaped(h)) for h in found))


def _safe_href(href: str) -> bool:
    """#536: an href a step selector may hold (the scanner's rule): no user:password@, nothing that
    redact_url changes, also once decoded (a %2D hides a token)."""
    try:
        decoded = unquote(href, errors="strict")
        return "@" not in urlsplit(href).netloc and redact_url(href) == href and redact_url(decoded) == decoded
    except (ValueError, UnicodeDecodeError):
        return False


def _is_web(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def _frame_of(request):
    try:
        return request.frame
    except Exception:   # a service worker's request has no frame
        return None


def _url_of(request) -> str:
    try:
        return request.url
    except Exception:
        return ""


def _redirected_from(request):
    try:
        return getattr(request, "redirected_from", None)
    except Exception:
        return None


# read_text tries no further tab after this many seconds (Recorder.read_text waits 30 more).
READ_SECONDS = 25.0
# choose: the one radio or checkbox of the page with this name (its aria-label, its own label, or
# the one label beside it), clicked as an element and not at a point of the screen. A styled choice
# (opacity 0, under a banner or another choice) takes a point click elsewhere (a chain-store site's regions).
# Run in an isolated world: the page cannot replace it; its click and change reach the page and the
# step script as a visitor's do, and the guard judges every request it causes.
_CHOOSE_JS = r"""(want) => {
  const norm = (s) => String(s || '').replace(/\s+/g, ' ').trim();
  // The loader's hiding and styledChoice (loader/src/10-form.js, the first look): a choice a person
  // cannot see is refused, unless it is a styled radio or checkbox whose own label shows text.
  const near = (el) => {
    const parent = el.parentElement;
    if (!parent || parent.querySelectorAll('input, select, textarea, button').length !== 1) return [];
    return [...parent.querySelectorAll(':scope > label')].filter((n) => !n.control || n.control === el);
  };
  const own = (el) => [...(el.labels || []), ...near(el)];
  const hiding = (el) => {
    let faded = false;
    for (let node = el.parentElement; node; node = node.parentElement) {
      if (node.getAttribute('aria-hidden') === 'true') return 'trap';
      const look = getComputedStyle(node);
      faded = faded || (look.display !== 'contents' && Number(look.opacity) === 0);
    }
    if (el.getAttribute('aria-hidden') === 'true') return 'trap';
    if (el.getClientRects().length === 0) return 'later';
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const styled = el instanceof HTMLInputElement && own(el).some((n) => hiding(n) === null && norm(n.innerText) !== '');
    if (rect.right <= 0 || rect.bottom <= 0
        || ((rect.width <= 1 || rect.height <= 1 || Number(style.opacity) === 0) && !styled)) return 'trap';
    return faded || style.visibility === 'hidden' ? 'later' : null;
  };
  const names = (el) => [el.getAttribute('aria-label'), ...own(el).map((n) => n.innerText)].map(norm).filter(Boolean);
  const all = [...document.querySelectorAll('input[type=radio], input[type=checkbox]')].filter((el) => hiding(el) === null);
  const hits = all.filter((el) => names(el).includes(norm(want)));
  if (hits.length === 0) {
    const seen = [...new Set(all.flatMap(names))].slice(0, 20);
    return {refused: 'no shown radio or checkbox is named ' + JSON.stringify(norm(want)) +
            (seen.length ? '; names here: ' + seen.join(', ') : '')};
  }
  if (hits.length > 1) return {refused: hits.length + ' radios or checkboxes are named ' + JSON.stringify(norm(want))};
  const el = hits[0];
  if (el.matches(':disabled')) return {refused: 'it is disabled'};
  el.click();
  return {type: el.type, checked: el.checked};
}"""
# mark_flow_end re-checks the flow's selectors in its open tabs for at most this long in all (#161),
# after the FLOW_END_WAIT_SECONDS budget: both stay under the 30-second command limit.
RECHECK_SECONDS = 5.0
# #487: then each page of the flow's steps is opened once more in a tab of its own, for at most
# this long in all (mark_flow_end's command limit grows by the same time).
PROBE_SECONDS = 20.0
# The step kinds step_script.js sends through __webmcp_forge_step.
_SCRIPT_KINDS = ("click", "fill", "select", "check")


@dataclass
class FlowRecording:
    """What happened between mark_flow_start and mark_flow_end."""
    name: str
    steps: list[dict] = field(default_factory=list)
    requests: list[dict] = field(default_factory=list)   # each has "role"
    stopped_by: str | None = None   # a stop inside this flow only (Guard.is_stop, or a card field), else None
    # Every write the guard let through in this flow and counted ({"method", "url" redacted,
    # "navigation"}), also a native form POST, which is a page load and so has no request row.
    sent_writes: list[dict] = field(default_factory=list)

    def summary_text(self) -> str:
        by_id = {r["id"]: r for r in self.requests}
        lines = []
        for s in self.steps:
            if s["kind"] == "check":
                shown = "on" if s["value"] == "true" else "off"
            elif s["kind"] == "extract":
                shown = '"%s: %s"' % (s["label"], s["value"])
            else:
                shown = '"%s"' % (s["label"] if s["kind"] == "click" else s["value"])
            line = f'{s["id"]} {s["kind"]} {s["css_selector"]} {shown}'
            if s.get("choices"):
                line += " one of: " + " | ".join(t[:40] for t in s["choices"]["labels"][:12])
            reqs = [_describe(by_id[i]) for i in s["request_ids"] if i in by_id]
            lines.append(line + (" -> " + ", ".join(reqs) if reqs else ""))
        attached = {i for s in self.steps for i in s["request_ids"]}
        background = sorted({f"{m} {p}{graphql_label(ops)}" for m, p, ops in
                             (_key(r) for r in self.requests if r["role"] == "background")})
        if background:
            lines.append("background: " + ", ".join(background))
        loose = [_describe(r) for r in self.requests
                 if r["id"] not in attached and r["role"] != "background"]
        if loose:
            lines.append("no step: " + ", ".join(loose))
        if self.stopped_by:
            lines.append(f"stopped: {self.stopped_by}")
        return "\n".join(lines)


def _describe(r: dict) -> str:
    if r["role"] == "blocked":
        landed = ", landed" if r.get("blocked_how") == "landed" else ""
        return f"{_host(r['url'])} (blocked{landed})"
    return f"{r['method']} {r['path_template']} ({r['role']})"


class _LoginWindow:
    """What webmcp_forge_scanner.login.log_in needs from a guard. Our Guard allows the login POST like
    any write (it counts toward --max-writes) and a 303 after it is simply followed."""
    login_window = False
    nav_redirect = None


class Recorder:
    def __init__(self, cdp_url: str, guard: Guard, log_path: Path, identity: dict | None = None) -> None:
        self.cdp_url = cdp_url
        self.guard = guard
        self.log_path = Path(log_path)
        self.identity = identity or {}
        self.card_field_seen = False
        self._first_stop: str | None = None   # the first stop of the run (guard or card field)
        self._card_stops: list[str] = []      # one text per card-field focus (recorder thread)
        # Every block is stamped with the trigger running at that moment (not when we drain it).
        guard.trigger_provider = lambda: self._trigger
        guard.write_counts = self.counts_write
        # Text typed in this run that is not the fake identity (also password and card fields).
        # Memory only: it is scrubbed out of every request item, never written.
        self._typed = TypedValues()
        self._logging_in = False                            # log_in is running (its tab is not recorded)
        self._login_pages: weakref.WeakSet = weakref.WeakSet()
        self._probed: set[str] = set()                     # step ids tested on a new load (#487)
        self._probe_pages: weakref.WeakSet = weakref.WeakSet()   # that load's tab and its popups
        self._held_pages: list = []                         # tabs that opened while log_in ran
        # The login's own secrets (username, password, login cookie values): also scrubbed out of
        # what the model reads (scrub_login_text), not only out of what is written.
        self._login_secrets = TypedValues()
        self._login_state = None                            # webmcp_forge_scanner.login.LoginState
        self._login_failed = False                          # a login failed: never tried again
        self._cookies_seen_at = 0.0
        self._ids = IdAllocator()
        self._commands: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._stopping = False
        self._log = None
        self._log_lock = threading.Lock()
        # Everything below is touched only on the recorder thread.
        self._recs: dict = {}                 # Page -> NetworkRecorder
        self._page_ids: dict[str, str] = {}   # http(s) URL (no #fragment) -> p<N>
        self._documents: dict[str, dict] = {}   # the same URL -> {"frame_policy", "status"} of its document (#278)
        self._page_of: dict = {}              # Page -> its current page id (or None)
        self._steps: list[dict] = []
        self._raw_ids: dict[str, list[str]] = {}   # step id -> every request id it triggered
        # step id -> (tab, document id) of a step from a tab's main frame, open flow only (#161)
        self._step_doc: dict[str, tuple] = {}
        self._requests: list[dict] = []
        self._read_post_ids: set[str] = set()
        self._failures: list[dict] = []       # scanner take_failures(): calls it could not record
        self._background: set[tuple] = set()
        self._idle_writes: Counter = Counter()   # writes seen with no step running (never reset)
        self._passive: set[tuple] = set()   # proven passive pings (_passive_key)
        self._since_step: Counter = Counter()  # idle repeats of each call since the last step
        self._window_keys: set = set()         # calls already seen in the current step window
        self._step_background: dict[str, frozenset] = {}  # step id -> background calls at that step
        self._step_passive: dict[str, frozenset] = {}     # step id -> proven passive pings at that step
        self._trigger: str | None = None      # "step:sN" while a step's requests may still come
        self._trigger_step: dict | None = None
        self._nav_pending: dict = {}           # the step's main-frame document request -> when its chain started
        self._nav_started: dict = {}           # every such request of the step window (also done ones) -> same
        self._last_activity = 0.0
        self._blocked_seen = 0
        self._flow: tuple[str, int, int, int, int, int] | None = None   # name, steps, requests, guard.blocked, card stops, sent writes
        self._sent_writes: list[dict] = []   # counted writes the guard let through, for FlowRecording.sent_writes
        self._cdp = None
        self._last_page = None   # the tab the explorer last acted on (a step or a page load): read_text looks there first
        self._read_texts: dict[str, str] = {}   # read step id -> the whole text read (memory only; the sample is cut from it)
        self._reader = read_script_path().read_text(encoding="utf-8")

    # -- public API (any thread) ---------------------------------------
    def start(self, timeout: float = 30.0) -> None:
        if self._thread is not None:
            raise RuntimeError("Recorder is already started")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # A page text cut inside an emoji gives half a UTF-16 pair (\udcb0); UTF-8 can not hold it: "replace" writes "?".
        self._log = self.log_path.open("a", encoding="utf-8", errors="replace")
        self._thread = threading.Thread(target=self._run, name="webmcp-forge-recorder", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            self._stopping = True
            self._close_log()   # the thread may still run; _write is a no-op once closed
            raise RuntimeError("Recorder did not connect to Chrome in time")
        if self._error is not None:
            self._close_log()
            raise RuntimeError(f"Recorder could not start: {self._error}") from self._error

    @property
    def error(self) -> BaseException | None:
        """Why the recorder thread ended early (e.g. Chrome went away), or None."""
        return self._error

    def stop(self, timeout: float = 30.0) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            try:
                self._call(self._ask_stop, timeout)
            except Exception:
                self._stopping = True
            thread.join(timeout)
        self._close_log()   # safe also when the join timed out: later writes are dropped

    def read_text(self, label: str, starts_with: str, ends_with: str = "", every: bool = False) -> dict | str:
        """Record an extract step: the text on the page that holds `starts_with` (and `ends_with`
        after it), found and proven by the reader (read_script.js, in an isolated world); with `every`,
        of all the blocks alike to that one (a list). Answers the new step (with "alike": N when the
        block is one of N alike blocks, not read with every; with "choices" when the page has radio groups
        outside any form, a filter), or a "Refused: ..." string (nothing
        recorded). Inside a flow only."""
        return self._call(lambda: self._read_text_now(label, starts_with, ends_with, every), timeout=READ_SECONDS + 30)

    def choose(self, label: str) -> str:
        """Click the one radio or checkbox named `label` on the page as an element (_CHOOSE_JS); the
        step script records the click as it records a visitor's. Inside a flow only."""
        return self._call(lambda: self._choose_now(label), timeout=45)

    def _choose_now(self, label: str) -> str:
        if self._flow is None:
            return "Refused: there is no flow open; call start_flow first."
        pages = self._read_pages()
        if not pages:
            return "Refused: no page of the site is open."
        try:
            out = self._evaluate(pages[0], f"({_CHOOSE_JS})({json.dumps(label)})", world="webmcp-forge-choose")
        except Exception as exc:   # the page navigated away meanwhile, or was closed
            return f"Refused: the page could not be used ({type(exc).__name__})."
        if not isinstance(out, dict):
            return "Refused: the page answered something unexpected."
        clean = lambda text: self._login_secrets.scrub(self._typed.scrub(text))
        if isinstance(out.get("refused"), str):
            return "Refused: " + clean(out["refused"])[:300]
        self._last_page = pages[0]
        state = "checked" if out.get("checked") else "not checked"
        return clean(f"Clicked the {out.get('type', 'choice')} {label!r}: it is {state} now. "
                     "Take a snapshot to see what changed.")

    def mark_flow_start(self, name: str) -> None:
        self._call(lambda: self._flow_start(name))

    def mark_flow_end(self) -> FlowRecording:
        return self._call(self._flow_end, 30.0 + PROBE_SECONDS + 5.0)

    def end_flow_unless(self, refuse) -> tuple[FlowRecording, str | None]:
        """Settle the open flow once, as mark_flow_end does, and ask `refuse(recording)`: a text keeps
        the flow open (that text is returned), None ends it. Either way the recording the check saw is
        returned, so what end_flow saves is exactly what it checked."""
        return self._call(lambda: self._end_flow_unless(refuse), 30.0 + PROBE_SECONDS + 5.0)

    def stop_reason(self) -> str | None:
        """Why the run must end, or None. The first stop wins: a guard stop text such as
        "blocked pay.example", or "card field on <page URL, redacted>" (a card field was focused
        on any page or frame, even from a payment company nobody listed). Any thread."""
        if self._first_stop is None:
            self._first_stop = self.guard.stopped_by   # a card stop in between latched it already
        return self._first_stop

    def steps(self) -> list[dict]:
        return self._call(lambda: (self._tick(), self._export_steps(self._steps))[1])

    def requests(self) -> list[dict]:
        return self._call(lambda: (self._tick(), self._export_requests(self._requests))[1])

    def pages(self) -> list[dict]:
        """Every http(s) page URL seen (redacted), with its id: [{"id": "p1", "url": "..."}]."""
        return self._call(self._export_pages)

    def _export_pages(self) -> list[dict]:
        return [{"id": pid, "url": self._typed.url(url), **self._documents.get(url, {})}
                for url, pid in self._page_ids.items()]

    def failures(self) -> list[dict]:
        """API calls the scanner's NetworkRecorder could not record: {"method", "url", "error"}."""
        return self._call(lambda: (self._tick(), [{**f, "url": self._typed.url(f["url"])}
                                                  for f in self._failures])[1])

    def __enter__(self) -> "Recorder":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def _call(self, fn, timeout: float = 30.0):
        if self._thread is None or not self._thread.is_alive() or self._stopping:
            raise RuntimeError(f"Recorder is not running: {self._error}") from self._error
        fut: Future = Future()
        self._commands.put((fn, fut))
        return fut.result(timeout)

    # -- the recorder thread -------------------------------------------
    def _run(self) -> None:
        from playwright.sync_api import sync_playwright

        try:
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(self.cdp_url)
                browser.on("disconnected", lambda _b: self._lost())
                context = browser.contexts[0]
                self._context = context
                self.guard.install(context)
                context.expose_binding("__webmcp_forge_step", self._on_step)
                context.expose_binding("__webmcp_forge_card_field", self._on_card_field)
                context.expose_binding("__webmcp_forge_typed_secret", self._on_typed_secret)
                context.add_init_script(path=str(step_script_path()))
                for page in context.pages:
                    self._attach(page)
                # context-wide; shortcut: over CDP a popup's very first answer comes before Playwright
                # attaches to its tab, so that page has no frame_policy ("not checked") until it loads
                # again; catching it needs CDP Network events from the browser session.
                context.on("response", self._on_response)
                context.on("page", self._attach)
                self._cdp = browser.new_browser_cdp_session()
                self._ready.set()
                while not self._stopping:
                    self._run_commands()
                    self._tick()
                    self._pump()
                if self._error is None:
                    self._tick()
                # Leaving sync_playwright drops our connection; Chrome itself keeps running.
        except BaseException as exc:  # reported by start(), _call() and the error property
            if self._error is None:
                self._error = exc
        finally:
            self._stopping = True
            try:
                self._log_writes()   # also when Chrome was lost (no last _tick); before start() can close the log
            except Exception:
                pass
            self._ready.set()
            self._fail_pending()

    def _ask_stop(self) -> None:
        self._stopping = True

    def _lost(self) -> None:
        if not self._stopping:
            self._error = RuntimeError("lost the connection to Chrome")
            self._stopping = True

    def _run_commands(self) -> None:
        while True:
            try:
                fn, fut = self._commands.get_nowait()
            except queue.Empty:
                return
            try:
                fut.set_result(fn())
            except BaseException as exc:
                fut.set_exception(exc)

    def _fail_pending(self) -> None:
        while True:
            try:
                _, fut = self._commands.get_nowait()
            except queue.Empty:
                return
            exc = RuntimeError(f"Recorder stopped: {self._error}")
            exc.__cause__ = self._error
            fut.set_exception(exc)

    def _pump(self) -> None:
        """Give Playwright time to deliver events (requests, bindings)."""
        page = next((p for p in self._recs if not p.is_closed()), None)
        try:
            if page is not None:
                page.wait_for_timeout(_TICK_MS)
                return
            self._cdp.send("Browser.getVersion")
        except Exception:
            pass
        time.sleep(_TICK_MS / 1000)

    def _attach(self, page) -> None:
        if page in self._recs or page in self._login_pages:   # the login tab is never recorded
            return
        if self._logging_in:   # the login tab, or another tab: sorted out when log_in ends
            try:
                if page.opener() in self._probe_pages:   # a popup of the #487 probe: never recorded
                    self._probe_pages.add(page)
                    self._login_pages.add(page)
            except Exception:
                pass
            self._held_pages.append(page)
            return
        rec = NetworkRecorder(page, self._ids, read_post=lambda method, url, body, ctype: is_read_post(
            self.guard.read_posts, method, url, self.guard.site_url, body, ctype))
        self._recs[page] = rec
        own = _is_web(page.url) and self.guard.is_same_site(page.url) and not is_payment_url(
            page.url, self.guard.extra_payment_hosts)
        self._page_of[page] = self._page_id(page.url) if own else None
        trigger = self._trigger or self._idle_trigger(page)
        if trigger:
            rec.set_trigger(trigger)
        page.on("request", lambda request: self._on_request(request, page))
        page.on("requestfinished", lambda request: self._on_document_done(request))
        page.on("requestfailed", lambda request: self._on_document_done(request))
        page.on("framenavigated", lambda frame: self._on_navigated(page, frame))

    def counts_write(self, method: str, url: str, is_navigation: bool = False,
                     body: str | None = None, content_type: str | None = None) -> bool:
        """Does this write count toward the guard's cap? Yes, unless it is a passive ping: not a page
        navigation (a form post always counts), and sent to an analytics host or seen with the
        same method, host, exact path and GraphQL operations (read from body and content_type, #525)
        BACKGROUND_REPEATS times while no step was running (an analytics ping on every page load).
        An unknown write counts, with or without a step."""
        if is_navigation:
            return True
        if analytics_host(url):
            return False
        ops = _passive_ops(method, url, body, content_type)
        return ops is None or _passive_key(method, url, ops) not in self._passive

    def _idle_trigger(self, page) -> str | None:
        pid = self._page_of.get(page)
        return f"page_load:{pid}" if pid else None

    def _page_id(self, url: str) -> str | None:
        """p<N> for an http(s) URL (one per URL without #fragment); None for about:blank etc."""
        if not _is_web(url):
            return None
        url = _no_fragment(url)
        if url not in self._page_ids:
            self._page_ids[url] = self._ids.next("p")
        return self._page_ids[url]

    # -- read_text (recorder thread) -------------------------------------
    def _read_pages(self) -> list:
        """The tabs of the site to read from: the one the explorer last acted on, then the others,
        newest first (never the login tab, a closed tab or a page of another site)."""
        own = [p for p in self._recs if not p.is_closed() and p not in self._login_pages and self._page_of.get(p)
               and self._on_site_now(p.url)]
        own.reverse()
        if self._last_page in own:
            own.remove(self._last_page)
            own.insert(0, self._last_page)
        return own

    def _on_site_now(self, url: str) -> bool:
        """The tab shows a page of the site right now (its page id may be from before it left)."""
        return (_is_web(url) and self.guard.is_same_site(url)
                and not is_payment_url(url, self.guard.extra_payment_hosts))

    def _evaluate_read(self, page, starts: str, ends: str, every: bool = False):
        """Run read_script.js in an isolated world of the tab's main frame: it sees the page's DOM
        but not its scripts, so the page cannot replace the reader or the built-ins it uses."""
        out = self._evaluate(page, f"({self._reader})({json.dumps(starts)}, {json.dumps(ends)}, {json.dumps(every)})",
                             world="webmcp-forge-read")
        return {"refused": "the page could not be read"} if out is None else out

    def _read_text_now(self, label: str, starts: str, ends: str, every: bool = False) -> dict | str:
        if self._flow is None:
            return "Refused: there is no flow open; call start_flow first."
        pages = self._read_pages()
        if not pages:
            return "Refused: no page of the site is open."
        not_found = None
        deadline = time.monotonic() + READ_SECONDS
        for n, page in enumerate(pages):
            if n and time.monotonic() > deadline:
                break   # the caller waits only so long: no tab is read (and recorded) after it gave up
            before = (self._page_of.get(page), _no_fragment(page.url))
            try:
                answer = self._evaluate_read(page, starts, ends, every)
            except Exception as exc:   # the page navigated away meanwhile, or was closed
                answer = {"refused": f"the page could not be read ({type(exc).__name__})"}
            # Only these two shapes count.
            refused = answer.get("refused") if isinstance(answer, dict) else None
            sel = answer.get("css_selector") if isinstance(answer, dict) else None
            text = answer.get("text") if isinstance(answer, dict) else None
            if isinstance(refused, str):
                why = "Refused: " + self._login_secrets.scrub(refused)[:300]
                if "not found" not in refused:
                    return why
                not_found = not_found or why   # the words may be in another tab
                continue
            if not (isinstance(sel, str) and sel.strip() and len(sel) <= 300 and isinstance(text, str)):
                return "Refused: the page answered something unexpected; nothing was recorded."
            if (self._page_of.get(page), _no_fragment(page.url)) != before:
                # The tab went to another page while the reader ran: the text may be from either.
                return "Refused: the page changed while it was read; read it again."
            step = self._add_read(page, label, sel, text)
            alike = answer.get("alike")
            # a copy: the stored step stays as the site map has it
            extra = {"alike": alike} if isinstance(alike, int) and not isinstance(alike, bool) and alike > 1 else {}
            choices = answer.get("choices")
            if isinstance(choices, list) and choices and all(
                    isinstance(g, list) and 2 <= len(g) <= 8 and all(isinstance(x, str) and len(x) <= 200 for x in g)
                    for g in choices[:3]):
                # scrubbed whole (typed values, secrets, cards, emails, phones), then cut
                extra["choices"] = [[self._sample(x)[:40] for x in g] for g in choices[:3]]
            return {**step, **extra} if extra else step
        return not_found

    def _add_read(self, page, label: str, selector: str, text: str) -> dict:
        sid = f"s{len(self._steps) + 1}"
        step = {
            "id": sid,
            "page_id": self._page_of.get(page) or self._page_id(page.url),
            "kind": "extract",
            "css_selector": self._login_secrets.scrub(selector),
            "label": self._login_secrets.scrub(self._typed.scrub(label))[:80],
            # A sample of what the loader would read: typed values and login secrets out first (on
            # the whole text, so a cut never leaves half of one), then cards, emails and phones.
            "value": self._sample(text),
            "request_ids": [],
            "navigated_to": None,
        }
        # No request window: a read sends nothing, so the trigger of the last step stays.
        self._steps.append(step)
        self._raw_ids[sid] = []
        self._read_texts[sid] = text
        self._last_page = page
        self._write({"type": "step", **step, "value": ""})   # the sample is in the site map, scrubbed at export
        return step

    def _sample(self, text: str) -> str:
        return redact_sample(self._login_secrets.scrub(self._typed.scrub(text)))

    def _selector_safe(self, selector: str) -> bool:
        """#536: no typed text, no login secret (also with its CSS escapes removed) and only safe hrefs."""
        return (all(self._typed.scrub(s, short_numbers=False) == s and self._login_secrets.scrub(s) == s
                    for s in (selector, _css_unescaped(selector)))
                and _hrefs_safe(selector))

    def _admit_selector(self, selector: str, plain) -> str:
        """#536: the step script's selector, or its plain one (no data-*, aria-label or href) when the first
        would write typed text, a login secret or an unsafe href: an aria-label with the login email,
        scrubbed, would find nothing."""
        if not self._selector_safe(selector) and isinstance(plain, str) and plain.strip() and len(plain) <= 2000:
            selector = plain
        if not _hrefs_safe(selector):
            return TYPED   # only a page's own call to the binding sends one with no safe plain selector
        return self._login_secrets.scrub(self._typed.scrub(selector, short_numbers=False))

    def _admit_choices(self, selector: str, choices) -> dict | None:
        """#3: the options beside a clicked one, only when no text in them is typed, a login secret, an email, a phone or a
        card number (the page's own scripts can call the binding too)."""
        if not isinstance(choices, dict):
            return None
        group, labels, selectors = (choices.get(k) for k in ("selector", "labels", "selectors"))
        if (not isinstance(labels, list) or not isinstance(selectors, list) or not 2 <= len(labels) <= 50
                or len(selectors) != len(labels) or not re.search(r":nth-of-type\(\d+\)$", selector)
                or not all(isinstance(s, str) and 0 < len(s) <= 300 and self._selector_safe(s) for s in (group, *selectors))
                or not all(isinstance(t, str) and t.strip() and len(t) <= 80
                           and redact_sample(self._login_secrets.scrub(self._typed.scrub(t, short_numbers=False))) == t
                           for t in labels)
                or len({"".join(t.split()).lower() for t in labels}) != len(labels)):
            return None
        return {"selector": group, "labels": list(labels), "selectors": list(selectors)}

    # -- events (recorder thread) --------------------------------------
    def _on_step(self, source, payload) -> None:
        payload = payload if isinstance(payload, dict) else {}
        page = source.get("page")
        if page is not None and page in self._login_pages:
            return   # the login tab: never recorded
        kind = str(payload.get("kind") or "")
        if kind not in _SCRIPT_KINDS:
            return   # the page's own scripts can call the binding too: an extract is read_text's alone
        value = str(payload.get("value") or "")
        label = str(payload.get("label") or "")
        if kind == "fill" and not is_identity_value(self.identity, value):
            # Only fake identity values are kept; the step script sends raw text. The raw text is
            # remembered (memory only) so it can be scrubbed out of request samples.
            self._typed.add(value, secret=False)
            if value and label.strip() == value.strip():
                label = ""   # a label that shows the typed text
            value = ""
        sid = f"s{len(self._steps) + 1}"
        page_url = page.url if page is not None else ""
        step = {
            "id": sid,
            "page_id": self._page_of.get(page) or self._page_id(page_url),
            "kind": kind,
            "css_selector": self._admit_selector(str(payload.get("css_selector") or ""), payload.get("css_plain")),
            "label": self._login_secrets.scrub(label),
            "value": value,
            "request_ids": [],
            "navigated_to": None,
        }
        if kind == "click" and (choices := self._admit_choices(step["css_selector"], payload.get("choices"))):
            step["choices"] = choices
        self._steps.append(step)
        self._raw_ids[sid] = []
        doc = payload.get("doc")
        if (self._flow is not None and page is not None and isinstance(doc, str)
                and source.get("frame") == page.main_frame):
            tag = payload.get("tag")   # the element's tag, for the #487 probe (the selector may not tell it)
            self._step_doc[sid] = (page, doc, tag if isinstance(tag, str) and tag.replace("-", "").isalnum() and len(tag) <= 40 else "")
        self._last_page = page
        self._trigger = f"step:{sid}"
        self._trigger_step = {"step": step, "url": _no_fragment(page_url), "page": page}
        self._nav_pending, self._nav_started = {}, {}
        self._last_activity = time.monotonic()
        self._since_step.clear()
        self._window_keys = set()
        self._step_background[sid] = frozenset(self._background)
        self._step_passive[sid] = frozenset(self._passive)
        for rec in self._recs.values():
            rec.set_trigger(self._trigger)
        # The options wait for the flow's end: a text typed later may be in them.
        self._write({"type": "step", **{k: v for k, v in step.items() if k != "choices"}})

    def scrub_login_text(self, value):
        """`value` with the login's username, password and cookie values replaced by <typed>:
        text, a list of content blocks ({"text": ...}) or anything else (passed through). Any
        thread. Used on everything the model reads (browser tool answers, the plan snapshot)."""
        if isinstance(value, str):
            return self._login_secrets.scrub(value)
        if isinstance(value, list):
            return [{**b, "text": self._login_secrets.scrub(b["text"])}
                    if isinstance(b, dict) and isinstance(b.get("text"), str)
                    else self.scrub_login_text(b) for b in value]
        return value

    def _secret(self, value: str) -> None:
        self._typed.add(value)
        self._login_secrets.add(value)

    def log_in(self, login, timeout: float = 120.0) -> None:
        """Log in once with the scanner's log_in (webmcp_forge_scanner.login), on a tab of our own that
        is never recorded: no page, step or request of it reaches the log or the site map. The
        password, the username and the cookies the login set are scrubbed from then on like typed
        text. From then on the guard blocks logout requests (Guard.keep_login), also beacons
        (NO_DETACHED_LOGOUT_JS). Raises LoginFailed; the message never holds the password."""
        self._call(lambda: self._log_in_now(login), timeout)

    def _log_in_now(self, login) -> None:
        from webmcp_forge_scanner.login import NO_DETACHED_LOGOUT_JS, LoginFailed, log_in

        if self._login_failed:   # one try: a login that failed once is never sent again
            raise LoginFailed("an earlier login of this run failed; it is not tried again")
        self._secret(login.username)
        self._secret(login.password)
        if not self.guard.keep_login:
            self._context.add_init_script(NO_DETACHED_LOGOUT_JS)
        self.guard.keep_login = True
        self._logging_in = True
        self.guard.logging_in = True   # the login submit is not held to --max-writes (read scope sets 0)
        page = None
        try:
            page = self._context.new_page()
            self._login_pages.add(page)

            def goto(url: str):
                try:
                    page.goto(url, wait_until="load", timeout=30000)
                except Exception as exc:
                    return exc
                return None

            def settle() -> None:
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass
                page.wait_for_timeout(300)

            try:
                state = log_in(page, _LoginWindow(), login, goto, settle)
            except LoginFailed:
                self._login_failed = True
                if self._login_state is not None and self._first_stop is None:
                    self._first_stop = "the login ended and logging in again failed"
                raise
        finally:
            self._logging_in = False
            self.guard.logging_in = False
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass
            held, self._held_pages = self._held_pages, []
            for other in held:   # a tab that opened during the login is recorded as usual
                if other not in self._login_pages:
                    self._attach(other)
        self._login_state = state
        for value in state.values:   # the session cookie's value, in memory only
            self._secret(value)

    def _on_typed_secret(self, source, payload) -> None:
        """The value of a password or card field (blanked in the step). Memory only, never logged."""
        value = payload.get("value") if isinstance(payload, dict) else None
        if isinstance(value, str):
            self._typed.add(value)

    def _on_card_field(self, source, payload) -> None:
        page = source.get("page")
        if page is not None and page in self._probe_pages:
            return   # the #487 probe's load: nobody types there, and the agent's own load saw that page
        self.card_field_seen = True
        try:
            page_url = page.url if page is not None else ""
        except Exception:
            page_url = ""
        text = "card field on " + (self._typed.url(page_url) or "an unknown page")
        self._card_stops.append(text)
        if self._first_stop is None:
            self._first_stop = self.guard.stopped_by or text   # a guard stop that came first wins
        selector = payload.get("selector") if isinstance(payload, dict) else None
        self._write({"type": "card_field", "selector": selector,
                     "page_id": self._page_of.get(source.get("page"))})

    def _on_request(self, request, page=None) -> None:
        try:
            rtype, url, method = request.resource_type, request.url, request.method.upper()
        except Exception:
            return
        t = self._trigger_step
        late_hop = False
        if rtype == "document" and t is not None and page is not None and t["page"] == page:
            try:
                main = request.is_navigation_request() and request.frame == page.main_frame
            except Exception:
                main = False
            if main:
                # The step's own page load: its window stays open until the new page commits
                # (a slow answer, e.g. a site search, can take longer than IDLE_SECONDS). A
                # redirect hop keeps the start of its chain: one NAV_WAIT_SECONDS per navigation.
                # A hop after that deadline holds nothing and does not keep the window open.
                now = time.monotonic()
                since = self._nav_started.get(_redirected_from(request), now)
                self._nav_started[request] = since
                if now - since < NAV_WAIT_SECONDS:
                    self._nav_pending[request] = since
                else:
                    late_hop = True
        if self._trigger is None and method not in _READ_METHODS and rtype in ("xhr", "fetch", "ping"):
            ops = _passive_ops(method, url, *_request_body(request))
            key = _passive_key(method, url, ops)   # learned for the write cap (counts_write)
            self._idle_writes[key] += 1
            if self._idle_writes[key] >= BACKGROUND_REPEATS and ops is not None:
                self._passive.add(key)
        if rtype in ("xhr", "fetch") and not is_noise(url, rtype):
            key = _live_key(request, method, url)
            if self._trigger is None:
                # Only repeats with no step running count: 3 calls from one click are not a poll.
                self._since_step[key] += 1
                if self._since_step[key] >= BACKGROUND_REPEATS:
                    self._background.add(key)
                return
            if key in self._background or key in self._window_keys:
                return  # a poll (or a repeat) does not keep a step's window open
            self._window_keys.add(key)
            self._last_activity = time.monotonic()
        elif rtype == "document" and self._trigger is not None and not late_hop:
            self._last_activity = time.monotonic()

    def _on_response(self, response) -> None:
        """The frame headers and status of a tab's own document answer, by its URL (#278), read
        with the scanner's rules (`frame_policy`, `pages[].status`). A redirect (3xx) is skipped:
        its headers do not protect the page it leads to, nor one seen before under its URL; so is a
        204, which leaves the page shown as it was. The
        login tab is never recorded. The last answer for a URL wins."""
        try:
            frame = response.frame
            if (response.request.resource_type != "document" or frame.parent_frame is not None
                    or frame.page in self._login_pages or 300 <= response.status < 400
                    or response.status == 204):   # 204: the page shown stays the one before
                return
            url = _no_fragment(response.url)
            if _is_web(url):
                self._documents[url] = {"frame_policy": frame_policy(response.all_headers()),
                                        "status": response.status}
        except Exception:
            return

    def _on_document_done(self, request) -> None:
        """A step's page load ended without (or after) a commit: a 204, a download, a block. The
        window then closes the usual way, IDLE_SECONDS from now (not past the chain's deadline)."""
        since = self._nav_pending.pop(request, None)
        if since is not None and time.monotonic() - since < NAV_WAIT_SECONDS:
            self._last_activity = time.monotonic()

    def _nav_waiting(self, now: float) -> bool:
        """Does a step's page load still wait for its answer, inside its chain's deadline?"""
        return any(now - since < NAV_WAIT_SECONDS for since in self._nav_pending.values())

    def _on_navigated(self, page, frame) -> None:
        try:
            if frame != page.main_frame:
                return
            url = frame.url
        except Exception:
            return
        # framenavigated also fires for a same-document navigation (a hash change, pushState),
        # which leaves the step's page load waiting. Only the commit of that load ends the wait:
        # the frame now shows the request's URL (fragment aside). A commit under another URL is
        # still ended by requestfinished / requestfailed.
        committed = [r for r in self._nav_pending
                     if _frame_of(r) == frame and _no_fragment(_url_of(r)) == _no_fragment(url)]
        for request in committed:
            del self._nav_pending[request]   # committed: the window closes the usual way
        if not _is_web(url):
            return
        if is_payment_url(url, self.guard.extra_payment_hosts) or not self.guard.is_same_site(url):
            return   # a 302 landed there; the guard sends the frame back. No page id.
        pid = self._page_id(url)
        self._page_of[page] = pid
        self._last_page = page
        if self._trigger is None:
            self._recs[page].set_trigger(f"page_load:{pid}")
            return
        self._last_activity = time.monotonic()
        t = self._trigger_step
        if not (t and t["page"] == page):
            return
        if committed and t.get("provisional"):
            # A same-document navigation (pushState) seen while the step's own page load still
            # waited: that load's commit replaces it, also when it lands back on the start URL.
            t["step"]["navigated_to"], t["provisional"] = None, False
        if _no_fragment(url) != t["url"] and t["step"]["navigated_to"] is None:
            # Otherwise the first navigation wins.
            t["step"]["navigated_to"] = self._typed.url(url)
            t["provisional"] = not committed and any(_frame_of(r) == frame for r in self._nav_pending)

    # -- periodic work (recorder thread) -------------------------------
    def _note_login_cookies(self) -> None:
        """A login cookie the site set again (a rotated session) is a new secret to scrub."""
        if self._login_state is None or time.monotonic() - self._cookies_seen_at < 1.0:
            return
        self._cookies_seen_at = time.monotonic()
        before = set(self._login_state.values)
        try:
            self._login_state.note_values(self._context.cookies())
        except Exception:
            return
        for value in self._login_state.values - before:
            self._secret(value)

    def _tick(self) -> None:
        self._note_login_cookies()   # before any request is written
        for rec in self._recs.values():
            for item in rec.drain():
                self._add_request(item)
            for method, url, error in rec.take_failures():
                self._failures.append({"method": method, "url": url, "error": error})
        new = self.guard.blocked[self._blocked_seen:]
        self._blocked_seen += len(new)
        for b in new:
            self._add_blocked(b)
        self._log_writes()
        now = time.monotonic()
        if self._trigger and not self._nav_waiting(now) and now - self._last_activity > IDLE_SECONDS:
            self._trigger = None
            self._trigger_step = None
            self._nav_pending, self._nav_started = {}, {}
            for page, rec in self._recs.items():
                trigger = self._idle_trigger(page)
                if trigger:
                    rec.set_trigger(trigger)

    def _log_writes(self) -> None:
        """Move the guard's new write decisions into the log as "write_count" lines: counted or
        not (why: "analytics host" or "passive ping"), the count after it, the cap and the
        trigger at that moment. The URL is redacted like a request URL."""
        new = self.guard.writes[:]
        del self.guard.writes[:len(new)]   # logged once, then out of memory (pings never stop)
        for w in new:
            line = {"type": "write_count", "counted": w["counted"], "n": w["n"],
                    "max": self.guard.max_writes, "method": w["method"],
                    "url": self._typed.url(w["url"]), "navigation": w["navigation"],
                    "trigger": w["trigger"]}
            if not w["counted"]:
                line["why"] = "analytics host" if analytics_host(w["url"]) else "passive ping"
            else:
                self._sent_writes.append({"method": w["method"], "url": line["url"], "navigation": w["navigation"]})
            self._write(line)

    def _add_blocked(self, b: dict) -> None:
        """A guard entry becomes a request with role blocked. how "request": the guard aborted it,
        so it never left (not_sent). how "landed": a redirect took the page there, so the request
        did reach the host; the guard then sent the frame to about:blank."""
        page = (self._trigger_step or {}).get("page")
        rec = self._recs.get(page) or next(iter(self._recs.values()), None)
        # The trigger the guard stamped when it blocked (a later step must not take the block).
        trigger = b["trigger"] if "trigger" in b else self._trigger
        trigger = trigger or self._idle_trigger(page) or next(
            (f"page_load:{pid}" for pid in self._page_ids.values()), "page_load:p1")
        items = []
        if rec is not None:
            # a Referer or Origin can carry a token in its query: redacted like the URLs
            headers = {k: redact_url(v) if k in ("referer", "origin") else v
                       for k, v in (b.get("headers") or {}).items()}
            rec.record_not_sent(b["method"], b["url"], headers, b.get("body"), trigger)
            items = rec.drain()
        made = [i for i in items if i.get("not_sent")]
        for other in items:
            if not other.get("not_sent"):
                self._add_request(other)
        item = made[0] if made else {   # the scanner filtered it out as noise
            "id": self._ids.next("r"), "method": b["method"], "url": redact_url(b["url"]),
            "path_template": path_template(b["url"]), "query": {}, "request_headers": {},
            "content_type": None, "request_body_sample": None, "status": 0,
            "response_sample": None, "inferred_schema": {"request": None, "response": None},
            "triggered_by": trigger, "auth_required": False,
        }
        how = b.get("how", "request")
        item.pop("not_sent", None)
        if how == "request" or b.get("not_sent"):   # aborted by the route, or a hop Chrome dropped
            item["not_sent"] = True
        item["blocked_reason"] = b["reason"]
        item["blocked_how"] = how
        self._add_request(item, navigation=bool(b.get("navigation")))

    def _add_request(self, item: dict, navigation: bool = False) -> None:
        if item.pop("read_post", False):   # the capture's verdict on the whole body; the site map keeps only the role
            self._read_post_ids.add(item["id"])
        ops = graphql_ops(item)   # before the scrub: a typed operation name keeps the write cap's verdict
        item = self._typed.scrub_item(item)
        if not navigation and self._passive_ping(item, ops):
            item["passive_ping"] = True
        self._requests.append(item)
        trig = item.get("triggered_by", "")
        if trig.startswith("step:") and trig[5:] in self._raw_ids:
            self._raw_ids[trig[5:]].append(item["id"])
        self._write({"type": "request", **item, "role": self._role(item)})

    def _role(self, item: dict) -> str:
        if "blocked_reason" in item:
            return "blocked"   # the guard aborted it, or the page landed on a payment host
        trig = item.get("triggered_by", "")
        # A request a step caused is background only if its call was already a poll when that
        # step happened; a call that becomes a poll later never relabels what a step did.
        if trig.startswith("step:"):
            background = self._step_background.get(trig[5:], frozenset())
        else:
            background = self._background
        if _key(item) in background:
            return "background"
        # A POST the owner lists in read_posts (#484, #712) is a read: the capture judged its whole body as the guard did
        if item["method"].upper() in _READ_METHODS or item["id"] in self._read_post_ids:
            return "read"
        return "write"

    def _passive_ping(self, item: dict, ops: tuple) -> bool:
        """The write cap's verdict (counts_write) on a write, for the site map (#311): an analytics host,
        or a proven passive ping. A step's request is judged by what was proven when that step started.
        ops: the item's GraphQL operations before the scrub."""
        if item["method"].upper() in _READ_METHODS:
            return False
        if analytics_host(item["url"]):
            return True
        trig = item.get("triggered_by", "")
        passive = self._step_passive.get(trig[5:], frozenset()) if trig.startswith("step:") else self._passive
        # The item's URL is redacted ({token}, typed text); _passive holds raw paths: redact them the same way.
        # shortcut: two raw paths that redact alike ({token}) share a verdict; fine for a ping, revisit if it misleads.
        # shortcut: a batch cut by the parser (_cut_batch) is judged by the calls it read; flag only (the cap counts it).
        return _passive_key(item["method"], item["url"], ops) in {
            _passive_key(m, self._typed.url(origin + path), o) for m, origin, path, o in passive}

    def _export_requests(self, items: list[dict]) -> list[dict]:
        # Scrub again: a value typed after the request was recorded is known only now.
        return [{**self._typed.scrub_item(i), "role": self._role(i)} for i in items]

    def _export_steps(self, steps: list[dict]) -> list[dict]:
        by_id = {r["id"]: r for r in self._requests}
        out = []
        for s in steps:
            ids, seen = [], set()
            for rid in self._raw_ids.get(s["id"], []):
                item = by_id[rid]
                # A poll is not caused by the step; the same call twice is listed once.
                if self._role(item) == "background" or _key(item) in seen:
                    continue
                seen.add(_key(item))
                ids.append(rid)
            # Scrub again: the URL may hold text typed after the navigation was seen.
            if s["kind"] == "extract":
                # From the whole text again: a value typed after the read is known only now.
                whole = self._read_texts.get(s["id"])
                value = self._sample(whole) if whole is not None else redact_sample(self._typed.scrub(s["value"]))
                s = {**s, "value": value, "label": self._typed.scrub(s["label"])}
            out.append({**s, "request_ids": ids, "navigated_to": self._typed.url(s["navigated_to"]),
                        "label": self._login_secrets.scrub(s["label"]),
                        "css_selector": self._login_secrets.scrub(s["css_selector"])})
            if "choices" in s and not self._admit_choices(out[-1]["css_selector"], s["choices"]):
                del out[-1]["choices"]   # a text typed after the click is known only now
        return out

    def _flow_start(self, name: str) -> None:
        self._tick()
        self._step_doc = {}
        self._flow = (name, len(self._steps), len(self._requests), self._blocked_seen,
                      len(self._card_stops), len(self._sent_writes))

    def _flow_end(self) -> FlowRecording:
        flow = self._flow_so_far()
        self._flow = None
        self._step_doc = {}
        return flow

    def _end_flow_unless(self, refuse) -> tuple[FlowRecording, str | None]:
        flow = self._flow_so_far()
        why = refuse(flow)
        if why is None:
            self._flow = None
            self._step_doc = {}
        return flow, why

    def _flow_so_far(self) -> FlowRecording:
        if self._flow is None:
            raise RuntimeError("mark_flow_end without mark_flow_start")
        budget_end = time.monotonic() + FLOW_END_WAIT_SECONDS
        # The last step's page load still waits for its answer: let it commit (or finish) first,
        # so the exported step has its navigated_to. Bounded by the chain's deadline and the budget.
        while self._nav_waiting(time.monotonic()) and time.monotonic() < budget_end:
            self._pump()
        for page, rec in list(self._recs.items()):
            left_ms = int((budget_end - time.monotonic()) * 1000)
            if left_ms <= 0:
                break
            try:
                if not page.is_closed():
                    # Let the last click's answer arrive. The deadline keeps it inside the
                    # budget in wall-clock time (left_ms only counts the sleeps asked for).
                    rec.wait_idle(min(2000, left_ms), deadline=budget_end)
            except Exception:
                pass
        self._tick()
        name, n_steps, n_requests, n_blocked, n_cards, n_writes = self._flow
        self._recheck_selectors(self._steps[n_steps:])
        self._probe_selectors(self._steps[n_steps:])
        # Only this flow's guard entries, and only real stops (a payment navigation or a landing).
        # A payment script on an ordinary page stays a blocked request row, not a stop.
        stops = [b for b in self.guard.blocked[n_blocked:self._blocked_seen] if Guard.is_stop(b)]
        cards = self._card_stops[n_cards:]
        return FlowRecording(
            name=name,
            steps=self._export_steps(self._steps[n_steps:]),
            requests=self._export_requests(self._requests[n_requests:]),
            # A card field is the stronger stop (it ends the whole run): it wins over a payment
            # stop in the same flow.
            stopped_by=cards[0] if cards else (Guard.stop_text(stops[-1]) if stops else None),
            # Redacted again: a typed value may have been learned after the write was logged.
            sent_writes=[{**w, "url": self._typed.url(w["url"])} for w in self._sent_writes[n_writes:]],
        )

    def _recheck_selectors(self, steps: list[dict]) -> None:
        """#161: ask each tab still on a step's document whether a selector of this flow now
        matches more than one element (content that loaded after the step), and take the new one
        its step script built for the same element. A step whose tab moved to another document,
        or that came from a frame, keeps its selector. The page could answer anything, as it can
        call __webmcp_forge_step itself: only a string up to 300 characters, with no typed text in it,
        that replaces a selector of this flow from that same document is used. At most
        RECHECK_SECONDS in all, a few seconds per tab."""
        by_page: dict = {}
        for s in steps:
            where = self._step_doc.get(s["id"])
            if where is not None and s["kind"] in _SCRIPT_KINDS:
                by_page.setdefault(where[0], []).append((where[1], s))
        deadline = time.monotonic() + RECHECK_SECONDS
        for page, mine in by_page.items():
            left_ms = int((deadline - time.monotonic()) * 1000)
            if left_ms < 200:
                break
            try:
                if page.is_closed():
                    continue
                answer = self._evaluate(page, "window.__webmcpForgeRecheck ? window.__webmcpForgeRecheck() : null",
                                        timeout_ms=min(3000, left_ms))
            except Exception:
                continue   # navigated, closed or slow: the selectors stay as recorded
            if not isinstance(answer, dict) or not isinstance(answer.get("changed"), list):
                continue
            doc = answer.get("doc")
            for item in answer["changed"]:
                old = item.get("old") if isinstance(item, dict) else None
                new = item.get("new") if isinstance(item, dict) else None
                if not (isinstance(old, str) and isinstance(new, str) and new.strip() and len(new) <= 300):
                    continue
                if not self._selector_safe(new):
                    continue   # typed text, a login secret or an unsafe href (#536): keep the old selector
                old, new = self._login_secrets.scrub(old), self._login_secrets.scrub(new)
                for step_doc, s in mine:
                    if step_doc == doc and s["css_selector"] == old:
                        s["css_selector"] = new
                        s.pop("choices", None)   # the group of the old selector
                        self._write({"type": "reselect", "step": s["id"], "old": old, "new": new})

    def _probe_selectors(self, steps: list[dict]) -> None:
        """#487: open each page of this flow's steps once more, on a new load, in a tab that is never
        recorded (as the login tab; the same guard), and ask step_script.js whether each step's
        selector still finds its element (`__webmcpForgeProbe`). A step whose selector does not, while one
        element of its tag has its label (an id new on each load), gets `unstable: true`, and the
        agent builds no tool on it. An element with an id of its own ({own: id}) that a second new load
        shows again is another field (the other choice's email box), so the step stays unchecked.
        Each step is tested once (end_flow_unless may settle a flow twice)."""
        by_url: dict = {}
        urls = {pid: url for url, pid in self._page_ids.items()}
        for s in steps:
            if s["id"] in self._probed or s["kind"] not in _SCRIPT_KINDS or self._step_doc.get(s["id"]) is None:
                continue   # a step in a frame keeps its selector, as in _recheck_selectors
            if urls.get(s["page_id"]):
                by_url.setdefault(urls[s["page_id"]], []).append(s)
        deadline = time.monotonic() + PROBE_SECONDS
        for url, mine in by_url.items():
            if deadline - time.monotonic() < 2.0:
                break   # the pages left stay unchecked, and a later flow end may test them
            self._probed.update(s["id"] for s in mine)
            items = [{"selector": s["css_selector"], "label": s["label"], "tag": self._step_doc[s["id"]][2]} for s in mine]
            answer = self._probe_page(url, items, deadline)
            if not isinstance(answer, list) or len(answer) != len(mine):
                continue   # the page did not load or answered nonsense: the selectors stay unchecked
            again = None
            if any(isinstance(v, dict) for v in answer) and deadline - time.monotonic() >= 2.0:
                again = self._probe_page(url, items, deadline)
            if not isinstance(again, list) or len(again) != len(mine):
                again = [None] * len(mine)   # no second answer: unstable, the safe choice
            for s, verdict, second in zip(mine, answer, again):
                if verdict == "unstable" or (isinstance(verdict, dict) and verdict != second):
                    s["unstable"] = True
                    self._write({"type": "unstable_selector", "step": s["id"],
                                 "selector": self._login_secrets.scrub(self._typed.scrub(s["css_selector"]))})

    def _probe_page(self, url: str, items: list[dict], deadline: float):
        """Load `url` in a new tab that is never recorded (nor its popups) and answer
        `__webmcpForgeProbe(items)`, or None. The guard refuses every write meanwhile (`probing`), so the
        load sends, counts and notes none. Each wait ends by `deadline` (time.monotonic())."""
        def left_ms(reserve: float = 0.0) -> int:
            return max(500, int((deadline - time.monotonic() - reserve) * 1000))

        self._logging_in = True   # holds tabs that open meanwhile, as during log_in
        self.guard.probing = True
        page = None
        try:
            page = self._context.new_page()
            self._probe_pages.add(page)
            self._login_pages.add(page)
            page.goto(url, wait_until="load", timeout=left_ms(reserve=1.5))
            try:
                page.wait_for_load_state("networkidle", timeout=min(2000, left_ms(reserve=1.0)))
            except Exception:
                pass
            return self._evaluate(page, "window.__webmcpForgeProbe ? window.__webmcpForgeProbe(%s) : null"
                                  % json.dumps(items), timeout_ms=min(2000, left_ms()))
        except Exception:
            return None
        finally:
            # Close first, then let writes and new tabs through: a page that sends a beacon as it
            # closes, or a popup of it, must still be refused and held.
            for other in [page, *self._held_pages]:
                if other is not None and other in self._probe_pages:
                    try:
                        other.close()
                    except Exception:
                        pass
            self.guard.probing = False
            self._logging_in = False
            held, self._held_pages = self._held_pages, []
            for other in held:
                if other not in self._login_pages:
                    self._attach(other)

    def _evaluate(self, page, expression: str, world: str | None = None, timeout_ms: int = 15000):
        """Runtime.evaluate in the tab's main frame, with a time limit. In the main world (where the
        step script lives), or in a new isolated world named `world` (sees the DOM, not the page's
        scripts). None when the expression threw."""
        cdp = page.context.new_cdp_session(page)
        try:
            params = {"expression": expression, "returnByValue": True, "timeout": timeout_ms}
            if world is not None:
                frame = cdp.send("Page.getFrameTree")["frameTree"]["frame"]["id"]
                params["contextId"] = cdp.send("Page.createIsolatedWorld",
                                               {"frameId": frame, "worldName": world})["executionContextId"]
            out = cdp.send("Runtime.evaluate", params)
        finally:
            try:
                cdp.detach()
            except Exception:
                pass
        if out.get("exceptionDetails"):
            return None
        return (out.get("result") or {}).get("value")

    # -- the JSONL log ---------------------------------------------------
    def _write(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._log_lock:
            if self._log is None:
                return   # closed (stop, or a start that timed out)
            self._log.write(line)
            self._log.flush()

    def _close_log(self) -> None:
        with self._log_lock:
            log, self._log = self._log, None
        if log is not None:
            log.close()
