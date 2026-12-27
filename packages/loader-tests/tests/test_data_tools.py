"""`data-tools`: the tag names the tools file, next to the script by default (the self-hosted layout of `export`).

    <script src="/webmcp-forge/webmcp-forge.js" data-site-id="my-site" data-tools="tools.json" defer></script>

The address is read against the script's own address, so `tools.json` is the file next to the script. With no
`data-tools` the runtime reads `manifests/<site_id>.json` one folder up, as before (the layout of `serve`).
"""
from __future__ import annotations

import json

import pytest
from test_loader import api_tool, call_tool, console, manifest

pytestmark = pytest.mark.browser

SITE_ID = "loader-test-site"
HELLO = api_tool("hello", "GET", "/api/hello")
ROUTES = {"/api/hello": (200, "application/json", '{"hi": 1}')}
STUB_PATH = "/loader/webmcp-forge.js"


def tools_route(doc: dict):
    """Serve `doc` as a tools file, with the page's own origin in `origins` (the harness does that only for its own path)."""
    def answer(req: dict):
        body = dict(doc, origins=[f"http://{req['headers']['host']}"])
        return 200, "application/json", json.dumps(body)
    return answer


def tag(src: str, tools: str | None) -> str:
    attr = f' data-tools="{tools}"' if tools is not None else ""
    return f'<script src="{src}" data-site-id="{SITE_ID}"{attr}></script>'


def hits(page, path: str) -> int:
    return sum(1 for _, hit in page.site.hits if hit == path)


def test_the_runtime_reads_the_tools_file_the_tag_names(loader_page):
    doc = manifest(HELLO)
    routes = {**ROUTES, "/loader/my-tools.json": tools_route(doc)}
    page = loader_page(doc, routes, loader_tags=0, body=tag("/loader/webmcp-forge-loader.js", "my-tools.json"))

    assert hits(page, "/loader/my-tools.json") == 1
    assert hits(page, f"/manifests/{SITE_ID}.json") == 0
    assert call_tool(page, "hello", {})["result"]["ok"] is True


def test_with_no_data_tools_the_old_path_is_read(loader_page):
    page = loader_page(manifest(HELLO), ROUTES, loader_tags=0, body=tag("/loader/webmcp-forge-loader.js", None))

    assert hits(page, f"/manifests/{SITE_ID}.json") == 1
    assert call_tool(page, "hello", {})["result"]["ok"] is True


def test_a_tools_address_that_is_not_an_address_registers_nothing(loader_page):
    page = loader_page(manifest(HELLO), ROUTES, loader_tags=0, body=tag("/loader/webmcp-forge-loader.js", "http://["))

    assert page.evaluate("Object.keys(window.__tools)") == []
    assert any("data-tools" in line for line in console(page, "error"))


def test_the_small_first_file_passes_data_tools_on(loader_page):
    stub = (__import__("pathlib").Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge.js").read_text("utf-8")
    doc = manifest(HELLO)
    routes = {**ROUTES, STUB_PATH: (200, "text/javascript; charset=utf-8", stub), "/loader/my-tools.json": tools_route(doc)}
    page = loader_page(doc, routes, loader_tags=0, body=tag(STUB_PATH, "my-tools.json"))

    assert hits(page, "/loader/my-tools.json") == 1
    assert hits(page, f"/manifests/{SITE_ID}.json") == 0
    assert call_tool(page, "hello", {})["result"]["ok"] is True


def test_a_page_script_that_changes_src_during_the_wait_cannot_move_the_tools_file(loader_page):
    """The small file reads its tools address at once. A script that changes its `src` while WebMCP is late (to another
    server) does not move `tools.json` there."""
    from test_loader_stub import LATE
    stub = (__import__("pathlib").Path(__file__).resolve().parents[3] / "loader" / "webmcp-forge.js").read_text("utf-8")
    doc = manifest(HELLO)
    routes = {**ROUTES, STUB_PATH: (200, "text/javascript; charset=utf-8", stub), "/loader/my-tools.json": tools_route(doc)}
    move = f"<script>document.querySelector('script[src=\"{STUB_PATH}\"]').src = 'http://127.0.0.1:9{STUB_PATH}';</script>"
    page = loader_page(doc, routes, loader_tags=0, init_script=LATE, body=tag(STUB_PATH, "my-tools.json") + move)

    assert hits(page, "/loader/my-tools.json") == 1
    assert page.evaluate("document.querySelector('script[src*=\"webmcp-forge-loader.js\"]').dataset.tools").startswith(page.site.url)
    assert call_tool(page, "hello", {})["result"]["ok"] is True
