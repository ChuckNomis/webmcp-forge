"""replay_draft on a tiny local page: one review note per tool, nothing removed, no write reaches the site."""
from __future__ import annotations

from urllib.parse import urlsplit

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_explorer.replay import concrete_route, replay_draft, replay_tool, sample_input

pytestmark = pytest.mark.browser

PAGE = b"""<!doctype html><title>t</title>
<button id="one" onclick="document.getElementById('out').textContent='done'">Go</button>
<button class="twin">A</button><button class="twin">B</button>
<button id="danger">Pay</button><button id="sneaky" onclick="fetch('/api/save', {method: 'POST', body: 'x'})">Save</button>
<button id="gone" onclick="fetch('/cart/remove?id=3')">Trash</button>
<button id="add" onclick="fetch('/cart/add?id=3')">Add</button>
<button id="late" onclick="setTimeout(() => fetch('/cart/add?id=4'), 200)">Later</button>
<button id="hop" onclick="fetch('/go')">Hop</button><button id="jump" onclick="location.href='/go'">Jump</button>
<button id="okhop" onclick="fetch('/ok')">Fine</button><button id="slow" onclick="fetch('/slow')">Slow</button>
<button id="nm" onclick="fetch('/304')">Not modified</button><button id="hang" onclick="fetch('/hang')">Hang</button>
<button id="again" onclick="fetch('/shop?sort=new')">Again</button>
<button id="omit" onclick="fetch('/echo', {credentials: 'omit'}).then(() => fetch('/echo3'))">Omit</button>
<button id="framed" onclick="document.body.append(Object.assign(document.createElement('iframe'),
  {src: 'http://localhost:' + location.port + '/frame'}))">Frame</button>
<button id="ghost" style="display:none">Ghost</button>
<button id="sock" onclick="new WebSocket('ws://' + location.host + '/ws')">Socket</button>
<button id="sister" onclick="fetch('http://localhost:' + location.port + '/personal-area/x')">Sister</button>
<button id="beacon" onclick="document.getElementById('out').textContent='done';
  fetch('https://bf1234abc.bf.dynatrace.com/bf?type=js3', {method: 'POST', body: 'x'})">Beacon</button>
<button id="adlink" onclick="location.href='https://ad.doubleclick.net/ddm/clk/1'">Ad</button>
<button id="chat" onclick="document.getElementById('out').textContent='done';
  fetch('http://localhost:' + location.port + '/bot/conversation/history', {method: 'POST', body: 'x'})">Chat</button>
<button id="chatdel" onclick="document.getElementById('out').textContent='done';
  fetch('http://localhost:' + location.port + '/bot/conversation/history', {method: 'POST', body: 'do=delete'})">Clear</button>
<p id="out"></p>"""


class Handler(BaseHTTPRequestHandler):
    seen: list[str] = []
    cookies: dict[str, str] = {}   # path -> the Cookie header it came with (#392)

    def do_GET(self):
        self.seen.append("GET " + self.path)
        self.cookies[self.path] = self.headers.get("Cookie") or ""
        if self.path == "/frame":   # a page of another site (localhost) in a frame of 127.0.0.1
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<img src="http://127.0.0.1:%d/echo2">' % self.server.server_port)
            return
        # #391: a GET that redirects to a write, one that does not, a slow one, and moved pages
        hops = {"/go": "/cart/add?id=5", "/ok": "/fine", "/slow": "/cart/add?id=6", "/start": "/plain",
                "/start-write": "/cart/add?id=7", "/304": "/fine",
                "/lap": "/a/%2e%2e/lap?mutate=1",   # Chrome reads it as /lap?mutate=1 (Codex round 2)
                "/app.js": "/cart/add?id=8"}        # a script of the page that redirects to a write (Codex round 2)
        if self.path == "/hidden":   # #33: a page nobody looks at (the loader opens no "Allow?" box there)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>h</title><button id="del">Delete my note</button><script>'
                             b'Object.defineProperty(document, "visibilityState", {get: () => "hidden"});</script>')
            return
        if self.path == "/pinging":   # #464: the page sends the Dynatrace beacon while it loads
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>p</title><button id="one">Go</button>'
                             b"<script>fetch('https://bf9.bf.dynatrace.com/bf', {method: 'POST', body: 'x'})</script>")
            return
        if self.path == "/drawn-late":   # #529: a slow app draws its text 5.5 s after load, after the loader's 5 s wait
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>d</title><p id="late"></p>'
                             b"<script>setTimeout(() => { document.getElementById('late').textContent = 'drawn' }, 5500)</script>")
            return
        if self.path == "/binary":   # #527: the page sends a POST whose body is not UTF-8 text while it loads
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>b</title><button id="one">Go</button>'
                             b"""<button id="bin" onclick="fetch('/api/save', {method: 'POST', body: new Uint8Array([255, 254, 0])})">Bin</button>"""
                             b"""<button id="find" onclick="fetch('/api/search', {method: 'POST', body: new Uint8Array([255, ...new TextEncoder().encode(' q=parks')])})">Find</button>"""
                             b"""<button id="wipe" onclick="fetch('/api/search', {method: 'POST', body: new Uint8Array([255, ...new TextEncoder().encode(' do=delete')])})">Wipe</button>"""
                             b"<script>fetch('/collect', {method: 'POST', body: new Uint8Array([255, 254, 0, 1])})</script>")
            return
        if self.path == "/one-path":   # #712: one path holds a read (hb_compare) and a write with no risk word
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>o</title><script>const fd = a => { const f = new FormData(); '
                             b"f.append('action', a); f.append('ids', '5104,6384'); return f; };</script>"
                             b"""<button id="compare" onclick="fetch('/api/ajax', {method: 'POST', body: fd('hb_compare')})">Compare</button>"""
                             b"""<button id="note" onclick="fetch('/api/ajax', {method: 'POST', body: fd('hb_note')})">Note</button>""")
            return
        if self.path == "/scripted":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<!doctype html><title>s</title><button id="one">Go</button><script src="/app.js"></script>')
            return
        if self.path == "/slow":
            time.sleep(0.8)   # the answer comes after the 0.5 s quiet time
        if self.path == "/hang":
            time.sleep(4)     # no answer within the 3 s cap
        if self.path == "/304":   # not a redirect: the browser does not follow it
            self.send_response(304)
            self.send_header("Location", hops[self.path])
            self.end_headers()
            return
        if self.path in hops:
            self.send_response(302)
            self.send_header("Location", hops[self.path])
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Set-Cookie", "leak=1; Path=/" if self.path == "/echo" else "sid=1; Path=/; SameSite=Strict")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        self.seen.append("POST " + self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        if self.path == "/api/search":   # #484: a search sent as POST answers with what it was asked
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"asked": ' + (body or b"null") + b"}")
            return
        if self.path == "/api/ajax":   # #749: a form POST answers with the form it was sent
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"asked": body.decode()}).encode())
            return
        self.end_headers()

    def log_message(self, *a):
        pass


def tool(name, selector, consequential=False, props=None, required=(), routes=None):
    t = {"name": name, "description": f"tool {name}", "consequential": consequential,
         **({"requires_end_user_approval": True} if consequential else {}),
         "input_schema": {"type": "object", "properties": props or {}, "required": list(required),
                          "additionalProperties": False},
         "annotations": {}, "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": selector}]}}
    if routes:
        t["available_on"] = routes
    return t


def draft_of(url, tools):
    return {"kind": "webmcp-forge.scan_result", "schema_version": "2", "status": "draft",
            "scan": {"site_id": "t", "target_url": url, "started_at": "2026-01-01T00:00:00Z",
                     "finished_at": "2026-01-01T00:00:01Z", "scanner_version": "0",
                     "limits": {"max_pages": 1, "max_depth": 0, "max_actions_per_page": 0, "allow_mutations": True},
                     "model": "m", "token_usage": {"input_tokens": 0, "output_tokens": 0}},
            "manifest": {"schema_version": "2", "site_id": "t", "origins": [url],
                         "endpoint_allowlist": [], "tools": tools},
            "evidence": {}, "review_notes": ["old note"], "skipped": []}


def test_replay_notes_and_no_writes(explorer_browser):
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        tools = [tool("works", "#one"), tool("twins", "button.twin"), tool("pay", "#danger", True),
                 tool("sneaky", "#sneaky"), tool("trash", "#gone"),
                 tool("coded", "#one", props={"code": {"type": "string", "pattern": "^[A-Z]{3}$"}}, required=["code"]),
                 tool("detail", "#one", routes=["/product/{id}"]), tool("adder", "#add"), tool("later", "#late"), tool("hopper", "#hop"), tool("jumper", "#jump"), tool("okhop", "#okhop"), tool("slowhop", "#slow"), tool("nm", "#nm"), tool("hanger", "#hang"),
                 tool("moved", "#one", routes=["/start", "/plain"]), tool("moved_write", "#one", routes=["/start-write"]),
                 tool("scripted", "#one", routes=["/scripted"]), tool("socket", "#sock"), tool("omit", "#omit"), tool("framed", "#framed"),
                 tool("twostep", "#one"), tool("missing", "#nope")]
        tools[-2]["action"]["steps"].append({"op": "click", "selector": "#after-click"})
        tools[5]["input_schema"]["properties"]["code"] = {"type": "bogus"}   # a broken schema must not stop the run
        draft = draft_of(url, tools)
        assert validate_doc("scan-result", draft) == []
        site_map = {"pages": [], "forms": [], "requests": [
            {"id": "r1", "method": "GET", "url": url + "/cart/add?id=1", "path_template": "/cart/add", "role": "write"}]}
        out = replay_draft(draft, url, explorer_browser, site_map)
    finally:
        server.shutdown()
    assert [t["name"] for t in out["manifest"]["tools"]] == [t["name"] for t in tools]   # none removed
    notes = out["review_notes"]
    assert notes[0] == "old note"
    assert "works: replay passed on /" in notes
    assert any(n.startswith("twins: replay failed on /:") and "2 elements" in n for n in notes)
    # preflight: no click ran, so nothing on the page changed; a consequential tool is looked at too
    assert "works: preflight passed on / (all 1 steps)" in notes
    assert "pay: preflight passed on / (all 1 steps)" in notes
    assert any(n.startswith("twins: preflight failed on /:") and "2 elements" in n for n in notes)
    assert "twostep: preflight passed on / (1 of 2 steps; the rest depend on an earlier click)" in notes
    assert any(n.startswith("missing: preflight passed on /") and "is not on the page" in n for n in notes)
    assert "pay: not replayed, check by hand (it is consequential)" in notes
    assert "sneaky: not replayed fully on /: it tried to send POST /api/save; check by hand" in notes
    assert "trash: not replayed fully on /: it tried to send GET /cart/remove; check by hand" in notes
    assert "adder: not replayed fully on /: it tried to send GET /cart/add; check by hand" in notes
    # #389: a request the click starts a moment later is still seen (the loader returns right after the click)
    assert "later: not replayed fully on /: it tried to send GET /cart/add; check by hand" in notes
    # #391: the redirect hop of an allowed GET is judged too (a fetch and a page change)
    assert "hopper: not replayed fully on /: it tried to send GET /cart/add (a redirect from /go); check by hand" in notes
    assert "jumper: not replayed fully on /: it tried to send GET /cart/add (a redirect from /go); check by hand" in notes
    # #392: Chrome follows a harmless redirect itself, after the guard judged the hop
    assert "okhop: replay passed on /" in notes
    assert "GET /fine" in Handler.seen
    assert "slowhop: not replayed fully on /: it tried to send GET /cart/add (a redirect from /slow); check by hand" in notes
    assert "nm: replay passed on /" in notes   # a 304 is not a redirect
    assert "hanger: not verified on /: a request it sent got no answer within 3 s" in notes
    # the replay's own page opening follows a checked redirect with a new page load (the page keeps
    # its real address, so the loader offers the tool only where available_on fits: here /plain)
    assert "moved: replay passed on /start" in notes
    assert "GET /plain" in Handler.seen
    assert any(n.startswith("moved_write: not verified on /start-write:") for n in notes)
    # a script of the page stopped at a redirect: the page did not load fully, so a pass proves nothing
    assert "scripted: not verified on /scripted: a script of its page redirects (GET /cart/add (a redirect from /app.js)); it was not loaded" in notes
    # #392: Chrome's own cookie rules: no cookie for credentials "omit", none of SameSite=Strict across sites
    assert "omit: replay passed on /" in notes and "framed: replay passed on /" in notes
    assert Handler.cookies["/echo"] == "" and Handler.cookies["/echo2"] == ""
    # the cookie exists (the next plain fetch sends it), and the answer to the "omit" fetch set none (Codex)
    assert Handler.cookies["/echo3"] == "sid=1"
    assert "coded: not verified on /: no sample input" in notes
    assert "coded: preflight not verified on /: no sample input" in notes
    assert "detail: not verified: no concrete page for its route" in notes
    assert not [s for s in Handler.seen if s.startswith("POST") or "remove" in s or "/cart/add" in s or s.endswith("/ws")]   # zero writes reached the site
    assert validate_doc("scan-result", out) == []


def test_a_hidden_page_where_the_loader_opens_no_allow_box_is_not_verified(explorer_browser):
    # #33: the loader would ask (a "Delete" button), but opens no box on a hidden page; that proves nothing
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        draft = draft_of(url, [tool("remover", "#del", routes=["/hidden"])])
        out = replay_draft(draft, url, explorer_browser, {"pages": [], "forms": [], "requests": []})
    finally:
        server.shutdown()
    note = "remover: not verified on /hidden: the loader would ask for a yes, but the page was not shown, so it opened no box"
    assert note in out["review_notes"], out["review_notes"]


def test_a_page_closed_during_the_wait_is_not_verified():
    """#389 (Codex review): the page closes (or crashes) while the replay waits for late requests:
    the tool is "not verified" and the run goes on (a fake browser: a page cannot close itself here)."""
    browser = MagicMock()
    page = browser.new_context.return_value.new_page.return_value
    page.evaluate.side_effect = [False, None, {"ok": True}]   # no loader yet, load it, the call
    page.wait_for_timeout.side_effect = RuntimeError("Target page, context or browser has been closed")
    status, text = replay_tool(browser, "http://127.0.0.1:1", tool("closer", "#one"), {})
    assert (status, text) == ("unverified", "RuntimeError: Target page, context or browser has been closed")
    browser.new_context.return_value.close.assert_called_once()


def test_a_page_closed_during_the_settle_wait_is_not_verified_and_not_called():
    """#529 (Codex review): the page closes during the settle wait, before the call."""
    browser = MagicMock()
    page = browser.new_context.return_value.new_page.return_value
    page.evaluate.side_effect = [False, None, {"ok": True}]
    page.wait_for_timeout.side_effect = RuntimeError("Target page, context or browser has been closed")
    status, text = replay_tool(browser, "http://127.0.0.1:1", tool("closer", "#one"), {}, settle_ms=500)
    assert (status, text) == ("unverified", "RuntimeError: Target page, context or browser has been closed")
    assert page.evaluate.call_count == 2   # the loader check and the load; never the call


@pytest.mark.parametrize("breaks", ["enable", "new_context", "close"])
def test_the_redirect_guard_is_always_detached(breaks):
    """#392 (Codex review): the DevTools session goes away on every path, an error too."""
    browser = MagicMock()
    session = browser.new_browser_cdp_session.return_value
    if breaks == "enable":
        session.send.side_effect = RuntimeError("no Fetch")
        assert replay_tool(browser, "http://127.0.0.1:1", tool("t", "#one"), {}) == (
            "unverified", "the redirect guard could not start: RuntimeError")
    else:
        if breaks == "new_context":
            browser.new_context.side_effect = RuntimeError("no context")
        else:
            browser.new_context.return_value.close.side_effect = RuntimeError("closed twice")
        with pytest.raises(RuntimeError):
            replay_tool(browser, "http://127.0.0.1:1", tool("t", "#one"), {})
    session.detach.assert_called_once()


def test_replay_does_not_abort_the_page_it_opens(explorer_browser):
    """#281: the site map says a (filter) form writes GET /shop, and the tool's page is /shop."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        tools = [tool("on_shop", "#one", routes=["/shop"]), tool("again", "#again", routes=["/shop"]),
                 tool("lap", "#one", routes=["/lap"])]
        draft = draft_of(url, tools)
        site_map = {"pages": [{"id": "p1", "url": url + "/shop"}, {"id": "p2", "url": url + "/lap"}], "requests": [], "forms": [
            {"id": "f1", "page_id": "p1", "method": None, "action": url + "/shop", "risk": "mutating"},
            {"id": "f2", "page_id": "p2", "method": None, "action": url + "/lap", "risk": "mutating"}]}
        out = replay_draft(draft, url, explorer_browser, site_map)
    finally:
        server.shutdown()
    notes = out["review_notes"]
    assert "on_shop: replay passed on /shop" in notes                       # the page itself loads
    # what a tool sends to that path is still judged: the click sends GET /shop?sort=new
    assert "again: not replayed fully on /shop: it tried to send GET /shop; check by hand" in notes
    assert Handler.seen.count("GET /shop") >= 2                      # the opening loads reached the site
    assert "GET /shop?sort=new" not in Handler.seen
    # #391 (Codex round 2): only the first load is exempt; a redirect back to the page's own path is judged
    assert any(n.startswith("lap: not verified on /lap:") for n in notes)
    assert "GET /lap?mutate=1" not in Handler.seen


def test_sample_input_and_route():
    schema = {"type": "object", "required": ["a", "b", "c"], "properties": {
        "a": {"type": "string", "format": "email"}, "b": {"type": "integer", "minimum": 5, "maximum": 9},
        "c": {"type": "array", "items": {"enum": ["x", "y"]}}}}
    assert sample_input(schema) == {"a": "sample@example.com", "b": 5, "c": ["x"]}
    assert sample_input({"type": "object", "required": ["o"], "properties": {"o": {"type": "object"}}}) is None
    t = {"available_on": ["/product/{id}"]}
    assert concrete_route(t, ("http://h/about", "http://h/product/12?x=1")) == "/product/12?x=1"
    assert concrete_route(t, ()) is None


def test_replay_never_opens_or_sends_to_a_never_touch_path(explorer_browser):
    """#483: the permission file's never_touch paths reach the replay: a tool on such a page is not opened, and a
    request (or a redirect hop) to such a path is blocked like a write."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        tools = [tool("private", "#one", routes=["/personal-area"]), tool("again", "#again"), tool("okhop", "#okhop"),
                 tool("sister", "#sister"), tool("home", "#one"), tool("scripted", "#one", routes=["/scripted"])]
        out = replay_draft(draft_of(url, tools), url, explorer_browser, None,
                           never_touch=("/PERSONAL-AREA", "/shop", "/fine", "/app.js"))   # read as the permission file's rule reads paths
    finally:
        server.shutdown()
    notes, checks = out["review_notes"], out["checks"]
    assert checks["private"] == {"status": "not checked", "reason": "it is on a never_touch path (/personal-area)"}
    assert "private: not replayed: it is on a never_touch path (/personal-area)" in notes
    assert not any(s.startswith("GET /personal-area") for s in Handler.seen)            # never opened
    assert "again: not replayed fully on /: it tried to send GET /shop; check by hand" in notes
    assert "GET /shop?sort=new" not in Handler.seen
    assert any(n.startswith("okhop: not replayed fully on /: it tried to send GET /fine") for n in notes)   # a redirect hop
    assert "GET /fine" not in Handler.seen
    assert any(n.startswith("sister: not replayed fully on /: it tried to send GET /personal-area/x") for n in notes)   # another host too
    assert "GET /personal-area/x" not in Handler.seen
    assert "home: replay passed on /" in notes                                             # the rest is replayed as before
    # a script of the page on a never_touch path is blocked while the page loads: the page is not whole, so no verdict
    assert "scripted: not verified on /scripted: a script of its page was blocked (GET /app.js); it was not loaded" in notes
    assert "GET /app.js" not in Handler.seen
    assert validate_doc("scan-result", out) == []


def post_tool(name, path):
    return {"name": name, "description": f"tool {name}", "consequential": False, "annotations": {},
            "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"], "additionalProperties": False},
            "action": {"type": "api_call", "request": {"method": "POST", "path": path, "body": {"q": "{{q}}"}}}}


def test_a_post_the_permission_file_lists_as_a_read_is_checked_like_a_get(explorer_browser):
    """#484: a search sent as POST, listed in read_posts, is called twice with inputs from the scan's bodies; a POST
    that is not listed is still never sent."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        site_map = {"pages": [], "requests": [
            {"method": "POST", "url": url + "/api/search", "status": 200, "request_body_sample": '{"q": "parks"}'},
            {"method": "POST", "url": url + "/api/search", "status": 200, "request_body_sample": '{"q": "concerts"}'}]}
        erase = post_tool("erase", "/api/search")
        erase["action"]["request"]["body"] = {"q": "{{q}}", "do": "delete"}     # listed path, but the body asks for a delete
        tools = [post_tool("search", "/api/search"), post_tool("note", "/api/note"), post_tool("wipe", "/api/delete-search"), erase]
        site_map["requests"] += [{"method": "POST", "url": url + "/api/search", "status": 200, "request_body_sample": b}
                                 for b in ('{"q": "x", "do": "delete"}', '{"q": "y", "do": "delete"}')]
        site_map["requests"] += [{"method": "POST", "url": url + "/api/delete-search", "status": 200, "request_body_sample": b}
                                 for b in ('{"q": "a"}', '{"q": "b"}')]
        for i, r in enumerate(site_map["requests"]):   # a real site map has both (#662)
            r.update(id=f"r{i}", path_template=urlsplit(r["url"]).path)
        out = replay_draft(draft_of(url, tools), url, explorer_browser, site_map,
                           read_posts=("/api/search", "/api/delete-search"))
    finally:
        server.shutdown()
    checks = out["checks"]
    assert checks["search"]["status"] == "passed", checks["search"]
    assert Handler.seen.count("POST /api/search") == 2
    assert checks["note"]["status"] == "not checked" and "read_posts" in checks["note"]["reason"]
    assert "POST /api/note" not in Handler.seen
    # listed, but its path has a risk word: the replay's own rule still stops it
    assert checks["wipe"]["status"] == "not checked" and "POST /api/delete-search" not in Handler.seen
    assert checks["erase"]["status"] == "not checked" and Handler.seen.count("POST /api/search") == 2   # only search's two
    assert validate_doc("scan-result", out) == []


def test_a_pages_analytics_beacon_is_refused_but_is_not_the_tools_write(explorer_browser):
    """#464: the click does its job and the page's script also sends the Dynatrace beacon (POST .../bf). The beacon is
    refused (it never leaves the browser: no internet is needed), and the tool passes with a note about it."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        out = replay_draft(draft_of(url, [tool("pinged", "#beacon"), tool("writes", "#sneaky"), tool("ad", "#adlink"),
                                          tool("loads", "#one", routes=["/pinging"])]), url, explorer_browser, None)
    finally:
        server.shutdown()
    notes, checks = out["review_notes"], out["checks"]
    assert "pinged: replay passed on /" in notes and checks["pinged"]["status"] == "passed"
    assert "pinged: the page also sent POST bf1234abc.bf.dynatrace.com/bf (an analytics host, or a request the scan saw only on page loads); refused, not the tool's" in notes
    assert not any("pinged: not replayed fully" in n for n in notes)
    # a write to the site itself is still the tool's
    assert "writes: not replayed fully on /: it tried to send POST /api/save; check by hand" in notes
    # the tool's own page load is never a ping, even to an ad-tracker host
    assert any(n.startswith("ad: not replayed fully on /: it tried to send GET ad.doubleclick.net/ddm/clk/1") for n in notes)
    # a beacon the page sends while it loads is not the tool's run: no note
    assert "loads: replay passed on /pinging" in notes and not any(n.startswith("loads: the page also sent") for n in notes)


def test_a_post_the_scan_saw_only_on_page_loads_is_refused_but_is_not_the_tools_write(explorer_browser):
    """#543: the chat bot widget of Springfield sends POST bot.../conversation/history by itself. The site map records it
    only from page loads, so it is the page's own: refused (it never reaches the site), and the tool passes with a note.
    A POST the scan also saw from a step stays the tool's write."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    bot = f"http://localhost:{server.server_port}/bot/conversation/history"
    site_map = {"pages": [], "requests": [
        {"method": "POST", "url": bot, "path_template": "/bot/conversation/history", "triggered_by": "page_load:p1", "role": "background"},
        {"method": "POST", "url": url + "/api/save", "path_template": "/api/save", "triggered_by": "page_load:p1"},
        {"method": "POST", "url": url + "/api/save", "path_template": "/api/save", "triggered_by": "step:s1"}]}
    try:
        out = replay_draft(draft_of(url, [tool("chats", "#chat"), tool("writes", "#sneaky"), tool("clears", "#chatdel")]), url,
                           explorer_browser, site_map)
    finally:
        server.shutdown()
    notes, checks = out["review_notes"], out["checks"]
    assert "chats: replay passed on /" in notes and checks["chats"]["status"] == "passed", notes
    assert any(n.startswith(f"chats: the page also sent POST localhost:{server.server_port}/bot/conversation/history") for n in notes)
    assert "POST /bot/conversation/history" not in Handler.seen
    assert "writes: not replayed fully on /: it tried to send POST /api/save; check by hand" in notes
    # a risk word in the body (do=delete) stays the tool's, also on that path (Codex review)
    assert "clears: not replayed fully on /: it tried to send POST /bot/conversation/history; check by hand" in notes


def test_the_settle_wait_lets_a_slow_page_draw_before_the_call(explorer_browser):
    """#529: the loader waits 5 s for text to read; a page that draws later passes only with the settle wait before the
    call. The wait is part of the page opening: what the page sends meanwhile is not the tool's."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    read = {"name": "read_late", "description": "tool read_late", "consequential": False, "annotations": {},
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "available_on": ["/drawn-late"], "action": {"type": "dom_simulation", "steps": [{"op": "extract", "selector": "#late"}]}}
    answer: dict = {}
    manifest = draft_of(url, [read])["manifest"]
    try:
        without = replay_tool(explorer_browser, url, read, manifest, settle_ms=0)   # Codex review: the control
        status, text = replay_tool(explorer_browser, url, read, manifest, answer=answer, settle_ms=1500)
    finally:
        server.shutdown()
    assert without[0] == "failed" and "found nothing to read within 5000 ms" in without[1], without
    assert (status, text) == ("passed", ""), text
    assert answer["data"] == [{"selector": "#late", "texts": ["drawn"]}]


def test_a_post_with_a_binary_body_does_not_stop_the_replay(explorer_browser):
    """#527: Playwright fails to read a body that is not UTF-8 (`post_data`). The page's own binary POST while it loads
    is refused as before, and the tool still passes; a binary POST of the tool is still refused as the tool's write."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        out = replay_draft(draft_of(url, [tool("loads", "#one", routes=["/binary"]), tool("sends", "#bin", routes=["/binary"])]),
                           url, explorer_browser, None)
    finally:
        server.shutdown()
    notes = out["review_notes"]
    assert "loads: replay passed on /binary" in notes and out["checks"]["loads"]["status"] == "passed", notes
    assert "sends: not replayed fully on /binary: it tried to send POST /api/save; check by hand" in notes, notes
    assert "POST /collect" not in Handler.seen and "POST /api/save" not in Handler.seen


def test_the_risk_words_of_a_binary_body_still_count(explorer_browser):
    """#527 Codex review: a POST that `read_posts` lets go, with a body that is not UTF-8, goes; the same POST whose
    bytes say delete is refused, as a text body would be."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        find, wipe = (tool(n, f"#{n}", routes=["/binary"]) for n in ("find", "wipe"))
        found = replay_tool(explorer_browser, url, find, draft_of(url, [find])["manifest"], read_posts=("/api/search",))
        wiped = replay_tool(explorer_browser, url, wipe, draft_of(url, [wipe])["manifest"], read_posts=("/api/search",))
    finally:
        server.shutdown()
    assert found == ("passed", "") and Handler.seen.count("POST /api/search") == 1, (found, Handler.seen)
    assert wiped == ("blocked", "POST /api/search") and Handler.seen.count("POST /api/search") == 1, wiped


def test_a_call_that_does_not_reach_the_site_is_not_verified(explorer_browser):
    """#579: the loader answers a network failure (it used to throw, which was "not verified"): the network failed, not
    the tool, so the tool is not marked failed (webmcp-forge-publish would refuse it, --repair would send it to the agent)."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    # a sister host that is down: a port bound but not listening while the call runs, so nobody else can take it
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        down = f"http://127.0.0.1:{probe.getsockname()[1]}"
        far = {"name": "get_far", "description": "tool get_far", "consequential": False,
               "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
               "annotations": {"readOnlyHint": True}, "action": {"type": "api_call", "request": {"method": "GET", "path": down + "/api/x"}}}
        try:
            status, text = replay_tool(explorer_browser, url, far, {**draft_of(url, [far])["manifest"], "endpoint_allowlist": [down]})
        finally:
            server.shutdown()
    assert status == "unverified" and text.startswith("the request did not reach the site"), (status, text)


def test_a_body_entry_lets_the_read_go_and_not_the_write_on_one_path(explorer_browser):
    """#712: a read_posts entry that names a body field lets the compare (FormData action=hb_compare) go; the other
    action to the same path is refused as the tool's write."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    entry = ({"path": "/api/ajax", "body": {"action": "hb_compare"}},)
    try:
        compare, note = (tool(n, f"#{n}", routes=["/one-path"]) for n in ("compare", "note"))
        compared = replay_tool(explorer_browser, url, compare, draft_of(url, [compare])["manifest"], read_posts=entry)
        noted = replay_tool(explorer_browser, url, note, draft_of(url, [note])["manifest"], read_posts=entry)
    finally:
        server.shutdown()
    assert compared == ("passed", "") and Handler.seen.count("POST /api/ajax") == 1, (compared, Handler.seen)
    assert noted == ("blocked", "POST /api/ajax") and Handler.seen.count("POST /api/ajax") == 1, noted


def test_a_form_tool_on_a_body_entry_path_is_checked_like_a_get(explorer_browser):
    """#749: an api_call POST whose form body fixes action=hb_compare (a read_posts body entry, #712) is called twice
    with inputs from the scan's form bodies; the tool with the other action is never sent."""
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        site_map = {"pages": [], "requests": [
            {"id": f"r{i}", "method": "POST", "url": url + "/api/ajax", "path_template": "/api/ajax", "status": 200,
             "request_body_sample": f"action={action}&q={q}"}
            for i, (action, q) in enumerate((("hb_compare", "a"), ("hb_compare", "b"), ("hb_note", "c"), ("hb_note", "d")))]}
        compare, note = post_tool("compare", "/api/ajax"), post_tool("note", "/api/ajax")
        for t, action in ((compare, "hb_compare"), (note, "hb_note")):
            t["action"]["request"].update(encoding="form", body={"action": action, "q": "{{q}}"})
        out = replay_draft(draft_of(url, [compare, note]), url, explorer_browser, site_map,
                           read_posts=({"path": "/api/ajax", "body": {"action": "hb_compare"}},))
    finally:
        server.shutdown()
    checks = out["checks"]
    assert checks["compare"]["status"] == "passed", checks["compare"]
    assert checks["note"]["status"] == "not checked", checks["note"]
    assert Handler.seen.count("POST /api/ajax") == 2   # the compare's two calls only
    assert validate_doc("scan-result", out) == []
