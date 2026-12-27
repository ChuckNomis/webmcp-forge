"""The browser side of the check: Chromium with the real loader on the live site, and a guard that keeps it read-only.

A short story. The check opens `https://shop.example/menu` in a headless Chromium. A stand-in `document.modelContext`
(`page_stub.js`) is in place, and the real loader is added to the page. The loader fetches the manifest and registers
its tools in the stand-in. The check then asks the page: which tools did the loader register? How many elements does
this selector match? What does this read tool answer for this input?

The loader and the manifest are not fetched from the network by the page: this module answers the browser's
requests for them (Playwright `route`), from the bytes it was given. So the check tests exactly the manifest it
was handed, with exactly the loader it was handed, on a real page of the live site.

Three guards, all in `Session._route`:

- Only GET, HEAD and OPTIONS requests leave the browser. Any other method is refused and written down. So even
  if a tool or the page itself tried to POST, the site would not see it.
- The page can never reach the cloud's metadata addresses (169.254.x.x), where a cloud machine keeps its keys.
- A loader tag that the site already has is stopped, so the loader that runs is the one the check was given.

Dialogs ("Allow?" boxes of the loader, alerts of the page) are always dismissed: nobody says yes.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from webmcp_forge_drift.addresses import is_metadata_address

# A made-up address the loader and manifest are "served" from. The browser never really connects to it.
FAKE_BASE = "https://webmcp-forge-drift.test"
LOADER_PATH = "/loader/webmcp-forge-loader.js"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
LOADER_FILE_RE = re.compile(r"/(?:webmcp-forge|webmcp)-loader[^/]*\.js$")
# Chromium in a container: Fargate gives no way to make /dev/shm bigger, so keep temporary files out of it.
BROWSER_ARGS = ["--disable-dev-shm-usage"]
NAVIGATION_TIMEOUT_MS = 30_000
LOADER_WAIT_MS = 15_000
CALL_TIMEOUT_MS = 30_000

STUB = (Path(__file__).with_name("page_stub.js")).read_text("utf-8")
BLOCKED_MARK = "__drift_blocked__ "      # the same text as in page_stub.js

_PROBE = """([selector, within]) => {
  const plain = (root, sel) => [...(root instanceof Document ? Document.prototype.querySelectorAll : root instanceof DocumentFragment
    ? fragQuery : Element.prototype.querySelectorAll).call(root, sel)];
  // #560: as the loader: each ">>>" (not inside quotes, brackets or a /* comment */) goes into the open shadow root of
  // what the part before it found, read through the prototype as the loader reads it; a closed root finds nothing, and
  // every part is checked first (an empty or broken one is not valid, also after a host that is not there)
  const getter = (proto, name) => Object.getOwnPropertyDescriptor(proto, name).get;
  const shadowOf = getter(Element.prototype, "shadowRoot"), slotOf = getter(Element.prototype, "assignedSlot");
  const parentOf = getter(Node.prototype, "parentElement"), hostOf = getter(ShadowRoot.prototype, "host");
  const rootOf = Node.prototype.getRootNode, fragQuery = DocumentFragment.prototype.querySelectorAll;
  // as the loader: when the shadowRoot getter or a root's querySelectorAll is not the browser's, ">>>" finds nothing
  const own = (fn, name) => new RegExp(`^function ${name}\\\\(\\\\)\\\\s*\\\\{\\\\s*\\\\[native code\\\\]\\\\s*\\\\}$`).test(Function.prototype.toString.call(fn));
  const shadowsOwn = own(shadowOf, "get shadowRoot") && own(fragQuery, "querySelectorAll");
  const parts = (sel) => {
    if (!sel.includes(">>>")) return [sel];
    const out = [];
    let start = 0, quote = "", depth = 0;
    for (let i = 0; i < sel.length; i++) {
      const c = sel[i];
      if (c === "\\\\") i++;
      else if (quote) { if (c === quote) quote = ""; }
      else if (c === "/" && sel[i + 1] === "*") { const end = sel.indexOf("*/", i + 2); i = end < 0 ? sel.length : end + 1; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === "[") depth++;
      else if (c === "]") depth = Math.max(0, depth - 1);
      else if (depth === 0 && sel.startsWith(">>>", i)) { out.push(sel.slice(start, i)); start = i + 3; i += 2; }
    }
    return [...out, sel.slice(start)];
  };
  const query = (root, sel) => {
    const [first, ...inside] = parts(sel);
    for (const part of inside) plain(document.createDocumentFragment(), part);
    let found = plain(root, first);
    for (const part of inside) found = shadowsOwn ? found.flatMap((host) => { const shadow = shadowOf.call(host); return shadow ? plain(shadow, part) : []; }) : [];
    return found;
  };
  // the way up across shadow roots, as the loader's hidden check walks it (#560)
  const up = (node) => {
    const next = slotOf.call(node) ?? parentOf.call(node);
    if (next) return next;
    const root = rootOf.call(node);
    return root instanceof ShadowRoot ? hostOf.call(root) : null;
  };
  let root = document;
  if (within) {
    let forms;
    try { forms = query(document, within); } catch { return { noRoot: "invalid" }; }
    if (forms.length !== 1) return { noRoot: forms.length };
    root = forms[0];
  }
  let found;
  try { found = query(root, selector); } catch { return { invalid: true }; }
  const first = found[0];
  const group = found.length > 1 && found.every((el) => el instanceof HTMLInputElement && el.name === first.name
    && el.type === first.type && (el.type === "radio" || el.type === "checkbox"));
  // shown: what the loader's first look counts as shown (its hiding(), #463): a hidden twin of the one
  // shown match is left out. sameNameTwin: a form field whose hidden twin of the same name in the same form
  // would be sent too, which the loader refuses.
  const isShown = (el) => {
    for (let node = el; node; node = up(node)) {
      const look = getComputedStyle(node);
      if (Element.prototype.getAttribute.call(node, "aria-hidden") === "true") return false;
      if (look.display !== "contents" && Number(look.opacity) === 0) return false;   // a box-less wrapper draws no opacity
    }
    if (el.getClientRects().length === 0) return false;
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    return !(r.width <= 1 || r.height <= 1 || r.right <= 0 || r.bottom <= 0 || st.visibility === "hidden");
  };
  const shownOnes = found.filter(isShown);
  const one = shownOnes.length === 1 ? shownOnes[0] : null;
  const sameNameTwin = Boolean(one && one.name && one.form
    && found.some((el) => el !== one && el.name === one.name && el.form === one.form && !el.disabled));
  return { count: found.length, group, shown: shownOnes.length, sameNameTwin, isForm: first instanceof HTMLFormElement };
}"""

_CALL = """async ([name, input, timeoutMs]) => {
  const tool = window.__drift.tools[name];
  if (!tool) return { missing: true };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const answer = await tool.execute(input, { signal: controller.signal });
    return { result: JSON.parse(answer.content[0].text) };
  } catch (error) {
    return { threw: String((error && error.message) || error).slice(0, 300) };
  } finally {
    clearTimeout(timer);
  }
}"""


@contextmanager
def launched_browser(*, headless: bool = True) -> Iterator[Any]:
    """A Chromium of our own (headless unless `webmcp-forge-try --watch` asks for a window), closed at the end.
    Tests pass the shared one instead (one Playwright per thread)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch(args=BROWSER_ARGS, headless=headless)
        try:
            yield chromium
        finally:
            chromium.close()


def short(error: BaseException, limit: int = 200) -> str:
    return " ".join(str(error).split())[:limit]


@dataclass
class Probe:
    """What a selector matched on the page."""

    count: int = 0
    group: bool = False         # several radios or checkboxes with one name: the loader fills those as one field
    shown: int = 0              # how many of the matches a person can see; several matches with one shown is a hidden twin (#463)
    same_name_twin: bool = False  # the one shown field has a hidden twin of the same name in its form: the loader refuses it
    is_form: bool = False
    invalid: bool = False       # not a valid CSS selector
    no_root: str | int | None = None   # for a field: the form around it was not found (how many matched), or its selector is invalid


class Session:
    """One Chromium context for one site: the loader and manifest are served from memory, writes are refused."""

    def __init__(self, browser: Any, *, site_url: str, site_id: str, manifest_bytes: bytes, loader_bytes: bytes,
                 navigation_timeout_ms: int = NAVIGATION_TIMEOUT_MS, loader_wait_ms: int = LOADER_WAIT_MS,
                 context_options: dict[str, Any] | None = None) -> None:
        self.site_url = site_url
        self.site_id = site_id
        self.manifest_bytes = manifest_bytes
        self.loader_bytes = loader_bytes
        self.navigation_timeout_ms = navigation_timeout_ms
        self.loader_wait_ms = loader_wait_ms
        self.blocked: list[str] = []           # "POST host/path" for every write the browser refused to send
        self.dialogs: list[str] = []
        self._page: Any = None
        # bypass_csp: the site's own policy would stop the stand-in's loader tag (it is not the site's script).
        # service_workers blocked: a worker could answer requests before the guard sees them.
        # context_options: extras for `webmcp-forge-try` (a viewport, video, locale); never the three safety settings above.
        self.context = browser.new_context(**{**(context_options or {}), "bypass_csp": True, "service_workers": "block",
                                              "accept_downloads": False})
        stub = STUB.replace("LOADER_URL", json.dumps(f"{FAKE_BASE}{LOADER_PATH}")).replace("SITE_ID", json.dumps(site_id))
        self.context.add_init_script(stub)
        self.context.route("**/*", self._route)

    # ---- the guard ----

    def _route(self, route: Any) -> None:
        try:
            self._decide(route)
        except PlaywrightError:      # the page went away while the request was being decided
            pass

    def _decide(self, route: Any) -> None:
        request = route.request
        parts = urlsplit(request.url)
        if request.url.startswith(FAKE_BASE + "/"):
            return self._serve(route, parts.path)
        if is_metadata_address(parts.hostname or ""):
            self.blocked.append(f"{request.method} {parts.hostname}{parts.path}")
            return route.abort("blockedbyclient")
        if LOADER_FILE_RE.search(parts.path):
            return route.abort("blockedbyclient")
        if self._refuses_write(request.method, request.url, request):
            self.blocked.append(f"{request.method} {parts.hostname}{parts.path}")
            return route.abort("blockedbyclient")
        return route.continue_()

    def _refuses_write(self, method: str, url: str, request: Any = None) -> bool:
        """The write rule of the check: only GET, HEAD and OPTIONS leave the browser. (`webmcp-forge-try` overrides this one rule.)"""
        return method not in SAFE_METHODS

    def _serve(self, route: Any, path: str) -> None:
        if path == LOADER_PATH:
            body, kind = self.loader_bytes, "text/javascript; charset=utf-8"
        elif path == f"/manifests/{self.site_id}.json":
            body, kind = self.manifest_bytes, "application/json; charset=utf-8"
        else:
            return route.fulfill(status=404, body=b"not found", headers={"Access-Control-Allow-Origin": "*"})
        route.fulfill(status=200, body=body, headers={"Content-Type": kind, "Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})

    # ---- pages ----

    def open(self, path: str, *, reuse: bool = False) -> "PageView":
        """Open `path` on the site, wait for the loader to finish, and return a view of the page.
        `reuse`: go to it in the page already open (one tab, one video) instead of opening a new tab."""
        if reuse and self._page is not None and not self._page.is_closed():
            page = self._page
        else:
            self.close_page()
            page = self.context.new_page()
            self._page = page
            page.on("dialog", self._dismiss)
            page.on("console", self._on_console)
        view = PageView(self, page, path)
        try:
            response = page.goto(self.site_url + path, wait_until="load", timeout=self.navigation_timeout_ms)
        except (PlaywrightError, PlaywrightTimeout) as error:
            view.error = short(error)
            return view
        view.status = response.status if response is not None else None
        view.final_url = page.url
        try:
            page.wait_for_function(
                "() => window.__webmcpForgeLoader !== undefined || window.__drift.lines.some((line) => line.level === 'error')",
                timeout=self.loader_wait_ms)
        except PlaywrightTimeout:
            view.loader_started = False
        except PlaywrightError as error:      # the page navigated away or closed under us
            view.error = short(error)
        return view

    def _dismiss(self, dialog: Any) -> None:
        self.dialogs.append(dialog.message[:200])
        try:
            dialog.dismiss()
        except PlaywrightError:
            pass

    def _on_console(self, message: Any) -> None:
        """A page reports a write it switched off itself (a beacon, a keepalive write; see page_stub.js)."""
        if message.text.startswith(BLOCKED_MARK) and len(self.blocked) < 500:
            self.blocked.append(message.text[len(BLOCKED_MARK):])

    def close_page(self) -> None:
        if self._page is not None:
            try:
                self._page.close()
            except PlaywrightError:
                pass
            self._page = None

    def close(self) -> None:
        self.close_page()
        try:
            self.context.close()
        except PlaywrightError:
            pass


@dataclass
class PageView:
    """One opened page: what the loader registered on it, and the questions the check asks it."""

    session: Session
    page: Any
    path: str
    status: int | None = None
    final_url: str = ""
    error: str | None = None            # the page could not be opened at all
    loader_started: bool = True         # False: the loader published nothing within the wait

    def registered(self) -> set[str]:
        try:
            return set(self.page.evaluate("() => Object.keys(window.__drift.tools)"))
        except PlaywrightError:
            return set()

    def has_own_loader_tag(self) -> bool | None:
        """Did the page itself have the loader's `<script data-site-id=...>` tag (before this check added its own)? `None`: not known."""
        try:
            value = self.page.evaluate("() => window.__drift ? window.__drift.ownTag : null")
        except PlaywrightError:
            return None
        return None if value is None else bool(value)

    def loader_lines(self) -> list[dict[str, str]]:
        try:
            return list(self.page.evaluate("() => window.__drift.lines"))
        except PlaywrightError:
            return []

    def probe(self, selector: str, within: str | None = None, *, wait_ms: int = 0, good=None) -> Probe:
        """Count what `selector` matches. With `wait_ms` and `good` (a function of the Probe), look again until `good`
        is true or the time is up: a page may draw its content a moment after the load."""
        waited = 0
        while True:
            raw = self.page.evaluate(_PROBE, [selector, within])
            probe = Probe(count=raw.get("count", 0), group=bool(raw.get("group")), shown=raw.get("shown", 0),
                          same_name_twin=bool(raw.get("sameNameTwin")), is_form=bool(raw.get("isForm")),
                          invalid=bool(raw.get("invalid")), no_root=raw.get("noRoot"))
            # A field whose form is missing is not waited for: the form's own check has already waited and said so.
            if good is None or good(probe) or probe.invalid or probe.no_root is not None or waited >= wait_ms:
                return probe
            self.page.wait_for_timeout(200)
            waited += 200

    def call(self, name: str, tool_input: dict[str, Any], timeout_ms: int = CALL_TIMEOUT_MS) -> dict[str, Any]:
        """Call a registered tool once. Returns the page's answer: {"result": ...}, {"threw": ...} or {"missing": True}.

        Only `check.py` calls this, and only for a tool that `classify.call_blocker` let through."""
        return self.page.evaluate(_CALL, [name, tool_input, timeout_ms])
