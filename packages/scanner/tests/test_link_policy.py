import pytest

from webmcp_forge_scanner.crawler import _OriginGuard
from webmcp_forge_scanner.guard import _get_link_risk
from webmcp_forge_scanner.crawl_shared import _link_risk


def link(text, path="/x"):
    return {"hint": text, "abs_href": "http://h" + path}


@pytest.mark.parametrize("text, expected", [
    ("התנתקות", "auth"),
    ("להתנתק", "auth"),
    ("התנתק", "auth"),
    ("ניתוק", "auth"),
    ("Sign off", "auth"),
    ("sign-off", "auth"),
    ("Log off", "auth"),
    ("מחיקת חשבון", "irreversible"),
    ("מחיקה", "irreversible"),
    ("למחוק", "irreversible"),
    ("מחק", "irreversible"),
    ("ביטול הזמנה", "irreversible"),
    ("לבטל", "irreversible"),
    ("בטל מנוי", "irreversible"),
    ("הסר", "irreversible"),
    ("הסרה", "irreversible"),
    ("הסרת פריט", "irreversible"),
    ("Destroy session", "irreversible"),
    ("Delete account", "irreversible"),
    # benign
    ("אודות", None),
    ("מוצרים", None),
    ("מחקר", None),
    ("הסרט החדש", None),
    ("בטלפון", None),
    ("removal", None),
    ("Cancelled orders", None),
    ("Removable", None),
    ("deleteme", None),
    ("Book now", None),
])
def test_link_text_verbs(text, expected):
    assert _link_risk(link(text)) == expected


@pytest.mark.parametrize("path, expected", [
    ("/he/%D7%94%D7%AA%D7%A0%D7%AA%D7%A7%D7%95%D7%AA", "auth"),  # /he/התנתקות
    ("/account/sign-off", "auth"),
    ("/session/destroy", "irreversible"),
    ("/reservation/1?checkout=x&delete=1", None),  # query never counts
    ("/about", None),
])
def test_link_path_verbs(path, expected):
    assert _get_link_risk("http://h" + path) == expected


class _FakeWs:
    def __init__(self, url):
        self.url, self.connected, self.closed = url, False, False

    def connect_to_server(self):
        self.connected = True

    def close(self):
        self.closed = True


@pytest.mark.parametrize("allow, url, connected", [
    (False, "ws://127.0.0.1:9/ws", False),   # a page could send a write message
    (True, "ws://127.0.0.1:9/ws", True),
    (True, "ws://evil.example/ws", False),   # never a third party
])
def test_websocket_connects_only_when_allowed_and_same_origin(allow, url, connected):
    guard = _OriginGuard(None, ("http", "127.0.0.1:9"), allow)
    ws = _FakeWs(url)
    guard.websocket(ws)
    assert ws.connected is connected
    assert ws.closed is False  # left mocked, never closed from the handler (that call could hang)


class _FakeRoute:
    def __init__(self, url, referer):
        self.request = type("R", (), {
            "url": url, "method": "POST", "headers": {"referer": referer},
            "header_value": lambda self, name: referer,
            "resource_type": "fetch", "frame": None, "is_navigation_request": lambda self: False,
        })()
        self.done = None

    def abort(self):
        self.done = "abort"

    def fetch(self, **_):
        self.done = "fetch"
        return type("Resp", (), {"status": 200, "headers": {}})()

    def fulfill(self, **_):
        pass


@pytest.mark.parametrize("read_scope, done", [(True, "abort"), (False, "fetch")])
def test_read_scope_refuses_the_pages_own_start_up_post(read_scope, done):
    guard = _OriginGuard(None, ("http", "h"), False)
    guard.read_scope = read_scope
    guard.loading_url = "http://h/page"  # the Referer matches: normally a page-load POST is let through
    route = _FakeRoute("http://h/api/sync", "http://h/page")
    guard.http(route)
    assert route.done == done


def test_frame_policy_reads_frame_ancestors_and_x_frame_options():
    from webmcp_forge_scanner.crawler import frame_policy  # #224

    assert frame_policy({}) == {"x_frame_options": None, "frame_ancestors": None}
    assert frame_policy({"content-security-policy": "script-src 'self'; Frame-Ancestors 'none' ",
                         "x-frame-options": " DENY "}) == {"x_frame_options": "DENY", "frame_ancestors": "'none'"}
    # two CSP headers come joined with ", "; both are enforced, so both are kept
    assert frame_policy({"content-security-policy": "frame-ancestors 'self', default-src 'self'; frame-ancestors https://a.example"}) \
        == {"x_frame_options": None, "frame_ancestors": "'self', https://a.example"}
    assert frame_policy({"content-security-policy": "frame-ancestors"})["frame_ancestors"] == ""  # sent, but empty


@pytest.mark.parametrize("name", ["_NO_DETACHED_POSTS_JS", "_GATED_DETACHED_POSTS_JS", "_LOOK_ONLY_DETACHED_JS",
                                  "login.NO_DETACHED_LOGOUT_JS"])
def test_the_in_page_blocker_parses(name, tmp_path):
    # A syntax error (a name declared twice) loads no blocker at all, and every beacon goes out.
    import shutil
    import subprocess
    from webmcp_forge_scanner import crawler, login
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = tmp_path / "blocker.js"
    module, _, attr = name.rpartition(".")
    script.write_text(getattr(login if module == "login" else crawler, attr).replace("__NEVER__", "[]").replace("__FORMS_TOKEN__", "t"), encoding="utf-8")
    assert subprocess.run([node, "--check", str(script)], capture_output=True).returncode == 0
def test_rate_limit_wait_reads_retry_after():
    from webmcp_forge_scanner.crawler import rate_limit_wait  # #275

    assert rate_limit_wait(200, {}) is None
    assert rate_limit_wait(404, {"retry-after": "3"}) is None
    assert rate_limit_wait(503, {}) is None             # a 503 without Retry-After is an ordinary error
    assert rate_limit_wait(429, {}) == 5                # no header: a few seconds
    assert rate_limit_wait(429, {"retry-after": " 2 "}) == 2
    assert rate_limit_wait(503, {"retry-after": "7"}) == 7
    assert rate_limit_wait(429, {"retry-after": "3600"}) == 30   # capped
    assert rate_limit_wait(429, {"retry-after": "soon"}) == 5    # unreadable: the default
    assert rate_limit_wait(429, {"retry-after": chr(178)}) == 5  # a superscript two is no number
    assert rate_limit_wait(503, {"retry-after": " "}) == 5       # sent, but empty: still a rate limit
    assert rate_limit_wait(429, {"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}) == 0  # a date in the past
    assert rate_limit_wait(429, {"retry-after": "Wed, 21 Oct 2099 07:28:00 GMT"}) == 30
