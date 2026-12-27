"""Guard.install on a real Chrome: a fake payment host on a second local port is never shown.

Site: http://127.0.0.1:<A>. Payment host: http://localhost:<B> (a different host name, marked as
payment with extra_payment_hosts). Everything runs on a worker thread because the shared session
fixture already holds the one sync Playwright of the main thread.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.guard import Guard

pytestmark = pytest.mark.browser
PAGES = Path(__file__).parent / "pages"


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return srv


@pytest.fixture
def servers():
    pay_hits: list[str] = []

    class Pay(BaseHTTPRequestHandler):
        def do_GET(self):
            pay_hits.append(self.path)
            self.send_response(200)
            if self.path.endswith(".js"):
                self.send_header("Content-Type", "application/javascript")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b"window.__paid = 1;")
                return
            self.send_header("Content-Type", "text/html")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b"<title>PAYMENT PAGE</title>card number")

        def log_message(self, *a):
            pass

    pay = _serve(Pay)
    pay_url = f"http://localhost:{pay.server_port}"

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            hops = {"/redirect": "/pay", "/redir-api": "/api", "/redir-script": "/sdk.js"}
            if self.path in hops:
                self.send_response(302)
                self.send_header("Location", pay_url + hops[self.path])
                self.end_headers()
                return
            body = (PAGES / "index.html").read_text(encoding="utf-8").replace("%PAY%", pay_url)
            if self.path == "/other":
                body = "<title>other</title>fine"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    site = _serve(Site)
    site_url = f"http://127.0.0.1:{site.server_port}"
    yield site_url, pay_url, pay_hits
    site.shutdown()
    pay.shutdown()


def _run(site_url, scenario, blocked_hosts=()):
    """Start Chrome, connect, install the guard, run scenario(guard, context, page), clean up.
    blocked_hosts: extra hosts Chrome itself cannot resolve (--host-resolver-rules)."""
    def work():
        from playwright.sync_api import sync_playwright

        with ChromeProcess(blocked_hosts=blocked_hosts) as cdp, sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp)
            context = browser.contexts[0]
            guard = Guard(site_url, extra_payment_hosts=("localhost",))
            guard.install(context)
            page = context.new_page()
            page.goto(site_url + "/")
            try:
                return scenario(guard, context, page)
            finally:
                browser.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(work).result(timeout=120)


def _no_payment_page(context):
    return all("localhost" not in p.url and "PAYMENT" not in (p.title() or "") for p in context.pages)


def test_button_to_payment_is_blocked(servers):
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        page.click("#go")
        page.wait_for_timeout(1000)
        assert page.url.startswith(site_url)
        assert _no_payment_page(context)
        assert guard.stopped_by == "blocked localhost"
        assert guard.blocked and guard.blocked[0]["reason"] == "block_payment"

    _run(site_url, scenario)
    assert pay_hits == []


def test_redirect_into_payment_ends_on_blank(servers):
    site_url, _, _ = servers

    def scenario(guard, context, page):
        page.click("#redir")
        page.wait_for_timeout(1500)
        assert page.url == "about:blank"
        assert _no_payment_page(context)
        assert guard.stopped_by == "blocked localhost"
        assert any(b["how"] == "landed" for b in guard.blocked)

    _run(site_url, scenario)


def test_popup_to_payment_is_blocked(servers):
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        page.click("#pop")
        page.wait_for_timeout(1500)
        assert _no_payment_page(context)
        assert guard.stopped_by == "blocked localhost"

    _run(site_url, scenario)
    assert pay_hits == []


def test_iframe_to_payment_is_blocked(servers):
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        page.click("#frame")
        page.wait_for_timeout(1500)
        assert all("localhost" not in f.url for f in page.frames)
        assert page.url.startswith(site_url)
        assert guard.stopped_by == "blocked localhost"

    _run(site_url, scenario)
    assert pay_hits == []


def test_normal_navigation_still_works(servers):
    site_url, _, _ = servers

    def scenario(guard, context, page):
        page.click("#ok")
        page.wait_for_timeout(500)
        assert page.url == site_url + "/other"
        assert guard.stopped_by is None and guard.blocked == []

    _run(site_url, scenario)


# -- redirect hops (finding 1a): Chrome's resolver cannot reach a payment host at all ----------
_FETCH = "fetch('/redir-api').then(r => r.status).catch(e => 'failed')"
_SCRIPT = """new Promise(done => { const s = document.createElement('script'); s.src = '/redir-script';
  s.onload = () => done('loaded'); s.onerror = () => done('error'); document.head.appendChild(s); })"""


def test_redirect_hops_reach_the_payment_host_without_resolver_rules(servers):
    """The control: the route alone does not see redirect hops (why the rules are needed)."""
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        page.evaluate(_FETCH)
        page.wait_for_timeout(300)

    _run(site_url, scenario)
    assert "/api" in pay_hits


def test_redirected_fetch_and_script_cannot_resolve_the_payment_host(servers):
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        assert page.evaluate(_FETCH) == "failed"
        assert page.evaluate(_SCRIPT) == "error"
        assert page.evaluate("window.__paid") is None
        page.wait_for_timeout(300)
        hops = [b for b in guard.blocked if b["how"] == "redirect"]
        assert {b["url"].rsplit("/", 1)[-1] for b in hops} >= {"api", "sdk.js"}
        assert all(not Guard.is_stop(b) for b in hops)     # sub-resources: blocked, not a stop
        assert guard.stopped_by is None

    _run(site_url, scenario, blocked_hosts=("localhost",))
    assert pay_hits == []


def test_redirected_navigation_with_resolver_rules_is_a_stop(servers):
    site_url, _, pay_hits = servers

    def scenario(guard, context, page):
        page.click("#redir")
        page.wait_for_timeout(1500)
        assert page.url.startswith(site_url) and _no_payment_page(context)
        assert guard.stopped_by == "blocked localhost"
        assert any(b["how"] == "redirect" and b["navigation"] for b in guard.blocked)

    _run(site_url, scenario, blocked_hosts=("localhost",))
    assert pay_hits == []
