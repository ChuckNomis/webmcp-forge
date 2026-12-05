"""Publish a draft, serve it, and let the REAL loader in Chromium read it from another origin.

This is the whole point of the command: a page on one origin loads the loader and the manifest from
another (a site that hosts the folder elsewhere), and the tools show up. A missing manifest must show as "HTTP 404", not as a
CORS error, because the server answers errors with CORS headers too.
"""
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish import export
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
    """#40: the tag with the runtime's `integrity` and `crossorigin` (as `DEPLOY.md` gives it for Shopify) runs the loader; with another file's hash
    the browser does not run it at all."""
    cdn_server, manifests = cdn
    body = default_loader().read_bytes()
    hash_ = export.integrity(body if right else body + b"// changed")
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


def site_server(folder):
    """One site that hosts the export itself, as DEPLOY.md says: the page with the tag, /api/hello, and /webmcp-forge/*."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.server.paths.append(self.path)
            if self.path == "/api/hello":
                body, kind = b'{"hello": "world"}', "application/json"
            elif self.path.startswith("/webmcp-forge/") and (folder / "webmcp-forge" / self.path.rsplit("/", 1)[1]).is_file():
                name = self.path.rsplit("/", 1)[1]
                body = (folder / "webmcp-forge" / name).read_bytes()
                kind = "application/json" if name.endswith(".json") else "text/javascript; charset=utf-8"
            elif self.path == "/":
                deploy = (folder / "DEPLOY.md").read_text("utf-8")
                tag = next(line for line in deploy.splitlines() if line.startswith("<script "))
                body, kind = f"<!doctype html><html><head><meta charset=utf-8>{tag}</head><body>page</body></html>".encode(), "text/html"
            else:
                body, kind = b"not found", "text/plain"
            self.send_response(404 if body == b"not found" else 200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.paths = []
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return server


def test_an_exported_folder_on_the_site_gives_the_page_its_tools(publish_browser, tmp_path):
    """The whole self-hosted path: `export` writes the folder; the site serves it and the tag from DEPLOY.md; the small
    file adds the full runtime (versioned name, its hash checked by the browser); the runtime reads tools.json next to
    it; a tool call works."""
    folder = tmp_path / "export"
    site = site_server(folder)
    try:
        draft = draft_for(f"http://127.0.0.1:{site.server_address[1]}")
        path = tmp_path / "scan-result.json"
        path.write_text(json.dumps(draft), "utf-8")
        assert main(["export", str(path), "--out", str(folder), "--approve", "--allow-no-site-map"]) == 0

        context, page = open_page(publish_browser, site)
        try:
            assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
            assert page.evaluate("Object.keys(window.__tools)") == ["hello"]
            version = export.runtime_version()
            assert site.paths[1:4] == ["/webmcp-forge/webmcp-forge.js", f"/webmcp-forge/webmcp-forge-loader.v{version}.js",
                                       "/webmcp-forge/tools.json"]
            answer = page.evaluate("async () => JSON.parse((await window.__tools.hello.execute({}, {})).content[0].text)")
            assert answer["ok"] is True and answer["data"] == {"hello": "world"}
        finally:
            context.close()
    finally:
        site.shutdown()
        site.server_close()
