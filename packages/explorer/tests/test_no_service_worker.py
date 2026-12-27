"""Browser test: with the step script injected (as the recorder does), a page cannot register a
service worker, so the worker's own background ping never reaches the server (golden NOISE-04)."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from webmcp_forge_explorer import step_script_path

pytestmark = pytest.mark.browser

PAGE = b"""<title>sw</title><script>
window.__sw = 'pending';
navigator.serviceWorker.register('/sw.js').then(
  () => { window.__sw = 'registered'; }, () => { window.__sw = 'refused'; });
</script>"""
WORKER = b"self.addEventListener('activate', () => fetch('/ping'));"


@pytest.fixture
def site():
    hits: list[str] = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body, kind = (WORKER, "application/javascript") if self.path == "/sw.js" else (
                (b"ok", "text/plain") if self.path == "/ping" else (PAGE, "text/html"))
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", hits
    srv.shutdown()


def test_page_cannot_register_a_service_worker(explorer_browser, site):
    url, hits = site
    context = explorer_browser.new_context()
    try:
        context.add_init_script(path=str(step_script_path()))
        page = context.new_page()
        page.goto(url + "/")
        page.wait_for_function("window.__sw !== 'pending'", timeout=5000)
        assert page.evaluate("window.__sw") == "refused"
        page.wait_for_timeout(500)
    finally:
        context.close()
    assert "/sw.js" not in hits and "/ping" not in hits


def test_without_the_script_the_worker_registers(explorer_browser, site):
    """Control: the page itself works, so the test above proves the script, not a broken page."""
    url, hits = site
    context = explorer_browser.new_context()
    try:
        page = context.new_page()
        page.goto(url + "/")
        page.wait_for_function("window.__sw !== 'pending'", timeout=5000)
        assert page.evaluate("window.__sw") == "registered"
    finally:
        context.close()
