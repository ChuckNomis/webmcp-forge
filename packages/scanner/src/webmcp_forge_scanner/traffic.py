"""Capture and noise rules (`_Traffic`): which requests of a page the crawl records, and what it
reports as refused or not recorded (in-page blocks, page-load writes, sister hosts, static files).
"""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from webmcp_forge_schema.sites import same_site

from .payloads import redact_url
from .templating import path_template
from .guard import _BLOCK_LOG_KEY, _origin


_COLLECT_BLOCKS_JS = """
(key) => {
  try {
    const log = JSON.parse(sessionStorage.getItem(key) || "[]");
    sessionStorage.removeItem(key);
    return Array.isArray(log) ? log.slice(0, 100) : [];
  } catch (e) { return []; }
}
"""


# Meta contents and storage entries, read into the auth tracker's memory only (never written).
# Values shorter than 8 or longer than 16384 characters can never match, so they are not read.
_PAGE_STATE_JS = """
() => {
  const ok = (v) => typeof v === "string" && v.length >= 8 && v.length <= 16384;
  const meta = [];
  for (const m of document.querySelectorAll("meta[name]")) {
    const c = m.getAttribute("content");
    if (ok(c)) meta.push([m.getAttribute("name"), c]);
  }
  const take = (store) => {
    const out = [];
    try {
      for (let i = 0; i < store.length && i < 500; i++) {
        const k = store.key(i), v = store.getItem(k);
        if (k && ok(v)) out.push([k, v]);
      }
    } catch (e) {}
    return out;
  };
  let local = [], session = [];
  try { local = take(window.localStorage); } catch (e) {}
  try { session = take(window.sessionStorage); } catch (e) {}
  return {meta, local, session};
}
"""


def is_static_json(item: dict, origin: tuple[str, str]) -> bool:
    """A page load's GET of a `.json` file below `/assets/` of the site's origin, with no query: kept once a scan
    (_repeat_static_file), so the page families leave it out of a page's shape too (families.py, #593)."""
    parts = urlsplit(item["url"])
    return (item["method"] == "GET" and item["triggered_by"].startswith("page_load:") and not parts.query
            and parts.path.startswith("/assets/") and parts.path.endswith(".json") and _origin(item["url"]) == origin)


def _repeat_static_file(item: dict, origin: tuple[str, str], kept: set[str]) -> bool:
    """True for a page load's GET of a `.json` file below `/assets/` of the site's origin, with no
    query, already kept in this scan (#368: each Springfield page loads `/assets/i18n/he.json` again).
    The first kept copy is added to `kept`. A click's or a submit's copy is never dropped."""
    url = item["url"]
    if not is_static_json(item, origin):
        return False
    if url in kept:
        return True
    kept.add(url)
    return False


class _Traffic:
    """A part of `_Crawler` (crawl_loop.py): its methods use the crawler's state."""

    def collect_in_page_blocks(self) -> None:
        """Pick up beacon/keepalive mutations the init script refused."""
        try:
            log = self.page.evaluate(_COLLECT_BLOCKS_JS, _BLOCK_LOG_KEY)
        except PlaywrightError:
            return
        for entry in log or []:
            try:
                doc, method, url = (str(x) for x in entry)
                path = urlsplit(redact_url(urljoin(doc, url))).path or "/"
            except (TypeError, ValueError):
                continue
            target = redact_url(doc) if doc.startswith(("http:", "https:")) else "unknown document"
            self.guard.blocked_mutations.append((target, f"blocked {method.upper()} {path}"))
            self.in_page_blocks.append((method.upper(), urljoin(doc, url)))

    def flush_blocked_mutations(self) -> None:
        if not self.opts.allow_mutations:
            self.collect_in_page_blocks()
        for target, detail in self.guard.blocked_mutations:
            if (target, detail) not in self._blocked_seen:
                self._blocked_seen.add((target, detail))
                self.result.not_explored.append(
                    {"target": target, "reason": "mutation_not_allowed", "detail": detail})
        self.guard.blocked_mutations.clear()
        for method, url, page_url in self.guard.allowed_mutations:
            self.log_page_load_mutation(method, url, page_url)
        self.guard.allowed_mutations.clear()

    def log_page_load_mutation(self, method: str, url: str, page_url: str) -> None:
        """Record a non-GET page-load request allowed without allow_mutations."""
        template = path_template(url)
        key = (method, template, path_template(page_url))
        if key in self._page_load_logged:
            return
        self._page_load_logged.add(key)
        path = urlsplit(redact_url(url)).path or "/"
        page = urlsplit(redact_url(page_url))
        page_shown = urlunsplit((page.scheme, page.netloc, page.path or "/", "", ""))
        self.result.not_explored.append({
            "target": f"{method} {path}",
            "reason": "page_load_mutation",
            "detail": f"allowed page-load {method} to {template} from {page_shown}; may write server state",
        })

    def report_unrecorded(self) -> None:
        """An API call that was not recorded is reported, never dropped silently: one entry per
        endpoint and error when the recorder could not record it, like a request that got no
        answer, and one per endpoint when the guard refused it for leaving the origin (#327)."""
        for method, url in self.guard.refused_calls:
            key = (method, urlsplit(url).netloc + path_template(url), "refused")
            if key in self._unrecorded_seen:
                continue
            self._unrecorded_seen.add(key)
            why = ("only reads may reach another host of this site" if same_site(url, self.guard.start)
                   else "it goes to another site")
            self.result.not_explored.append({
                "target": url, "reason": "off_origin",
                "detail": f"the scanner refused {method} {urlsplit(url).path or '/'}: {why}; not recorded",
            })
        self.guard.refused_calls.clear()
        for method, url, error in self.recorder.take_failures():
            key = (method, urlsplit(url).netloc + path_template(url), error)
            if key in self._unrecorded_seen:
                continue
            self._unrecorded_seen.add(key)
            self.result.not_explored.append({
                "target": url, "reason": "error",
                "detail": f"could not record {method} {urlsplit(url).path or '/'}: {error}",
            })

    def note_page_state(self) -> None:
        """Hand the page's cookies, meta contents and storage to the auth tracker (memory only),
        so a pass a request sent can be traced to where the page keeps it. Never written."""
        try:
            url = self.page.url
            if not url.startswith(("http:", "https:")):
                return
            cookies = [(c["name"], c["value"]) for c in self.page.context.cookies(url)
                       if not c.get("httpOnly")]  # page script cannot read an HttpOnly cookie
            state = self.page.evaluate(_PAGE_STATE_JS)
        except Exception:  # a closed or navigating page: nothing to note this time
            return
        self.recorder.auth.add_page_state(
            cookies=cookies, metas=state.get("meta", []),
            local=state.get("local", []), session=state.get("session", []))

    def take_requests(self, page_rec: dict, trigger: str | None = None) -> list[str]:
        """Keep everything drained on this page; return the ids caused by `trigger`."""
        self.note_page_state()
        self.flush_blocked_mutations()
        self.report_unrecorded()
        # Only kept traffic counts: a load thrown away (a 429 retry) never hides the first copy.
        items = [r for r in self.recorder.drain() if not _repeat_static_file(r, self.origin, self._static_kept)]
        self.result.requests.extend(items)
        page_rec["request_ids"].extend(r["id"] for r in items)
        for r in items:
            form = self._submitted_in.get(self.recorder.late.pop(r["id"], None))
            if form is not None:  # #670: the late answer of an earlier submit
                self.note_submit(form, [r["id"]])
        return [r["id"] for r in items if trigger is None or r["triggered_by"] == trigger]
