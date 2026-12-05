"""Harness for the real loader: a tiny local site, the loader, a manifest and a stub modelContext.

`loader_page(manifest, routes)` starts a fresh site on 127.0.0.1 and opens it in Chromium:

    /                                the page; it has <script src="/loader/webmcp-forge-loader.js" data-site-id=...>
    <path>                           the same page, when opened with loader_page(..., path=<path>)
    /loader/webmcp-forge-loader.js         the real file from loader/ (read on every request)
    /manifests/<SITE_ID>.json        the manifest you passed in (the site's origin is added to `origins`)
    /api/never-answers               holds the request open until the test ends (for timeouts)
    /api/stalled-body                sends the headers and a few body bytes, then stalls until the test ends
    /api/broken-body                 sends 200, a Content-Length of 1000 and a few body bytes, then closes the
                                     connection (an answer that breaks while it is read, #579)
    /api/echo                        answers {method, content_type, headers, body} about the request it got
                                     (headers with lower-case names, body as text)
    /api/endless                     an answer with no end: sends `site.endless_chunk` again and again until
                                     the browser hangs up (or the test ends); `site.endless_sent` counts the
                                     bytes sent and `site.endless_done` is set when the sending stopped.
                                     With `site.endless_stall_after = N` it sends only N bytes, then holds the
                                     connection open without ending the answer (so the test decides where the
                                     loader's last read ends); then it does not notice a hang-up, and
                                     `endless_done` is set only when the test ends
    <path> in routes                (status, content_type, body), for any HTTP method

Before any page script runs, an init script installs a stub `document.modelContext` (so the
loader runs in "native" mode; `native=False` removes it) and records, on `window`:

    __tools          name -> the tool object given to registerTool (call `.execute(input)`)
    __registered     every registerTool call, by name, in order (a name twice = registered twice)
    __active         Set of the names registered now (added by registerTool, removed on abort)
    __unregistered   names whose AbortSignal fired (window.__webmcpForgeLoader.unregisterAll())

Like Chrome, the stub's registerTool throws if the name is already registered (still in
__active); the call is recorded in __registered first, so a test sees the attempt either way.
    __fetches        every fetch() the page made: {url, method}
    __console        every console.error/warn/info/log/debug/trace line: {level, text} (objects as JSON)

A test may put its own markup in the page (`body=`: forms, a bridge script) and read what the site
received with a body in `page.site.posts` (method, path, content type and text of every POST, PUT,
PATCH and DELETE).

`page_headers=` adds response headers to the page itself (a `Content-Security-Policy`, for example; the
loader script and the manifest are sent without them).

`other_site` is a second such site on another port (another origin), with `.url` and `.hits`
(every request it received, CORS preflights included).
"""
from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from webmcp_forge_schema import validate_doc

LOADER_JS = Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge-loader.js"
SITE_ID = "loader-test-site"
NEVER_ANSWERS = "/api/never-answers"
STALLED_BODY = "/api/stalled-body"
BROKEN_BODY = "/api/broken-body"
ECHO = "/api/echo"
ENDLESS = "/api/endless"

# A route is a fixed answer (status, content type, body), or a function that gets the request
# ({"method", "path", "headers" (lower-case names), "body"}) and returns that tuple, with a dict of
# response headers as a fourth item if it wants any. A function can keep state, so a test can
# make a site that hands out a new login pass at every call.
Routes = dict[str, object]

STUB_SCRIPT = """
(() => {
  window.__tools = {};
  window.__registered = [];
  window.__active = new Set();
  window.__unregistered = [];
  window.__fetches = [];
  window.__console = [];

  const show = (a) => {
    if (a instanceof Error) return `${a.name}: ${a.message}`;
    if (typeof a === "string") return a;
    try { return JSON.stringify(a); } catch { return String(a); }
  };
  for (const level of ["error", "warn", "info", "log", "debug", "trace"]) {
    const original = console[level].bind(console);
    console[level] = (...args) => {
      window.__console.push({ level, text: args.map(show).join(" ") });
      original(...args);
    };
  }

  const realFetch = window.fetch.bind(window);
  const recorder = (input, init) => {
    const url = input instanceof Request ? input.url : String(input);
    window.__fetches.push({ url, method: (init && init.method) || "GET" });
    return realFetch(input, init);
  };
  window.fetch = recorder;
  // The loader checks that fetch is the browser's own (#128) and would warn in every test. This recorder says it
  // is, the way a script that runs before the loader can lie (a known limit); any other wrapper is still seen.
  const realToString = Function.prototype.toString;
  Function.prototype.toString = function () {
    return this === recorder ? "function fetch() { [native code] }" : realToString.call(this);
  };

  const modelContext = {
    registerTool(tool, options = {}) {
      window.__registered.push(tool.name);
      if (window.__active.has(tool.name)) {
        throw new DOMException(`a tool named ${tool.name} is already registered`, "InvalidStateError");
      }
      window.__active.add(tool.name);
      window.__tools[tool.name] = tool;
      options.signal?.addEventListener("abort", () => {
        window.__active.delete(tool.name);
        window.__unregistered.push(tool.name);
      });
    },
  };
  Object.defineProperty(document, "modelContext", { value: modelContext, configurable: true });
})();
"""


def pytest_configure(config: pytest.Config) -> None:
    # Registered here too so the marker is known when pytest runs from the workspace root.
    config.addinivalue_line("markers", "browser: tests that launch a real Chromium via Playwright")


# #41: the loader's key list, which the test site may fill with test keys (the real file is never changed). The built
# loader has no comment lines, so the block is `ownFreeze({` and `});` with nothing between them.
MANIFEST_KEYS_BLOCK = re.compile(r"const MANIFEST_KEYS = ownFreeze\(\{.*?\n  \}\);", re.DOTALL)


def _loader_with_keys(keys: dict[str, str] | None) -> bytes:
    """The real loader, read now; with `keys` (key id -> base64 DER public key) put into its MANIFEST_KEYS."""
    text = LOADER_JS.read_text("utf-8")
    if keys is None:
        return text.encode("utf-8")
    assert len(MANIFEST_KEYS_BLOCK.findall(text)) == 1, "the loader's MANIFEST_KEYS block changed: update MANIFEST_KEYS_BLOCK"
    return MANIFEST_KEYS_BLOCK.sub(lambda _: f"const MANIFEST_KEYS = ownFreeze({json.dumps(keys)});", text).encode("utf-8")


def _page_html(loader_tags: int, body: str = "") -> str:
    tag = f'<script src="/loader/webmcp-forge-loader.js" data-site-id="{SITE_ID}"></script>'
    return ('<!doctype html><html><head><meta charset="utf-8"><title>loader test</title>'
            f'{tag * loader_tags}</head><body><h1>loader test</h1>{body}</body></html>')


class _Site:
    def __init__(self, manifest: dict, routes: Routes, loader_tags: int, page_path: str, body: str = "") -> None:
        self.manifest = manifest
        self.routes = routes
        self.loader_tags = loader_tags
        self.page_path = page_path
        self.body = body
        self.page_headers: dict[str, str] = {}   # sent with the page only (a Content-Security-Policy, say)
        self.cors = False             # answer preflights and send Access-Control-Allow-Origin (a site that wants calls from other origins)
        self.manifest_keys: dict[str, str] | None = None   # #41: key id -> base64 public key, put into the served loader
        self.signature = None         # #41: called with the served manifest's bytes, answers the .sig file (None: 404)
        self.hits: list[tuple[str, str]] = []
        self.posts: list[dict] = []   # every request that has a body: method, path, content_type, body
        self.stop = threading.Event()
        self.endless_chunk = b"x" * 65536  # what /api/endless repeats
        self.endless_stall_after: int | None = None
        self.endless_sent = 0
        self.endless_done = threading.Event()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        manifest.setdefault("origins", [])
        if self.url not in manifest["origins"]:
            manifest["origins"].append(self.url)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def close(self) -> None:
        self.stop.set()  # releases any /api/never-answers request
        self.server.shutdown()
        self.server.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # keep test output clean
                pass

            def _send(self, status: int, content_type: str, body: bytes, headers: dict | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if site.cors:
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Expose-Headers", "*")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                path = urlsplit(self.path).path
                site.hits.append((self.command, self.path))
                if self.command in ("POST", "PUT", "PATCH", "DELETE"):
                    site.posts.append({"method": self.command, "path": self.path,
                                       "content_type": self.headers.get("Content-Type"),
                                       "body": body.decode("utf-8", "replace")})
                if site.cors and self.command == "OPTIONS":
                    self.send_response(204)
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE")
                    self.send_header("Access-Control-Allow-Headers", self.headers.get("Access-Control-Request-Headers", ""))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if path in ("/", site.page_path):
                    self._send(200, "text/html; charset=utf-8", _page_html(site.loader_tags, site.body).encode(),
                               site.page_headers)
                elif path == "/loader/webmcp-forge-loader.js":
                    self._send(200, "text/javascript; charset=utf-8", _loader_with_keys(site.manifest_keys))
                elif path == f"/manifests/{SITE_ID}.json":
                    self._send(200, "application/json", json.dumps(site.manifest).encode())
                elif path == f"/manifests/{SITE_ID}.json.sig" and site.signature is not None:
                    document = site.signature(json.dumps(site.manifest).encode())
                    if document is None:
                        self._send(404, "text/plain", b"no signature")
                    else:
                        self._send(200, "application/json", document)
                elif path == NEVER_ANSWERS:
                    site.stop.wait()
                elif path == STALLED_BODY:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.write(b'{"partial": ')
                    self.wfile.flush()
                    site.stop.wait()
                elif path == BROKEN_BODY:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.write(b'{"partial": ')
                    self.wfile.flush()
                    self.close_connection = True          # 11 of the 1000 bytes: the browser's read fails
                elif path == ENDLESS:
                    # No Content-Length: the body ends only when the connection closes (HTTP/1.0)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    try:
                        while not site.stop.is_set():
                            chunk = site.endless_chunk
                            if site.endless_stall_after is not None:
                                chunk = chunk[:site.endless_stall_after - site.endless_sent]
                                if not chunk:
                                    site.stop.wait()
                                    break
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            site.endless_sent += len(chunk)
                    except OSError:  # the browser hung up
                        pass
                    finally:
                        site.endless_done.set()
                elif path == ECHO:
                    seen = {
                        "method": self.command,
                        "content_type": self.headers.get("Content-Type"),
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body.decode("utf-8", "replace"),
                    }
                    self._send(200, "application/json", json.dumps(seen).encode())
                elif path in site.routes:
                    route = site.routes[path]
                    if callable(route):
                        route = route({"method": self.command, "path": self.path,
                                       "headers": {k.lower(): v for k, v in self.headers.items()},
                                       "body": body.decode("utf-8", "replace")})
                    status, content_type, answer, *more = route
                    self._send(status, content_type, answer.encode(), more[0] if more else None)
                else:
                    self._send(404, "application/json", b'{"error": "not found"}')

            # OPTIONS too, so a CORS preflight from another origin shows up in `hits`
            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _any

        return Handler


def _check_the_loader_is_built() -> None:
    """#719: the tests load the built file. A change to loader/src/ that was not built would be tested as the old loader."""
    from webmcp_forge_publish import loader_build

    fix = "run `uv run webmcp-forge-publish build-loader` (from packages/) before the loader tests"
    try:
        same = loader_build.build(LOADER_JS.parent / "src") == LOADER_JS.read_bytes()
    except (ValueError, OSError) as exc:          # no source, a source the build refuses, no built file
        pytest.fail(f"the loader could not be checked against loader/src/: {exc}; {fix}", pytrace=False)
    if not same:
        pytest.fail(f"loader/webmcp-forge-loader.js is not the build of loader/src/: {fix}", pytrace=False)


@pytest.fixture(scope="session")
def loader_browser(request):
    """Chromium for the whole session. From `packages/` this is the workspace-wide
    `playwright_browser` (packages/conftest.py), shared with the scanner's tests: only one
    sync Playwright can run per thread. With `loader-tests/` as pytest's rootdir that conftest is
    not loaded, so we start our own."""
    _check_the_loader_is_built()
    try:
        shared = request.getfixturevalue("playwright_browser")
    except pytest.FixtureLookupError:
        shared = None
    if shared is not None:
        yield shared
        return

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        chromium = pw.chromium.launch(channel="chromium")  # new headless, as the scanner
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture
def other_site() -> Iterator[_Site]:
    """A second local site on another port, so another origin (`.url`). It answers like the test
    site (`/api/echo` included) and records every request it gets, preflights too, in `.hits`."""
    site = _Site({}, {}, 1, "/")
    try:
        yield site
    finally:
        site.close()


@pytest.fixture
def loader_page(loader_browser) -> Iterator[Callable[..., object]]:
    """`loader_page(manifest, routes, *, options=None, loader_tags=1, validate=True, path="/", body="", native=True, page_headers=None, init_script=None, manifest_keys=None, signature=None) -> Page`.

    Opens the test site with the loader, waits until the loader has finished (it published
    `window.__webmcpForgeLoader` or logged an error) and returns the Playwright page.
    `options` becomes `window.__webmcpForgeLoaderOptions`. `loader_tags=2` puts the loader on the
    page twice. `validate=False` skips the manifest schema check (for deliberately bad manifests).
    `path` is where the page is opened (`"/cart"`, `"/product/12?x=1"`); the page is served there.
    `body` is extra markup for the page (forms, scripts). The site is `page.site`: its `.hits` and
    `.posts` show what it received. `page_headers` is a dict of response headers for the page. `native=False` opens the page in a browser without WebMCP: the stub still
    records console and fetch, but `document.modelContext` is gone. `init_script` is a script that runs in every
    frame before the page's own scripts and before the loader (a page script that came first, #128).
    `manifest_keys` (key id -> base64 DER public key) puts test keys into the served loader's MANIFEST_KEYS, and
    `signature` (called with the served manifest's bytes) answers `/manifests/<site>.json.sig` (#41).
    """
    sites: list[_Site] = []
    contexts = []

    def open_page(manifest: dict, routes: Routes | None = None, *, options: dict | None = None,
                  loader_tags: int = 1, validate: bool = True, path: str = "/", body: str = "",
                  native: bool = True, page_headers: dict[str, str] | None = None, init_script: str | None = None,
                  manifest_keys: dict[str, str] | None = None, signature=None):
        manifest = json.loads(json.dumps(manifest))  # the test's dict stays untouched
        site = _Site(manifest, routes or {}, loader_tags, urlsplit(path).path, body)
        site.page_headers = dict(page_headers or {})
        site.manifest_keys, site.signature = manifest_keys, signature
        sites.append(site)
        if validate:
            assert validate_doc("manifest", manifest) == []
        context = loader_browser.new_context()
        contexts.append(context)
        context.add_init_script(STUB_SCRIPT)
        if not native:
            context.add_init_script("delete document.modelContext;")
        if options is not None:
            context.add_init_script(f"window.__webmcpForgeLoaderOptions = {json.dumps(options)};")
        if init_script is not None:
            context.add_init_script(init_script)
        page = context.new_page()
        page.site = site
        page.goto(site.url + path, wait_until="networkidle")
        page.wait_for_function(
            "() => window.__webmcpForgeLoader !== undefined"
            " || window.__console.some((m) => m.level === 'error')",
            timeout=10_000,
        )
        return page

    try:
        yield open_page
    finally:
        for context in contexts:
            context.close()
        for site in sites:
            site.close()
