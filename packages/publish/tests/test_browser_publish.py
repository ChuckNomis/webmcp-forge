"""Publish a draft, serve it, and let the REAL loader in Chromium read it from another origin.

This is the whole point of the command: a page on one origin loads the loader and the manifest from
another (like the CDN), and the tools show up. A missing manifest must show as "HTTP 404", not as a
CORS error, because the server answers errors with CORS headers too.
"""
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish import cdn as cdn_module
from webmcp_forge_publish.cli import main
from webmcp_forge_publish.paths import default_loader
from webmcp_forge_publish.serve import make_server

pytestmark = pytest.mark.browser

STUB = """
(() => { window.__tools = {};
  Object.defineProperty(document, "modelContext", { configurable: true, value: { registerTool(t, o = {}) {
    window.__tools[t.name] = t; o.signal?.addEventListener("abort", () => delete window.__tools[t.name]); } } });
  window.__console = [];
  for (const level of ["error", "warn", "info"]) { const orig = console[level].bind(console);
    console[level] = (...a) => { window.__console.push(level + " " + a.map(String).join(" ")); orig(...a); }; }
})();
"""


def page_server(cdn_port: int, site_id: str, attrs: str = "", path: str = "loader/webmcp-forge-loader.js", tag: str | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/api/hello":
                body, kind = b'{"hello": "world"}', "application/json"
            else:
                script = tag or f'<script src="http://127.0.0.1:{cdn_port}/{path}"{attrs} data-site-id="{site_id}"></script>'
                body, kind = f"<!doctype html><html><head><meta charset=utf-8>{script}</head><body>page</body></html>".encode(), "text/html"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return server


def draft_for(origin: str) -> dict:
    """A small valid draft whose manifest is for the page at `origin`."""
    draft = copy.deepcopy(json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8")))
    tool = {"name": "hello", "description": "Say hello.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            "annotations": {"readOnlyHint": True}, "consequential": False,
            "action": {"type": "api_call", "request": {"method": "GET", "path": "/api/hello"}}}
    draft["manifest"] = {"schema_version": "2", "site_id": "demo-site", "origins": [origin], "endpoint_allowlist": [], "tools": [tool]}
    draft["scan"]["site_id"] = "demo-site"
    first = next(iter(draft["evidence"].values()))
    draft["evidence"] = {"hello": first}
    draft["review_notes"], draft["skipped"] = [], []
    return draft


@pytest.fixture
def cdn(tmp_path):
    manifests = tmp_path / "manifest"
    manifests.mkdir()
    loader = default_loader()
    assert loader is not None
    server = make_server(manifests, loader, "127.0.0.1", 0, log=False)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server, manifests
    server.shutdown()
    server.server_close()


def open_page(browser, page_origin_server):
    context = browser.new_context()
    context.add_init_script(STUB)
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{page_origin_server.server_address[1]}/", wait_until="load")
    page.wait_for_function("window.__webmcpForgeLoader !== undefined || window.__console.some(m => m.startsWith('error'))", timeout=10000)
    return context, page


def test_a_published_manifest_gives_the_page_its_tools_across_origins(publish_browser, cdn, tmp_path):
    cdn_server, manifests = cdn
    pages = page_server(cdn_server.server_address[1], "demo-site")
    try:
        draft = draft_for(f"http://127.0.0.1:{pages.server_address[1]}")
        path = tmp_path / "scan-result.json"
        path.write_text(json.dumps(draft), "utf-8")
        assert main(["publish", str(path), "--manifest-dir", str(manifests), "--approve", "--allow-no-site-map"]) == 0

        context, page = open_page(publish_browser, pages)
        try:
            assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
            assert page.evaluate("Object.keys(window.__tools)") == ["hello"]
            answer = page.evaluate("async () => JSON.parse((await window.__tools.hello.execute({}, {})).content[0].text)")
            assert answer["ok"] is True and answer["data"] == {"hello": "world"}
        finally:
            context.close()
    finally:
        pages.shutdown()
        pages.server_close()


def test_a_manifest_that_was_not_published_shows_as_404_not_as_a_cors_error(publish_browser, cdn):
    cdn_server, _ = cdn
    pages = page_server(cdn_server.server_address[1], "never-published")
    try:
        context, page = open_page(publish_browser, pages)
        try:
            errors = page.evaluate("window.__console.filter(m => m.startsWith('error'))")
            assert any("manifest HTTP 404" in e for e in errors), errors
            assert not any("CORS" in e or "Failed to fetch" in e for e in errors), errors
        finally:
            context.close()
    finally:
        pages.shutdown()
        pages.server_close()


@pytest.mark.parametrize("right", [True, False], ids=["right hash", "wrong hash"])
def test_the_tag_with_the_integrity_hash_runs_only_that_exact_loader(publish_browser, cdn, tmp_path, right):
    """#40: the tag that `upload-loader` prints (integrity and crossorigin) runs the loader; with another file's hash
    the browser does not run it at all."""
    cdn_server, manifests = cdn
    body = default_loader().read_bytes()
    hash_ = cdn_module.integrity(body if right else body + b"// changed")
    pages = page_server(cdn_server.server_address[1], "demo-site", f' integrity="{hash_}" crossorigin="anonymous"')
    try:
        draft = draft_for(f"http://127.0.0.1:{pages.server_address[1]}")
        path = tmp_path / "scan-result.json"
        path.write_text(json.dumps(draft), "utf-8")
        assert main(["publish", str(path), "--manifest-dir", str(manifests), "--approve", "--allow-no-site-map"]) == 0

        context = publish_browser.new_context()
        context.add_init_script(STUB)
        page = context.new_page()
        messages = []
        page.on("console", lambda message: messages.append(message.text))
        try:
            page.goto(f"http://127.0.0.1:{pages.server_address[1]}/", wait_until="load")
            if right:
                page.wait_for_function("window.__webmcpForgeLoader !== undefined", timeout=10000)
                assert page.evaluate("Object.keys(window.__tools)") == ["hello"]
            else:
                page.wait_for_timeout(1000)
                assert page.evaluate("window.__webmcpForgeLoaderLoaded === undefined && window.__webmcpForgeLoader === undefined")
                assert any("integrity" in text for text in messages), messages
        finally:
            context.close()
    finally:
        pages.shutdown()
        pages.server_close()


def bucket_server(bucket, manifests):
    """The CDN for the test: the files `upload-loader` put in the fake bucket, and the published manifests, with CORS."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.server.paths.append(self.path)
            name = self.path.lstrip("/")
            if name.startswith("manifests/") and (manifests / name.removeprefix("manifests/")).is_file():
                body, kind = (manifests / name.removeprefix("manifests/")).read_bytes(), "application/json"
            else:
                body, kind = bucket.live_body(name), "text/javascript; charset=utf-8"
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Type", kind)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.paths = []
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return server


def test_the_small_files_tag_from_upload_loader_loads_the_full_loader_and_the_tools_work(publish_browser, tmp_path, capsys):
    """#570 end to end: the real loader files go through `upload-loader` into a fake bucket; a page on another origin
    has the first tag that the command printed (the small file, with its hash; only the CDN's address is changed to
    the test's); the small file adds the full loader's versioned file with its hash; a tool call works. Both files
    are checked by the browser."""
    import re

    from s3_fakes import FakeBucket

    bucket, manifests = FakeBucket("webmcp-forge-test-cdn-123456789012"), tmp_path / "manifest"
    manifests.mkdir()
    assert main(["upload-loader", "--bucket", "webmcp-forge-test-cdn-123456789012", "--cdn-url", "https://cdn.example"],
                s3_client=bucket) == 0
    printed = re.search(r'<script async src="https://cdn\.example/([^"]+)" (integrity="[^"]+" crossorigin="anonymous") '
                        r'data-site-id="YOUR-SITE-ID"></script>', capsys.readouterr().out)
    version = cdn_module.loader_version(default_loader().read_text("utf-8"))
    assert printed and printed.group(1) == f"loader/webmcp-forge.v{version}.js"
    cdn_server = bucket_server(bucket, manifests)
    port = cdn_server.server_address[1]
    tag = printed.group(0).replace("https://cdn.example", f"http://127.0.0.1:{port}").replace("YOUR-SITE-ID", "demo-site")
    pages = page_server(port, "demo-site", tag=tag)          # the printed tag, async included
    try:
        draft = draft_for(f"http://127.0.0.1:{pages.server_address[1]}")
        path = tmp_path / "scan-result.json"
        path.write_text(json.dumps(draft), "utf-8")
        assert main(["publish", str(path), "--manifest-dir", str(manifests), "--approve", "--allow-no-site-map"]) == 0

        context, page = open_page(publish_browser, pages)
        try:
            assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
            assert page.evaluate("Object.keys(window.__tools)") == ["hello"]
            full = page.evaluate("document.querySelector('script[src*=\"webmcp-forge-loader.v\"]').integrity")
            assert full == cdn_module.integrity(bucket.live_body(cdn_module.pinned_loader_key(version)))
            assert cdn_server.paths[:2] == [f"/loader/webmcp-forge.v{version}.js", f"/loader/webmcp-forge-loader.v{version}.js"]
            answer = page.evaluate("async () => JSON.parse((await window.__tools.hello.execute({}, {})).content[0].text)")
            assert answer["ok"] is True and answer["data"] == {"hello": "world"}
        finally:
            context.close()
    finally:
        pages.shutdown()
        pages.server_close()
        cdn_server.shutdown()
        cdn_server.server_close()
