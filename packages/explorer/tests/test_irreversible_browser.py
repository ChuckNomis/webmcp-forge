"""Guard.install on a real Chrome: a form the seed tagged irreversible never reaches the server;
an untagged form on the same page does. Runs on a worker thread like test_guard_browser.py."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.irreversible import irreversible_forms

pytestmark = pytest.mark.browser

PAGE = b"""<title>book</title>
<form id="reserve" method="post" action="/reserve"><input name="time" value="19:00">
<button id="book">Book now</button></form>
<form id="contact" method="post" action="/contact"><input name="msg" value="hi">
<button id="send">Send</button></form>
<form id="hop" method="post" action="/x"><input name="time" value="20:00">
<button id="via">Send via /x</button></form>
<form id="newtab" method="post" action="/x" target="_blank"><input name="t" value="2">
<button id="pop">Send in a new tab</button></form>
<script>window.hop = (path) => fetch(path, {method: 'POST', body: 't=1'})
  .then(r => 'status ' + r.status).catch(e => 'failed');</script>"""
# Sends three requests while it closes (pagehide): Chrome sends them after the page is gone
LEAVE = b"""<title>leave</title><script>
window.addEventListener('pagehide', () => {
  navigator.sendBeacon('/ping', 'a');
  navigator.sendBeacon('/checkout/beacon', 'b');
  fetch('/contact/keep', {method: 'POST', body: 'c', keepalive: true});
});</script>"""
# A service worker: Chrome runs it in a target of its own, outside every page
SW = b"""self.addEventListener('message', e => fetch('/x', {method: 'POST', body: 't=1'})
  .then(r => 'status ' + r.status).catch(x => 'failed').then(t => e.source.postMessage(t)));"""


@pytest.fixture
def site():
    posts: list[str] = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            body = {"/sw.js": SW, "/leave": LEAVE}.get(self.path, PAGE)
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript" if body is SW else "text/html")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            posts.append(self.path)
            # 307 and 308 keep the method and the body
            hops = {"/x": ("/reserve", 307), "/x8": ("/reserve", 308), "/y": ("/contact", 307)}
            location, code = hops.get(self.path, ("/", 303))
            self.send_response(code)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", posts
    srv.shutdown()


def _run(site_url, scenario, never_send=()):
    seed = {"forms": [{"method": "post", "action": site_url + "/reserve", "risk": "irreversible"},
                      {"method": "post", "action": site_url + "/contact", "risk": "mutating"}]}

    def work():
        from playwright.sync_api import sync_playwright

        with ChromeProcess() as cdp, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp)
            context = browser.contexts[0]
            guard = Guard(site_url, irreversible_forms=irreversible_forms(seed), never_send=never_send)
            guard.install(context)
            page = context.new_page()
            page.goto(site_url + "/")
            try:
                return scenario(guard, page)
            finally:
                browser.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(work).result(timeout=120)


def test_tagged_form_is_never_sent_and_untagged_one_is(site):
    site_url, posts = site

    def scenario(guard, page):
        page.click("#book")
        page.wait_for_timeout(1000)
        assert [b["reason"] for b in guard.blocked] == ["block_irreversible"]
        assert guard.stopped_by is None
        page.goto(site_url + "/")
        page.click("#send")
        page.wait_for_timeout(1000)

    _run(site_url, scenario)
    assert posts == ["/contact"]


# -- a redirect hop (307/308) is seen too: Playwright's route never sees one ---------------------
@pytest.mark.parametrize("first", ["/x", "/x8"])   # 307, 308
def test_a_fetch_redirected_into_a_tagged_form_never_reaches_it(site, first):
    site_url, posts = site

    def scenario(guard, page):
        assert page.evaluate(f"window.hop('{first}')") == "failed"
        assert [(b["reason"], b["method"], b["how"], b["not_sent"]) for b in guard.blocked] == [
            ("block_irreversible", "POST", "redirect", True)]

    _run(site_url, scenario)
    assert posts == [first]                     # the first request went, the hop did not


def test_a_form_redirected_into_a_tagged_form_never_reaches_it_and_the_page_goes_back(site):
    site_url, posts = site

    def scenario(guard, page):
        page.click("#via", no_wait_after=True)
        for _ in range(100):   # Playwright calls pump the guard's events on this thread
            if guard.blocked and page.url == site_url + "/":
                break
            page.wait_for_timeout(100)
        assert [(b["reason"], b["how"], b["navigation"]) for b in guard.blocked] == [
            ("block_irreversible", "redirect", True)]
        page.wait_for_timeout(1000)                  # the error page has come and gone by now
        assert page.url == site_url + "/"            # back on the last good page, not an error page

    _run(site_url, scenario)
    assert posts == ["/x"]


def test_an_allowed_redirect_hop_is_sent_and_counts_as_a_write(site):
    site_url, posts = site

    def scenario(guard, page):
        assert page.evaluate("window.hop('/y')").startswith("status")
        assert guard.blocked == []
        assert guard.writes_seen == 2            # POST /y and its hop POST /contact

    _run(site_url, scenario)
    assert posts == ["/y", "/contact"]



# -- new targets: a popup and a service worker are watched from their first request ----------
def _wait_for(page, done, tries=100):
    for _ in range(tries):   # Playwright calls pump the guard's events on this thread
        if done():
            return
        page.wait_for_timeout(100)


def test_a_form_that_posts_into_a_new_tab_never_reaches_a_tagged_form(site):
    site_url, posts = site

    def scenario(guard, page):
        page.click("#pop")
        _wait_for(page, lambda: guard.blocked)
        page.wait_for_timeout(1000)
        assert [(b["reason"], b["how"], b.get("not_sent")) for b in guard.blocked] == [
            ("block_irreversible", "redirect", True)]

    _run(site_url, scenario)
    assert posts == ["/x"]


def test_a_service_worker_redirected_into_a_tagged_form_never_reaches_it(site):
    site_url, posts = site

    def scenario(guard, page):
        answer = page.evaluate("""() => Promise.race([
          (async () => {
            await navigator.serviceWorker.register('/sw.js');
            const reg = await navigator.serviceWorker.ready;
            return new Promise(res => {
              navigator.serviceWorker.onmessage = e => res(e.data);
              reg.active.postMessage('go');
            });
          })(),
          new Promise(res => setTimeout(() => res('no answer in 15 s'), 15000)),
        ])""")
        assert answer == "failed"
        assert [(b["reason"], b["how"], b.get("not_sent")) for b in guard.blocked] == [
            ("block_irreversible", "redirect", True)]

    _run(site_url, scenario)
    assert posts == ["/x"]                        # the worker's POST /x went, its hop did not


# -- a request sent while a page closes (sendBeacon, fetch keepalive) ------------------------
def test_a_beacon_or_keepalive_fetch_sent_on_leaving_never_reaches_a_blocked_path(site):
    site_url, posts = site

    def scenario(guard, page):
        page.goto(site_url + "/leave")
        page.goto(site_url + "/")                 # pagehide: the three requests go now
        _wait_for(page, lambda: "/ping" in posts)
        page.wait_for_timeout(1000)
        assert sorted(b["url"].removeprefix(site_url) for b in guard.blocked) == [
            "/checkout/beacon", "/contact/keep"]
        assert [w["url"].removeprefix(site_url) for w in guard.writes] == ["/ping"]   # counted once
        assert guard.writes_seen == 1

    _run(site_url, scenario, never_send=("/contact",))
    assert "/ping" in posts                       # a beacon does leave Chrome ...
    assert "/checkout/beacon" not in posts and "/contact/keep" not in posts   # ... but not these
