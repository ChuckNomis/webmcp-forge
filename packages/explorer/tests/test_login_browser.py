"""Login isolation, credential scrubbing and logout blocking with two real CDP clients."""
from __future__ import annotations

import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from webmcp_forge_explorer.browser import ChromeProcess
from webmcp_forge_explorer.guard import Guard
from webmcp_forge_explorer.recorder import Recorder
from webmcp_forge_explorer.redact import TYPED
from webmcp_forge_scanner.login import Login, LoginFailed

pytestmark = pytest.mark.browser

EMAIL = "ada.login@example.test"
PASSWORD = "correct-horse-Login!947"
LOGIN_HTML = b"""<!doctype html><title>Login</title>
<form method="post" action="/login">
<label>Email <input type="email" name="email" autocomplete="username"></label>
<label>Password <input type="password" name="password"></label>
<button type="submit">Log in</button></form>"""
APP_HTML = b"""<!doctype html><title>Account</title><a href="/logout">Log out</a>
<button name="ada.login@example.test">ada.login@example.test</button>
<script>window.me = fetch('/api/me').then(r => r.json());</script>"""


@pytest.fixture
def site():
    state = SimpleNamespace(requests=[], sessions={}, issued=[], hold_login=False,
                            login_started=threading.Event(), release_login=threading.Event())

    class Site(BaseHTTPRequestHandler):
        def _record(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            state.requests.append((self.command, self.path, body))
            return body

        def _send(self, status, body=b"", content_type="text/html", **headers):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)

        def _session(self):
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            return cookie["session"].value if "session" in cookie else None

        def do_GET(self):
            self._record()
            sid = self._session()
            if self.path == "/login":
                self._send(200, LOGIN_HTML)
            elif self.path == "/app":
                if sid in state.sessions:
                    self._send(200, APP_HTML)
                else:
                    self._send(302, Location="/login")
            elif self.path == "/api/me" and sid in state.sessions:
                # Neutral keys ensure the explorer's value scrubber, rather than the
                # scanner's sensitive-key rules, must hide every echoed credential.
                email, password = state.sessions[sid]
                body = json.dumps({"email": email, "opaque": sid, "echo": password,
                                   "ok": True}).encode()
                self._send(200, body, "application/json")
            elif self.path == "/api/rotate" and sid in state.sessions:
                rotated = secrets.token_urlsafe(48)
                state.sessions[rotated] = state.sessions.pop(sid)
                state.issued.append(rotated)
                self._send(200, b'{"ok": true}', "application/json",
                           Set_Cookie=f"session={rotated}; Path=/; HttpOnly; SameSite=Lax")
            elif self.path == "/logout":
                state.sessions.pop(sid, None)
                self._send(303, Location="/login", Set_Cookie="session=; Path=/; Max-Age=0")
            else:
                self._send(404)

        def do_POST(self):
            fields = parse_qs(self._record())
            if self.path == "/login" and state.hold_login:
                state.login_started.set()
                state.release_login.wait(timeout=10)
            if self.path != "/login":
                self._send(404)
            elif fields.get("email") == [EMAIL] and fields.get("password") == [PASSWORD]:
                sid = secrets.token_urlsafe(48)
                state.sessions[sid] = (EMAIL, PASSWORD)
                state.issued.append(sid)
                self._send(303, Location="/app",
                           Set_Cookie=f"session={sid}; Path=/; HttpOnly; SameSite=Lax")
            else:
                self._send(401, LOGIN_HTML)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield state
    finally:
        state.release_login.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def recorder(site, tmp_path):
    with ChromeProcess() as cdp:
        rec = Recorder(cdp, Guard(site.url), tmp_path / "explorer-log.jsonl")
        rec.start()
        try:
            yield rec
        finally:
            rec.stop()


@pytest.fixture
def logged_in(recorder, site):
    recorder.log_in(Login(site.url + "/login", EMAIL, PASSWORD))
    assert len(site.issued) == 1
    return recorder


def _wait_until(condition, what, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def _drive(recorder, actions, before_tab=None):
    """A second CDP connection on a worker thread, like DevTools MCP."""
    def work():
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            context = pw.chromium.connect_over_cdp(recorder.cdp_url).contexts[0]
            if before_tab is not None:
                before_tab()
            page = context.new_page()
            page.set_default_timeout(5000)
            return actions(page)

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(work).result(timeout=45)


def _open_app(page, site):
    page.goto(site.url + "/app")
    assert page.url == site.url + "/app"
    assert page.evaluate("window.me") == {
        "email": EMAIL, "opaque": site.issued[-1], "echo": PASSWORD, "ok": True,
    }


def _me_requests(recorder):
    return [r for r in recorder.requests() if r["path_template"] == "/api/me"
            and r["status"] == 200 and r["response_sample"]]


def _log(recorder):
    recorder.requests()  # drain network events and flush the log on the recorder thread
    return recorder.log_path.read_text(encoding="utf-8")


def test_login_session_is_shared_with_the_driven_page(recorder, site):
    def actions(page):
        page.goto(site.url + "/app")
        assert page.url == site.url + "/login"  # the site really requires a session
        recorder.log_in(Login(site.url + "/login", EMAIL, PASSWORD))
        _open_app(page, site)
        page.reload()
        _open_app(page, site)
        assert "session=" not in page.evaluate("document.cookie")
        cookie = next(c for c in page.context.cookies() if c["name"] == "session")
        assert cookie["httpOnly"] and cookie["value"] == site.issued[-1]

    _drive(recorder, actions)
    assert sum(method == "POST" and path == "/login"
               for method, path, _ in site.requests) == 1


def test_login_tab_and_post_are_never_recorded(logged_in, site):
    """The login's POST is no page, step or request. It is one write toward --max-writes, so
    the log keeps exactly one write_count line for it: the URL only (README, Logging in)."""
    # Before any driven page visits the site, none of the login tab's pages or steps exist.
    assert logged_in.pages() == []
    assert logged_in.steps() == []
    _drive(logged_in, lambda page: _open_app(page, site))
    _wait_until(lambda: _me_requests(logged_in), "the driven page's API response")
    assert [p["url"] for p in logged_in.pages()] == [site.url + "/app"]
    lines = list(map(json.loads, _log(logged_in).splitlines()))
    login_lines = [line for line in lines if line.get("method") == "POST"
                   and urlsplit(line.get("url", "")).path == "/login"]
    assert [(line["type"], line["counted"], line["n"]) for line in login_lines] == [
        ("write_count", True, 1)]
    assert set(login_lines[0]) <= {"type", "counted", "n", "max", "method", "url", "navigation",
                                   "trigger", "why"}   # no body: nothing that held the password
    for item in logged_in.requests():
        assert not (item.get("method") == "POST"
                    and urlsplit(item.get("url", "")).path == "/login"), item
    assert sum(method == "POST" and path == "/login"
               for method, path, _ in site.requests) == 1


def test_login_credentials_and_cookie_are_scrubbed_from_api_and_log(logged_in, site):
    _drive(logged_in, lambda page: _open_app(page, site))
    _wait_until(lambda: _me_requests(logged_in), "a recorded /api/me response")
    log = _log(logged_in)
    requests = logged_in.requests()
    for secret in (EMAIL, PASSWORD, site.issued[-1]):
        assert secret not in log
        assert secret not in json.dumps(requests)
    expected = {"email": TYPED, "opaque": TYPED, "echo": TYPED, "ok": True}
    assert all(json.loads(r["response_sample"]) == expected for r in _me_requests(logged_in))
    recorded_me = [line for line in map(json.loads, log.splitlines())
                   if line.get("type") == "request" and line.get("path_template") == "/api/me"]
    assert recorded_me
    assert all(json.loads(r["response_sample"]) == expected for r in recorded_me)


def test_logout_navigation_is_blocked_before_it_reaches_the_site(logged_in, site):
    def actions(page):
        from playwright.sync_api import Error

        _open_app(page, site)
        try:
            page.goto(site.url + "/logout")
        except Error as exc:
            assert "ERR_FAILED" in str(exc) or "ERR_ABORTED" in str(exc)
        _wait_until(lambda: logged_in._call(lambda: any(
            b["reason"] == "block_logout" and b["method"] == "GET" and b["navigation"]
            and b["url"] == site.url + "/logout" for b in logged_in.guard.blocked
        )), "the guard's logout navigation block")

    _drive(logged_in, actions)
    assert not any(method == "GET" and path == "/logout" for method, path, _ in site.requests)
    assert site.issued[-1] in site.sessions


def test_wrong_password_raises_login_failed_after_exactly_one_post(recorder, site):
    with pytest.raises(LoginFailed):
        recorder.log_in(Login(site.url + "/login", EMAIL, "definitely-wrong-password"))
    before_retry = list(site.requests)
    with pytest.raises(LoginFailed):
        recorder.log_in(Login(site.url + "/login", EMAIL, PASSWORD))
    assert site.requests == before_retry  # the latch rejects even a GET of the login page
    posts = [body for method, path, body in site.requests if method == "POST" and path == "/login"]
    assert len(posts) == 1
    assert parse_qs(posts[0]) == {"email": [EMAIL], "password": ["definitely-wrong-password"]}
    assert site.issued == []


def test_login_email_is_scrubbed_from_click_label_and_selector(logged_in, site):
    def actions(page):
        _open_app(page, site)
        page.get_by_role("button", name=EMAIL, exact=True).click()

    _drive(logged_in, actions)
    _wait_until(lambda: logged_in.steps(), "the account button's click")
    steps = logged_in.steps()
    written = [line for line in map(json.loads, _log(logged_in).splitlines())
               if line["type"] == "step"]
    assert len(steps) == len(written) == 1
    for step in steps + written:
        assert step["kind"] == "click"
        assert step["label"] == TYPED
        assert step["css_selector"] == f'button[name="{TYPED}"]'
        assert EMAIL not in step["label"] + step["css_selector"]

    secrets_text = " | ".join((EMAIL, PASSWORD, site.issued[-1]))
    expected = " | ".join([TYPED] * 3)
    assert logged_in.scrub_login_text(secrets_text) == expected
    blocks = [{"type": "text", "text": secrets_text}, secrets_text,
              {"type": "image", "data": "unchanged"}, 17]
    assert logged_in.scrub_login_text(blocks) == [
        {"type": "text", "text": expected}, expected, blocks[2], 17,
    ]


def test_rotated_login_cookie_is_scrubbed_from_requests_and_log(logged_in, site):
    old = site.issued[-1]

    def actions(page):
        _open_app(page, site)
        _wait_until(lambda: _me_requests(logged_in), "the original session's response")
        assert page.evaluate("fetch('/api/rotate').then(r => r.json())") == {"ok": True}
        assert len(site.issued) == 2 and site.issued[-1] != old
        page.wait_for_timeout(1500)  # the recorder samples login cookies once a second
        answer = page.evaluate("fetch('/api/me').then(r => r.json())")
        assert answer["opaque"] == site.issued[-1]
        assert answer["opaque"] != old

    _drive(logged_in, actions)
    _wait_until(lambda: len(_me_requests(logged_in)) == 2, "the rotated session's response")
    log = _log(logged_in)
    requests = logged_in.requests()
    for secret in (old, site.issued[-1]):
        assert secret not in log
        assert secret not in json.dumps(requests)
    assert all(json.loads(r["response_sample"])["opaque"] == TYPED
               for r in _me_requests(logged_in))
    assert any(r["path_template"] == "/api/rotate" and r["status"] == 200 for r in requests)


def test_tab_opened_during_login_is_recorded_afterwards(recorder, site):
    site.hold_login = True
    with ThreadPoolExecutor(max_workers=1) as pool:
        login = None

        def start_login():
            nonlocal login
            login = pool.submit(recorder.log_in, Login(site.url + "/login", EMAIL, PASSWORD))
            assert site.login_started.wait(timeout=5), "login never reached its held POST"

        try:
            def actions(page):
                # _drive created this tab through the other CDP client while login was held.
                assert not login.done(), "the driver's tab must open during log_in"
                assert page.url == "about:blank"
                site.release_login.set()
                login.result(timeout=15)
                assert recorder.pages() == []
                assert recorder.steps() == []
                _open_app(page, site)

            _drive(recorder, actions, before_tab=start_login)
        finally:
            site.release_login.set()
            if login is not None:
                login.result(timeout=15)

    _wait_until(lambda: _me_requests(recorder), "the tab held during login's API response")
    assert len(_me_requests(recorder)) == 1
    assert [p["url"] for p in recorder.pages()] == [site.url + "/app"]
    assert recorder.steps() == []
    requests = recorder.requests()
    assert {r["path_template"] for r in requests} == {"/api/me"}
    lines = list(map(json.loads, _log(recorder).splitlines()))
    assert not any(line["type"] in {"step", "request"}
                   and urlsplit(line.get("url", "")).path == "/login" for line in lines)
    assert sum(line["type"] == "write_count" and line["method"] == "POST"
               and urlsplit(line["url"]).path == "/login" for line in lines) == 1


def test_failed_relogin_stops_run_and_rejects_further_attempts(logged_in, site):
    assert logged_in.stop_reason() is None
    with pytest.raises(LoginFailed):
        logged_in.log_in(Login(site.url + "/login", EMAIL, "definitely-wrong-password"))
    posts = [body for method, path, body in site.requests if method == "POST" and path == "/login"]
    assert len(posts) == 2
    assert parse_qs(posts[-1])["password"] == ["definitely-wrong-password"]
    assert logged_in.stop_reason() == "the login ended and logging in again failed"
    before_retry = list(site.requests)
    with pytest.raises(LoginFailed):
        logged_in.log_in(Login(site.url + "/login", EMAIL, PASSWORD))
    assert site.requests == before_retry
    assert len(site.issued) == 1
    assert logged_in.stop_reason() == "the login ended and logging in again failed"
