"""Run a plan: open the pages, call the planned tools one by one, and write down what happened to the page.

A short story. The plan says: on `/menu`, run `add_to_cart` with `{"qty": 2}`. This module opens `/menu` with the real
loader (the same browser part as `webmcp-forge-drift check`), takes a screenshot, starts the page watcher, calls the tool
through the loader, waits a moment, stops the watcher, boxes the changed parts in red, takes the second screenshot,
and keeps the requests the page sent meanwhile. One `Card` per planned entry comes out; `try_report.py` draws them.

The browser is safe in the same way as in the check, with one rule changed: instead of "no write at all" the rules of
`try_guard.py` apply (writes only with `--allow-writes`, and never to checkout, contact, account, sign-up, newsletter,
payment or chat places).
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

from webmcp_forge_drift import try_changes
from webmcp_forge_drift.browser import FAKE_BASE, LOADER_PATH, PageView, Session, short
from webmcp_forge_drift.sources import Loaded
from webmcp_forge_drift.try_guard import WritePolicy
from webmcp_forge_drift.try_plan import Entry, form_text, run_order
from webmcp_forge_schema.bodies import post_text
from webmcp_forge_schema.permission import is_read_post
from webmcp_forge_drift.try_tool import describe_tool, group_requests

PAGE_JS = Path(__file__).with_name("try_page.js").read_text("utf-8")
# Must match the explorer's window (WINDOW_SIZE in explorer/src/webmcp_forge_explorer/browser.py, #161): at a narrower width a shop
# shows its mobile layout, and a tool recorded at 1366 may touch elements that are hidden there. Not imported: drift stays small.
VIEWPORT = {"width": 1366, "height": 900}
CALL_TIMEOUT_MS = 60_000
CONFIRM_STARTS = ("An AI agent wants to run ", "An AI agent wants to: ")   # the loader's "Allow?" box, without and with an approval sentence (#726)
HARD_TO_UNDO = "This looks hard to undo"     # the loader's own warning (a delete, a pay button): declined on a real site
MAX_REQUESTS = 200
MAX_ANSWER_CHARS = 20_000            # the full answer in the report
LOADER_URL = FAKE_BASE + LOADER_PATH
SEEN_TYPES = ("document", "fetch", "xhr")
MOVE_MARK = "__webmcp_forge_try_move__ "       # + the step index or "none": the page started to leave during a call (try_page.js, #337)

_CALL = """async ([name, input, timeoutMs]) => {
  const tool = window.__drift.tools[name];
  if (!tool) return { missing: true };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const answer = await tool.execute(input, { signal: controller.signal });
    const text = answer && answer.content && answer.content[0] ? answer.content[0].text : undefined;
    try { return { result: JSON.parse(text) }; } catch { return { text: String(text).slice(0, 400) }; }
  } catch (error) {
    return { threw: String((error && error.message) || error).slice(0, 300) };
  } finally {
    clearTimeout(timer);
  }
}"""

_FETCH = """async ([method, path, body, timeoutMs, form]) => {
  const init = { method, credentials: "include", headers: {} };
  if (form) init.body = new URLSearchParams(body);   // fetch sets the form Content-Type itself (#748)
  else if (body !== undefined && body !== null) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(path, { ...init, signal: controller.signal });
    const text = await response.text();
    return { status: response.status, ok: response.ok, text: text.slice(0, 20000) };
  } finally {
    clearTimeout(timer);
  }
}"""


@dataclass
class Card:
    """What happened to one planned entry. `to_dict()` is what `try.json` holds."""

    index: int
    total: int
    title: str
    kind: str                                 # "tool" or "request"
    page: str
    args: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    cleanup: bool = False
    status: str = "error"                     # "ok", "error" or "skipped" (the plan check said it cannot run)
    answer: str = ""                          # the short text
    answer_json: Any = None
    answer_full: str = ""                     # the whole answer as text, cut at MAX_ANSWER_CHARS
    tool_info: dict[str, Any] = field(default_factory=dict)      # try_tool.describe_tool: kind, steps, request template ...
    loader_lines: list[str] = field(default_factory=list)        # the loader's own warnings and errors during the call
    seconds: float = 0.0
    requests: list[dict[str, Any]] = field(default_factory=list)       # {method, path, status, other_host?, failed?}
    refused: list[str] = field(default_factory=list)                   # "POST host/path -> reason"
    beacons: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    touched: list[str] = field(default_factory=list)
    off_screen: int = 0                       # changed elements that were outside the picture
    dialogs: list[str] = field(default_factory=list)
    before: str | None = None                 # picture file, relative to the report
    after: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Live:
    """The options of the visible mode."""

    watch: bool = False
    slow_ms: int = 500
    step: bool = False


def reads_only(tool: dict[str, Any] | None, posted_read: bool) -> bool:
    """#688: an api_call tool that only reads: a GET (or HEAD), or a POST that went as a read during its call
    (`posted_read`: the write guard let a POST go because its address, as the browser sent it, is in `read_posts`, #386).
    The address is the one the loader really sent, not one built again from the manifest: the loader's own rules for
    its inputs (String(value), encodeURIComponent, which names are placeholders) decide it (Codex review). Known limit:
    a listed read POST that the page's own script sends during a write tool's call makes that tool a read too."""
    action = (tool or {}).get("action") or {}
    if action.get("type") != "api_call":
        return False
    method = str((action.get("request") or {}).get("method") or "GET").upper()
    return method in ("GET", "HEAD") or (method == "POST" and posted_read)


def says_yes(policy: WritePolicy, kind: str, message: str) -> bool:
    """Is this box the loader's "Allow?" (a confirm in one of its two forms, ending in Allow?), and may the plan say yes?"""
    loader_box = kind == "confirm" and message.startswith(CONFIRM_STARTS) and message.endswith("\n\nAllow?")
    return (loader_box and policy.allow_writes and policy.approve
            and (policy.local or HARD_TO_UNDO not in message))


def short_answer(result: Any, read: bool = False) -> tuple[bool, str]:
    """(did the tool answer ok, a short text) from what the loader returned.

    The loader answers `{"ok": true, "status": 200, "data": ...}` or `{"ok": false, "error": "..."}`. `read`: the tool
    only reads (`reads_only`), so a web page where data was expected (`web_page`, #581) is a failure (#688); a write
    keeps its `ok` (a form POST that ends on a thank-you page did work)."""
    if isinstance(result, dict) and (result.get("approval_unavailable") or result.get("cancelled") is True):
        # webmcp-forge-try answers the loader's "Allow?" itself, at once, so the loader calls it a box nobody saw (#33); with
        # --watch a hidden window opens no box at all. A DOM tool asked during its run already ran `completed` steps.
        who = ("webmcp-forge-try said no (see the notes)" if result.get("cancelled") is True else
               "no person answered (webmcp-forge-try says no to it; with --watch, a hidden window opens no box)")
        done = int(result.get("completed") or 0)
        ran = (f"; the {'1 step' if done == 1 else f'{done} steps'} before the question ran (see the requests)" if done > 0
               else ", so nothing was sent")
        return False, f"not run: the loader asked \"Allow?\" and {who}{ran}"
    if read and isinstance(result, dict) and result.get("web_page"):
        # before `ok`: a final HTTP 3xx page (300) has `ok: false` and is a web page too (Codex review)
        sent = f", after a redirect to {result['redirected_to']}" if result.get("redirected_to") else ""
        status = f" (HTTP {result['status']})" if result.get("status") else ""
        text = f"error: a read tool answered with a web page, not data{sent}{status}"
        return False, (f"{text}: {str(result.get('data'))[:160]}" if result.get("data") else text)[:300]
    if isinstance(result, dict) and result.get("ok") is False:
        extra = " (a login is needed)" if result.get("login_required") else ""
        return False, f"error: {result.get('error') or 'the tool failed'}{extra}"[:300]
    if isinstance(result, dict) and result.get("ok") is True:
        status = f" (HTTP {result['status']})" if result.get("status") else ""
        if result.get("missing_fields"):   # #4: picked fields that the site's answer does not have
            return False, f"error: the answer has no field {', '.join(result['missing_fields'])}{status}"[:300]
        data = result.get("data")
        if data is None:
            return True, f"ok{status}"
        if isinstance(data, dict) and result.get("steps") and data.get("page_errors"):   # #3: a DOM tool whose steps ran
            return True, f"ok, but the page shows an error: {'; '.join(data['page_errors'])}"[:300]
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        return True, f"ok{status}: {text[:160]}{'...' if len(text) > 160 else ''}"
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return False, f"the tool answered something unexpected: {text[:160]}"


def dom_steps(tool: dict[str, Any] | None) -> list[dict[str, Any]]:
    action = (tool or {}).get("action") or {}
    return (action.get("steps") or []) if action.get("type") == "dom_simulation" else []


def click_selectors(tool: dict[str, Any] | None) -> list[list[Any]]:
    """[step index, selector] of each click step: the page watcher reports which of them a click was on (#337)."""
    return [[i, step["selector"]] for i, step in enumerate(dom_steps(tool))
            if step.get("op") == "click" and isinstance(step.get("selector"), str)]


def moved_text(tool: dict[str, Any] | None, step: int | None, landed: str, *, answered: bool, ok: bool = True) -> str | None:
    """The sentence for a tool whose page loaded another page in the middle of the call (#337).

    `step`: the click step that was running when the page started to leave (try_page.js: the Navigation API's `navigate`
    event fired while the loader's click on that step's element was being handled), or None when the page left at any
    other moment (a select whose script changes the address, a timer) or no click step is known. `answered`: the loader
    still answered; then the text is a note, or None when there is nothing to warn about. `ok`: that answer was ok (every
    later step ran on the page being left); an error answer stopped at some step, so no count is given."""
    steps = dom_steps(tool)
    if step is None or not 0 <= step < len(steps):
        return None if answered else f"the page moved to {landed} before the tool answered"
    later = len(steps) - 1 - step
    what = f'a click moved the page to {landed} during step {step + 1} (click "{steps[step].get("selector", "")}")'
    count = f"{later} later step{'' if later == 1 else 's'}"
    if answered and not ok:
        return f"{what}: the loader's answer is about the page being left, not about {landed}"
    if answered:
        one = later == 1
        return (f"{what}: the {count} {'was' if one else 'were'} run on the page being left, so what {'it' if one else 'they'} "
                f"did or read is from that page, not from {landed}") if later else None
    return f"{what}, so the {count} did not run" if later else f"{what}, the last step, before the tool could answer"


class TrySession(Session):
    """The check's browser session, with the write rule of `webmcp-forge-try`, a log of the requests, and a plan-aware dialog rule."""

    def __init__(self, browser: Any, *, policy: WritePolicy, **kw: Any) -> None:
        self.policy = policy
        self.requests: list[dict[str, Any]] = []
        self.beacons: list[str] = []            # writes a page switched off itself (page_stub.js), told apart from the guard's refusals
        self.confirms: list[str] = []
        self.moves: list[int | None] = []      # MOVE_MARK lines of the running call: the click step that was running, or None
        self.initiators: dict[tuple[str, str], str] = {}     # (method, url) -> who started it, from the DevTools protocol
        self._cdp_pages: list[Any] = []
        super().__init__(browser, **kw)
        self.context.on("response", self._on_response)
        self.context.on("requestfailed", self._on_failed)
        self._hops = self._watch_hops(browser) if policy.allow_writes or policy.read_posts else None

    def _refuses_write(self, method: str, url: str, request: Any = None) -> bool:
        # #712: a read_posts entry may name a body field (a redirect hop, in _on_paused, has no body to give)
        body = ctype = None
        if request is not None and self.policy.read_posts:
            body, ctype = post_text(request), request.headers.get("content-type")
        return self.policy.check(method, url, body, ctype)

    def _watch_hops(self, browser: Any) -> Any:
        """#386: Playwright's route sees only the first request of a redirect chain, so a POST that may go (a `read_posts`
        search, or any write with --allow-writes) that the server answers with 307 to `POST /contact` would reach /contact
        unseen. One DevTools (CDP) session on the browser pauses every request and asks the write rules again for each
        redirect hop (the explorer's guard does the same). A run that may write never runs without it."""
        session = None
        try:
            session = browser.new_browser_cdp_session()
            session.on("Fetch.requestPaused", lambda event: self._on_paused(session, event))
            session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})
        except PlaywrightError as error:
            if session is not None:
                try:
                    session.detach()
                except PlaywrightError:
                    pass
            super().close()
            raise RuntimeError(f"the redirect-hop guard could not start: {short(error)}") from None
        return session

    def _on_paused(self, session: Any, event: dict[str, Any]) -> None:
        """A first request goes on (the route decides it); a redirect hop goes only if the write rules let it."""
        request = event.get("request") or {}
        try:
            refuse = event.get("redirectedRequestId") is not None and self.policy.check(str(request.get("method") or "GET"),
                                                                                       str(request.get("url") or ""))
        except Exception:      # noqa: BLE001 - not decided: not sent
            refuse = True
        try:
            if refuse:
                session.send("Fetch.failRequest", {"requestId": event["requestId"], "errorReason": "BlockedByClient"})
            else:
                session.send("Fetch.continueRequest", {"requestId": event["requestId"]})
        except PlaywrightError:      # the request or its page is gone
            pass

    def close(self) -> None:
        super().close()
        if self._hops is not None:
            try:
                self._hops.detach()
            except PlaywrightError:
                pass
            self._hops = None

    def open(self, path: str, *, reuse: bool = False) -> Any:
        view = super().open(path, reuse=reuse)
        self._watch_initiators(view.page)
        return view

    def _watch_initiators(self, page: Any) -> None:
        """Ask Chromium (DevTools protocol) which script started each request, to tell the loader's own fetch from the site's."""
        if any(page is seen for seen in self._cdp_pages):
            return
        try:
            cdp = self.context.new_cdp_session(page)
            cdp.on("Network.requestWillBeSent", self._on_will_send)
            cdp.send("Network.enable")
            self._cdp_pages.append(page)
        except PlaywrightError:
            pass

    def _on_will_send(self, params: dict[str, Any]) -> None:
        request = params.get("request", {})
        stack = (params.get("initiator") or {}).get("stack") or {}
        # the first frame with an address: the check's own fetch wrapper (page_stub.js) has none and sits on top of every fetch
        top = next((f.get("url") for f in stack.get("callFrames", []) if f.get("url")), None)
        urls = []
        while stack:
            urls.extend(frame.get("url") for frame in stack.get("callFrames", []))
            stack = stack.get("parent")
        who = "loader" if top == LOADER_URL else "loader-below" if LOADER_URL in urls else "other"
        if len(self.initiators) < 20000:
            self.initiators[(request.get("method", ""), request.get("url", ""))] = who

    def _on_console(self, message: Any) -> None:
        if message.text.startswith(MOVE_MARK):
            index = message.text[len(MOVE_MARK):]
            if len(self.moves) < 100:
                self.moves.append(int(index) if index.isdigit() else None)
            return
        before = len(self.blocked)
        super()._on_console(message)
        self.beacons.extend(self.blocked[before:])

    def _dismiss(self, dialog: Any) -> None:
        """The loader's "Allow?" for a tool in the plan is answered yes, but only with --allow-writes and not with --no-approval, and on a real site not when the loader itself warns "hard to undo"; any other box is dismissed."""
        if says_yes(self.policy, dialog.type, dialog.message):
            self.dialogs.append("allowed by the plan: " + dialog.message.split("\n")[0][:160])
            try:
                dialog.accept()
            except PlaywrightError:
                pass
            return
        super()._dismiss(dialog)

    def _entry(self, request: Any) -> dict[str, Any] | None:
        if request.url.startswith(FAKE_BASE) or request.resource_type not in SEEN_TYPES:
            return None
        parts = urlsplit(request.url)
        site = urlsplit(self.site_url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        entry: dict[str, Any] = {"method": request.method, "path": path[:120], "type": request.resource_type,
                                 "initiator": self.initiators.get((request.method, request.url))}
        if parts.netloc != site.netloc:
            entry["other_host"] = parts.netloc
        if self.policy.read_posts and is_read_post(self.policy.read_posts, request.method, request.url, self.site_url,
                                                   post_text(request), request.headers.get("content-type")):
            entry["read_post"] = True   # a POST the site record lists as a read: the bench does not count it as a lead
        return entry

    def _on_response(self, response: Any) -> None:
        try:
            entry = self._entry(response.request)
            if entry is not None and len(self.requests) < 5000:
                self.requests.append({**entry, "status": response.status})
        except PlaywrightError:
            pass

    def _on_failed(self, request: Any) -> None:
        try:
            entry = self._entry(request)
            if entry is not None and len(self.requests) < 5000:
                self.requests.append({**entry, "status": None, "failed": (request.failure or "failed")[:60]})
        except PlaywrightError:
            pass


class Runner:
    """Runs the entries of a plan, in order, on one `TrySession`."""

    def __init__(self, session: TrySession, entries: list[Entry], out_dir: Path, *, live: Live = Live(), settle_ms: int = 1000,
                 after_ms: int = 600, steps: "queue.Queue[str] | None" = None, log: Callable[[str], None] = print,
                 manifest: dict[str, Any] | None = None) -> None:
        self.tools = {t["name"]: t for t in (manifest or {}).get("tools", [])}
        self.session = session
        self.entries = run_order(entries)
        self.out_dir = out_dir
        self.live = live
        self.settle_ms = settle_ms
        self.after_ms = after_ms
        self.steps = steps
        self.log = log
        self.current: str | None = None        # the page now open (None: it must be opened again)
        self.doc: str | None = None            # window.__try.doc of the document that was opened (#544)
        self.last_page = "/"                    # the page the last entry used: an entry without `page` runs there
        self.view: PageView | None = None
        self.cards: list[Card] = []
        (out_dir / "shots").mkdir(parents=True, exist_ok=True)

    # ---- the whole plan ----

    def run(self) -> list[Card]:
        total = len(self.entries)
        for index, entry in enumerate(self.entries, start=1):
            card = Card(index=index, total=total, title=entry.title, kind="tool" if entry.tool else "request",
                        page=entry.page or self.last_page, args=entry.request if entry.request else entry.args,
                        note=entry.note, cleanup=entry.cleanup)
            started = time.monotonic()
            tool = self.tools.get(entry.tool) if entry.tool else None
            if tool is not None:
                card.tool_info = describe_tool(tool, entry.args)
            elif entry.request:
                card.tool_info = {"kind": "request", "request": f"{entry.request['method']} {entry.request['path']}"}
            if entry.skip:
                card.status, card.answer = "skipped", "skipped: " + entry.skip
                self.cards.append(card)
                self.log(f"[{index}/{total}] {card.title}: {card.answer[:140]}")
                continue
            try:
                self._run_one(entry, card)
            except Exception as error:      # noqa: BLE001 - one broken entry must not stop the clean-up that follows
                card.status = "error"
                card.answer = f"could not run: {type(error).__name__}: {short(error, 200)}"
                self.current = None            # the page may be gone: open it again for the next entry
            card.seconds = round(time.monotonic() - started, 1)
            self.cards.append(card)
            self.log(f"[{index}/{total}] {card.title}: {card.status} - {card.answer[:120]}")
        return self.cards

    # ---- one entry ----

    def _run_one(self, entry: Entry, card: Card) -> None:
        session = self.session
        reloaded = not entry.reload and self._new_document()
        if reloaded and self._loader_ready_here():   # Codex review: keep a usable new document and what is on it
            reloaded = False
            card.notes.append("the page holds a new document since the last entry (the site loaded it by itself, or a "
                              "step of an earlier tool did); the try waited for its loader and runs there")
        elif reloaded:
            card.notes.append("the page holds a new document since the last entry and its loader did not start within "
                              "the wait, so the page was opened again")
        if (entry.reload or reloaded or self.view is None or self.current is None or self.view.page.is_closed()
                or card.page != self.current):
            if not self._open(card.page, card):
                return
        view = self.view
        assert view is not None
        page = view.page
        if entry.tool is not None and entry.tool not in view.registered():
            lines = " ".join(line["text"] for line in view.loader_lines())[:200]
            card.answer = f"error: the tool is not registered on {card.page}" + (f" (loader said: {lines})" if lines else "")
            self._panel(card, "error", "not registered")
            return

        self._panel(card, "ready", "", waiting=self.live.step)
        if self.live.step:
            self._wait_for_person(card)
        self._shot(card, "before")
        mark_requests, mark_refused, mark_beacons, mark_dialogs = (len(session.requests), len(session.policy.refused),
                                                                    len(session.beacons), len(session.dialogs))
        mark_reads = len(session.policy.reads_sent)
        doc = None
        tool_of = self.tools.get(entry.tool) if entry.tool else None
        session.moves.clear()
        try:
            doc = page.evaluate("(selectors) => window.__try.watchStart(selectors)", click_selectors(tool_of))
        except PlaywrightError as error:
            card.notes.append("the page watcher could not start: " + short(error, 120))
        self._panel(card, "running", "")
        self._pause()
        started = time.monotonic()
        navigated = False
        moved_error = False
        lines_before = len(view.loader_lines())
        try:
            if entry.tool is not None:
                answer = page.evaluate(_CALL, [entry.tool, entry.args, CALL_TIMEOUT_MS])
                if answer.get("missing"):
                    ok, text, data = False, "error: the tool is not registered", None
                elif "text" in answer:
                    # Not the loader's JSON: another script registered a tool of this name first (the page's own WebMCP tool), so the
                    # loader's was refused and this is the page's answer.
                    ok, text, data = False, "error: the answer is not the loader's (a tool of this name that the page registered itself answered): " + answer["text"][:160], answer["text"]
                    card.notes.append("the loader's tool of this name was not registered because the name was already taken: " + " | ".join(l["text"] for l in view.loader_lines())[:300])
                elif "threw" in answer:
                    ok, text, data = False, f"error: the tool threw: {answer['threw']}", None
                else:
                    posted_read = len(session.policy.reads_sent) > mark_reads
                    ok, text = short_answer(answer.get("result"), read=reads_only(tool_of, posted_read))
                    data = answer.get("result")
            else:
                ok, text, data = self._request(page, entry.request or {}, mark_refused)
        except PlaywrightError as error:
            navigated = True
            moved_error = not page.is_closed() and "context was destroyed" in str(error).lower()
            ok, text, data = False, "error: the page changed or closed before the tool answered (" + short(error, 100) + ")", None
        card.seconds = round(time.monotonic() - started, 1)
        card.status = "ok" if ok else "error"
        card.answer = text
        card.answer_json = _small(data)
        card.answer_full = _full_text(data, text)
        card.loader_lines = [f"{line['level']}: {line['text']}" for line in view.loader_lines()[lines_before:]]
        page.wait_for_timeout(self.live.slow_ms if self.live.watch else self.after_ms)
        step = session.moves[0] if session.moves else None      # the first time the page started to leave
        if moved_error:
            card.answer = "error: " + moved_text(tool_of, step, self._landed(page), answered=False)

        raw = None
        if not navigated:
            try:
                raw = page.evaluate("() => window.__try.watchStop()")
            except PlaywrightError:
                card.notes.append("the page was left (a new page loaded) before the changes could be read")
        if raw is not None and doc is not None and raw.get("doc") != doc:
            card.notes.append("the page loaded again while the tool ran (a form submit or a link): the changes of the old page are lost and the after picture is the new page")
            lost = moved_text(tool_of, step, self._landed(page), answered=True, ok=ok)
            if lost:
                card.notes.append(lost)
        card.changes = try_changes.summarize(raw)
        card.touched = try_changes.touches(raw)
        rects, card.off_screen = try_changes.boxes(raw)
        self._shot(card, "after", rects)

        delta = session.requests[mark_requests:]
        kind = card.tool_info.get("kind", "api_call")
        card.requests = group_requests(delta, kind, entry.request["path"] if entry.request else None)[:MAX_REQUESTS]
        if len(delta) > MAX_REQUESTS:
            card.notes.append(f"{len(delta) - MAX_REQUESTS} more requests are not listed")
        card.refused = session.policy.refused[mark_refused:]
        card.beacons = session.beacons[mark_beacons:]
        card.dialogs = session.dialogs[mark_dialogs:]
        if card.refused and ok:
            card.notes.append("the tool answered ok, but a write it tried was refused: see the requests")
        for box in card.dialogs:
            if not box.startswith("allowed"):
                card.notes.append(f"a box opened and the answer was no (dismissed): {box[:120]!r}")
        self._panel(card, card.status, card.answer[:60])
        self._pause()

    def _new_document(self) -> bool:
        """The page open for this plan holds another document than the one `_open` opened (#544): the site loaded it by
        itself (a reload, a redirect of its own) or a tool's step did. False when nothing is open."""
        if self.view is None or self.current is None or self.view.page.is_closed():
            return False
        try:
            return self.view.page.evaluate("() => window.__try && window.__try.doc") != self.doc
        except PlaywrightError:
            return True

    def _loader_ready_here(self) -> bool:
        """Wait on the new document for its loader, as `open` does, then `settle_ms`; True when it started. Its doc
        becomes the page's doc."""
        page = self.view.page
        try:
            page.wait_for_function(
                "() => window.__webmcpForgeLoader !== undefined || window.__drift.lines.some((line) => line.level === 'error')",
                timeout=self.session.loader_wait_ms)
            page.wait_for_timeout(self.settle_ms)
            self.doc = page.evaluate("() => window.__try && window.__try.doc")
            return True
        except PlaywrightError:      # also the timeout
            return False

    def _landed(self, page: Any) -> str:
        """Where the page is now: the path (and query) on this site, the whole address on another one."""
        if page.url.startswith("chrome-error:"):
            return "an address that did not open (refused or failed: see the requests)"
        now = urlsplit(page.url)
        here = urlsplit(self.session.site_url)
        if (now.scheme, now.netloc) != (here.scheme, here.netloc):
            return page.url
        return (now.path or "/") + (f"?{now.query}" if now.query else "")

    def _open(self, path: str, card: Card) -> bool:
        self._panel_text(card, "opening " + path)
        view = self.session.open(path, reuse=self.view is not None)
        self.view = view
        self.current = self.last_page = path
        if view.error:
            card.answer = f"error: could not open {path}: {view.error}"
            self.current = None
            return False
        if view.status is not None and view.status >= 400:
            card.notes.append(f"the page answered HTTP {view.status}")
        if not view.loader_started:
            card.notes.append("the loader published nothing within the wait")
        try:
            self.doc = view.page.evaluate("() => window.__try && window.__try.doc")
            view.page.wait_for_timeout(self.settle_ms)
        except PlaywrightError as error:
            card.answer = f"error: the page closed while it was loading: {short(error, 100)}"
            self.current = None
            return False
        return True

    def _request(self, page: Any, request: dict[str, Any], mark_refused: int) -> tuple[bool, str, Any]:
        method, path = request["method"], request["path"]
        try:
            body = form_text(request["body"]) if request.get("encoding") == "form" else request.get("body")
            got = page.evaluate(_FETCH, [method, path, body, CALL_TIMEOUT_MS, request.get("encoding") == "form"])
        except PlaywrightError as error:
            refused = self.session.policy.refused[mark_refused:]
            why = f" ({refused[-1]})" if refused else ""
            return False, f"error: the request did not go through{why}: {short(error, 100)}", None
        text = f"HTTP {got['status']}: {' '.join(str(got['text']).split())[:160]}"
        return bool(got["ok"]), (text if got["ok"] else "error: " + text), {"status": got["status"], "body": got["text"]}

    # ---- the pictures and the panel ----

    def _shot(self, card: Card, which: str, rects: list[dict[str, Any]] | None = None) -> None:
        page = self.view.page if self.view else None
        if page is None:
            return
        name = f"shots/{card.index:02d}-{which}.png"
        try:
            page.evaluate("() => window.__try.hidePanel(true)")
            if rects:
                page.evaluate("(r) => window.__try.drawBoxes(r)", rects)
            page.screenshot(path=str(self.out_dir / name), timeout=15_000)
            page.evaluate("() => { window.__try.clearBoxes(); window.__try.hidePanel(false); }")
            setattr(card, which, name)
        except PlaywrightError as error:
            card.notes.append(f"no {which} picture: {short(error, 100)}")

    def _panel(self, card: Card, status: str, detail: str, *, waiting: bool = False) -> None:
        args = json.dumps(card.args, ensure_ascii=False, separators=(",", ":")) if card.args else ""
        self._set_panel({"index": card.index, "total": card.total, "name": card.title, "args": args, "status": status,
                         "detail": detail, "waiting": waiting})

    def _panel_text(self, card: Card, detail: str) -> None:
        self._set_panel({"index": card.index, "total": card.total, "name": card.title, "args": "", "status": "running",
                         "detail": detail, "waiting": False})

    def _set_panel(self, state: dict[str, Any]) -> None:
        if self.view is None:
            return
        try:
            self.view.page.evaluate("(s) => window.__try && window.__try.setPanel(s)", state)
        except PlaywrightError:
            pass

    def _pause(self) -> None:
        if self.live.watch and self.view is not None:
            try:
                self.view.page.wait_for_timeout(self.live.slow_ms)
            except PlaywrightError:
                pass

    def _wait_for_person(self, card: Card) -> None:
        """--step: wait for Enter in the terminal or the Next button in the panel."""
        assert self.view is not None
        page = self.view.page
        steps = self.steps
        closed = False
        while steps is not None and not steps.empty():
            closed = closed or steps.get_nowait() == ""      # an Enter pressed earlier does not count; the end of input does
        if closed:
            self.log("[step] the terminal input is closed: running without waiting")
            return
        try:
            page.evaluate("() => { window.__try.nextClicked = false; }")
        except PlaywrightError:
            return
        self.log(f"[step] tool {card.index} of {card.total}: {card.title} {json.dumps(card.args, ensure_ascii=False)[:100]} - press Enter here (or Next in the page) to run it")
        while True:
            if steps is not None and not steps.empty():
                steps.get_nowait()
                return
            try:
                if page.evaluate("() => window.__try.nextClicked"):
                    return
                page.wait_for_timeout(150)
            except PlaywrightError:
                return


def stdin_lines() -> "queue.Queue[str]":
    """A queue that gets one item each time the person presses Enter in the terminal (and one at the end of input, so a closed stdin never hangs)."""
    lines: queue.Queue[str] = queue.Queue()

    def read() -> None:
        while True:
            line = sys.stdin.readline()
            lines.put(line)
            if line == "":
                return

    threading.Thread(target=read, daemon=True).start()
    return lines


def _full_text(data: Any, short_text: str) -> str:
    """The whole answer as text for the report (an expandable block), cut at MAX_ANSWER_CHARS."""
    if data is None:
        return ""
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1, default=str)
    return text if len(text) <= MAX_ANSWER_CHARS else text[:MAX_ANSWER_CHARS] + f"\n... (cut: {len(text) - MAX_ANSWER_CHARS} more characters)"


def _small(data: Any, limit: int = 4000) -> Any:
    """The answer for try.json: whole when small, else cut to text."""
    try:
        text = json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(data)[:limit]
    return data if len(text) <= limit else text[:limit] + "..."


def session_options(live: Live, video_dir: Path, locale: str | None) -> dict[str, Any]:
    options: dict[str, Any] = {"viewport": VIEWPORT, "record_video_dir": str(video_dir), "record_video_size": VIEWPORT}
    if locale:
        options["locale"] = locale
    return options


def page_script(live: Live) -> str:
    """try_page.js with its settings in front: live mode, and how long a red box stays."""
    head = f"window.__tryLive = {str(live.watch).lower()}; window.__tryTtl = {max(1200, live.slow_ms * 3)};\n"
    return head + PAGE_JS


def start_session(browser: Any, *, site_id: str, site_url: str, manifest: Loaded, loader: Loaded, policy: WritePolicy,
                  live: Live, video_dir: Path, locale: str | None = None) -> TrySession:
    session = TrySession(browser, policy=policy, site_url=site_url, site_id=site_id, manifest_bytes=manifest.data,
                         loader_bytes=loader.data, context_options=session_options(live, video_dir, locale))
    session.context.add_init_script(page_script(live))
    return session

