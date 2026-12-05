"""webmcp-forge-explore end to end on a real Chrome (the real ChromeProcess, Guard and Recorder) with a
scripted model. No real model and no DevTools MCP: the browser tools are fakes with the DevTools
names (navigate_page, take_snapshot, click, fill, wait_for) that drive a tab over a second CDP
connection, the way chrome-devtools-mcp would.

Threads: main() runs on a worker thread (asyncio.run cannot start on the main thread while the
shared sync Playwright of the browser suites holds its loop there). The fake tools drive the page
from a third thread with a Playwright of their own (one sync Playwright per thread is allowed; the
main thread's shared one cannot be used from other threads). The recorder has its own thread too.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from langchain_core.tools import StructuredTool
from webmcp_forge_schema import validate_doc

import webmcp_forge_explorer.cli as cli
from scripted_model import ScriptedChatModel, call, fake_browser_tools, say
from webmcp_forge_explorer.browser import ChromeProcess

pytestmark = pytest.mark.browser

SITE_ID = "tickets"
ORDER_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Tickets</title></head>
<body><h1>Buy tickets</h1>
<label>Tickets <select class="tickets"><option value="">Choose</option>
<option value="1">1</option><option value="2">2</option></select></label>
<button type="button" class="continue" disabled>Continue</button>
<form id="details" hidden onsubmit="return false">
  <label>Name <input id="name" name="name" type="text"></label>
  <label>Email <input id="email" name="email" type="email"></label>
  <button type="button" class="send">Send</button>
</form>
<p id="done" hidden>Order received</p>
<script>
  var sel = document.querySelector('select.tickets');
  sel.addEventListener('change', function () {
    document.querySelector('button.continue').disabled = !sel.value;
  });
  document.querySelector('button.continue').addEventListener('click', function () {
    document.getElementById('details').hidden = false;
  });
  document.querySelector('button.send').addEventListener('click', function () {
    fetch('/api/order', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({tickets: sel.value, name: document.getElementById('name').value,
                            email: document.getElementById('email').value})})
      .then(function () { document.getElementById('done').hidden = false; });
  });
</script></body></html>"""


class _Quiet(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass   # Chrome drops connections when it is closed: not a test failure


def _serve():
    orders: list[dict] = []

    class Site(BaseHTTPRequestHandler):
        def _send(self, body: bytes, kind: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(ORDER_PAGE.encode(), "text/html")

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            orders.append(json.loads(self.rfile.read(size) or b"{}"))
            self._send(b'{"order_id": 7}', "application/json")

        def log_message(self, *a):
            pass

    srv = _Quiet(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv, orders


def _wait_until(cond, timeout: float = 20.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        time.sleep(0.05)


class Driver:
    """A tab in the explorer's Chrome, driven from its own thread by a second CDP client."""

    def __init__(self, cdp: str, log_path: Path):
        self.log_path = log_path
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pool.submit(self._open, cdp).result(timeout=60)

    def _open(self, cdp: str) -> None:
        from playwright.sync_api import sync_playwright

        req = urllib.request.Request(cdp + "/json/new?about:blank", method="PUT")
        with urllib.request.urlopen(req, timeout=10) as r:
            target = json.load(r)["id"]
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.connect_over_cdp(cdp)
        context = self.browser.contexts[0]
        self.page = None
        for p in context.pages:
            s = context.new_cdp_session(p)
            if s.send("Target.getTargetInfo")["targetInfo"]["targetId"] == target:
                self.page = p
            s.detach()
        assert self.page is not None, "the driver's tab was not found"

    def _logged_post(self) -> bool:
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False
        return any(json.loads(line).get("type") == "request" and '"POST"' in line
                   and "/api/order" in line for line in lines if line.strip())

    # what each fake tool does (on the driver thread)
    def _goto(self, url):
        self.page.goto(url)
        return f"navigated to {self.page.url}"

    def _click(self, uid):
        self.page.click(uid)
        return f"clicked {uid}"

    def _fill(self, uid, value):
        if self.page.eval_on_selector(uid, "e => e.tagName") == "SELECT":
            self.page.select_option(uid, value)   # DevTools MCP's fill also picks options
        else:
            self.page.fill(uid, value)
        return f"filled {uid}"

    def _wait_for(self, text):
        self.page.get_by_text(text).wait_for(state="visible")
        # A stand-in for the time a real agent takes: the recorder has logged the order request.
        _wait_until(self._logged_post, what="the recorder to log POST /api/order")
        return f"found {text!r}"

    def _snapshot(self):
        return self.page.inner_text("body")

    def tools(self) -> list:
        def on_driver(fn, *args):
            return asyncio.wrap_future(self.pool.submit(fn, *args))

        async def navigate_page(url: str) -> str:
            return await on_driver(self._goto, url)

        async def click(uid: str) -> str:
            return await on_driver(self._click, uid)

        async def fill(uid: str, value: str) -> str:
            return await on_driver(self._fill, uid, value)

        async def wait_for(text: str) -> str:
            return await on_driver(self._wait_for, text)

        async def take_snapshot() -> str:
            return await on_driver(self._snapshot)

        mine = [StructuredTool.from_function(coroutine=f, name=f.__name__, description=d)
                for f, d in ((navigate_page, "Open a URL."),
                             (click, "Click an element (uid: a CSS selector here)."),
                             (fill, "Type into a field or choose an option."),
                             (wait_for, "Wait until a text shows."),
                             (take_snapshot, "The page text."))]
        names = {t.name for t in mine}
        return mine + [t for t in fake_browser_tools() if t.name not in names]

    def close(self) -> None:
        def stop():
            self.browser.close()
            self.pw.stop()
        self.pool.submit(stop).result(timeout=30)
        self.pool.shutdown()


@pytest.fixture(scope="module")
def explored(tmp_path_factory, monkeypatch_module):
    srv, orders = _serve()
    site = f"http://127.0.0.1:{srv.server_port}/"
    out = tmp_path_factory.mktemp("explore") / "out"
    log_path = out / SITE_ID / "explorer-log.jsonl"
    chromes: list[ChromeProcess] = []

    class Tracked(ChromeProcess):   # the real ChromeProcess; only remembered for the checks
        def __init__(self, **kw):
            super().__init__(**kw)
            chromes.append(self)
    monkeypatch_module.setattr(cli, "ChromeProcess", Tracked)

    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "order tickets", "start_url": site}]})),
        call("start_flow", {"name": "order_tickets"}),
        call("fill", {"uid": "select.tickets", "value": "2"}),
        call("click", {"uid": "button.continue"}),
        call("fill", {"uid": "#name", "value": "Sample Name"}),
        call("fill", {"uid": "#email", "value": f"scan+{SITE_ID}@example.com"}),
        call("click", {"uid": "button.send"}),
        call("wait_for", {"text": "Order received"}),
        call("end_flow", {"why": "a visitor orders tickets", "outcome": "completed"}),
        call("propose_tool", {"name": "order_tickets", "type": "dom_simulation",
                              "consequential": True, "description": "Order tickets.",
                              "inputs": {"tickets": "s1", "name": "s3", "email": "s4"},
                              "fixed": ["s2", "s5"]}),
        say("done"),
    ], calls=[])
    drivers: list[Driver] = []

    async def browser_tools_factory(cdp_url):
        driver = Driver(cdp_url, log_path)
        drivers.append(driver)

        async def close():
            await asyncio.to_thread(driver.close)
        return driver.tools(), close

    argv = [site, "--site-id", SITE_ID, "--model", "scripted", "--out", str(out),
            "--action-delay-ms", "50"]
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            code = pool.submit(cli.main, argv, llm_factory=lambda *a, **kw: model,
                               browser_tools_factory=browser_tools_factory).result(timeout=300)
    finally:
        srv.shutdown()
    return {"code": code, "out": out / SITE_ID, "model": model, "chromes": chromes,
            "orders": orders}


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_explore_a_local_site_end_to_end(explored):
    assert explored["code"] == 0
    model = explored["model"]
    assert model.cursor == len(model.responses)
    tool_answers = [m.content for m in model.calls[-1] if m.type == "tool"]
    assert tool_answers[-1] == "accepted", tool_answers
    assert explored["orders"] == [{"tickets": "2", "name": "Sample Name",
                                   "email": f"scan+{SITE_ID}@example.com"}]
    site_dir = explored["out"]
    for name in ("site-map.json", "explorer-state.sqlite", "explorer-log.jsonl",
                 "explorer-transcript.json", "explorer-run.json"):
        assert (site_dir / name).exists(), name
    doc = json.loads((site_dir / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    [flow] = doc["flows"]
    assert flow["name"] == "order_tickets" and flow["outcome"] == "completed"
    assert flow["tool"]["type"] == "dom_simulation" and flow["tool"]["consequential"] is True
    steps = {s["id"]: s for s in doc["steps"]}
    kinds = [steps[sid]["kind"] for sid in flow["steps"]]
    assert kinds == ["select", "click", "fill", "fill", "click"]
    send = steps[flow["steps"][-1]]
    by_id = {r["id"]: r for r in doc["requests"]}
    assert [(by_id[r]["method"], by_id[r]["path_template"]) for r in send["request_ids"]] == [
        ("POST", "/api/order")]
    assert doc["scan"]["explorer"]["stop_reason"] == "all tasks done"
    assert doc["scan"]["explorer"]["limits"]["action_delay_ms"] == 50


def test_chrome_is_gone_after_the_run(explored):
    [chrome] = explored["chromes"]
    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{chrome.port}/json/version", timeout=2)
    assert chrome.profile_dir and not Path(chrome.profile_dir).exists()


def test_clear_site_data_deletes_cookies_and_storage(tmp_path):
    srv, _ = _serve()
    site = f"http://127.0.0.1:{srv.server_port}/"

    def run():
        with ChromeProcess() as cdp:
            driver = Driver(cdp, tmp_path / "unused.jsonl")
            try:
                def fill_storage():
                    driver.page.goto(site)
                    driver.page.evaluate("document.cookie = 'seen=1; path=/';"
                                         "localStorage.setItem('cart', '2')")
                    return driver.page.evaluate("[document.cookie, localStorage.getItem('cart')]")

                def read_storage():
                    driver.page.reload()
                    return driver.page.evaluate("[document.cookie, localStorage.getItem('cart')]")

                before = driver.pool.submit(fill_storage).result(timeout=30)
                cli.clear_site_data(cdp, site.rstrip("/"))
                after = driver.pool.submit(read_storage).result(timeout=30)
                return before, after
            finally:
                driver.close()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            before, after = pool.submit(run).result(timeout=120)
    finally:
        srv.shutdown()
    assert before == ["seen=1", "2"]
    assert after == ["", None]
