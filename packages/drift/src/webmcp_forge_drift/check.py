"""One drift check of one site: open its pages with the real loader, look at every tool, write a report.

A short story. The manifest has 27 tools on 9 pages. The check opens each page once (so 9 page loads), and on each
page, for each tool that belongs there:

1. Is the tool registered, and is the page it was checked on one of its own? (The loader decides by the page's address,
   so a moved page or a changed route shows here. A form tool with a fixed page is registered on every page since #467,
   to open its page, so for a tool with `available_on` the page the visitor landed on must be one of its routes.)
2. A plain read (a GET `api_call` the manifest does not mark consequential): call it once with its saved sample.
3. A form or DOM tool: count what its selectors match. Never submitted, never clicked.
4. Everything else (a POST, a bridge tool, a tool that asks first): not called. Reported as "not checked".

The rule that nothing which writes is ever called is `classify.call_blocker`, and the only call in this file
(`view.call`) sits behind it.
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urlsplit

from playwright.sync_api import Error as PlaywrightError

from webmcp_forge_schema.sites import split_target

from webmcp_forge_drift import classify
from webmcp_forge_drift.browser import PageView, Probe, Session, launched_browser, short
from webmcp_forge_drift.classify import SelectorCheck
from webmcp_forge_drift.permission import is_never_touch
from webmcp_forge_drift.report import BROKEN, NOT_CHECKED, OK, RESULT_ERROR, WARNING, Check, Report, ToolResult, summarize_blocked
from webmcp_forge_drift.drift_file import DriftFile
from webmcp_forge_drift.sources import Loaded, load_manifest
from webmcp_forge_drift.try_routes import route_matches

MAX_RATE_WAIT_S = 12        # the longest the check waits when the loader says "too fast"
PLACEHOLDER = re.compile(r"\{\{\w+\}\}")

# A redirect to a page like this means "log in first": the check has no login yet, so it is not a broken tool.
LOGIN_WORDS = re.compile(r"(?<![a-z])(log-?in|sign-?in|sso|o?auth)(?![a-z])", re.IGNORECASE)


@dataclass
class CheckInput:
    site_id: str
    site_url: str
    manifest: dict[str, Any]
    manifest_loaded: Loaded
    loader_loaded: Loaded
    pages: dict[str, str] = field(default_factory=dict)       # route with a {placeholder} -> a real page
    samples: dict[str, dict[str, Any]] = field(default_factory=dict)
    ignore_selectors: dict[str, list[str]] = field(default_factory=dict)   # tool name -> labels ("field city") to leave out
    never_touch: tuple[str, ...] = ()    # paths from the site record: not opened, not called
    wait_ms: int = 3000         # how long to keep looking for a selector that has not shown up yet
    delay_ms: int = 500          # a pause before each call: the loader allows 30 calls in 10 seconds, and a site should not be hit in a burst
    site_seconds: float = 600    # the whole check of this site stops looking after this long (the rest is `not_checked`)


def utc_stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def page_for(tool: dict[str, Any], pages: dict[str, str]) -> tuple[str | None, str | None]:
    """A page where the tool is registered: `(path, None)`, or `(None, why not)`.

    No `available_on` means every page: the home page. Otherwise the first route that is a plain path, or that the
    drift file gives a real page for.
    """
    routes = tool.get("available_on")
    if not routes:
        return "/", None
    for route in routes:
        if route in pages:
            return pages[route], None
    for route in routes:
        if "{" not in route:
            return route, None
    example = routes[0]
    return None, f"no page to open for its route {example}: add it to `pages` in the drift file, like {{\"{example}\": \"/an/example/page\"}}"


def run_check(inp: CheckInput, *, browser: Any = None, now: Callable[[], datetime] | None = None) -> Report:
    """Check every tool of the manifest on the live site. Pass a Playwright browser, or leave `browser` out to start one."""
    clock = now or (lambda: datetime.now(timezone.utc))
    report = Report(site_id=inp.site_id, site=inp.site_url, checked_at=utc_stamp(clock()),
                    manifest_source=inp.manifest_loaded.source, manifest_sha256=inp.manifest_loaded.sha256,
                    loader_source=inp.loader_loaded.source, loader_sha256=inp.loader_loaded.sha256)
    try:
        if browser is not None:
            _run(inp, browser, report)
        else:
            with launched_browser() as own:
                _run(inp, own, report)
    except Exception as error:      # noqa: BLE001 - a browser that dies must still leave a report behind
        report.result = RESULT_ERROR
        report.reason = f"the check could not run: {type(error).__name__}: {short(error, 300)}"
        return report
    return report.finish()


def _run(inp: CheckInput, browser: Any, report: Report) -> None:
    tools = inp.manifest["tools"]
    names = {tool["name"] for tool in tools}
    for name in sorted(set(inp.samples) - names):
        report.notes.append(f"the drift file has a sample for {name}, which is not in the manifest (removed or renamed?)")
    if inp.manifest.get("preview") is True:
        report.notes.append("the manifest is in preview (#319): this check sees its tools, but a visitor gets them only after "
                            "opening a page with ?webmcp-forge=preview (or with the cookie webmcp_forge_preview=1)")
    for name in sorted(set(inp.samples) & names):
        tool = next(t for t in tools if t["name"] == name)
        reason = classify.call_blocker(tool)
        if reason is not None:
            report.notes.append(f"the sample for {name} is not used: {reason}")

    by_page: dict[str, list[dict[str, Any]]] = {}
    results: dict[str, ToolResult] = {}
    for tool in tools:
        path, why = page_for(tool, inp.pages)
        if path is None:
            results[tool["name"]] = ToolResult(tool["name"], tool["action"]["type"], NOT_CHECKED, why or "no page")
        else:
            by_page.setdefault(path, []).append(tool)

    session = Session(browser, site_url=inp.site_url, site_id=inp.site_id,
                      manifest_bytes=inp.manifest_loaded.data, loader_bytes=inp.loader_loaded.data)
    started = time.monotonic()
    out_of_time = f"the time limit for this site ({inp.site_seconds / 60:g} minutes) ran out before it was looked at"
    without_tag: list[str] = []
    try:
        for path, page_tools in by_page.items():
            late = time.monotonic() - started > inp.site_seconds
            forbidden = is_never_touch(inp.never_touch, inp.site_url + path)
            view = None if (late or forbidden) else session.open(path)
            if view is not None and view.error is None and view.has_own_loader_tag() is False:
                without_tag.append(path)
            for tool in page_tools:
                if forbidden:
                    results[tool["name"]] = ToolResult(tool["name"], tool["action"]["type"], NOT_CHECKED, page=path,
                                                       reason=f"the site record says never to touch {path} (never_touch), so the page was not opened")
                    continue
                if view is None or time.monotonic() - started > inp.site_seconds:
                    results[tool["name"]] = ToolResult(tool["name"], tool["action"]["type"], NOT_CHECKED, out_of_time, page=path)
                    report.incomplete = out_of_time
                    continue
                try:
                    results[tool["name"]] = _check_tool(view, tool, inp)
                except PlaywrightError as error:      # the page moved on while it was being looked at (a script redirected it)
                    results[tool["name"]] = ToolResult(tool["name"], tool["action"]["type"], NOT_CHECKED, page=path,
                                                       reason=f"the page changed while the tool was being looked at, so it was not judged: {short(error)}")
    finally:
        session.close()
    if without_tag:
        shown = ", ".join(without_tag[:3]) + (", ..." if len(without_tag) > 3 else "")
        report.notes.append(f"{len(without_tag)} of {len(by_page)} pages have no <script data-site-id=\"{inp.site_id}\"> loader tag of their own ({shown}); "
                            "the check added its own so it could test the tools. If the site should have the tag, visitors get no tools")
    report.blocked_requests = summarize_blocked(session.blocked)
    report.tools = [results[tool["name"]] for tool in tools if tool["name"] in results]


def _same_path(asked: str, landed: str) -> bool:
    """The page we asked for is the page we landed on: a trailing slash and percent-encoding do not count
    (Chromium shows /תפריט as /%D7%AA...)."""
    return unquote(asked).rstrip("/") == unquote(landed).rstrip("/")


def _page_problem(view: PageView) -> tuple[str, str] | None:
    """`(status, reason)` when the page itself is why its tools cannot be judged; `None` when the page is fine."""
    if view.error is not None:
        return BROKEN, f"the page {view.path} could not be opened: {view.error}"
    if view.status is not None and view.status >= 400:
        return BROKEN, f"the page {view.path} answered HTTP {view.status}"
    asked, landed = urlsplit(view.path), urlsplit(view.final_url)
    if not _same_path(asked.path, landed.path) and LOGIN_WORDS.search(landed.netloc + landed.path):
        return NOT_CHECKED, f"the page {view.path} sent the visitor to {unquote(landed.path) or '/'}, so it needs a login, which the check does not have yet"
    # Any other redirect is not judged by itself (`/` to `/en/` can be harmless): the tool is judged by whether the loader
    # registers it on the page the visitor lands on. If it does not, the reason says where the visitor landed.
    return None


def _check_tool(view: PageView, tool: dict[str, Any], inp: CheckInput) -> ToolResult:
    name, kind = tool["name"], tool["action"]["type"]
    result = ToolResult(name, kind, NOT_CHECKED, "", page=view.path)
    problem = _page_problem(view)
    if problem is not None:
        result.status, result.reason = problem
        return result

    if name not in view.registered():
        result.status = BROKEN
        result.reason = f"the loader did not register it on {view.path}{_loader_hint(view, name)}"
        result.checks.append(Check("registered", BROKEN, result.reason))
        return result
    landed = urlsplit(_live_url(view)).path or "/"
    routes = tool.get("available_on")
    if routes and not any(isinstance(route, str) and route_matches(route, landed) for route in routes):
        result.status = BROKEN
        result.reason = (f"it is not on its own page: {unquote(landed)} is not one of {routes} (the loader offers a form tool "
                         f"on other pages only to open its page; the page {view.path} now sends the visitor there)")
        result.checks.append(Check("registered", BROKEN, result.reason))
        return result
    result.checks.append(Check("registered", OK, f"registered by the loader on {view.path}"))

    blocker = classify.call_blocker(tool)
    if blocker is None:
        _call_read(view, tool, inp, result)
        return result
    checks = classify.selector_checks(tool)
    if checks:
        _look_at_selectors(view, checks, inp.wait_ms, result, set(inp.ignore_selectors.get(name, ())))
        return result
    result.status, result.reason = NOT_CHECKED, blocker
    return result


def _live_url(view: PageView) -> str:
    """The page's address now: a single-page app's router may have moved it after the load, and the loader follows the
    live address. The address after the load when the page cannot say."""
    try:
        return view.page.url or view.final_url
    except PlaywrightError:
        return view.final_url


def _loader_hint(view: PageView, name: str) -> str:
    """The loader's own words about why a tool is missing, if it said any, and where the visitor landed if the page redirected."""
    where = unquote(urlsplit(view.final_url).path) or "/"
    moved = "" if _same_path(urlsplit(view.path).path, where) else f"; the page now sends the visitor to {where}"
    lines = view.loader_lines()
    about = [line["text"] for line in lines if name in line["text"]]
    pick = about or [line["text"] for line in lines if line["level"] == "error"]
    if pick:
        return f" (the loader said: {pick[0]}{moved})"
    if not view.loader_started:
        return f" (the loader never finished: it may be blocked, or the page is very slow{moved})"
    return f" (the loader registered no tool of this name there: the route or the page may have changed{moved})"


# ---- reads: call once ----


def _call_read(view: PageView, tool: dict[str, Any], inp: CheckInput, result: ToolResult) -> None:
    name = tool["name"]
    request = tool["action"]["request"]
    sample = inp.samples.get(name)
    if sample is None:
        if classify.has_required_inputs(tool):
            needs = ", ".join(tool["input_schema"]["required"])
            result.status = NOT_CHECKED
            result.reason = f"not called (no sample): it needs {needs} and the drift file has none for it"
            return
        sample = {}
    where = f"GET {request['path']}"
    origin, path = split_target(request["path"])   # a tool on a sister host has a full URL (#329)
    if is_never_touch(inp.never_touch, (origin or inp.site_url) + PLACEHOLDER.sub("x", path)):
        result.status = NOT_CHECKED
        result.reason = f"not called: the site record says never to touch {request['path']} (never_touch)"
        return
    time.sleep(inp.delay_ms / 1000)
    answer = view.call(name, sample)
    result.how = "called"

    # The loader limits how fast tools may run (its default: 30 calls in 10 seconds). Told to wait, wait once and ask again.
    limited = (answer.get("result") or {}) if isinstance(answer.get("result"), dict) else {}
    if limited.get("error") == "rate_limited":
        time.sleep(min(max(float(limited.get("retry_after_ms") or 1000), 0) / 1000 + 0.2, MAX_RATE_WAIT_S))
        answer = view.call(name, sample)

    if answer.get("missing"):
        return _finish(result, BROKEN, "call", "the tool disappeared from the page before it could be called")
    if "threw" in answer:
        return _finish(result, BROKEN, "call", f"calling it failed: {answer['threw']}")
    reply = answer.get("result")
    if not isinstance(reply, dict):
        return _finish(result, BROKEN, "call", "the loader's answer was not what a tool call returns")
    # The check dismisses every box at once, so the loader may call it a box nobody saw (#33): the same thing
    if reply.get("cancelled") or reply.get("approval_unavailable"):
        result.how = None
        return _finish(result, NOT_CHECKED, "call", f"not called: the loader asks the visitor first for {where}, and the check never says yes")
    if reply.get("login_required"):
        return _finish(result, NOT_CHECKED, "call", "not called: it needs a logged-in visitor and the check has no login yet")
    error = str(reply.get("error", ""))
    if error == "rate_limited" or error.startswith(("tool paused", "too many calls", "already running")):
        # The loader's own limit, not the site's answer: nothing is known about the tool, so it is not judged.
        return _finish(result, NOT_CHECKED, "call", f"not judged: the loader refused the call to keep its own limits ({error})")
    if error.startswith("input is not valid"):
        return _finish(result, BROKEN, "call", f"the saved sample no longer fits the tool: {error}")
    if reply.get("web_page"):
        # #688: since #581 the loader marks a whole web page where data was expected, and `ok` stays what the site
        # said. The check has no login, so a page behind one is broken here too, as an HTTP 401 is.
        sent = f", after a redirect to {reply['redirected_to']}" if reply.get("redirected_to") else ""
        return _finish(result, BROKEN, "call", f"{where} answered with a web page, not data{sent} (a login page, "
                                               "or a path the site no longer knows?)")
    output = tool["action"].get("output")
    if output:   # #4: the loader names a picked field that the answer does not have (`ok` is false when all are gone)
        if reply.get("ok") is True and reply.get("truncated"):
            return _finish(result, BROKEN, "call", f"{where} answered, but the answer is too large to pick fields from")
        if reply.get("missing_fields"):
            source = f"{output['from']}: " if "from" in output else ""
            gone = ", ".join(f"{field} ({source}{output['fields'].get(field)})" for field in reply["missing_fields"])
            return _finish(result, BROKEN, "call", f"{where} answered, but it has no field {gone}: did the site rename it?")
    if reply.get("ok") is True:
        return _finish(result, OK, "call", f"called with {'the saved sample' if name in inp.samples else 'no input'}; {where} answered {reply.get('status', 'ok')}")
    detail = f"HTTP {reply['status']}" if "status" in reply else error or "failed"
    return _finish(result, BROKEN, "call", f"{where} failed: {detail}")


def _finish(result: ToolResult, status: str, kind: str, reason: str) -> None:
    result.status = status
    result.reason = reason
    result.checks.append(Check(kind, status, reason))


# ---- forms and DOM tools: count what the selectors match ----


def _look_at_selectors(view: PageView, checks: list[SelectorCheck], wait_ms: int, result: ToolResult,
                       ignored: frozenset[str] | set[str] = frozenset()) -> None:
    result.how = "selectors"
    looked = skipped = on_fallback = 0
    broken: list[str] = []
    swapped: dict[str, str] = {}   # #497: a selector -> the fallback that fits; its fields are looked for in that one
    for item in checks:
        if item.skipped is not None:
            skipped += 1
            result.checks.append(Check("selector", NOT_CHECKED, f"{item.label}: not looked at, it {item.skipped}", item.selector))
            continue
        if item.label in ignored:
            skipped += 1
            result.checks.append(Check("selector", NOT_CHECKED, f"{item.label}: not looked at, the drift file says to leave it out", item.selector))
            continue
        within = swapped.get(item.within, item.within) if item.within else item.within
        probe = view.probe(item.selector, within, wait_ms=wait_ms, good=lambda p, rule=item.rule: _fits(rule, p))
        if not _fits(item.rule, probe) and probe.count == 0 and not probe.invalid and probe.no_root is None:
            # the loader tries the fallbacks only when the selector finds nothing (not two, not an invalid one)
            # as the loader: the first fallback that finds something is the one used, and it must fit
            other = next(((f, p) for f in item.fallbacks
                          if (p := view.probe(f, within, wait_ms=0)).count > 0 and not p.invalid), None)
            if other is not None and not _fits(item.rule, other[1]):
                text = f"{item.label}: {item.selector} finds nothing, and its fallback {other[0]}: {_mismatch(item.rule, other[1])}"
                looked += 1
                broken.append(text)
                result.checks.append(Check("selector", BROKEN, text, item.selector, 0))
                continue
            if other is not None:
                swapped[item.selector] = other[0]
                looked += 1
                on_fallback += 1
                result.checks.append(Check("selector", WARNING, f"{item.label}: works on a fallback: {other[0]} "
                                           f"({_what_matched(item.rule, other[1])}); {item.selector} finds nothing",
                                           item.selector, 0))
                continue
        if probe.no_root is not None:
            result.checks.append(Check("selector", NOT_CHECKED, f"{item.label}: not looked at, the form it belongs to was not found", item.selector))
            skipped += 1
            continue
        looked += 1
        if _fits(item.rule, probe):
            result.checks.append(Check("selector", OK, f"{item.label}: {_what_matched(item.rule, probe)}", item.selector, probe.count))
        else:
            text = f"{item.label}: {_mismatch(item.rule, probe)}"
            broken.append(text)
            result.checks.append(Check("selector", BROKEN, text, item.selector, probe.count))
    if broken:
        result.status = BROKEN
        result.reason = broken[0] + (f" (and {len(broken) - 1} more)" if len(broken) > 1 else "")
    elif looked:
        result.status = OK
        tail = (f"; {on_fallback} only on a fallback (warning)" if on_fallback else "") + (
            f"; {skipped} not looked at" if skipped else "")
        result.reason = f"{looked} selector{'s' if looked != 1 else ''} still match{'' if looked != 1 else 'es'}{tail}; never submitted or clicked"
    else:
        result.status = NOT_CHECKED
        result.reason = "no selector could be looked at"


def _fits(rule: str, probe: Probe) -> bool:
    if probe.invalid:
        return False
    if rule == classify.ONE_FORM:
        return probe.count == 1 and probe.is_form
    if rule == classify.ONE_OR_GROUP:
        return probe.count == 1 or (probe.count > 1 and (probe.group or (probe.shown == 1 and not probe.same_name_twin)))
    if rule == classify.SOME:
        return probe.count >= 1
    return probe.count == 1 or (probe.count > 1 and probe.shown == 1 and not probe.same_name_twin)   # a hidden twin: the loader uses the shown one (#463)


def _what_matched(rule: str, probe: Probe) -> str:
    if rule == classify.SOME:
        return f"matches {probe.count} element{'s' if probe.count != 1 else ''}"
    if probe.count == 1:
        return "matches the one element it should"
    if probe.group:
        return f"matches one group of {probe.count} choices"
    return f"matches {probe.count} elements, one of them shown (the others are hidden twins)"


def _mismatch(rule: str, probe: Probe) -> str:
    if probe.invalid:
        return "the selector is not valid CSS"
    if rule == classify.ONE_FORM and probe.count == 1:
        return "the selector matches an element that is not a form"
    if probe.same_name_twin:
        return f"the selector matches {probe.count} elements, and a hidden one of the same name would be sent too"
    wanted = "at least 1 element" if rule == classify.SOME else "exactly 1 element"
    return f"the selector matches {probe.count} element{'s' if probe.count != 1 else ''}, it should match {wanted}"


def build_input(drift: DriftFile, manifest_source: str, loader: Loaded, *, wait_ms: int, delay_ms: int,
                site_seconds: float = 600, never_touch: tuple[str, ...] = ()) -> CheckInput:
    """Read and check the manifest, and put everything the check needs together. Raises `InputError`."""
    manifest, loaded = load_manifest(manifest_source, expect_site_id=drift.site_id)
    return CheckInput(site_id=drift.site_id, site_url=drift.site, manifest=manifest, manifest_loaded=loaded,
                      loader_loaded=loader, pages=drift.pages, samples=drift.samples, ignore_selectors=drift.ignore_selectors,
                      never_touch=never_touch, wait_ms=wait_ms, delay_ms=delay_ms, site_seconds=site_seconds)
