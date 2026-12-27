"""One Chromium for every browser suite in the process (see packages/conftest.py).

Playwright's sync API allows one `sync_playwright()` per thread, so the scanner's `browser` and
the loader's `loader_browser` both borrow the workspace-wide `playwright_browser`. These tests
check that, and that the scanner's own `crawl()` (which starts a Playwright of its own, on a
worker thread) still runs while the shared one is open.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = pytest.mark.browser

PAGE = b'<!doctype html><html><head><meta charset="utf-8"><title>shared</title></head><body>hi</body></html>'


class _Page(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # keep test output clean
        pass

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)


@pytest.fixture
def tiny_site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_loader_browser_is_the_workspace_browser(request, loader_browser):
    try:
        shared = request.getfixturevalue("playwright_browser")
    except pytest.FixtureLookupError:
        pytest.skip("packages/conftest.py is not loaded: run pytest from packages/")
    assert loader_browser is shared
    assert loader_browser.is_connected()


def test_scanner_crawl_runs_while_the_shared_browser_is_open(loader_browser, tiny_site):
    crawler = pytest.importorskip("webmcp_forge_scanner.crawler")
    context = loader_browser.new_context()
    try:
        page = context.new_page()
        page.goto(tiny_site)
        result = crawler.crawl(tiny_site, crawler.CrawlOptions(max_depth=0))
        assert len(result.pages) == 1
        page.reload()  # the shared browser still works after crawl() closed its own
        assert page.title() == "shared"
    finally:
        context.close()
    assert loader_browser.is_connected()
