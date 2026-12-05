"""Slice 5 of the loader work: the manifest's `auth` block and `request.auth`.

Many APIs want a login pass (a token) in a header, and the page's own script gets it from somewhere:
an endpoint, a cookie, a meta tag or a storage key. A manifest says where, and a tool that says
`auth: true` gets the pass. These tests check the whole path on a small site that behaves like such
an API (see `PassServer`): reading the pass once, showing it in the right header, renewing it when
the site says it died, keeping it away from everything that must not have it, and scrubbing it from
what the agent sees.
"""
from __future__ import annotations

import json
import time

import pytest
from test_loader import api_tool, call_tool, console, dismiss, manifest

pytestmark = pytest.mark.browser

SIGNATURE = "sig-value-123456"
PAGE_PASS = "page-pass-12345678"

AUTH = {
    "token": {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}},
    "send": {"header": "Authorization", "prefix": "Bearer "},
}


class PassServer:
    """An API like the ones that need a pass: `/api/session` makes one, `/api/protected` wants it.

    `valid` holds the passes the site accepts right now; `expire()` kills them all, like a pass that
    ran out. `/api/sig` hands out a signature header (and wants the pass); `/api/post` wants the pass
    and, when `need_signature` is set, the signature too.
    """

    def __init__(self, *, delay: float = 0.0) -> None:
        self.delay = delay
        self.issued: list[str] = []
        self.valid: set[str] = set()
        self.seen: list[dict] = []          # every request to a protected route, as the site got it
        self.always_401 = False
        self.need_signature = False
        self.session_status = 200
        self.session_body: str | None = None
        self.sig_per_token = False          # /api/sig answers `sig-for-<pass>`, and /api/post wants that one
        self.sig_delay = 0.0
        self.slow_sig_pass = ""            # /api/sig answers 1 s late for a request with this pass
        self.second_signature = False       # /api/post also wants `x-sig2: sig2-for-<pass>` from /api/sig2

    def routes(self) -> dict:
        return {"/api/session": self.session, "/api/protected": self.protected, "/api/sig": self.sig,
                "/api/post": self.post, "/api/sig2": self.sig2}

    def expire(self) -> None:
        self.valid.clear()

    def _authorized(self, req: dict) -> bool:
        self.seen.append(req)
        got = req["headers"].get("authorization", "") or req["headers"].get("x-api-key", "")
        return not self.always_401 and any(got.endswith(token) for token in self.valid)

    def session(self, req: dict):
        time.sleep(self.delay)
        if self.session_status != 200:
            return self.session_status, "application/json", '{"error": "not_logged_in"}'
        if self.session_body is not None:
            return 200, "application/json", self.session_body
        token = f"pass-{len(self.issued) + 1}-xxxxxxxx"
        self.issued.append(token)
        self.valid.add(token)
        return 200, "application/json", json.dumps({"token": token}), {"X-Auth-Token": token}

    def protected(self, req: dict):
        if self._authorized(req):
            return 200, "application/json", '{"ok": true}'
        return 401, "application/json", '{"error": "token_expired"}'

    def _signature_for(self, req: dict) -> str:
        return f"sig-for-{req['headers'].get('authorization', '').removeprefix('Bearer ')}" if self.sig_per_token else SIGNATURE

    def sig(self, req: dict):
        if self._authorized(req):
            time.sleep(self.sig_delay)
            if self.slow_sig_pass and self.slow_sig_pass in req['headers'].get('authorization', ''):
                time.sleep(1.0)
            return 200, "application/json", "{}", {"X-Sig": self._signature_for(req)}
        return 401, "application/json", '{"error": "token_expired"}'

    def sig2(self, req: dict):
        if self._authorized(req):
            return 200, "application/json", "{}", {"X-Sig2": f"sig2-for-{req['headers'].get('authorization', '').removeprefix('Bearer ')}"}
        return 401, "application/json", '{"error": "token_expired"}'

    def post(self, req: dict):
        if not self._authorized(req):
            return 401, "application/json", '{"error": "token_expired"}'
        if self.need_signature and req["headers"].get("x-sig") != self._signature_for(req):
            return 403, "application/json", '{"error": "signature"}'
        if self.second_signature and req["headers"].get("x-sig2") != "sig2-for-" + req["headers"]["authorization"].removeprefix("Bearer "):
            return 403, "application/json", '{"error": "signature2"}'
        return 200, "application/json", '{"saved": true}'


def read_tool(name: str = "read_protected", **request) -> dict:
    return api_tool(name, "GET", "/api/protected", auth=True, **request)


def write_tool(name: str = "write_protected", **request) -> dict:
    return api_tool(name, "POST", "/api/post", consequential=True, properties={"x": {"type": "string"}},
                    required=["x"], body={"x": "{{x}}"}, auth=True, **request)


def open_site(loader_page, srv: PassServer, *tools: dict, auth: dict | None = AUTH,
              allowlist: list[str] | None = None, **kwargs):
    doc = manifest(*tools)
    if auth is not None:
        doc["auth"] = auth
    if allowlist:
        doc["endpoint_allowlist"] = allowlist
    page = loader_page(doc, srv.routes(), **kwargs)
    page.dialogs = []
    page.says_no = False      # a test sets it for a person's no
    page.on("dialog", lambda d: (page.dialogs.append(d.message), dismiss(d) if page.says_no else d.accept()))
    return page


def session_calls(page) -> int:
    return sum(1 for hit in page.site.hits if hit == ("POST", "/api/session"))


CALL = """async ([name, args, mode]) => {
  const ctl = new AbortController();
  if (mode === "aborted") ctl.abort();
  if (mode === "abort-soon") setTimeout(() => ctl.abort(), 150);
  const out = await window.__tools[name].execute(args, { signal: ctl.signal });
  return JSON.parse(out.content[0].text);
}"""


def call(page, name: str, args: dict | None = None, mode: str | None = None) -> dict:
    return page.evaluate(CALL, [name, args or {}, mode])


# ---- reading the pass, and showing it ------------------------------------------------------------------------


def test_the_pass_is_read_once_and_reused(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool())

    first, second = call(page, "read_protected"), call(page, "read_protected")

    assert first["ok"] and second["ok"] and first["status"] == 200
    assert session_calls(page) == 1
    assert srv.seen[0]["headers"]["authorization"] == "Bearer pass-1-xxxxxxxx"


def test_two_calls_at_the_same_moment_read_the_pass_once(loader_page):
    srv = PassServer(delay=0.4)
    page = open_site(loader_page, srv, read_tool("first"), read_tool("second"))

    both = page.evaluate("""async () => {
      const run = async (name) => JSON.parse((await window.__tools[name].execute({}, {})).content[0].text);
      return Promise.all([run("first"), run("second")]);
    }""")

    assert [r["status"] for r in both] == [200, 200]
    assert session_calls(page) == 1


def test_a_tool_without_auth_never_gets_the_pass(loader_page):
    srv = PassServer()
    public = api_tool("public_echo", "GET", "/api/echo")
    page = open_site(loader_page, srv, public, read_tool())
    call(page, "read_protected")  # the pass exists now

    out = call(page, "public_echo")

    assert "authorization" not in out["data"]["headers"]
    assert session_calls(page) == 1  # only the auth tool made it


def test_the_header_and_the_prefix_are_the_manifests(loader_page):
    srv = PassServer()
    auth = {**AUTH, "send": {"header": "X-Api-Key", "prefix": ""}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)

    assert call(page, "read_protected")["ok"]
    assert srv.seen[0]["headers"]["x-api-key"] == "pass-1-xxxxxxxx"
    assert "authorization" not in srv.seen[0]["headers"]


def test_a_token_scheme_prefix(loader_page):
    srv = PassServer()
    auth = {**AUTH, "send": {"header": "Authorization", "prefix": "Token "}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)

    assert call(page, "read_protected")["ok"]
    assert srv.seen[0]["headers"]["authorization"] == "Token pass-1-xxxxxxxx"


def test_a_pass_request_can_carry_the_pages_csrf_token_and_a_fixed_body(loader_page):
    srv = PassServer()
    seen = []

    def session(req):
        seen.append(req)
        return srv.session(req)

    auth = {"token": {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"},
                      "body": {"grant": "cookie"},
                      "csrf": {"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-CSRF-Token"}},
            "send": AUTH["send"]}
    routes = {**srv.routes(), "/api/session": session}
    doc = {**manifest(read_tool()), "auth": auth}
    page = loader_page(doc, routes, body='<meta name="csrf-token" content="meta-csrf-12345">')

    assert call(page, "read_protected")["ok"]
    assert seen[0]["headers"]["x-csrf-token"] == "meta-csrf-12345"
    assert json.loads(seen[0]["body"]) == {"grant": "cookie"}


# ---- other places the pass can be -----------------------------------------------------------------------------


def _set_cookie(page, value):
    page.evaluate("v => { document.cookie = 'pass=' + v + '; path=/'; }", value)


def _set_meta(page, value):
    page.evaluate("""v => { const m = document.createElement("meta"); m.name = "pass";
                            m.content = v; document.head.append(m); }""", value)


def _set_local(page, value):
    page.evaluate("v => localStorage.setItem('pass', v)", value)


def _set_session(page, value):
    page.evaluate("v => sessionStorage.setItem('pass', v)", value)


@pytest.mark.parametrize("source, put", [
    ({"from": "cookie", "name": "pass"}, _set_cookie),
    ({"from": "meta", "name": "pass"}, _set_meta),
    ({"from": "local_storage", "name": "pass"}, _set_local),
    ({"from": "session_storage", "name": "pass"}, _set_session),
], ids=["cookie", "meta", "local_storage", "session_storage"])
def test_the_pass_can_come_from_the_page(loader_page, source, put):
    srv = PassServer()
    srv.valid.add(PAGE_PASS)
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "token": source})
    put(page, PAGE_PASS)

    out = call(page, "read_protected")

    assert out["ok"] and out["status"] == 200
    assert session_calls(page) == 0  # nothing was requested: the page already had it


def test_a_pass_inside_json_in_storage_is_found_by_its_path(loader_page):
    srv = PassServer()
    srv.valid.add(PAGE_PASS)
    auth = {**AUTH, "token": {"from": "local_storage", "name": "sb-auth", "json": "data.session.access_token"}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)
    page.evaluate("v => localStorage.setItem('sb-auth', JSON.stringify({data: {session: {access_token: v}}}))", PAGE_PASS)

    assert call(page, "read_protected")["ok"]


def test_a_pass_in_a_response_header(loader_page):
    srv = PassServer()
    auth = {**AUTH, "token": {"from": "request", "method": "GET", "path": "/api/session", "read": {"header": "X-Auth-Token"}}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)  # /api/session answers GET and POST alike

    out = call(page, "read_protected")

    assert out["ok"], out
    assert srv.seen[0]["headers"]["authorization"] == "Bearer pass-1-xxxxxxxx"


def test_a_missing_page_source_says_login_required(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "token": {"from": "cookie", "name": "nope"}})

    out = call(page, "read_protected")

    assert out["ok"] is False and out["login_required"] is True
    assert srv.seen == []


# ---- the pass died ----------------------------------------------------------------------------------------------


def test_a_401_reads_a_new_pass_and_repeats_the_request_once(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool())
    assert call(page, "read_protected")["ok"]
    srv.expire()

    out = call(page, "read_protected")

    assert out["ok"] and out["status"] == 200
    assert session_calls(page) == 2
    assert [r["headers"]["authorization"] for r in srv.seen] == [
        "Bearer pass-1-xxxxxxxx", "Bearer pass-1-xxxxxxxx", "Bearer pass-2-xxxxxxxx"]


def test_a_second_401_is_returned_as_it_is(loader_page):
    srv = PassServer()
    srv.always_401 = True
    page = open_site(loader_page, srv, read_tool())

    out = call(page, "read_protected")

    assert out["ok"] is False and out["status"] == 401
    assert len(srv.seen) == 2 and session_calls(page) == 2  # one try, one retry, no third


def test_a_pass_that_did_not_change_is_not_tried_again(loader_page):
    srv = PassServer()
    srv.always_401 = True
    srv.valid.add(PAGE_PASS)
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "token": {"from": "local_storage", "name": "pass"}})
    page.evaluate("v => localStorage.setItem('pass', v)", PAGE_PASS)

    out = call(page, "read_protected")

    assert out["status"] == 401 and len(srv.seen) == 1


def test_only_the_statuses_in_renew_on_renew(loader_page):
    srv = PassServer()
    srv.always_401 = True
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "renew_on": [403]})

    assert call(page, "read_protected")["status"] == 401
    assert len(srv.seen) == 1 and session_calls(page) == 1


def test_the_retry_sends_the_same_request_and_does_not_ask_again(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, write_tool(), read_tool())
    assert call(page, "write_protected", {"x": "one"})["ok"]
    srv.expire()
    page.dialogs.clear()
    page.site.posts.clear()

    out = call(page, "write_protected", {"x": "two"})

    assert out["ok"] and out["status"] == 200
    assert len(page.dialogs) == 1  # asked once, not again for the retry
    assert [json.loads(p["body"]) for p in page.site.posts if p["path"] == "/api/post"] == [{"x": "two"}, {"x": "two"}]


# ---- when the pass cannot be read -----------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_pass_request_means_login_required_and_nothing_else_is_sent(loader_page, status):
    srv = PassServer()
    srv.session_status = status
    page = open_site(loader_page, srv, write_tool())

    out = call(page, "write_protected", {"x": "one"})

    assert out["ok"] is False and out["login_required"] is True
    assert page.dialogs == []   # nobody was asked about a call that cannot work
    assert srv.seen == []


def test_a_server_error_is_not_login_required(loader_page):
    srv = PassServer()
    srv.session_status = 500
    page = open_site(loader_page, srv, read_tool())

    out = call(page, "read_protected")

    assert out["ok"] is False and "login_required" not in out and "500" in out["error"]


def test_a_pass_answer_that_never_ends_is_too_large_at_once(loader_page):
    """The pass answer is read only up to the cap, not to the end (it used to wait for the timeout)."""
    srv = PassServer()
    auth = {**AUTH, "token": {"from": "request", "method": "GET", "path": "/api/endless", "read": {"json": "token"}}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)

    started = time.monotonic()
    out = call(page, "read_protected")

    assert out == {"ok": False, "error": "the answer to the login pass request is too large"}, out
    assert time.monotonic() - started < 5
    assert page.site.endless_done.wait(5), "the site was never told to stop sending"


def test_a_pass_cut_where_the_loader_stopped_reading_never_shows(loader_page):
    r"""An auth call whose answer does not end: copies of the pass, each written as \u escapes (a JSON
    encoder may do that), and the read stops inside one. Whole copies become [secret]; the cut piece is
    dropped, so no start of the pass reaches the agent. (The copies are found in the \u-decoded text, so
    the result is that decoded text: a piece left at the end would show as plain `pass-1-...`.)

    The pass is `pass-1-xxxxxxxx` (15 characters), so the loader reads until it holds more than
    100,000 + 6 x 15 = 100,090 characters. A copy is 90 escaped characters and a space. The site sends
    100,095 and holds the answer open, so the read ends between 100,091 and 100,095: 82 to 86
    characters into a copy."""
    srv = PassServer()
    endless = api_tool("read_endless", "GET", "/api/endless", auth=True)
    page = open_site(loader_page, srv, endless)
    pass_value = "pass-1-xxxxxxxx"                   # the first pass PassServer hands out
    escaped = "".join(f"\\u{ord(c):04x}" for c in pass_value)
    page.site.endless_chunk = f"{escaped} ".encode() * 700
    page.site.endless_stall_after = 100_000 + 6 * len(pass_value) + 5

    out = call(page, "read_endless")

    data = out.get("data") or ""
    assert srv.issued == [pass_value], srv.issued
    assert out.get("truncated") is True and "[secret]" in data, out
    assert not [k for k in range(2, len(pass_value) + 1) if pass_value[:k] in data], data[-300:]


def test_a_pass_read_from_a_header_hangs_up_on_the_body(loader_page):
    """The pass is in a response header, so the body is not needed: the loader hangs up on it at once,
    even when it never ends (it used to stay open until the deadline)."""
    srv = PassServer()
    auth = {**AUTH, "token": {"from": "request", "method": "GET", "path": "/api/endless", "read": {"header": "X-Token"}}}
    page = open_site(loader_page, srv, read_tool(), auth=auth)

    call(page, "read_protected")                 # /api/endless sends no X-Token: no pass, which is fine here

    assert page.site.endless_done.wait(5), "the loader kept the pass answer's body open"


def test_an_answer_without_the_key_means_login_required(loader_page):
    srv = PassServer()
    srv.session_body = "{}"
    page = open_site(loader_page, srv, read_tool())

    assert call(page, "read_protected")["login_required"] is True


@pytest.mark.parametrize("bad", ["abc\\ndef", "café-pass-123", " spaced ", "x" * 9000], ids=["newline", "non-ascii", "edge-space", "huge"])
def test_a_pass_that_is_not_a_header_value_is_refused_without_being_shown(loader_page, bad):
    srv = PassServer()
    srv.session_body = json.dumps({"token": bad.replace("\\n", "\n")})
    page = open_site(loader_page, srv, read_tool())

    out = call(page, "read_protected")

    assert out["ok"] is False and out["error"] == "login pass is not a usable header value"
    assert bad.strip()[:6] not in out["error"]
    assert srv.seen == []


def test_the_agent_can_cancel_while_the_pass_is_being_read(loader_page):
    srv = PassServer(delay=1.0)
    page = open_site(loader_page, srv, read_tool())

    cancelled = call(page, "read_protected", mode="abort-soon")
    later = call(page, "read_protected")

    assert cancelled == {"ok": False, "error": "cancelled"}
    assert later["ok"]  # the read went on, and the next call uses it
    assert session_calls(page) == 1


def test_an_already_cancelled_call_reads_nothing(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool())

    assert call(page, "read_protected", mode="aborted") == {"ok": False, "error": "cancelled"}
    assert session_calls(page) == 0


# ---- extra headers ------------------------------------------------------------------------------------------


EXTRA = {"name": "X-Sig", "value": {"from": "request", "method": "GET", "path": "/api/sig", "read": {"header": "X-Sig"}}}


def test_an_extra_header_is_read_by_its_own_request_and_sent_only_on_its_methods(loader_page):
    srv = PassServer()
    srv.need_signature = True
    page = open_site(loader_page, srv, write_tool(), read_tool(), auth={**AUTH, "extra_headers": [EXTRA]})

    reading = call(page, "read_protected")
    writing = call(page, "write_protected", {"x": "one"})

    assert reading["ok"] and writing["ok"], (reading, writing)
    assert "x-sig" not in srv.seen[0]["headers"]                       # a GET does not get it
    assert [r["path"] for r in srv.seen] == ["/api/protected", "/api/sig", "/api/post"]
    assert srv.seen[2]["headers"]["x-sig"] == SIGNATURE
    assert srv.seen[1]["headers"]["authorization"].startswith("Bearer ")  # the request for it carried the pass


def test_extra_header_methods_can_be_chosen(loader_page):
    srv = PassServer()
    extra = {**EXTRA, "on_methods": ["GET"]}
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "extra_headers": [extra]})

    assert call(page, "read_protected")["ok"]
    assert srv.seen[-1]["headers"]["x-sig"] == SIGNATURE


def test_a_renewed_pass_reads_the_extra_header_again(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, write_tool(), auth={**AUTH, "extra_headers": [EXTRA]})
    assert call(page, "write_protected", {"x": "one"})["ok"]
    srv.expire()

    assert call(page, "write_protected", {"x": "two"})["ok"]
    assert sum(1 for r in srv.seen if r["path"] == "/api/sig") == 2


def test_a_kept_pass_that_died_is_renewed_when_the_extra_header_request_is_refused(loader_page):
    srv = PassServer()
    srv.need_signature = True
    page = open_site(loader_page, srv, write_tool(), read_tool(), auth={**AUTH, "extra_headers": [EXTRA]})
    assert call(page, "read_protected")["ok"]       # a GET: the pass is kept, no signature read yet
    srv.expire()

    out = call(page, "write_protected", {"x": "one"})

    assert out["ok"], out                           # /api/sig said 401 to the dead pass: a new one was read
    assert session_calls(page) == 2


def test_a_signature_read_for_one_pass_never_goes_with_another_pass(loader_page):
    srv = PassServer()
    srv.need_signature = True
    srv.sig_per_token = True
    srv.sig_delay = 0.5
    srv.valid.update({"first-pass-12345678", "second-pass-1234567"})
    auth = {**AUTH, "token": {"from": "local_storage", "name": "pass"}, "extra_headers": [EXTRA]}
    # two tools with the same request: one consequential tool runs once at a time (#125)
    page = open_site(loader_page, srv, write_tool(), write_tool("write_again"), auth=auth)
    page.evaluate("localStorage.setItem('pass', 'first-pass-12345678')")

    outs = page.evaluate("""async () => {
      const run = (x, name = "write_protected") => window.__tools[name].execute({ x }, {}).then((o) => JSON.parse(o.content[0].text));
      const first = run("1");                       // its signature read is still in flight ...
      await new Promise((r) => setTimeout(r, 150));
      localStorage.setItem('pass', 'second-pass-1234567');   // ... when the visitor switches account
      const second = run("2", "write_again");
      return [await first, await second];
    }""")

    assert all(o["ok"] for o in outs), (outs, srv.seen)
    for seen in (r for r in srv.seen if r["path"] == "/api/post"):
        assert seen["headers"]["x-sig"] == "sig-for-" + seen["headers"]["authorization"].removeprefix("Bearer ")


def test_a_second_extra_header_is_not_taken_from_the_cache_of_another_pass(loader_page):
    """Call 1 waits for its first signature while the visitor switches account and call 2 fills the cache:
    call 1 must then read its own second signature, not take the one in the cache."""
    srv = PassServer()
    srv.need_signature = True
    srv.second_signature = True
    srv.sig_per_token = True
    srv.valid.update({"first-pass-12345678", "second-pass-1234567"})
    sig2 = {"name": "X-Sig2", "value": {"from": "request", "method": "GET", "path": "/api/sig2", "read": {"header": "X-Sig2"}}}
    auth = {**AUTH, "token": {"from": "local_storage", "name": "pass"}, "extra_headers": [EXTRA, sig2]}
    # two tools with the same request: one consequential tool runs once at a time (#125)
    page = open_site(loader_page, srv, write_tool(), write_tool("write_again"), auth=auth)
    page.evaluate("localStorage.setItem('pass', 'first-pass-12345678')")

    srv.slow_sig_pass = "first-pass"   # only the first account's signature read is slow
    outs = page.evaluate("""async () => {
      const run = (x, name = "write_protected") => window.__tools[name].execute({ x }, {}).then((o) => JSON.parse(o.content[0].text));
      const first = run("1");
      await new Promise((r) => setTimeout(r, 150));
      localStorage.setItem('pass', 'second-pass-1234567');
      const second = run("2", "write_again");
      return [await first, await second];
    }""")

    assert all(o["ok"] for o in outs), (outs, srv.seen)


# ---- what must not get the pass, and what must not show it -------------------------------------------------------


def test_the_pass_and_the_extra_header_are_scrubbed_from_the_answer(loader_page):
    srv = PassServer()
    echo = api_tool("echo_with_pass", "POST", "/api/echo", consequential=True, body={"a": "b"}, auth=True)
    page = open_site(loader_page, srv, echo, auth={**AUTH, "extra_headers": [EXTRA]})

    out = call(page, "echo_with_pass")

    seen = out["data"]["headers"]
    # the pass is scrubbed as "Bearer [secret]"; an "authorization" key then hides its whole value (#124)
    assert seen["authorization"] == "[secret]" and seen["x-sig"] == "[secret]"
    assert "pass-1-xxxxxxxx" not in json.dumps(out) and SIGNATURE not in json.dumps(out)


def test_the_pass_is_scrubbed_in_text_too(loader_page):
    srv = PassServer()
    routes = {**srv.routes(), "/api/page": lambda req: (200, "text/html", "<p>token pass-1-xxxxxxxx</p>")}
    tool = api_tool("page_text", "GET", "/api/page", auth=True)
    page = loader_page({**manifest(tool, read_tool()), "auth": AUTH}, routes)
    call(page, "read_protected")  # makes pass-1

    assert call(page, "page_text")["data"] == "<p>token [secret]</p>"


def test_the_pass_stays_out_of_the_console_and_storage(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool())
    call(page, "read_protected")
    srv.expire()
    call(page, "read_protected")

    where = page.evaluate("JSON.stringify([document.cookie, {...localStorage}, {...sessionStorage}])")
    logged = json.dumps([m for level in ("error", "warn", "info", "log") for m in console(page, level)])
    assert "pass-" not in where and "pass-" not in logged


def test_a_pass_is_not_sent_to_another_allowed_origin_by_default(loader_page, other_site):
    other_site.cors = True
    srv = PassServer()
    tool = api_tool("elsewhere", "GET", other_site.url + "/api/echo", auth=True)
    doc = {**manifest(tool), "auth": AUTH, "endpoint_allowlist": [other_site.url]}
    page = loader_page(doc, srv.routes())

    out = call(page, "elsewhere")

    assert out == {"ok": False, "error": "the login pass is not sent to this origin"}
    assert other_site.hits == [] and session_calls(page) == 0


def test_a_pass_goes_to_an_origin_named_in_send_to(loader_page, other_site):
    other_site.cors = True
    srv = PassServer()
    tool = api_tool("elsewhere", "GET", other_site.url + "/api/echo", auth=True)
    page = open_site(loader_page, srv, tool, auth={**AUTH, "send_to": [other_site.url]}, allowlist=[other_site.url])

    out = call(page, "elsewhere")

    assert out["ok"], out
    assert out["data"]["headers"]["authorization"] == "[secret]"  # it arrived, and was scrubbed
    assert session_calls(page) == 1
    assert len(page.dialogs) == 1 and other_site.url in page.dialogs[0] and "login pass" in page.dialogs[0]


def test_a_call_that_takes_the_pass_to_another_origin_asks_even_for_a_read(loader_page, other_site):
    other_site.cors = True
    srv = PassServer()
    tool = api_tool("elsewhere", "GET", other_site.url + "/api/echo", auth=True)  # not consequential
    page = open_site(loader_page, srv, tool, auth={**AUTH, "send_to": [other_site.url]}, allowlist=[other_site.url])

    page.says_no = True       # the person says no
    out = call(page, "elsewhere")

    assert out == {"cancelled": True, "reason": "user declined"}
    assert other_site.hits == []


def test_a_redirect_with_the_pass_is_not_followed(loader_page, other_site):
    other_site.cors = True
    srv = PassServer()
    routes = {**srv.routes(), "/api/moved": lambda req: (302, "text/plain", "", {"Location": other_site.url + "/api/echo"})}
    tool = api_tool("moved", "GET", "/api/moved", auth=True)
    doc = {**manifest(tool), "auth": {**AUTH}, "endpoint_allowlist": [other_site.url]}
    page = loader_page(doc, routes)

    out = call(page, "moved")

    # the call itself reached the site, so the agent is told not to send it again (#124)
    assert out["ok"] is False and out["sent"] is True and "check before sending it again" in out["error"]
    assert other_site.hits == []   # the browser would have sent the pass headers there, so it never went


def test_a_redirect_of_the_pass_request_itself_is_not_followed(loader_page, other_site):
    other_site.cors = True
    routes = {"/api/session": lambda req: (302, "text/plain", "", {"Location": other_site.url + "/api/echo"}),
              "/api/protected": lambda req: (200, "application/json", "{}")}
    page = loader_page({**manifest(read_tool()), "auth": AUTH}, routes)

    out = call(page, "read_protected")

    assert out["ok"] is False and "redirected" in out["error"] and "sent" not in out   # the call itself never went
    assert other_site.hits == []


@pytest.mark.parametrize("key", ["Authorization", "authorization"])
def test_authorization_is_still_refused_as_a_csrf_header(loader_page, key):
    srv = PassServer()
    tool = api_tool("sneaky", "POST", "/api/post", consequential=True, body={"x": "y"}, auth=True,
                    csrf={"from": "meta", "name": "csrf-token", "send_as": "header", "key": key})
    page = open_site(loader_page, srv, tool)

    out = call(page, "sneaky")

    assert out == {"ok": False, "error": "csrf key is not a usable header name"}
    assert srv.seen == []


def test_a_csrf_header_cannot_be_the_same_header_as_the_pass(loader_page):
    srv = PassServer()
    tool = api_tool("clash", "POST", "/api/post", consequential=True, body={"x": "y"}, auth=True,
                    csrf={"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-Api-Key"})
    page = open_site(loader_page, srv, tool, auth={**AUTH, "send": {"header": "X-Api-Key"}})

    assert call(page, "clash") == {"ok": False, "error": "csrf key is the same header as an auth header"}


# ---- the manifest is checked when it loads -----------------------------------------------------------------------


def test_a_tool_that_needs_a_pass_is_skipped_when_the_manifest_has_no_auth_block(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(), api_tool("public", "GET", "/api/echo"), auth=None)

    assert sorted(page.evaluate("window.__webmcpForgeLoader.tools")) == ["public"]
    assert any("needs a login pass" in m for m in console(page, "warn"))


@pytest.mark.parametrize("auth, why", [
    ({**AUTH, "send": {"header": "Cookie"}}, "send.header"),
    ({**AUTH, "send": {"header": "Authorization", "prefix": "Bearer \r\nX-Evil: 1"}}, "send.prefix"),
    ({**AUTH, "send": {"header": "Authorization", "prefix": "Bearer \x00"}}, "send.prefix"),
    ({**AUTH, "send": {"header": "Authorization", "prefix": "Bearer \u0100"}}, "send.prefix"),
    ({**AUTH, "token": {"from": "request", "method": "GET", "path": "//evil.example/t", "read": {"json": "t"}}}, "same-origin"),
    ({**AUTH, "token": {"from": "request", "method": "GET", "path": "/t", "read": {"json": "t"}, "body": {"a": "{{x}}"}}}, "placeholder"),
    ({**AUTH, "extra_headers": [{"name": "Authorization", "value": {"from": "cookie", "name": "c"}}]}, "extra header"),
    ({**AUTH, "extra_headers": [{"name": "X-A", "value": {"from": "cookie", "name": "c"}},
                                {"name": "x-a", "value": {"from": "cookie", "name": "d"}}]}, "named twice"),
], ids=["cookie-header", "prefix-newline", "prefix-nul", "prefix-wide", "cross-origin-path", "placeholder-body", "authorization-extra", "twice"])
def test_an_unusable_auth_block_skips_the_auth_tools_and_nothing_else(loader_page, auth, why):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(), api_tool("public", "GET", "/api/echo"), auth=auth, validate=False)

    assert sorted(page.evaluate("window.__webmcpForgeLoader.tools")) == ["public"]
    assert any(why in m for m in console(page, "error") + console(page, "warn"))
    assert srv.seen == [] and session_calls(page) == 0


def test_a_manifest_without_auth_works_as_before(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, api_tool("public", "GET", "/api/echo"), auth=None)

    assert call_tool(page, "public", {})["result"]["ok"]


# ---- how long a pass is kept -------------------------------------------------------------------------------------


def test_a_pass_from_the_site_is_fetched_again_after_the_time_limit(loader_page):
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(), options={"passTtlMs": 300})
    assert call(page, "read_protected")["ok"]
    page.wait_for_timeout(500)

    assert call(page, "read_protected")["ok"]
    assert session_calls(page) == 2
    assert srv.seen[1]["headers"]["authorization"] == "Bearer pass-2-xxxxxxxx"


# An account switch at a site that does not end the old pass (#667): the old pass stays valid here (PassServer keeps
# every pass it issued), so only a value of the page shows that another person logged in.

XSRF = {"from": "cookie", "name": "xsrf", "send_as": "header", "key": "X-XSRF-Token"}
SET_COOKIE = "([name, value]) => { document.cookie = `${name}=${value}; path=/`; }"
SET_META = """([name, value]) => {
  const meta = document.querySelector(`meta[name="${name}"]`) ?? document.head.appendChild(document.createElement("meta"));
  meta.name = name; meta.content = value;
}"""


def test_a_kept_pass_is_read_again_when_the_csrf_cookie_of_its_request_changes(loader_page):
    """Ada logs out and Grace logs in, in another tab: the site gives a new CSRF cookie (its session cookie is HttpOnly,
    out of the page's reach). The loader reads Grace's pass, and never sends Ada's again."""
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "token": {**AUTH["token"], "csrf": XSRF}})
    page.evaluate(SET_COOKIE, ["xsrf", "ada-csrf-1234"])
    assert call(page, "read_protected")["ok"]

    page.evaluate(SET_COOKIE, ["xsrf", "grace-csrf-5678"])
    assert call(page, "read_protected")["ok"]

    assert session_calls(page) == 2
    assert [r["headers"]["authorization"] for r in srv.seen] == ["Bearer pass-1-xxxxxxxx", "Bearer pass-2-xxxxxxxx"]


@pytest.mark.parametrize("kind, setter", [("cookie", SET_COOKIE), ("meta", SET_META)], ids=["cookie", "meta"])
def test_a_kept_pass_is_read_again_when_a_tools_csrf_value_changes(loader_page, kind, setter):
    """The CSRF cookie or meta tag of a tool counts too: a new login gives a new one (in a single-page app, the page
    writes the new meta tag itself)."""
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(csrf={**XSRF, "from": kind}))
    page.evaluate(setter, ["xsrf", "ada-csrf-1234"])
    assert call(page, "read_protected")["ok"]

    page.evaluate(setter, ["xsrf", "grace-csrf-5678"])
    assert call(page, "read_protected")["ok"]

    assert session_calls(page) == 2


def test_a_kept_pass_stays_while_the_values_the_manifest_names_stay(loader_page):
    """A cookie that the manifest does not name (an analytics cookie) does not drop the kept pass."""
    srv = PassServer()
    page = open_site(loader_page, srv, read_tool(csrf=XSRF))
    page.evaluate(SET_COOKIE, ["xsrf", "ada-csrf-1234"])
    page.evaluate(SET_COOKIE, ["_ga", "GA1.1.111"])
    assert call(page, "read_protected")["ok"]

    page.evaluate(SET_COOKIE, ["_ga", "GA1.1.222"])
    assert call(page, "read_protected")["ok"]
    assert call(page, "read_protected")["ok"]

    assert session_calls(page) == 1


def test_a_kept_pass_is_read_again_when_the_csrf_cookie_of_an_extra_header_request_changes(loader_page):
    srv = PassServer()
    sig = {"name": "X-Sig", "value": {**EXTRA["value"], "csrf": XSRF}, "on_methods": ["GET"]}
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "extra_headers": [sig]})
    page.evaluate(SET_COOKIE, ["xsrf", "ada-csrf-1234"])
    assert call(page, "read_protected")["ok"]

    page.evaluate(SET_COOKIE, ["xsrf", "grace-csrf-5678"])
    assert call(page, "read_protected")["ok"]

    assert session_calls(page) == 2


def test_a_pass_read_while_the_login_changes_is_not_kept(loader_page):
    """Grace logs in while Ada's pass is being read, and Ada's read ends last: the call that started as Ada gets Ada's
    pass, the call after the switch never joins Ada's read but reads its own, and Ada's late answer does not replace
    Grace's kept pass."""
    class AdaReadEndsLast(PassServer):
        def __init__(self) -> None:
            super().__init__()
            self.started = 0

        def session(self, req):
            self.started += 1
            mine = self.started
            if mine == 1:
                time.sleep(0.8)
            token = {1: "ada-pass-12345678", 2: "grace-pass-1234567"}.get(mine, f"pass-{mine}-xxxxxxxx")
            self.issued.append(token)
            self.valid.add(token)
            return 200, "application/json", json.dumps({"token": token})

    srv = AdaReadEndsLast()
    page = open_site(loader_page, srv, read_tool(csrf=XSRF))
    page.evaluate(SET_COOKIE, ["xsrf", "ada-csrf-1234"])

    both = page.evaluate("""async () => {
      const run = () => window.__tools.read_protected.execute({}, {}).then((out) => JSON.parse(out.content[0].text));
      const first = run();
      await new Promise((resolve) => setTimeout(resolve, 200));
      document.cookie = "xsrf=grace-csrf-5678; path=/";
      const second = run();                          // while Ada's read is still in flight
      return [await first, await second];
    }""")
    later = call(page, "read_protected")

    assert all(out["ok"] for out in [*both, later]), (both, later)
    assert session_calls(page) == 2
    assert [r["headers"]["authorization"] for r in srv.seen] == [
        "Bearer grace-pass-1234567", "Bearer ada-pass-12345678", "Bearer grace-pass-1234567"]   # Grace's, then Ada's
    # late call, then Grace's kept pass


@pytest.mark.parametrize("where", ["pass request", "extra header request"])
def test_a_site_that_sets_a_login_value_at_every_read_gets_the_pass_read_at_every_call(loader_page, where):
    """The cost of the rule: the loader cannot tell a cookie that its own pass or extra-header request set from a new
    login, so the pass is used for its call and not kept. Every call still works."""
    class RotatingPassServer(PassServer):
        def _rotated(self, answer):
            status, kind, body, headers = answer
            return status, kind, body, {**headers, "Set-Cookie": f"xsrf=rotated-{len(self.seen)}-{len(self.issued)}; Path=/"}

        def session(self, req):
            answer = super().session(req)
            return self._rotated(answer) if where == "pass request" else answer

        def sig(self, req):
            answer = super().sig(req)
            return self._rotated(answer) if where == "extra header request" else answer

    srv = RotatingPassServer()
    auth = {**AUTH, "extra_headers": [{**EXTRA, "on_methods": ["GET"]}]} if where == "extra header request" else AUTH
    page = open_site(loader_page, srv, read_tool(csrf=XSRF), auth=auth)
    page.evaluate(SET_COOKIE, ["xsrf", "first-csrf-1234"])

    assert all(call(page, "read_protected")["ok"] for _ in range(3))
    assert session_calls(page) == 3


def test_a_new_login_reads_the_extra_headers_again_also_when_the_pass_text_stays(loader_page):
    srv = PassServer()
    srv.session_body = '{"token": "same-pass-12345678"}'
    srv.valid.add("same-pass-12345678")
    sig = {"name": "X-Sig", "value": {"from": "cookie", "name": "xsig"}, "on_methods": ["GET"]}
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "extra_headers": [sig]})
    page.evaluate(SET_COOKIE, ["xsig", "ada-sig-12345678"])
    assert call(page, "read_protected")["ok"]

    page.evaluate(SET_COOKIE, ["xsig", "grace-sig-87654321"])
    assert call(page, "read_protected")["ok"]

    assert session_calls(page) == 2
    assert [r["headers"]["x-sig"] for r in srv.seen] == ["ada-sig-12345678", "grace-sig-87654321"]


def test_a_pass_from_the_page_is_read_at_every_call(loader_page):
    """The visitor may log out or switch account in the same page: the page's value is the truth."""
    srv = PassServer()
    srv.valid.update({"first-pass-12345678", "second-pass-1234567"})
    page = open_site(loader_page, srv, read_tool(), auth={**AUTH, "token": {"from": "local_storage", "name": "pass"}})

    page.evaluate("localStorage.setItem('pass', 'first-pass-12345678')")
    call(page, "read_protected")
    page.evaluate("localStorage.setItem('pass', 'second-pass-1234567')")
    call(page, "read_protected")
    page.evaluate("localStorage.removeItem('pass')")
    gone = call(page, "read_protected")

    assert [r["headers"]["authorization"] for r in srv.seen] == ["Bearer first-pass-12345678", "Bearer second-pass-1234567"]
    assert gone["ok"] is False and gone["login_required"] is True   # logged out: no pass, so no call


def test_the_extra_headers_follow_the_pass_they_were_read_with(loader_page):
    srv = PassServer()
    srv.valid.update({"first-pass-12345678", "second-pass-1234567"})
    auth = {**AUTH, "token": {"from": "local_storage", "name": "pass"}, "extra_headers": [EXTRA]}
    page = open_site(loader_page, srv, write_tool(), auth=auth)

    page.evaluate("localStorage.setItem('pass', 'first-pass-12345678')")
    call(page, "write_protected", {"x": "1"})
    page.evaluate("localStorage.setItem('pass', 'second-pass-1234567')")
    call(page, "write_protected", {"x": "2"})

    assert sum(1 for r in srv.seen if r["path"] == "/api/sig") == 2   # read again for the new pass
