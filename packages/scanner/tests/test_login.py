"""Scanning behind a login: a tiny local site with a working login, on a server of its own.

The site: `/login` (a form with a hidden CSRF field), `POST /login` (303 to `/app` with a session
cookie, or 401 with the form again), `/app` and `/app/*` behind the login (302 to `/login?next=`
without it), a logout link, a "Done" button whose script calls `POST /api/logout`, a "Tidy up" button
that sends `DELETE /api/sessions`, and `/app/archive`, a page whose path says nothing but which ends
the session when it loads (only when `kill` is on).
"""
from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from webmcp_forge_schema import validate_doc

from webmcp_forge_scanner.crawler import CrawlOptions, crawl
from webmcp_forge_scanner.login import Login, LoginFailed, is_logout_request
from webmcp_forge_scanner.sitemap import build_site_map

USER = "ada@login.test"
PASSWORD = "Pw-Secret-9137"
TWO_STEP_USER = "two@login.test"

_LOGIN_FORM = """<!doctype html><title>Sign in</title>
<h1>Sign in</h1>
<form method="post" action="/login">
  <input type="hidden" name="csrf" value="csrf-token-123456">
  <label>Email <input type="email" name="email" autocomplete="username"></label>
  <label>Password <input type="password" name="password"></label>
  <label><input type="checkbox" name="remember"> Remember me</label>
  <button type="submit">Sign in</button>
</form>
<a href="/forgot">Forgot your password?</a>"""

_APP = """<!doctype html><title>Dashboard</title>
<h1>Dashboard</h1>
<p>Signed in as ada@login.test</p>
<nav>
  <a href="/app/tickets">Tickets</a>
  <a href="/app/settings">Settings</a>
  <a href="/app/archive">Archive</a>
  <a href="/app/profile">Profile</a>
  <a href="/logout">Log out</a>
</nav>
<button id="done" type="button">Done</button>
<button id="tidy" type="button">Tidy up</button>
<script>
  document.getElementById("done").onclick = () => fetch("/api/logout", {method: "POST"});
  document.getElementById("tidy").onclick = () => fetch("/api/sessions", {method: "DELETE"});
  fetch("/api/me").then((r) => r.json());
</script>"""

_PAGES = {
    # An ordinary beacon (not a logout): safe mode must still refuse it with a login on.
    "/app/tickets": '<!doctype html><title>Tickets</title><h1>Tickets</h1>'
                    '<a href="/app/tickets/1">First ticket</a>'
                    "<script>addEventListener('pagehide', () => navigator.sendBeacon('/api/track', 'x'));</script>",
    "/app/tickets/1": "<!doctype html><title>Ticket 1</title><h1>Printer on fire</h1>",
    # Unload traffic is not routed: a logout beacon and a keepalive logout must be refused in the page.
    "/app/settings": "<!doctype html><title>Settings</title><h1>Settings</h1><script>"
                     "addEventListener('pagehide', () => { navigator.sendBeacon('/api/logout');"
                     " fetch('/logout', {keepalive: true}); });</script>",
    # #288: a keepalive logout whose init says "no keepalive" to the first read only.
    "/app/profile": "<!doctype html><title>Profile</title><h1>Profile</h1><script>"
                    "addEventListener('pagehide', () => { let n = 0;"
                    " fetch('/api/signout', { get keepalive() { return ++n > 1; } }); });</script>",
    "/app/archive": '<!doctype html><title>Archive</title><h1>Archive</h1><a href="/app/old">Old</a>',
    "/app/old": "<!doctype html><title>Old</title><h1>Old tickets</h1>",
}


@dataclass
class LoginSite:
    url: str
    kill: bool = False  # True: loading /app/archive ends the session
    sessions: dict[str, str] = field(default_factory=dict)  # session id -> user
    hits: list[tuple[str, str, bytes]] = field(default_factory=list)
    robots: str = ""  # the text of /robots.txt (#405)


def _handler(site: LoginSite) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, status: int, body: str = "", headers: dict[str, str] | None = None,
                  content_type: str = "text/html; charset=utf-8") -> None:
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _session(self) -> str | None:
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == "sid" and value in site.sessions:
                    return value
            return None

        def _end(self) -> None:
            if sid := self._session():
                site.sessions.pop(sid, None)

        def _record(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            site.hits.append((self.command, self.path, body))
            return body

        def do_GET(self) -> None:
            self._record()
            path = urlsplit(self.path).path
            if path == "/robots.txt":
                self._send(200, site.robots, content_type="text/plain")
            elif path == "/":
                self._send(200, '<!doctype html><title>Home</title><h1>Home</h1>'
                                '<a href="/app">Dashboard</a> <a href="/about">About</a>')
            elif path == "/about":
                self._send(200, "<!doctype html><title>About</title><h1>About us</h1>")
            elif path == "/login":
                self._send(200, _LOGIN_FORM)
            elif path == "/login/2fa":
                self._send(200, '<!doctype html><title>Code</title><form method="post">'
                                '<input name="code"><button>Check</button></form>')
            elif path == "/logout":
                self._end()
                self._send(302, headers={"Location": "/"})
            elif path == "/api/me":
                if sid := self._session():  # echoes the email and the session id (the scan must not keep them)
                    self._send(200, json.dumps({"name": "Ada", "email": USER, "sid": sid}),
                               content_type="application/json")
                else:
                    self._send(401, "{}", content_type="application/json")
            elif path == "/app" or path in _PAGES:
                if not self._session():
                    self._send(302, headers={"Location": "/login?next=" + quote(path)})
                    return
                if path == "/app/archive" and site.kill:
                    self._end()
                # The welcome cookie the login set is short-lived: the settings page deletes it.
                extra = {"Set-Cookie": "welcome=; Path=/; Max-Age=0"} if path == "/app/settings" else None
                self._send(200, _APP if path == "/app" else _PAGES[path], headers=extra)
            else:
                self._send(404, "<!doctype html><title>404</title>")

        def do_POST(self) -> None:
            body = self._record()
            path = urlsplit(self.path).path
            if path == "/login":
                form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                if form.get("password") != PASSWORD or form.get("csrf") != "csrf-token-123456":
                    self._send(401, _LOGIN_FORM)
                elif form.get("email") == TWO_STEP_USER:
                    self._send(303, headers={"Location": "/login/2fa"})
                elif form.get("email") == USER:
                    sid = secrets.token_hex(16)
                    site.sessions[sid] = USER
                    self.send_response(303)
                    self.send_header("Location", "/app")
                    self.send_header("Set-Cookie", f"sid={sid}; Path=/; HttpOnly")
                    self.send_header("Set-Cookie", "welcome=hello-ada; Path=/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._send(401, _LOGIN_FORM)
            elif path == "/api/logout":
                self._end()
                self._send(204)
            else:
                self._send(404)

        def do_DELETE(self) -> None:
            self._record()
            if urlsplit(self.path).path == "/api/sessions":
                site.sessions.clear()
                self._send(204)
            else:
                self._send(404)

    return Handler


@contextmanager
def _serve(kill: bool = False) -> Iterator[LoginSite]:
    site = LoginSite(url="", kill=kill)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(site))
    site.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield site
    finally:
        server.shutdown()
        server.server_close()


def _login(site: LoginSite, user: str = USER, password: str = PASSWORD) -> Login:
    return Login(url=site.url + "/login", username=user, password=password)


def _paths(result) -> set[str]:
    return {urlsplit(p["url"]).path for p in result.pages}


# -- fast tests ------------------------------------------------------------------------------------

@pytest.mark.parametrize("method, url", [
    ("GET", "http://h/logout"),
    ("POST", "http://h/logout"),
    ("GET", "http://h/account/log-out?next=/"),
    ("POST", "http://h/api/auth/signout"),
    ("GET", "http://h/users/sign_out"),
    ("GET", "http://h/LogOff"),
    ("POST", "http://h/api/logout.json"),
    ("DELETE", "http://h/api/sessions"),
    ("DELETE", "http://h/api/session/42"),
])
def test_logout_requests_are_recognised(method, url):
    assert is_logout_request(method, url)


@pytest.mark.parametrize("method, url", [
    ("GET", "http://h/app/tickets"),
    ("GET", "http://h/blog/logout-tips-for-admins-guide"),  # a word inside a longer slug
    ("GET", "http://h/api/sessions"),  # reading the session list is fine
    ("POST", "http://h/api/session/ping"),
    ("GET", "http://h/catalog?logout=1"),  # only the path counts
    ("GET", "http://logout.example/app"),  # never the host
    ("DELETE", "http://h/api/tickets/1"),
])
def test_other_requests_are_not_logout(method, url):
    assert not is_logout_request(method, url)


def test_login_repr_never_shows_the_password():
    login = Login(url="http://h/login", username="u", password=PASSWORD)
    assert PASSWORD not in repr(login)
    assert PASSWORD not in str(CrawlOptions(login=login))


def test_site_map_says_a_login_was_used_and_nothing_else():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    from webmcp_forge_scanner.crawler import CrawlResult
    opts = CrawlOptions(login=Login(url="http://x/login?next=/secret", username=USER, password=PASSWORD))
    sm = build_site_map(CrawlResult(), site_id="s", target_url="http://x", opts=opts,
                        started_at=t, finished_at=t)
    assert sm["scan"]["options"]["login"] is True
    text = json.dumps(sm)
    assert PASSWORD not in text and USER not in text and "secret" not in text
    assert validate_doc("site-map", sm) == []


# -- browser tests ---------------------------------------------------------------------------------

browser = pytest.mark.browser


@browser
def test_without_a_login_the_pages_behind_it_are_not_scanned():
    with _serve() as site:
        result = crawl(site.url, CrawlOptions(allow_mutations=True))
    assert "/app/tickets" not in _paths(result)
    assert not any(m == "POST" and p.startswith("/login") for m, p, _ in site.hits)


@browser
def test_logged_in_the_scan_finds_the_pages_behind_the_login():
    with _serve() as site:
        result = crawl(site.url, CrawlOptions(allow_mutations=True, login=_login(site)))
    assert {"/app", "/app/tickets", "/app/settings", "/app/tickets/1"} <= _paths(result)
    # The welcome cookie the login set is deleted by /app/settings: a check, not a lost login.
    assert result.login_lost is False
    # One login, one try.
    assert [p for m, p, _ in site.hits if m == "POST" and p == "/login"] == ["/login"]


@browser
def test_the_password_and_the_login_request_never_reach_the_site_map():
    with _serve() as site:
        opts = CrawlOptions(allow_mutations=True, login=_login(site))
        result = crawl(site.url, opts)
        sid = next(iter(site.sessions))
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    text = json.dumps(build_site_map(result, site_id="s", target_url=site.url, opts=opts,
                                     started_at=t, finished_at=t))
    assert PASSWORD not in text
    assert sid not in text  # the session cookie's value, echoed by /api/me
    assert USER not in text  # the greeting and /api/me show the username
    assert "[login-user]" in text and "[login-cookie]" in text
    assert not any(r["method"] == "POST" and r["path_template"] == "/login" for r in result.requests)


@browser
def test_safe_mode_still_logs_in_and_still_blocks_other_writes():
    with _serve() as site:
        result = crawl(site.url, CrawlOptions(login=_login(site)))
    assert "/app/tickets" in _paths(result)
    writes = [(m, p) for m, p, _ in site.hits if m not in ("GET", "HEAD")]
    assert writes == [("POST", "/login")]


@browser
def test_a_wrong_password_is_tried_once_and_fails():
    with _serve() as site:
        with pytest.raises(LoginFailed) as failed:
            crawl(site.url, CrawlOptions(allow_mutations=True, login=_login(site, password="wrong-pw")))
    assert PASSWORD not in str(failed.value) and "wrong-pw" not in str(failed.value)
    assert [p for m, p, _ in site.hits if m == "POST"] == ["/login"]


@browser
def test_a_second_login_step_counts_as_failed():
    with _serve() as site:
        with pytest.raises(LoginFailed, match="login"):
            crawl(site.url, CrawlOptions(allow_mutations=True, login=_login(site, user=TWO_STEP_USER)))


@browser
def test_a_login_page_without_a_password_field_fails():
    with _serve() as site:
        with pytest.raises(LoginFailed, match="password field"):
            crawl(site.url, CrawlOptions(login=Login(url=site.url + "/about", username=USER,
                                                     password=PASSWORD)))
    assert not any(m == "POST" for m, _, _ in site.hits)


@browser
def test_logout_never_reaches_the_site():
    with _serve() as site:
        result = crawl(site.url, CrawlOptions(allow_mutations=True, login=_login(site)))
        still_in = bool(site.sessions)
    sent = {(m, urlsplit(p).path) for m, p, _ in site.hits}
    assert ("GET", "/logout") not in sent
    assert ("POST", "/api/logout") not in sent
    assert ("DELETE", "/api/sessions") not in sent
    assert ("POST", "/api/logout") not in sent  # the pagehide beacon of /app/settings
    assert ("GET", "/app/profile") in sent  # its pagehide ran: the scan left it
    assert ("GET", "/api/signout") not in sent  # the changing keepalive getter of /app/profile (#288)
    assert still_in
    blocked = [n for n in result.not_explored if n["reason"] == "auth" and "keep the login" in n.get("detail", "")]
    assert {n["detail"].split(" to keep")[0] for n in blocked} >= {"blocked POST /api/logout",
                                                                   "blocked DELETE /api/sessions"}


@browser
def test_a_lost_login_stops_the_scan():
    with _serve(kill=True) as site:
        result = crawl(site.url, CrawlOptions(allow_mutations=True, max_pages=20,
                                              login=_login(site)))
    assert result.login_lost is True
    reasons = [n for n in result.not_explored if n["reason"] == "login_lost"]
    assert reasons, result.not_explored
    # Nothing behind the login is visited after the session ended.
    assert "/app/old" not in _paths(result)


# -- scrub_login (fast) -----------------------------------------------------------------------------

class _Jar:
    def __init__(self, cookies):
        self._cookies = cookies

    def cookies(self):
        return self._cookies


def _scrub(result, username, values=(), jar=(), password=PASSWORD):
    from webmcp_forge_scanner.login import LoginState, scrub_login
    state = LoginState(login_path="/login", landing_url="http://h/app",
                       cookies=frozenset({("sid", "h", "/")}), names=frozenset({"sid"}))
    state.values.update(values)
    scrub_login(result, Login(url="http://h/login", username=username, password=password), state, _Jar(list(jar)))
    return result


def _small_result(text):
    from webmcp_forge_scanner.crawler import CrawlResult
    return CrawlResult(
        pages=[{"id": "p10", "url": "http://h/app", "route_template": "/app", "title": "Dashboard",
                "headings": [], "text_excerpt": text, "links": [], "form_ids": [], "action_ids": [],
                "request_ids": ["r1"]}],
        not_explored=[{"target": "p10", "reason": "error", "detail": text}])


def _valid(result):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sm = build_site_map(result, site_id="s", target_url="http://h", opts=CrawlOptions(),
                        started_at=t, finished_at=t)
    assert validate_doc("site-map", sm) == []
    return json.dumps(sm)


def test_scrub_replaces_the_username_and_keeps_the_site_map_valid():
    text = _valid(_scrub(_small_result(f"Signed in as {USER.upper()} with {PASSWORD}"), USER))
    assert USER.upper() not in text and PASSWORD not in text
    assert "Signed in as [login-user] with [login-password]" in text


@pytest.mark.parametrize("username", ["p10", "url", "id", "r1"])
def test_scrub_never_touches_ids_keys_or_a_too_short_username(username):
    text = _valid(_scrub(_small_result("plain text"), username))
    assert '"id": "p10"' in text and '"url": "http://h/app"' in text and '"r1"' in text


def test_scrub_only_replaces_whole_words():
    result = _scrub(_small_result("response_sample and the sample"), "sample")
    assert result.pages[0]["text_excerpt"] == "response_sample and the [login-user]"


def test_scrub_replaces_a_session_value_seen_earlier_even_after_it_rotated():
    old, new = "old-session-value-1234", "new-session-value-5678"
    result = _scrub(_small_result(f"session {old} then {new}"), USER, values=[old],
                    jar=[{"name": "sid", "domain": "h", "path": "/", "value": new}])
    assert result.pages[0]["text_excerpt"] == "session [login-cookie] then [login-cookie]"


@pytest.mark.parametrize("password", ["Pw p&ss/ü\"9", "ab", "x"])
def test_scrub_removes_the_password_embedded_short_and_encoded(password):
    from urllib.parse import quote, quote_plus
    import html
    forms = [password, quote(password, safe=""), quote_plus(password),
             json.dumps(password)[1:-1], json.dumps(password, ensure_ascii=False)[1:-1], html.escape(password)]
    text = " | ".join(f"pre{f}post" for f in forms)
    out = _scrub(_small_result(text), USER, password=password).pages[0]["text_excerpt"]
    for f in forms:
        assert f not in out
    assert "[login-password]" in out


def test_fill_value_is_not_in_the_playwright_api_log():
    # DEBUG=pw:api makes the driver print fill("...") values; log_in must not use fill for the password.
    import inspect
    from webmcp_forge_scanner import login
    assert ".fill(login.password" not in inspect.getsource(login.log_in)


def test_scrub_removes_a_password_that_looks_like_an_id_and_other_escapings():
    out = _scrub(_small_result("p1234"), USER, password="p1234").pages[0]["text_excerpt"]
    assert out == "[login-password]"
    out = _scrub(_small_result("Ab/c%20d9 and Ab\\/c d9"), USER, password="Ab/c d9").pages[0]["text_excerpt"]
    assert "Ab" not in out


@pytest.mark.browser
def test_a_login_that_lands_on_a_page_robots_refuses_fails_without_loading_it():
    """#405: the page a login submit lands on is checked against robots.txt too."""
    with _serve() as site:
        site.robots = "User-agent: *\nDisallow: /app\n"
        with pytest.raises(LoginFailed):
            crawl(site.url, CrawlOptions(login=_login(site)))
        assert ("POST", "/login") in {(m, p) for m, p, _ in site.hits}   # the login itself was sent
        assert not [p for m, p, _ in site.hits if urlsplit(p).path.startswith("/app")]


def test_scrub_drops_an_operation_name_that_holds_the_username_and_keeps_the_site_map_valid():
    # review #496: "[login-user]" is not a GraphQL name; the name goes, the operation type stays
    result = _small_result("hello")
    result.requests.append({
        "id": "r1", "method": "POST", "url": "http://h/graphql", "path_template": "/graphql", "query": {},
        "request_headers": {}, "content_type": "application/json", "request_body_sample": None, "status": 200,
        "response_sample": None, "inferred_schema": {"request": None, "response": None},
        "triggered_by": "page_load:p10", "auth_required": False,
        "graphql": [{"operation_name": "Searcher", "operation_type": "query"}]})
    _scrub(result, "Searcher")
    assert result.requests[0]["graphql"] == [{"operation_name": None, "operation_type": "query"}]
    _valid(result)
