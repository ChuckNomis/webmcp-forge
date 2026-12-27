"""#374: replay_draft writes `checks` - two calls of a plain GET, two page loads of a DOM tool, nothing else runs."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_explorer.replay import replay_draft
from test_replay_browser import draft_of, tool

pytestmark = pytest.mark.browser


class Site(BaseHTTPRequestHandler):
    loads = 0            # each load of / gets a new id on its second button (#364)
    seen: list[str] = []

    def do_GET(self):
        self.seen.append("GET " + self.path)
        u = urlsplit(self.path)
        city = (parse_qs(u.query).get("city") or [""])[0]
        answers = {"/api/events": (200, {"city": city, "kind": "show"}), "/api/same": (200, {"all": 1}),
                   "/api/gone": (404, {"error": "no"}), "/api/menu": (200, {"menu": 1}), "/api/one": (200, {"city": city}),
                   "/api/large": (200, {"text": "x" * 100_001})}
        if u.path == "/api/orders":   # #688: a read behind a login: the site sends the visitor to its sign-in page
            self.send_response(302)
            self.send_header("Location", "/signin?next=/api/orders")
            self.end_headers()
            return
        if u.path in ("/api/hop", "/api/hop2"):   # reads that redirect to a write word: encoded, and lost by a decode
            self.send_response(302)
            self.send_header("Location", {"/api/hop": "/api/%64elete", "/api/hop2": "/api/%cancel"}[u.path])
            self.end_headers()
            return
        if u.path in answers:
            code, body = answers[u.path]
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())
            return
        Site.loads += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<!doctype html><title>t</title><button id="one">Go</button><button id="b%d">Moving</button>'
                         % Site.loads)

    def do_POST(self):
        self.seen.append("POST " + self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


def api(name, path, method="GET", city=True):
    t = tool(name, "#one", props={"city": {"type": "string"}} if city else None)
    t["annotations"] = {"readOnlyHint": method == "GET"}
    t["action"] = {"type": "api_call", "request": {"method": method, "path": path,
                                                   **({"query": {"city": "{{city}}"}} if city else {})}}
    return t


def test_the_check_of_each_tool(explorer_browser):
    Site.loads, Site.seen = 0, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        # The moving tool comes first: its preflight is load 1, its replays are loads 2 and 3.
        tools = [tool("moving", "#b2"), api("events", "/api/events"), api("same", "/api/same"),
                 api("gone", "/api/gone"), api("menu", "/api/menu", city=False), api("one", "/api/one"),
                 api("save", "/api/save", method="POST"), tool("stable", "#one"), tool("pay", "#one", True),
                 api("hop", "/api/hop", city=False), api("hop2", "/api/hop2", city=False),
                 api("lost", "/api/lost", city=False), api("orders", "/api/orders", city=False),
                 # #4: output fields
                 api("renamed", "/api/menu", city=False), api("equal", "/api/events"), api("equal_all", "/api/same"),
                 api("large", "/api/large", city=False)]
        picks = {"renamed": {"dish": "gone"}, "equal": {"kind": "kind"}, "equal_all": {"all": "all"}, "large": {"text": "text"}}
        for t in tools:
            if t["name"] in picks:
                t["action"]["output"] = {"fields": picks[t["name"]]}
        tools[6]["consequential"], tools[6]["requires_end_user_approval"] = True, True
        draft = draft_of(url, tools)
        assert validate_doc("scan-result", draft) == []
        site_map = {"pages": [], "forms": [], "requests": [
            {"id": f"r{i}", "method": "GET", "url": url + p, "path_template": p.split("?")[0]}
            for i, p in enumerate(["/api/events?city=haifa", "/api/events?city=eilat", "/api/same?city=haifa",
                                   "/api/same?city=eilat", "/api/gone?city=a", "/api/gone?city=b", "/api/one?city=a"])]}
        out = replay_draft(draft, url, explorer_browser, site_map)
    finally:
        server.shutdown()
    checks = out["checks"]
    assert list(checks) == [t["name"] for t in tools]   # every tool, in order
    assert checks["moving"]["status"] == "failed" and "failed on page load 2" in checks["moving"]["reason"]
    assert checks["events"] == {"status": "passed", "reason": 'two calls with inputs from the scan ({"city": "haifa"}, '
                                                             '{"city": "eilat"}) got two different 200 answers'}
    assert checks["same"]["status"] == "failed" and "got the same answer" in checks["same"]["reason"]
    assert checks["gone"] == {"status": "failed", "reason": 'the call with {"city": "a"} answered 404'}
    assert checks["menu"] == {"status": "passed", "reason": "one call (it has no inputs) answered 200"}
    assert checks["one"] == {"status": "not checked", "reason": "the scan sent only one input to it; two different inputs are needed"}
    assert checks["save"] == {"status": "not checked", "reason": "it is consequential, so the check never runs it"}
    assert checks["stable"] == {"status": "passed", "reason": "on /: passed on two new page loads"}
    assert checks["pay"] == {"status": "not checked", "reason": "it is consequential, so the check never runs it"}
    assert checks["hop"] == {"status": "not checked",
                             "reason": "it tried to send GET /api/%64elete (a redirect from /api/hop)"}
    assert checks["hop2"] == {"status": "not checked",
                              "reason": "it tried to send GET /api/%cancel (a redirect from /api/hop2)"}
    # #688: a web page where data was expected (/api/lost gets the site's own page) is no answer of a read tool
    assert checks["lost"] == {"status": "failed", "reason": "the call with {} answered with a web page, not data"}
    assert checks["orders"] == {"status": "failed",
                                "reason": "the call with {} answered with a web page, not data, after a redirect to /…"}
    # #4: a picked field that the site does not send; equal picks of two different answers; equal answers
    assert checks["renamed"] == {"status": "failed", "reason": "the call with {} got an answer that has no field dish (gone)"}
    assert checks["equal"]["status"] == "passed" and "two different 200 answers" in checks["equal"]["reason"]
    assert checks["equal_all"]["status"] == "failed" and "got the same answer" in checks["equal_all"]["reason"]
    assert checks["large"] == {"status": "failed", "reason": "the call with {} got an answer that is too large to pick fields from"}
    assert "GET /api/%64elete" not in Site.seen and "GET /api/%cancel" not in Site.seen
    assert "GET /api/events?city=eilat" in Site.seen
    assert not [s for s in Site.seen if s.startswith("POST")]   # nothing that writes reached the site
    assert validate_doc("scan-result", out) == []
