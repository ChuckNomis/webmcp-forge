"""Network capture: record XHR/fetch traffic into site-map `requests[]` items."""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from urllib.parse import parse_qsl, quote_plus, unquote_plus, urlsplit, urlunsplit

from playwright.sync_api import Page
from webmcp_forge_schema.bodies import MAX_BODY, multipart_pairs, post_text
from webmcp_forge_schema.bodies import media_type as _media
from webmcp_forge_schema.sites import split_target

from .authfacts import AuthTracker
from .extract import IdAllocator
from .filters import is_noise
from .graphql import graphql_operations
from .payloads import (
    is_sensitive_header,
    is_sensitive_key,
    cap_schema,
    infer_schema,
    SAMPLE_LIMIT,
    redact_url,
    sanitize_headers,
    truncate,
)
from .templating import path_template, split_query

_BUNDLE_RE = re.compile(r"""["'`](/api/[^"'`\s]*)["'`]""")
_JS_TYPES = ("javascript", "ecmascript")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_FORM_RE = re.compile(r"^[^=\s&]+=[^&]*(?:&[^=&]+=[^&]*)*$")
# Runs are bounded ({0,64}) so a long run of letters cannot make the regex backtrack for ages.
_KV_RE = re.compile(
    r"(?i)([\"']?[\w\-]{0,64}(?:token|secret|password|passwd|pwd|api[_-]?key|authorization|bearer|jwt"
    r"|csrf|cvv|card[_-]?number|session[_-]?id|signature)[\w\-]{0,64}[\"']?\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s&,;}\]]+)"
)
# key=value inside free text (a URL in a JSON string, an HTML attribute): the key starts the
# text or follows ? & ; # whitespace or a quote.
_INLINE_PAIR_RE = re.compile(
    r"""(?:^|(?<=[?&;#\s"']))([\w.\-\[\]%+]{1,64})=("[^"]{0,500}"|'[^']{0,500}'|[^&;#\s"'<>]*)"""
)
# An <input> (or <meta>, for csrf-token metas) tag, and the attributes that matter in it.
_TAG_RE = re.compile(r"(?i)<(?:input|meta)\b[^<>]{0,1000}>")
_TAG_NAME_RE = re.compile(r"""(?i)(?<=\s)name\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_TAG_VALUE_RE = re.compile(r"""(?i)((?<=\s)(?:value|content)\s*=\s*)("[^"]*"|'[^']*'|[^\s"'>]+)""")
# Only the first 2000 characters of a body are kept, so scrubbing more than this is wasted time.
_SCRUB_WINDOW = 8000
MAX_SCRIPT = 1_000_000
MAX_SCRIPTS_TOTAL = 8_000_000


def find_bundle_endpoints(js: str) -> list[str]:
    return sorted(set(_BUNDLE_RE.findall(js)))


# #371: what a minified single-page app writes (Lakeside's Angular build). A config object holds
# the API host (`apiUrl:"https://api2.x"`), a variable holds the API base (`var e=`${s.apiUrl}/api``)
# and each address is built on it (`${e}/EventBoard/${o}/search`). Hints only, never proof.
_URL_PROP = re.compile(r"""(?<![\w$])([A-Za-z_$][\w$]*)\s*:\s*["'](https?://[\w.:-]+)/?["']""")
_API_SUFFIX = r"(?:/[\w.-]+)*/api(?:/v\d+)?"
_BASE_DEF = re.compile(
    r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=\s*(?:"
    rf"`\$\{{(?:[\w$]+\.)*([\w$]+)\}}({_API_SUFFIX})`"   # `${s.apiUrl}/api`
    rf"""|["']((?:https?://[\w.:-]+)?{_API_SUFFIX})["'])"""  # "/api/v2" or "https://shop.test/api"
)
_BASE_USE = re.compile(r"`\$\{([A-Za-z_$][\w$]*)\}(/[^`\s]*)`")
_PLACEHOLDER = re.compile(r"\$\{[^}`]*\}")
_ROUTE = re.compile(r"""\{\s*path\s*:\s*(["'`])([^"'`\s]*)\1""")
_FILE_NAME = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def find_url_config(scripts: list[str]) -> dict[str, str | None]:
    """`{"apiUrl": "https://api2.x"}`: the config properties of the scripts whose value is an origin.
    A name with two different values is None: its host is not known."""
    config: dict[str, str | None] = {}
    for js in scripts:
        for name, url in _URL_PROP.findall(js):
            config[name] = url if config.get(name, url) == url else None
    return config


def find_bundle_templates(js: str, config: dict[str, str | None]) -> list[str]:
    """The API addresses built on an API base variable of `js`: `/api/EventBoard/{id}/search`, or a
    full URL when the base's host is known (`config`, see `find_url_config`). A `${...}` is `{id}`.
    The scope of a name is not known, so a name given two different bases is not used, and an
    address that ends in a file name (`${e}/logo.png`) is not kept."""
    bases: dict[str, set[str]] = {}
    for name, prop, suffix, literal in _BASE_DEF.findall(js):
        if prop and prop not in config and not prop.endswith(("Url", "URL", "url", "Host", "host")):
            continue
        bases.setdefault(name, set()).add((config.get(prop) or "") + suffix if prop else literal)
    found: set[str] = set()
    for name, rest in _BASE_USE.findall(js):  # one pass over the script
        if len(bases.get(name, ())) == 1 and not _FILE_NAME.search(rest.split("?", 1)[0]):
            found.add(next(iter(bases[name])) + _PLACEHOLDER.sub("{id}", rest))
    return sorted(found)


_SLOT = re.compile(r"\{\{[^}]*\}\}|\{[A-Za-z_]\w*\}")


def slot_path(path: str) -> str:
    """A path as the agent's validator compares paths (`_norm(path, False)` in validate/common.py, keep
    the two the same): no host and no query, and a segment with a `{...}` is `{}`."""
    path = split_target(path.split("?", 1)[0])[1]
    return "/".join("{}" if _SLOT.search(seg) else seg for seg in path.split("/"))


def find_bundle_routes(js: str) -> list[str]:
    """The route patterns of the app's router table (`{path:"events/:slug",...}`), without the empty
    and the `**` routes. A `${...}` in a route is `:param`. An Angular route never starts with `/`, so
    `{path:"/assets/x.json"}` (an animation's options) is not one, nor is a file name."""
    routes = {_PLACEHOLDER.sub(":param", m[1]) for m in _ROUTE.findall(js)}
    return sorted(r for r in routes if r and r != "**" and not r.startswith("/") and not _FILE_NAME.search(r))


_is_sensitive_key = is_sensitive_key


def _scrub_value(text: str) -> str:
    return _JWT_RE.sub("REDACTED", _BEARER_RE.sub("REDACTED", text))


def _kv_sub(m: re.Match) -> str:
    quote = m.group(2)[:1]
    if quote in ("\"", "'"):
        return f"{m.group(1)}{quote}REDACTED{quote}"
    return f"{m.group(1)}REDACTED"


def _inline_pair_sub(m: re.Match) -> str:
    if not _is_sensitive_key(unquote_plus(m.group(1))):
        return m.group(0)
    quote = m.group(2)[:1]
    if quote in ("\"", "'"):
        return f"{m.group(1)}={quote}REDACTED{quote}"
    return f"{m.group(1)}=REDACTED"


def _tag_sub(m: re.Match) -> str:
    tag = m.group(0)
    name = _TAG_NAME_RE.search(tag)
    if name is None or not _is_sensitive_key(next(g for g in name.groups() if g is not None)):
        return tag
    return _TAG_VALUE_RE.sub(_kv_sub, tag)


def _redact_inline(text: str) -> str:
    """Redact secrets written inside free text: `token=...` pairs (a URL inside a JSON string)
    and the value of an HTML input (or meta) whose name is a secret name."""
    return _INLINE_PAIR_RE.sub(_inline_pair_sub, _TAG_RE.sub(_tag_sub, text))


def _scrub_text(text: str) -> str:
    """Every free-text rule: `token: x` / `csrfToken = 'x'` pairs, key=value pairs, input and meta
    tags, Bearer and JWT values. Used on text bodies, form values and every JSON string."""
    return _scrub_value(_redact_inline(_KV_RE.sub(_kv_sub, text)))


def _redact_json(value, budget: list[int] | None = None):
    """Redact a parsed JSON value. All its strings share one scrub budget of _SCRUB_WINDOW
    characters, taken in the order json.dumps writes them: once the strings so far fill the
    budget, everything after them lies beyond the 2000-character sample, so it is emptied
    instead of scrubbed. This keeps a 2 MB answer of many strings as fast as one text body."""
    if budget is None:
        budget = [_SCRUB_WINDOW]
    if isinstance(value, dict):
        return {
            k: ("REDACTED" if _is_sensitive_key(str(k)) else _redact_json(v, budget))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_json(v, budget) for v in value]
    if isinstance(value, str):
        part = value[:budget[0]]
        budget[0] -= len(part)
        return _scrub_text(part) if part else ""
    return value


def _form_sample(pairs: list[tuple[str, str | None]]) -> str:
    """`k=v&...`: a secret name's value REDACTED, every other value scrubbed, a file part `<file>`, cut to 2000
    characters. Pairs past the cut are not scrubbed, so a big multipart body stays fast."""
    out, size = [], 0
    for k, v in pairs:
        if size > SAMPLE_LIMIT:
            break
        value = ("REDACTED" if _is_sensitive_key(k) else "<file>" if v is None
                 else quote_plus(_scrub_text(v[:_SCRUB_WINDOW])))
        out.append(f"{quote_plus(k)}={value}")
        size += len(out[-1]) + 1
    return truncate("&".join(out))


def _redacted_sample(body: str | None, content_type: str | None) -> str | None:
    """Redact secret values then truncate to 2000 chars. Never stores a raw secret-bearing body."""
    if body is None:
        return None
    if _media(content_type).startswith("multipart/"):
        pairs = multipart_pairs(body, content_type)
        return None if pairs is None else _form_sample(pairs)
    text = body.strip()
    if text[:1] in ("{", "["):
        try:
            # letters stay letters: as \u05e9 one Hebrew letter takes 6 of the 2000 characters (half a pair, "\ud800", is no letter)
            plain = json.dumps(_redact_json(json.loads(text)), ensure_ascii=False)
            return truncate(plain.encode("utf-8", "replace").decode("utf-8"))
        except (ValueError, RecursionError):  # not JSON, or nested too deep: treat as text
            pass
        text = text[:_SCRUB_WINDOW]
    else:
        cut = len(text) > _SCRUB_WINDOW
        text = text[:_SCRUB_WINDOW]  # cut before any regex runs
        if cut and "&" in text:
            # the last pair of a cut body may be cut too (its name or value): left out, so no reader takes it as whole (#749)
            text = text[:text.rindex("&")]
        if _FORM_RE.match(text):
            return _form_sample(parse_qsl(text, keep_blank_values=True))
    return truncate(_scrub_text(text))


def _redact_full_url(url: str) -> str:
    url = redact_url(url)
    parts = urlsplit(url)
    if not parts.query:
        return url
    pieces = []
    for piece in re.split(r"([&;])", parts.query):
        key, sep, _ = piece.partition("=")
        pieces.append(f"{key}=REDACTED" if sep and _is_sensitive_key(unquote_plus(key)) else piece)
    return urlunsplit(parts._replace(query="".join(pieces)))


# Public name for other packages (the explorer); the scanner itself keeps using _redact_full_url.
redact_full_url = _redact_full_url


def _too_big(headers: dict[str, str], limit: int) -> bool:
    try:
        return int(headers.get("content-length", "0")) > limit
    except ValueError:
        return False


def _origin(url: str) -> tuple[str, str]:
    p = urlsplit(url)
    return (p.scheme, p.netloc)


_HEADER_NAME_RE = re.compile(r"^[a-z0-9!#$&'*+.^_`|~-]{1,128}$")


def _origin_text(url: str) -> str:
    """`scheme://host[:port]` of a URL, without any user:password@."""
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc.rpartition('@')[2]}".lower()


def _cookie_names(header: str | None) -> list[str]:
    """Names in a `Cookie` request header (`a=1; b=2` -> [a, b]). Values are never kept."""
    names = set()
    for piece in (header or "").split(";"):
        name, sep, _ = piece.partition("=")
        name = name.strip()
        if sep and name and len(name) <= 256:  # a piece without "=" is a bare value, not a name
            names.add(name)
    return sorted(names)


# The browser's network clock and the page's Date.now() can differ by a ms or so (#507)
_START_SLACK_MS = 5


def _started_after(since: float | None, start: float) -> bool:
    return since is None or not start or start >= since - _START_SLACK_MS


class NetworkRecorder:
    def __init__(self, page: Page, ids: IdAllocator, merge_repeats: bool = False,
                 read_post: Callable[[str, str, str | None, str | None], bool] | None = None) -> None:
        self._page = page
        # The explorer's read_posts rule (method, url, body, content type), run on the whole body before the scrub:
        # an item it holds gets "read_post": True, which the explorer turns into its role and takes off (#712).
        self._read_post = read_post
        # The scanner merges repeated GETs (below); the explorer records every copy and lists a
        # repeat once in its step itself.
        self._merge_repeats = merge_repeats
        self._ids = ids
        self._trigger = "page_load:p1"
        self._items: list[dict] = []
        self._scripts: list[tuple[str, str]] = []
        self._script_urls: set[str] = set()
        self._scripts_total = 0
        self._started: dict = {}
        # API calls whose recording raised: (method, redacted url, exception name).
        self._failures: list[tuple[str, str, str]] = []
        page.on("request", self._on_start)
        page.on("requestfinished", self._on_finished)
        page.on("requestfailed", self._on_failed)
        self._abandoned: set = set()
        # Auth facts: values held in memory only, matched and forgotten at the end of the scan.
        self.auth = AuthTracker()
        # The submit window (see `open_submit_window`): the open window's number, or None, and for
        # each window not yet closed the (id, start time) of the calls recorded so far.
        self._window: int | None = None
        self._windows = 0
        self._window_ids: dict[int, list[tuple[str, float]]] = {}
        # #670: each closed window's `since`, and the calls of one that finished later (item id -> window).
        self._closed: dict[int, float | None] = {}
        self.late: dict[str, int] = {}
        # #670: the field the crawler changes now (`_Forms.changing`), the step each call started in, and
        # the (item, step, body) of each answered call of a step, until `_Forms.note_filled` reads them.
        self.fill_step: dict | None = None
        self._fill_of: dict = {}
        self.fill_answers: list[tuple[dict, dict, str]] = []
        # The item `_handle` recorded for each request, by request (not by order: recording one call
        # waits on Playwright, and another call's event may run in between).
        self._item_of: dict = {}
        # When the last API call started (time.monotonic()), for `wait_quiet`.
        self._last_start: float | None = None
        # GETs recorded since the last drain outside a submit window, (trigger, url, status, answer
        # hash) -> item id: the same read sent again by the same step with the same answer is kept once
        # (#327: a loading loop sent one GET 499 times). Another step keeps its own copy, so its
        # request_ids still show it.
        self._gets_seen: dict[tuple, str] = {}

    def set_trigger(self, trigger: str) -> None:
        self._trigger = trigger

    def open_submit_window(self) -> int:
        """Called right before the crawler clicks a form's submit (the page has settled). Every
        API call that starts from now on is the submit's, until `close_submit_window`, or until the
        page starts loading another document (a native submit, a script's redirect): the reads of
        the next page are that page's, not the submit's. Returns the window's number."""
        self._windows += 1
        self._window = self._windows
        self._window_ids[self._window] = []
        return self._window

    def close_submit_window(self, window: int, since: float | None = None) -> set[str]:
        """The ids of the API calls recorded in `window` (call it after the page settled). A call
        of the window that finishes later is kept in `late` (#670). `since` (wall-clock ms, the moment the page
        saw the click or submit event): a call that started before it does not count either (it
        started while Playwright's click still waited for the button); a call whose start time
        Playwright did not give (0) is kept. The start time comes from the browser's network side and
        `since` from the page's Date.now(): `_START_SLACK_MS` lets a call sent in the same moment as the
        click count even when the two differ by a ms or so (#507)."""
        if self._window == window:
            self._window = None
        self._closed[window] = since
        return {i for i, start in self._window_ids.pop(window, []) if _started_after(since, start)}

    def wait_quiet(self, quiet_ms: int, cap_ms: int) -> None:
        """Wait until no API call has started for `quiet_ms` and none is in flight, at most `cap_ms`
        (a page that polls is never quiet). Called after filling a form and before clicking its
        submit, so a suggestion a moment after typing (a debounce, often 300 to 500 ms) has started
        and finished before the click, and is not counted as the submit's."""
        start = time.monotonic()
        while time.monotonic() - start < cap_ms / 1000:
            last = max(start, self._last_start or start)
            if time.monotonic() - last >= quiet_ms / 1000 and not self._pending():
                return
            self._page.wait_for_timeout(50)

    def drain(self) -> list[dict]:
        items, self._items = self._items, []
        self._gets_seen.clear()  # drained traffic may be thrown away: a load done again keeps its reads
        return items

    def _pending(self) -> list:
        return [r for r in self._started
                if r not in self._abandoned and r.resource_type in ("xhr", "fetch")
                and not is_noise(r.url, r.resource_type)]

    def has_pending(self) -> bool:
        """An XHR/fetch request is still in flight (one already given up on does not count)."""
        return bool(self._pending())

    def wait_idle(self, timeout_ms: int, deadline: float | None = None) -> list[str]:
        """Wait (bounded) for in-flight XHR/fetch requests to finish.

        Playwright's "networkidle" returns at once when it already fired for the
        page load, so a slow answer to a click/submit would be missed. Returns
        "METHOD url" for requests still pending at the deadline; each is waited
        for only once, so a long-poll cannot slow every later step.

        `timeout_ms` counts the 50 ms sleeps asked for, not the time they took: when
        Playwright delivers events slowly, one sleep can take much longer. `deadline`
        (a `time.monotonic()` value) is an extra wall-clock bound, checked before each
        sleep, so the call ends at most one sleep after it.
        """
        waited = 0
        while (self._pending() and waited < timeout_ms
               and (deadline is None or time.monotonic() < deadline)):
            self._page.wait_for_timeout(50)
            waited += 50
        late = self._pending()
        self._abandoned.update(late)
        return [f"{r.method} {_redact_full_url(r.url)}" for r in late]

    def has_abandoned(self) -> bool:
        """True once a request was given up on: "networkidle" will never fire again
        while it is open, so waiting for it would only burn the timeout."""
        return any(r in self._started for r in self._abandoned)

    def scripts(self) -> list[tuple[str, str]]:
        return list(self._scripts)

    def take_failures(self) -> list[tuple[str, str, str]]:
        """API calls that could not be recorded since the last call, as
        (method, redacted url, exception name). Kept apart from `drain()`, which also
        throws traffic away, so a failure is never discarded with it."""
        failures, self._failures = self._failures, []
        return failures

    # -- internals ---------------------------------------------------------
    def _loads_a_document(self, request) -> bool:
        """The page's main frame starts loading another document."""
        try:
            return request.is_navigation_request() and request.frame == self._page.main_frame
        except Exception:  # a request with no frame (a service worker's)
            return False

    def _on_start(self, request) -> None:
        if (self._window is not None or self.fill_step is not None) and self._loads_a_document(request):
            self._window = self.fill_step = None  # what the next document asks for is not the submit's or the field's
        self._started[request] = (self._trigger, self._window)
        if self.fill_step is not None:
            self._fill_of[request] = self.fill_step
        try:
            if request.resource_type in ("xhr", "fetch") and not is_noise(request.url, request.resource_type):
                self._last_start = time.monotonic()
        except Exception:
            pass

    def _on_finished(self, request) -> None:
        trigger, window = self._started.pop(request, (self._trigger, None))
        try:
            self._handle(request, trigger, window)
        except Exception as exc:  # never let an odd request crash the scan, nor vanish silently
            self._note_failure(request, exc)
        self._fill_of.pop(request, None)
        item_id = self._item_of.pop(request, None)  # this request's own item, if it got one
        if item_id is not None and window is not None:
            try:
                start = float((request.timing or {}).get("startTime") or 0)
            except Exception:
                start = 0.0
            if window in self._window_ids:
                self._window_ids[window].append((item_id, start))
            elif window in self._closed and _started_after(self._closed[window], start):
                self.late[item_id] = window

    def _keep(self, request, item: dict) -> None:
        """Add `item` (recorded for `request`) to the items; note it as that request's own."""
        self._items.append(item)
        self._item_of[request] = item["id"]

    def _note_failure(self, request, exc: Exception) -> None:
        try:
            url, rtype = request.url, request.resource_type
            if rtype not in ("xhr", "fetch") or is_noise(url, rtype):
                return  # only an API call would have become a `requests[]` item
            self._failures.append((request.method, _redact_full_url(url), type(exc).__name__))
        except Exception:
            pass

    def _on_failed(self, request) -> None:
        self._started.pop(request, None)  # blocked or aborted: nothing was answered
        self._fill_of.pop(request, None)

    def _handle(self, request, trigger: str, window: int | None = None) -> None:
        url = request.url
        rtype = request.resource_type
        if is_noise(url, rtype):
            return
        response = request.response()
        if response is None:
            return
        resp_headers = response.headers
        resp_type = resp_headers.get("content-type")
        limit = MAX_SCRIPT if rtype == "script" else MAX_BODY
        body = None
        if not _too_big(resp_headers, limit):
            try:
                body = response.text()
            except Exception:
                body = None
        if body is not None and len(body) > limit:
            body = None
        if rtype == "script":
            self._maybe_script(request, url, resp_type, body)
            return
        if rtype not in ("xhr", "fetch"):
            return
        try:
            headers = request.all_headers()
        except Exception:
            headers = request.headers
        req_body = post_text(request)  # None over MAX_BODY
        req_type = headers.get("content-type")

        seen = None
        step = self._fill_of.get(request)
        # Looked up after the last wait on Playwright (#694): an equal GET cannot be recorded between this look
        # and the write of `_gets_seen` below.
        # A submit window keeps every copy: the one that started before the click does not count.
        if self._merge_repeats and request.method == "GET" and body is not None and window is None:
            answer = hashlib.sha256(body.encode("utf-8", "surrogatepass")).digest()
            seen = (trigger, url, response.status, answer, step and step["field"])  # #670: each field its own copy
            if seen in self._gets_seen:
                # Not recorded again, but its answer may hand out a new pass in a header (auth facts).
                self.auth.add_answer(self._gets_seen[seen], "GET", path_template(url), body, resp_type,
                                     resp_headers)
                return

        item = self._item(request.method, url, headers, req_body, req_type, trigger,
                          response.status, body, resp_type)
        self._keep(request, item)
        if step is not None:
            item["fill_source"] = {"field": step["field"]}
            if body is not None:
                self.fill_answers.append((item, step, body))
        if seen is not None:
            self._gets_seen[seen] = item["id"]
        self.auth.add_answer(item["id"], request.method, item["path_template"], body, resp_type,
                             resp_headers)

    def _item(self, method: str, url: str, headers: dict, req_body: str | None, req_type: str | None,
              trigger: str, status: int, body: str | None, resp_type: str | None,
              not_sent: bool = False) -> dict:
        item = {
            "id": self._ids.next("r"),
            "method": method,
            "url": _redact_full_url(url),
            "path_template": path_template(url),
            "query": {k: ["REDACTED" if _is_sensitive_key(k) else _scrub_value(v) for v in vs]
                      for k, vs in split_query(url).items()},
            "request_headers": sanitize_headers(headers),
            "content_type": req_type,
            "request_body_sample": _redacted_sample(req_body, req_type),
            "status": status,
            "response_sample": _redacted_sample(body, resp_type),
            "inferred_schema": {
                "request": infer_schema(req_body, req_type),
                "response": cap_schema(infer_schema(body, resp_type)),  # #369: the request side feeds tool inputs, never cut
            },
            "triggered_by": trigger,
            "auth_required": status in (401, 403),
        }
        if not_sent:
            item["not_sent"] = True
        if self._read_post is not None and method.upper() == "POST" and self._read_post(method, url, req_body, req_type):
            item["read_post"] = True
        graphql = graphql_operations(method, url, req_body, req_type)   # #496: from the whole body, not the cut sample
        if graphql:
            item["graphql"] = graphql
        # Secret headers: their names go in the site-map; their values only to the auth tracker.
        secret = {}
        for name, value in headers.items():
            lname = name.lower()
            if lname != "cookie" and is_sensitive_header(lname) and _HEADER_NAME_RE.match(lname):
                secret[lname] = value
        if secret:
            item["secret_headers"] = sorted(secret)
        cookies = _cookie_names(next((v for k, v in headers.items() if k.lower() == "cookie"), None))
        if cookies:
            item["sent_cookies"] = cookies
        origin = _origin_text(url)
        for lname, value in secret.items():
            self.auth.hold(item["id"], lname, value, status, origin)
        return item

    def record_not_sent(self, method: str, url: str, headers: dict, req_body: str | None,
                        trigger: str) -> str | None:
        """A write the page tried to make during a dry run. The scanner's guard aborted it, so
        it never reached the site: no answer (status 0). Kept so the real body is known.
        Returns the new item's id (None when nothing was recorded)."""
        if is_noise(url, "fetch"):
            return None
        if req_body is not None and len(req_body) > MAX_BODY:
            req_body = None
        try:
            item = self._item(method, url, headers, req_body, headers.get("content-type"),
                              trigger, 0, None, None, not_sent=True)
        except Exception as exc:
            self._failures.append((method, _redact_full_url(url), type(exc).__name__))
            return None
        self._items.append(item)
        return item["id"]

    def _maybe_script(self, request, url: str, resp_type: str | None, body: str | None) -> None:
        if body is None:
            return
        if not any(t in _media(resp_type) for t in _JS_TYPES) and not urlsplit(url).path.endswith(".js"):
            return
        try:
            page_origin = _origin(request.frame.url or self._page.url)
        except Exception:
            page_origin = _origin(self._page.url)
        if _origin(url) != page_origin or url in self._script_urls:
            return
        if self._scripts_total + len(body) > MAX_SCRIPTS_TOTAL:
            return
        self._script_urls.add(url)
        self._scripts_total += len(body)
        self._scripts.append((_redact_full_url(url), body))
