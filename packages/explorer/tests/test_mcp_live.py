"""Live test: starts the explorer's Chrome and chrome-devtools-mcp through npx.

Opt-in: EXPLORER_MCP=1 uv run pytest explorer/tests/test_mcp_live.py -q -m mcp
The first run downloads chrome-devtools-mcp and is slow. Needs Node and network.

What it proves: the real tools of chrome-devtools-mcp 1.12.0 still work when wrapped by
guard_browser_tools and with_action_delay (same names and schemas), _navigate/_snapshot send the
right pageId, and the guard refuses another site before the real tool runs.
"""
import asyncio
import http.server
import os
import re
import socket
import threading
from functools import partial

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.cli import with_action_delay
from webmcp_forge_explorer.mcp import guard_browser_tools, load_devtools_tools
from webmcp_forge_explorer.nodes import Deps, _navigate, _page_id, _snapshot, _text

pytestmark = [
    pytest.mark.mcp,
    pytest.mark.skipif(os.environ.get("EXPLORER_MCP") != "1", reason="set EXPLORER_MCP=1"),
]

PAGE = b"""<!doctype html><html><head><title>Live page</title></head><body>
<h1>Hello live tools</h1>
<a href="/second.html">Go to second</a>
<label>Search <input id="q" type="text" name="q"></label>
</body></html>"""
SECOND = b"""<!doctype html><html><head><title>Second</title></head><body>
<h1>Second page</h1>
<label>Word <input id="w" type="text" name="w"></label>
</body></html>"""


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = SECOND if self.path.startswith("/second") else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def _deps(tools, tmp_path):
    return Deps(llm=None, browser_tools=tools, recorder=None, guard=None, clock=lambda: 0.0,
                limits={}, base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)


def _wrapped(tools, base):
    guarded = guard_browser_tools(tools, same_site=lambda u: u.startswith(base))
    return with_action_delay(guarded, 50)


def _uid(snapshot: str, role: str, label: str) -> str:
    """The uid of the first snapshot line with this role and label.

    chrome-devtools-mcp 1.12.0 lines look like `uid=1_3 textbox "Word " value="x"`; the label's
    own text is a separate line (`uid=1_2 "Word "`), so the role must match too."""
    for line in snapshot.splitlines():
        if re.search(rf'uid=\S+ {re.escape(role)} "', line) and label in line:
            m = re.search(r"uid=(\S+)", line)
            if m:
                return m.group(1)
    raise AssertionError(f"no uid for {label!r} in snapshot:\n{snapshot}")


def _tool(tools, name):
    return next(t for t in tools if t.name == name)


def test_load_tools_live():
    async def go():
        tools, close = await load_devtools_tools(url)
        try:
            return sorted(t.name for t in tools)
        finally:
            await close()

    with ChromeProcess() as url:
        names = asyncio.run(go())
    assert "take_snapshot" in names
    assert "evaluate_script" not in names
    assert "upload_file" not in names


def test_wrapped_real_tools_navigate_snapshot_click_fill(site, tmp_path):
    async def go(cdp_url):
        tools, close = await load_devtools_tools(cdp_url)
        try:
            wrapped = _wrapped(tools, site)
            deps = _deps(wrapped, tmp_path)
            nav = await _navigate(deps, site)
            assert nav is not None and nav.startswith("Successfully navigated"), nav
            snap = await _snapshot(deps)
            assert "Hello live tools" in snap, snap
            pid = await _page_id(deps)   # list_pages: "## Pages" then "1: Title (url) [selected]"
            assert pid == 1
            pid_arg = {"pageId": pid} if "pageId" in _tool(wrapped, "click").args else {}
            clicked = _text(await _tool(wrapped, "click").ainvoke(
                {"uid": _uid(snap, "link", "Go to second"), "includeSnapshot": True, **pid_arg}))
            assert clicked.startswith("Successfully clicked"), clicked
            assert "Latest page snapshot" not in clicked, clicked   # #357: the gate turns it off
            snap2 = await _snapshot(deps)
            assert "Second page" in snap2, snap2
            filled = _text(await _tool(wrapped, "fill").ainvoke(
                {"uid": _uid(snap2, "textbox", "Word"), "value": "pancakes", **pid_arg}))
            assert filled.startswith("Successfully filled"), filled
            snap3 = await _snapshot(deps)
            assert 'value="pancakes"' in snap3, snap3
        finally:
            await close()

    with ChromeProcess() as cdp_url:
        asyncio.run(go(cdp_url))


def test_guard_refuses_other_site_with_real_tools(site, tmp_path):
    async def go(cdp_url):
        tools, close = await load_devtools_tools(cdp_url)
        try:
            wrapped = _wrapped(tools, site)
            deps = _deps(wrapped, tmp_path)
            await _navigate(deps, site)
            pages_before = _text(await _tool(wrapped, "list_pages").ainvoke({}))
            answer = await _navigate(deps, "http://example.com/")
            assert answer is not None and answer.startswith("Refused:"), answer
            pages_after = _text(await _tool(wrapped, "list_pages").ainvoke({}))
            assert site in pages_after and "example.com" not in pages_after, pages_after
            assert pages_after == pages_before
        finally:
            await close()

    with ChromeProcess() as cdp_url:
        asyncio.run(go(cdp_url))
