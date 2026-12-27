"""Recorder on a real Chrome, driven by a second CDP client (a stand-in for DevTools MCP).

Site: http://127.0.0.1:<A>/shop.html (GET /api/price, POST /api/order, GET /api/status polled
every 300 ms). Payment host: http://localhost:<B> (marked as payment with extra_payment_hosts).
The driver opens its tab with a raw CDP `PUT /json/new` and drives it from another Playwright
connection on its own thread, so the Recorder only sees what the page does.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.identity import make_identity
from webmcp_forge_explorer.recorder import Recorder

pytestmark = pytest.mark.browser
PAGES = Path(__file__).parent / "pages"
ROLES = {"read", "write", "blocked", "background"}


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv


@pytest.fixture
def app():
    class Pay(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<title>PAYMENT PAGE</title>card number")

        def log_message(self, *a):
            pass

    pay = _serve(Pay)
    pay_url = f"http://localhost:{pay.server_port}"

    class Site(BaseHTTPRequestHandler):
        def _send(self, body: bytes, ctype: str = "application/json", headers: dict | None = None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", pay_url + "/pay")
                self.end_headers()
                return
            if self.path.startswith("/api/items/"):
                return self._send(b'{"item": 1}')
            if self.path.startswith("/api/price"):
                return self._send(b'{"price": 120}')
            if self.path.startswith("/api/status"):
                return self._send(b'{"ok": true}')
            if self.path.startswith("/cart.html"):
                return self._send((PAGES / "cart.html").read_bytes(), "text/html; charset=utf-8")
            if self.path in ("/changing-id.html", "/choice-fields.html"):
                return self._send((PAGES / self.path[1:]).read_bytes(), "text/html; charset=utf-8")
            if self.path.startswith("/framed.html"):   # #278: a page another site may not frame
                return self._send((PAGES / "job.html").read_bytes(), "text/html; charset=utf-8",
                                  {"X-Frame-Options": "SAMEORIGIN",
                                   "Content-Security-Policy": "frame-ancestors 'self' https://partner.example"})
            if self.path == "/regions.html":
                return self._send((PAGES / "regions.html").read_bytes(), "text/html; charset=utf-8")
            if self.path == "/job.html":
                return self._send((PAGES / "job.html").read_bytes(), "text/html; charset=utf-8")
            if self.path == "/job-hostile.html":   # the page tries to forge the reader's answer
                forged = (b"<script>window.__webmcpForgeReadText = () => ({css_selector: 'div#evil:nth-child(9)', "
                          b"text: 'fake'}); Element.prototype.closest = function () { return null; };</script>")
                return self._send((PAGES / "job.html").read_bytes().replace(b"<body>", b"<body>" + forged),
                                  "text/html; charset=utf-8")
            html = (PAGES / "shop.html").read_text(encoding="utf-8").replace("%PAY%", pay_url)
            self._send(html.encode(), "text/html")

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self._send(b'{"order": 7}')

        def log_message(self, *a):
            pass

    site = _serve(Site)
    yield f"http://127.0.0.1:{site.server_port}"
    site.shutdown()
    pay.shutdown()


@pytest.fixture
def chrome():
    with ChromeProcess() as cdp:
        yield cdp


@pytest.fixture
def recorder(chrome, app, tmp_path):
    guard = Guard(app, extra_payment_hosts=("localhost",))
    rec = Recorder(chrome, guard, tmp_path / "log.jsonl", identity=make_identity("t1"))
    rec.start()
    yield rec
    rec.stop()


def _wait_until(cond, what: str, timeout: float = 15.0) -> None:
    """Poll cond() until it is true. cond usually asks the recorder (recorder.requests(), ...),
    which runs on the recorder's own thread, so plain sleeping here does not stall its events."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def _status_is_background(recorder) -> bool:
    return any(r["path_template"] == "/api/status" and r["role"] == "background"
               for r in recorder.requests())


def _drive(cdp: str, url: str, actions, recorder=None) -> None:
    """Open a tab with raw CDP, then drive it from a second Playwright on its own thread.
    With a recorder, wait until it has marked the status poll as background before acting."""
    def work():
        from playwright.sync_api import sync_playwright

        req = urllib.request.Request(cdp + "/json/new?about:blank", method="PUT")
        with urllib.request.urlopen(req, timeout=10) as r:
            target = json.load(r)["id"]
        with sync_playwright() as pw:
            context = pw.chromium.connect_over_cdp(cdp).contexts[0]
            page = None
            for p in context.pages:
                s = context.new_cdp_session(p)
                if s.send("Target.getTargetInfo")["targetInfo"]["targetId"] == target:
                    page = p
                s.detach()
            assert page is not None, "the driver's tab was not found"
            page.goto(url)
            if recorder is not None:
                _wait_until(lambda: _status_is_background(recorder), "the status poll")
            actions(page)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(work).result(timeout=120)


def _shown(flow, step):
    by_id = {r["id"]: r for r in flow.requests}
    return [(by_id[i]["method"], by_id[i]["path_template"], by_id[i]["role"]) for i in step["request_ids"]]


def test_requests_attach_to_the_step_that_caused_them(recorder, chrome, app):
    def actions(page):
        page.select_option("select.ticket-quantity", "2")
        page.wait_for_timeout(1000)
        page.click("button.send")
        page.wait_for_timeout(1000)

    recorder.mark_flow_start("order")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    select = [s for s in flow.steps if s["kind"] == "select"]
    click = [s for s in flow.steps if s["kind"] == "click"]
    assert len(select) == 1 and len(click) == 1
    select, click = select[0], click[0]
    assert select["value"] == "2"
    assert select["css_selector"] == "form select.ticket-quantity"
    assert select["id"] == "s1" and click["id"] == "s2"
    assert select["page_id"].startswith("p") and select["navigated_to"] is None
    assert set(select) == {"id", "page_id", "kind", "css_selector", "label", "value",
                           "request_ids", "navigated_to"}
    assert _shown(flow, select) == [("GET", "/api/price", "read")]
    assert _shown(flow, click) == [("POST", "/api/order", "write")]
    by_id = {r["id"]: r for r in flow.requests}
    assert by_id[select["request_ids"][0]]["triggered_by"] == "step:s1"
    assert all(r["role"] in ROLES for r in flow.requests)
    assert 'select form select.ticket-quantity "2" -> GET /api/price (read)' in flow.summary_text()
    assert "POST /api/order (write)" in flow.summary_text()


def test_polling_is_background(recorder, chrome, app):
    def actions(page):
        page.select_option("select.ticket-quantity", "1")
        page.wait_for_timeout(1000)
        page.click("button.twice")
        page.wait_for_timeout(1000)

    recorder.mark_flow_start("refresh")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    status = [r for r in flow.requests if r["path_template"] == "/api/status"]
    assert len(status) >= 3 and all(r["role"] == "background" for r in status)
    attached = {i for s in flow.steps for i in s["request_ids"]}
    assert not attached & {r["id"] for r in status}
    assert "background: GET /api/status" in flow.summary_text()

    twice = [s for s in flow.steps if s["kind"] == "click"][0]
    prices = [r for r in flow.requests
              if r["path_template"] == "/api/price" and r["triggered_by"] == f"step:{twice['id']}"]
    assert len(prices) == 2  # both are recorded ...
    assert _shown(flow, twice) == [("GET", "/api/price", "read")]  # ... the step lists it once


def test_payment_request_is_logged_as_blocked(recorder, chrome, app, tmp_path):
    def actions(page):
        page.click("button.pay")
        page.wait_for_timeout(1500)

    recorder.mark_flow_start("pay")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    pay = [s for s in flow.steps if s["kind"] == "click"][0]
    blocked = [r for r in flow.requests if r["role"] == "blocked"]
    assert blocked and "localhost" in blocked[0]["url"]
    assert blocked[0]["id"] in pay["request_ids"]
    assert "localhost (blocked)" in flow.summary_text()

    steps, requests = recorder.steps(), recorder.requests()
    recorder.stop()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted(x["id"] for x in lines if x["type"] == "step") == sorted(s["id"] for s in steps)
    assert sorted(x["id"] for x in lines if x["type"] == "request") == sorted(r["id"] for r in requests)
    assert len(lines) == len(steps) + len(requests)
    with urllib.request.urlopen(chrome + "/json/version", timeout=5) as r:
        assert r.status == 200  # stop() leaves Chrome running


def test_fill_keeps_only_identity_values(recorder, chrome, app, tmp_path):
    def actions(page):
        page.fill("input[placeholder='Your nickname']", "my real nickname")
        page.fill("input[placeholder='Email']", "scan+t1@example.com")
        page.wait_for_timeout(800)

    _drive(chrome, app + "/shop.html", actions, recorder)
    fills = {s["css_selector"]: s["value"] for s in recorder.steps() if s["kind"] == "fill"}
    assert fills == {'input[placeholder="Your nickname"]': "", 'input[placeholder="Email"]': "scan+t1@example.com"}
    recorder.stop()
    log = (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert "my real nickname" not in log
    assert "scan+t1@example.com" in log


def test_card_field_flag(recorder, chrome, app):
    def actions(page):
        page.click("input[placeholder='Email']")
        # Barrier: a click step after the focus. Once the recorder has that step, it has also
        # handled anything the Email focus sent before it (bindings arrive in order).
        page.click("button.twice")
        _wait_until(lambda: any(s["kind"] == "click" for s in recorder.steps()), "the barrier step")
        assert not recorder.card_field_seen
        page.click("input[placeholder='Card number']")
        _wait_until(lambda: recorder.card_field_seen, "the card field flag")

    assert not recorder.card_field_seen
    _drive(chrome, app + "/shop.html", actions, recorder)
    assert recorder.card_field_seen


def test_repeats_inside_one_step_are_not_background(recorder, chrome, app):
    def actions(page):
        page.click("button.many")
        page.wait_for_timeout(2500)  # past the idle window: nothing may relabel them later

    recorder.mark_flow_start("items")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    click = [s for s in flow.steps if s["kind"] == "click"][0]
    items = [r for r in flow.requests if r["path_template"].startswith("/api/items/")]
    assert len(items) == 3 and all(r["role"] == "read" for r in items)
    assert all(r["triggered_by"] == f"step:{click['id']}" for r in items)
    assert [(m, t.startswith("/api/items/"), role) for m, t, role in _shown(flow, click)] ==         [("GET", True, "read")]
    status = [r for r in flow.requests if r["path_template"] == "/api/status"]
    assert status and all(r["role"] == "background" for r in status)


def test_redirect_into_payment_is_blocked_landed(recorder, chrome, app):
    seen = {}

    def actions(page):
        page.click("a.redir")
        page.wait_for_timeout(1500)
        seen["url"] = page.url

    recorder.mark_flow_start("pay_redirect")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    assert seen["url"] == "about:blank"
    landed = [r for r in recorder.requests() if r.get("blocked_how") == "landed"]
    assert landed and landed[0]["role"] == "blocked" and "localhost" in landed[0]["url"]
    assert not landed[0].get("not_sent")  # that request did reach the payment host
    assert "localhost (blocked, landed)" in flow.summary_text()
    assert flow.stopped_by == "blocked localhost"
    assert recorder.pages() and not any("localhost" in p["url"] for p in recorder.pages())


def test_payment_script_is_blocked_but_not_a_stop(recorder, chrome, app):
    def actions(page):
        page.click("button.sdk")
        _wait_until(lambda: any(r["role"] == "blocked" for r in recorder.requests()), "the block")

    recorder.mark_flow_start("sdk")
    _drive(chrome, app + "/shop.html", actions, recorder)
    flow = recorder.mark_flow_end()

    blocked = [r for r in flow.requests if r["role"] == "blocked"]
    assert blocked and "sdk.js" in blocked[0]["url"] and blocked[0]["blocked_how"] == "request"
    assert flow.stopped_by is None
    assert "stopped:" not in flow.summary_text()


def test_next_flow_after_a_stop_is_not_stopped(recorder, chrome, app):
    def pay(page):
        page.click("button.pay")
        _wait_until(lambda: any(r["role"] == "blocked" for r in recorder.requests()), "the block")

    recorder.mark_flow_start("pay")
    _drive(chrome, app + "/shop.html", pay, recorder)
    first = recorder.mark_flow_end()
    assert first.stopped_by == "blocked localhost"

    def choose(page):
        page.select_option("select.ticket-quantity", "2")
        page.wait_for_timeout(500)

    recorder.mark_flow_start("choose")
    _drive(chrome, app + "/shop.html", choose, recorder)
    second = recorder.mark_flow_end()
    assert second.steps and second.stopped_by is None


def test_pages_skip_blank_and_hide_secrets(recorder, chrome, app):
    _drive(chrome, app + "/shop.html?token=abc123", lambda page: None, recorder)
    urls = [p["url"] for p in recorder.pages()]
    assert urls and all(u.startswith("http") for u in urls)
    assert not any("abc123" in u for u in urls)
    assert recorder.failures() == []


def test_each_page_has_the_frame_headers_of_its_document(recorder, chrome, app):
    # #278: the same rule as the scanner (frame_policy); a page without them says so with nulls
    _drive(chrome, app + "/framed.html", lambda page: page.wait_for_timeout(500))   # no status poll here
    _drive(chrome, app + "/job.html", lambda page: page.wait_for_timeout(500))
    by_url = {p["url"]: p for p in recorder.pages()}
    assert by_url[app + "/framed.html"]["frame_policy"] == {
        "x_frame_options": "SAMEORIGIN", "frame_ancestors": "'self' https://partner.example"}
    assert by_url[app + "/job.html"]["frame_policy"] == {"x_frame_options": None, "frame_ancestors": None}


def test_lost_chrome_is_reported(app, tmp_path):
    chrome = ChromeProcess()
    cdp = chrome.start()
    rec = Recorder(cdp, Guard(app), tmp_path / "log.jsonl")
    rec.start()
    try:
        chrome.close()
        for _ in range(100):
            if rec.error is not None:
                break
            threading.Event().wait(0.1)
        assert rec.error is not None
        with pytest.raises(RuntimeError) as info:
            rec.steps()
        assert info.value.__cause__ is not None
    finally:
        rec.stop()
        chrome.close()


def test_typed_text_never_reaches_request_samples(recorder, chrome, app, tmp_path):
    """The order body carries what was typed; requests() and the log show <typed> / <card>."""
    def actions(page):
        page.fill("input[placeholder='Your nickname']", "my real nickname")
        page.fill("input[placeholder='Card number']", "4111 1111 1111 1111")
        page.click("button.send")
        _wait_until(lambda: any(r["path_template"] == "/api/order" for r in recorder.requests()),
                    "the order request")

    _drive(chrome, app + "/shop.html", actions, recorder)
    order = [r for r in recorder.requests() if r["path_template"] == "/api/order"][0]
    assert "<typed>" in order["request_body_sample"]
    recorder.stop()
    text = json.dumps(order) + (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert "my real nickname" not in text and "4111" not in text


def test_form_data_post_keeps_its_text_fields_never_the_file(recorder, chrome, app, tmp_path):
    """#730: the explorer records with the scanner's capture, so a FormData POST gets its text fields too."""
    def actions(page):
        page.evaluate("""async () => {
          const fd = new FormData();
          fd.append('action', 'shop_compare'); fd.append('ids', '2101,3202'); fd.append('password', 'Zq9-DISTINCT-pw');
          fd.append('cv', new File([new Uint8Array([0x25, 0xff, 0xfe, 0x00]), 'SECRETFILE'], 'cv-dana.pdf'));
          await fetch('/api/order', {method: 'POST', body: fd});
        }""")
        _wait_until(lambda: any(r["path_template"] == "/api/order" for r in recorder.requests()),
                    "the order request")

    _drive(chrome, app + "/shop.html", actions, recorder)
    order = [r for r in recorder.requests() if r["path_template"] == "/api/order"][0]
    assert order["request_body_sample"] == "action=shop_compare&ids=2101%2C3202&password=REDACTED&cv=<file>"
    recorder.stop()
    text = json.dumps(order) + (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    assert "SECRETFILE" not in text and "cv-dana" not in text and "Zq9-DISTINCT-pw" not in text


def test_password_keystrokes_never_reach_the_log(recorder, chrome, app, tmp_path):
    """Each keystroke posts {"candidate": <text so far>} before any fill step exists (300 ms debounce)."""
    word = "hunter2pass"

    def actions(page):
        page.click("input.pw")
        page.keyboard.type(word, delay=40)
        _wait_until(lambda: sum(r["path_template"] == "/api/check" for r in recorder.requests()) >= len(word),
                    "every strength check")

    _drive(chrome, app + "/shop.html", actions, recorder)
    requests = recorder.requests()
    recorder.stop()
    text = json.dumps(requests) + (tmp_path / "log.jsonl").read_text(encoding="utf-8")
    for n in range(3, len(word) + 1):
        assert word[:n] not in text, word[:n]


# -- a card field ends the run, from any frame --------------------------------------------------
@pytest.fixture
def iframe_app():
    """A site page with an iframe from another origin that holds a card field and a plain field.
    Neither is a listed payment host. The iframe is http://www.localhost:<port> and the page is
    http://localhost:<port>: a different origin, but the same site for the guard (it ignores a
    leading www.). A frame on a different port would be blocked by the guard before any field
    could be focused, so that case cannot happen in a run."""
    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/frame"):
                body = (b'<form><input id="name" name="who" placeholder="Your name">'
                        b'<input id="card" autocomplete="cc-number">'
                        b'<button id="go" type="button">Go</button></form>')
            else:
                port = self.server.server_port
                body = f'<title>host</title><iframe src="http://www.localhost:{port}/frame.html"></iframe>'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    site = _serve(Site)
    yield f"http://localhost:{site.server_port}"
    site.shutdown()


@pytest.fixture
def iframe_recorder(chrome, iframe_app, tmp_path):
    rec = Recorder(chrome, Guard(iframe_app), tmp_path / "log.jsonl", identity=make_identity("t1"))
    rec.start()
    yield rec
    rec.stop()


def _focus_in_iframe(selector):
    def actions(page):
        # Locators wait for the iframe and the field; the focus itself comes from a script. An
        # unfocused tab fires no focusin, so the tab is brought to the front first.
        page.bring_to_front()
        page.frame_locator("iframe").locator(selector).evaluate("e => e.focus()")
    return actions


def test_card_field_in_cross_origin_iframe_stops(iframe_recorder, chrome, iframe_app):
    assert iframe_recorder.stop_reason() is None
    _drive(chrome, iframe_app + "/", _focus_in_iframe("#card"))
    _wait_until(lambda: iframe_recorder.stop_reason(), "the card field stop", timeout=2.0)
    assert iframe_recorder.stop_reason() == f"card field on {iframe_app}/"


def test_plain_text_field_does_not_stop(iframe_recorder, chrome, iframe_app):
    def actions(page):
        _focus_in_iframe("#name")(page)
        # Barrier: a focus on the card field would have reached the recorder before this click
        # step (bindings arrive in order), so no stop by now means no stop at all.
        page.frame_locator("iframe").locator("#go").click()
        _wait_until(lambda: any(s["kind"] == "click" for s in iframe_recorder.steps()),
                    "the barrier step")

    _drive(chrome, iframe_app + "/", actions)
    assert iframe_recorder.stop_reason() is None and not iframe_recorder.card_field_seen


# -- a GET form whose action is the same path: only the query changes --------------------------
@pytest.fixture
def search_app():
    """Like jobs.example.com: a native <form method=get> whose action is the page itself, two
    selects and an <input type=submit> (no script). "/" alone lists no jobs; "/?s=..&job_region=.."
    does. The search answer waits `slow["seconds"]` before it starts (a slow site search). With
    `slow["hash"]`, the old page changes its #hash 300 ms after the submit (a same-document
    navigation while the real one still waits)."""
    slow = {"seconds": 0.0, "hash": False}

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            if "?" in self.path:
                time.sleep(slow["seconds"])
                body = b"<title>jobs</title><p class=job>Job 1</p><p class=job>Job 2</p>"
            else:
                port = self.server.server_port
                body = (f'<title>home</title><form class="search_form" method="get" '
                        f'action="http://127.0.0.1:{port}/"><fieldset>'
                        '<select name="s"><option value="all_jobs">Field</option>'
                        '<option value="admin">Admin</option></select>'
                        '<select name="job_region"><option value="">Area</option>'
                        '<option value="dan">Dan</option></select>'
                        '<input type="submit" value="Find jobs"></fieldset></form>'
                        + ('<script>document.forms[0].addEventListener("submit", () => '
                           'setTimeout(() => { location.hash = "searching"; }, 300));</script>'
                           if slow["hash"] else '')).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    site = _serve(Site)
    yield f"http://127.0.0.1:{site.server_port}", slow
    site.shutdown()


@pytest.mark.parametrize("seconds, hash_change", [(0.0, False), (2.5, False), (2.5, True)])
def test_get_form_to_the_same_path_records_navigated_to(chrome, search_app, tmp_path, seconds,
                                                         hash_change):
    """Submitting the search changes only the query (/ -> /?s=admin&job_region=dan). The
    submit step says where it went, also when the answer takes longer than IDLE_SECONDS, and also
    when the old page changes its #hash while the answer is on its way."""
    app, slow = search_app
    slow["seconds"], slow["hash"] = seconds, hash_change
    rec = Recorder(chrome, Guard(app), tmp_path / "log.jsonl", identity=make_identity("t1"))
    rec.start()
    try:
        def actions(page):
            page.select_option("select[name=s]", "admin")
            page.select_option("select[name=job_region]", "dan")
            page.wait_for_timeout(300)
            page.click("input[type=submit]")
            page.wait_for_selector("p.job", timeout=15000)
            page.wait_for_timeout(500)

        rec.mark_flow_start("search")
        _drive(chrome, app + "/", actions)
        flow = rec.mark_flow_end()
        submit = [s for s in flow.steps if s["kind"] == "click"]
        assert len(submit) == 1, flow.steps
        assert submit[0]["navigated_to"] == app + "/?s=admin&job_region=dan"
        assert app + "/?s=admin&job_region=dan" in {p["url"] for p in rec.pages()}
    finally:
        rec.stop()


def test_read_text_records_an_extract_step(recorder, chrome, app):
    assert recorder.read_text("job title", "קורס מעשי").startswith("Refused: ")  # no flow open
    recorder.mark_flow_start("read a job")
    _drive(chrome, app + "/job.html", lambda page: page.wait_for_timeout(300))
    step = recorder.read_text("job title", "קורס מעשי – תחזוקת")
    refused = recorder.read_text("note", "Position only")
    flow = recorder.mark_flow_end()

    assert isinstance(step, dict), step
    assert step["kind"] == "extract" and step["css_selector"] == "h3.ad_title"
    assert step["label"] == "job title" and step["value"] == "קורס מעשי – תחזוקת מערכות מים"
    assert step["request_ids"] == [] and step["navigated_to"] is None and step["page_id"].startswith("p")
    assert refused.startswith("Refused: ") and "larger block" in refused
    assert [s["id"] for s in flow.steps] == [step["id"]]  # the refusal recorded nothing
    assert flow.steps[0]["value"] == step["value"]


def test_choose_clicks_a_styled_radio_a_point_click_misses(recorder, chrome, app):
    """a chain-store site's regions: the radio lies under a banner and the other radios, so a click at its
    centre never reaches it; choose clicks the element, and the step script records it."""
    assert recorder.choose("North").startswith("Refused: ")  # no flow open
    recorder.mark_flow_start("filter by region")

    def point_click(page):   # what DevTools MCP's click does: the centre of the element, which the banner covers
        box = page.locator('input[aria-label="North"]').bounding_box()
        page.mouse.click(max(1, min(box["x"] + box["width"] / 2, page.evaluate("innerWidth") - 1)),
                         box["y"] + box["height"] / 2)
        page.wait_for_timeout(300)
        assert page.text_content("#shown") == "all"

    _drive(chrome, app + "/regions.html", point_click)
    answer = recorder.choose("North")
    missing = recorder.choose("East")
    twice = recorder.choose("Twice")
    off = recorder.choose("Off")
    traps = [recorder.choose("Trap"), recorder.choose("Unseen")]   # a spam trap: no label a person sees
    _wait_until(lambda: any(r["path_template"].startswith("/api/items/") for r in recorder.requests()), "the region request")
    flow = recorder.mark_flow_end()

    assert answer.startswith("Clicked the radio 'North': it is checked now"), answer
    assert missing.startswith("Refused: no shown radio or checkbox") and "North" in missing, missing
    assert twice.startswith("Refused: 2 radios or checkboxes"), twice
    assert off == "Refused: it is disabled", off
    assert all(t.startswith("Refused: no shown radio or checkbox") for t in traps), traps
    # the point click on the banner recorded nothing; choose's click is the one step, with its request
    assert [(x["kind"], x["css_selector"], x["label"]) for x in flow.steps] == [("click", 'input[data-cat="31"]', "North")]
    assert flow.steps[0]["request_ids"], flow.steps
    assert any(r["url"].endswith("/api/items/31") for r in flow.requests), flow.requests


def test_a_page_cannot_forge_a_read(recorder, chrome, app):
    recorder.mark_flow_start("read a job")
    _drive(chrome, app + "/job-hostile.html", lambda page: page.wait_for_timeout(300))
    step = recorder.read_text("job title", "קורס מעשי – תחזוקת")
    recorder.mark_flow_end()
    assert isinstance(step, dict) and step["css_selector"] == "h3.ad_title", step


def test_a_tab_on_about_blank_is_not_read(recorder, chrome, app):
    recorder.mark_flow_start("read a job")
    _drive(chrome, app + "/job.html", lambda page: page.goto("about:blank"))
    assert recorder.read_text("job title", "קורס מעשי") == "Refused: no page of the site is open."
    recorder.mark_flow_end()


def test_flow_end_rebuilds_a_selector_that_now_matches_more(recorder, chrome, app, tmp_path):
    """#161: demostore's add button was the only button[name="add"] until recommendation cards
    loaded; the loader then found 9 and refused the tool. The flow end checks it again."""
    recorder.mark_flow_start("add_to_cart")

    def actions(page):
        page.click("button[name=plus]")      # the page's script sets the box: not a fill
        page.click("button[name=add]")
        page.wait_for_timeout(500)
        page.evaluate("window.addRecommendations(8)")

    _drive(chrome, app + "/cart.html", actions)
    _wait_until(lambda: len(recorder.steps()) >= 2, "the two clicks")
    flow = recorder.mark_flow_end()
    assert [(s["kind"], s["css_selector"]) for s in flow.steps] == [
        ("click", 'button[name="plus"]'), ("click", "form button.buy__submit")]
    recorder.stop()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {"type": "reselect", "step": flow.steps[1]["id"], "old": 'button[name="add"]',
            "new": "form button.buy__submit"} in lines


def test_flow_end_rewrites_only_steps_of_the_document_that_answered(recorder, chrome, app):
    """Review of #161: the same selector clicked on an earlier page of the same tab keeps its own."""
    recorder.mark_flow_start("two_pages")

    def actions(page):
        page.click("button[name=add]")
        page.wait_for_timeout(300)
        page.goto(app + "/cart.html?again=1")
        page.click("button[name=add]")
        page.wait_for_timeout(300)
        page.evaluate("window.addRecommendations(3)")

    _drive(chrome, app + "/cart.html", actions)
    _wait_until(lambda: len(recorder.steps()) >= 2, "the two clicks")
    flow = recorder.mark_flow_end()
    assert [s["css_selector"] for s in flow.steps] == ['button[name="add"]', "form button.buy__submit"]


def test_a_field_of_a_choice_is_not_unstable_when_the_other_choice_has_its_label(recorder, chrome, app):
    """A waitlist form: "No account" shows #1st-guest-email. A new load shows the customers' #login-email, with
    the same label and the same id on each load: another field, not this one with a new id. An id that a
    counter or a random word makes stays unstable."""
    recorder.mark_flow_start("waitlist")

    def actions(page):
        page.set_default_timeout(5000)
        page.click("#guest")
        page.fill("[id='1st-guest-email']", "a@example.com")
        page.click("text=Open menu")
        page.fill(".city", "Haifa")
        page.wait_for_timeout(1200)

    _drive(chrome, app + "/choice-fields.html", actions)
    _wait_until(lambda: len(recorder.steps()) >= 4, "the four steps")
    flow = recorder.mark_flow_end()
    assert [(s["css_selector"].split("-")[0], s.get("unstable", False)) for s in flow.steps] == [
        ("input#guest", False), ("input#\\31 st", False), ("button#menu", True), ("input#city", True)]


def test_flow_end_marks_a_selector_that_changes_on_a_new_load_unstable(recorder, chrome, app, tmp_path):
    """#487: "Show events" is #ui-id-<random> on each load. The flow end loads the page once more in a
    tab that is never recorded: that step becomes unstable; a stable id and an element that shows
    only after a click (not on a new load: not checked) stay as they are."""
    recorder.mark_flow_start("events")

    def actions(page):
        page.click("text=Show events")
        page.click("#stay")
        page.click("text=Next week")
        page.click("#more")
        page.click("button.pick")
        page.wait_for_timeout(300)

    _drive(chrome, app + "/changing-id.html", actions)
    _wait_until(lambda: len(recorder.steps()) >= 5, "the five clicks")
    pages_before, loads_before = recorder.pages(), [r for r in recorder.requests() if r["path_template"].startswith("/api/items/")]
    writes_before = recorder.guard.writes_seen
    flow = recorder.mark_flow_end()
    assert [(s["label"], s.get("unstable", False)) for s in flow.steps] == [
        ("Show events", True), ("Today", False), ("Next week", True), ("More", False), ("Concert", False)]
    assert flow.steps[0]["css_selector"].startswith("button#ui-id-")
    # The probe tab added no page, request or step.
    assert recorder.pages() == pages_before
    assert [r for r in recorder.requests() if r["path_template"].startswith("/api/items/")] == loads_before == loads_before[:1]
    assert len(recorder.steps()) == 5
    assert recorder.guard.writes_seen == writes_before   # the load's POST /api/track was not sent
    recorder.stop()
    lines = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["step"] for x in lines if x.get("type") == "unstable_selector"] == [
        flow.steps[0]["id"], flow.steps[2]["id"]]
