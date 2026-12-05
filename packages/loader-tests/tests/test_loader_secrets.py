"""Secrets the loader never sent stay out of results, errors and redirects (#124).

The loader already scrubs what it sent itself (the CSRF token, the login pass). A server can print
other secrets: a debug page with the request headers, a JWT, another user's session id, a cookie of
the page. Four rules:

1. Every result of every tool type is scrubbed by shape: JWTs, `Bearer`/`Basic` values, header-like
   lines (`Authorization:`, `Cookie:`, ...), secret-named keys (`password`, `refresh_token`, ...) and
   the page's readable cookies of 16 characters or more all become `[secret]`.
2. An error answer is short: a 5xx HTML page gives no body (`data_omitted`), any other error at
   most 2,000 characters.
3. A call that carries a CSRF token (header or form field) never follows a redirect; the agent is told
   the request was sent (`sent: true`), so it does not send it twice.
4. No secret ever reaches the browser console (any level) or a page error.

Every "secret" here is fake. The JWT is built from parts so the file holds no whole token.
"""
from __future__ import annotations

import json
import time

import pytest
from test_bridge import bridge_tool, open_with_bridge
from test_dom import dom_tool, open_dom, step
from test_loader import (CSRF_META, JSON_TYPE, api_tool, call_tool, contact_tool, manifest,
                         set_meta)
from test_loader_auth import AUTH, PassServer, read_tool

pytestmark = pytest.mark.browser

JWT = ".".join(["eyJhbGciOiJub25lIn0", "eyJzdWIiOiJjYW5hcnkifQ", "Y2FuYXJ5LXNpZ25hdHVyZQ"])
COOKIE = "cookie-canary-0000111122223333"
CANARY = "canary-aaaa1111bbbb2222"


def result(page, name: str, args: dict | None = None) -> dict:
    out = call_tool(page, name, args or {})
    assert "result" in out, out
    return out["result"]


def answers(body: str, content_type: str = JSON_TYPE, status: int = 200) -> dict:
    """A site with one GET tool, `read`, on /api/read."""
    return {"/api/read": (status, content_type, body)}


READ = api_tool("read", "GET", "/api/read")


# ---- 1. scrub by shape ----

def test_a_jwt_in_an_answer_is_hidden(loader_page):
    page = loader_page(manifest(READ), answers(json.dumps({"user": "ann", "note": f"token {JWT} here"})))

    out = result(page, "read")

    assert out["data"] == {"user": "ann", "note": "token [secret] here"}


def test_a_normal_answer_is_unchanged(loader_page):
    rooms = [{"roomid": 1, "roomName": "101", "price": 150, "token_count": 3, "next_page_token": "p2",
              "description": "Basic information about the room. Bearer of good news."}]
    page = loader_page(manifest(READ), answers(json.dumps(rooms)))

    assert result(page, "read")["data"] == rooms


def test_bearer_and_basic_values_are_hidden(loader_page):
    text = "<p>sent Bearer abcd1234efgh and Basic dXNlcjpwYXNzMTIz</p>"
    page = loader_page(manifest(READ), answers(text, "text/html"))

    assert result(page, "read")["data"] == "<p>sent Bearer [secret] and Basic [secret]</p>"


def test_header_lines_in_a_debug_page_are_hidden(loader_page):
    text = ("Request headers:\nAuthorization: Bearer abcd1234efgh\nCookie: sid=abc; theme=dark\n"
            "Set-Cookie: sid=new123; HttpOnly\nX-Api-Key: key-0000\nAccept: text/html\n")
    page = loader_page(manifest(READ), answers(text, "text/plain"))

    assert result(page, "read")["data"] == (
        "Request headers:\nAuthorization: [secret]\nCookie: [secret]\n"
        "Set-Cookie: [secret]\nX-Api-Key: [secret]\nAccept: text/html\n")


def test_secret_named_keys_are_hidden_at_any_depth(loader_page):
    body = {"user": {"name": "ann", "password": "hunter22", "db_password": "pw-0000",
                     "refresh_token": "r-0000", "api-key": "k-0000", "session_id": 123456,
                     "client_secret": "c-0000", "password_hint": "a pet", "empty_password": ""},
            "headers": {"cookie": "sid=abc", "accept": "*/*"}}
    page = loader_page(manifest(READ), answers(json.dumps(body)))

    out = result(page, "read")["data"]

    assert out == {"user": {"name": "ann", "password": "[secret]", "db_password": "[secret]",
                            "refresh_token": "[secret]", "api-key": "[secret]", "session_id": "[secret]",
                            "client_secret": "[secret]", "password_hint": "a pet", "empty_password": ""},
                   "headers": {"cookie": "[secret]", "accept": "*/*"}}


def test_secret_pairs_in_text_are_hidden(loader_page):
    text = "<a href='/cb?access_token=tok-0000&state=x'>back</a> password: hunter22, api_key=k-1111"
    page = loader_page(manifest(READ), answers(text, "text/html"))

    assert result(page, "read")["data"] == (
        "<a href='/cb?access_token=[secret]&state=x'>back</a> password: [secret], api_key=[secret]")


def test_a_long_readable_cookie_is_hidden_and_a_short_one_kept(loader_page):
    page = loader_page(manifest(READ), answers(json.dumps({"cart": COOKIE, "lang": "en-GB"})))
    page.evaluate("(v) => { document.cookie = 'cart=' + v; document.cookie = 'lang=en-GB'; }", COOKIE)

    out = result(page, "read")["data"]

    assert out["cart"] == "[secret]" and out["lang"] == "en-GB"


def test_server_variables_and_session_cookie_names_are_hidden(loader_page):
    text = ("HTTP_COOKIE: sid=abc123\nHTTP_AUTHORIZATION: Basic dXNlcjpwYXNzMTIz\nX-CSRF-Token: tok-0000\n"
            "PHPSESSID=php-0000; JSESSIONID=java-0000; secret_key=sk-0000; api_token=at-0000\nHTTP_ACCEPT: */*\n")
    page = loader_page(manifest(READ), answers(text, "text/plain"))

    assert result(page, "read")["data"] == (
        "HTTP_COOKIE: [secret]\nHTTP_AUTHORIZATION: [secret]\nX-CSRF-Token: [secret]\n"
        "PHPSESSID=[secret]; JSESSIONID=[secret]; secret_key=[secret]; api_token=[secret]\nHTTP_ACCEPT: */*\n")


def test_a_list_or_object_under_a_secret_key_is_hidden_whole(loader_page):
    body = {"set-cookie": ["sid=abc123; HttpOnly"], "cookies": {"session": "abc123"},
            "password": {"old": "x", "new": "y"}, "aws_secret_access_key": "wJal-0000", "api_token": "at-0000",
            "cookies_ok": True, "empty_cookies": [], "next_token": "page-2", "csrf_token": "form-token-0000"}
    page = loader_page(manifest(READ), answers(json.dumps(body)))

    assert result(page, "read")["data"] == {
        "set-cookie": "[secret]", "cookies": "[secret]", "password": "[secret]", "aws_secret_access_key": "[secret]",
        "api_token": "[secret]", "cookies_ok": True, "empty_cookies": [], "next_token": "page-2",
        "csrf_token": "form-token-0000"}


def test_a_secret_used_as_a_key_is_hidden(loader_page):
    page = loader_page(manifest(READ), answers(json.dumps({"sessions": {JWT: {"user": "bob"}}})))

    assert result(page, "read")["data"] == {"sessions": {"[secret]": {"user": "bob"}}}


def test_two_secret_keys_stay_two_entries(loader_page):
    other = JWT.replace("Y2FuYXJ5", "b3RoZXJz")
    sessions = {JWT: {"user": "alice"}, other: {"user": "bob"}, "[secret] 2": {"user": "carol"}}
    page = loader_page(manifest(READ), answers(json.dumps({"sessions": sessions})))

    out = result(page, "read")["data"]["sessions"]

    assert sorted(user["user"] for user in out.values()) == ["alice", "bob", "carol"]
    assert JWT not in json.dumps(out) and other not in json.dumps(out)


def test_env_dump_secrets_in_text_are_hidden(loader_page):
    text = "AWS_SECRET_ACCESS_KEY=wJal-0000\nAPP_SECRET=abcd1234\nSTRIPE_SECRET_KEY=sk-0000\nAPP_ENV=prod\n"
    page = loader_page(manifest(READ), answers(text, "text/plain"))

    assert result(page, "read")["data"] == (
        "AWS_SECRET_ACCESS_KEY=[secret]\nAPP_SECRET=[secret]\nSTRIPE_SECRET_KEY=[secret]\nAPP_ENV=prod\n")


def test_a_secret_key_too_deep_to_walk_hides_the_deep_part(loader_page):
    deep = {"cookies": {"sid": "pw 0000"}}   # no text pattern matches this: only the key rule can hide it
    for _ in range(80):
        deep = {"next": deep}
    page = loader_page(manifest(READ), answers(json.dumps(deep)))

    out = json.dumps(result(page, "read"))

    assert "pw-0000" not in out and "[secret]" in out


def test_a_secret_in_a_deep_answer_hides_the_deep_part(loader_page):
    deep = {"a": "safe"}
    for _ in range(80):
        deep = {"next": deep}
    leaf = deep
    for _ in range(70):
        leaf = leaf["next"]
    leaf["note"] = JWT
    page = loader_page(manifest(READ), answers(json.dumps(deep)))

    out = result(page, "read")

    assert JWT not in json.dumps(out) and "[secret]" in json.dumps(out)


def test_a_bridge_result_is_scrubbed(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("whoami", "whoami"))
    page.evaluate("(jwt) => { window.__toolBridge.whoami = () => ({ name: 'ann', token: jwt, password: 'pw-0000' }); }", JWT)

    out = result(page, "whoami")

    assert out == {"ok": True, "source": "site", "untrusted": True, "data": {"name": "ann", "token": "[secret]", "password": "[secret]"}}


def test_dom_extract_text_is_scrubbed(loader_page):
    body = f'<div id="box">Your key: Bearer abcd1234efgh, and {JWT}</div>'
    page = open_dom(loader_page, dom_tool([step("extract", "#box")], "read_box"), body=body)

    out = result(page, "read_box")

    assert JWT not in json.dumps(out) and "abcd1234efgh" not in json.dumps(out)
    assert "Your key: Bearer [secret], and [secret]" in json.dumps(out)


# ---- 2. short error answers ----

def test_a_5xx_html_page_gives_no_body(loader_page):
    page_500 = f"<html><body><h1>Error</h1><pre>Traceback ... {CANARY}</pre></body></html>"
    page = loader_page(manifest(READ), answers(page_500, "text/html", 500))

    out = result(page, "read")

    assert out == {"ok": False, "status": 500, "data_omitted": "html error page"}


def test_a_json_error_still_gives_its_message(loader_page):
    page = loader_page(manifest(READ), answers('{"error": "date already booked"}', JSON_TYPE, 409))

    assert result(page, "read") == {"ok": False, "status": 409, "source": "site", "untrusted": True, "data": {"error": "date already booked"}}


def test_a_5xx_json_error_is_kept(loader_page):
    page = loader_page(manifest(READ), answers('{"error": "database down"}', JSON_TYPE, 503))

    assert result(page, "read") == {"ok": False, "status": 503, "source": "site", "untrusted": True, "data": {"error": "database down"}}


@pytest.mark.parametrize(("status", "content_type"), [(404, "text/html"), (500, "text/plain"), (400, JSON_TYPE)])
def test_a_long_error_is_cut_to_2000_characters(loader_page, status, content_type):
    body = {JSON_TYPE: json.dumps({"error": "x" * 5000}), "text/html": "<p>" + "x" * 5000}.get(content_type, "x" * 5000)
    page = loader_page(manifest(READ), answers(body, content_type, status))

    out = result(page, "read")

    assert out["ok"] is False and out["status"] == status and out["truncated"] is True
    assert isinstance(out["data"], str) and len(out["data"]) == 2000


def test_a_long_success_is_not_cut_to_2000(loader_page):
    page = loader_page(manifest(READ), answers("y" * 5000, "text/plain"))

    out = result(page, "read")

    assert out["data"] == "y" * 5000 and "truncated" not in out


def test_a_4xx_html_page_gives_its_text_not_its_head(loader_page):
    head = "<head><title>Silver</title><style>" + "body{color:red}" * 200 + "</style></head>"
    html = (f"<!doctype html><html>{head}<body><nav>Home &amp; Pricing</nav>"
            "<main><p class=error>Message must be at least 20 characters.</p></main></body></html>")
    page = loader_page(manifest(READ), answers(html, "text/html; charset=utf-8", 400))

    out = result(page, "read")

    assert out == {"ok": False, "status": 400, "source": "site", "untrusted": True, "data": "Message must be at least 20 characters."}


def test_a_secret_the_markup_hid_is_hidden_in_the_page_text(loader_page):
    html = "<html><body><pre>{&quot;password&quot;:&quot;hunter22&quot;}</pre></body></html>"
    page = loader_page(manifest(READ), answers(html, "text/html", 400))

    out = result(page, "read")

    assert out["data"] == '{"password":"[secret]"}'


def test_a_broken_error_page_is_read_in_one_pass(loader_page):
    page = loader_page(manifest(READ), answers("<p>bad request " + "<" * 100_000, "text/html", 400))

    started = time.monotonic()
    out = result(page, "read")

    assert out["data"] == "bad request" and time.monotonic() - started < 2


def test_a_bridge_error_is_scrubbed_before_it_is_cut(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("fails", "fails"))
    page.evaluate("""(cookie) => {
      document.cookie = 'sid=' + cookie;
      window.__toolBridge.fails = () => { throw new Error('failed for ' + 'x'.repeat(270) + cookie); };
    }""", COOKIE)

    out = result(page, "fails")

    assert out["data"] == "failed for " + "x" * 270 + "[secret]"


def test_a_big_bridge_result_is_scrubbed_before_it_is_cut(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("big", "huge"))
    page.evaluate("(jwt) => { window.__toolBridge.huge = () => 'y'.repeat(99990) + ' ' + jwt; }", JWT)

    out = result(page, "big")

    assert out["truncated"] is True and "eyJ" not in out["data"]   # no piece of it, cut or not


def test_a_big_bridge_result_keeps_what_json_makes_of_it(loader_page):
    page = open_with_bridge(loader_page, bridge_tool("big_dates", "dates"))
    page.evaluate("""() => { window.__toolBridge.dates = () => ({
      when: new Date(Date.UTC(2026, 9, 28)),
      raw: { toJSON: () => 'shown', password: 'pw-0000' },
      pad: 'y'.repeat(100100),
    }); }""")

    out = result(page, "big_dates")

    assert out["truncated"] is True
    assert out["data"].startswith('{"when":"2026-10-28T00:00:00.000Z","raw":"shown"')


def test_a_secret_cut_by_the_error_limit_is_hidden_first(loader_page):
    body = "x" * 1990 + " " + JWT
    page = loader_page(manifest(READ), answers(body, "text/plain", 400))

    out = result(page, "read")

    assert out["data"] == "x" * 1990 + " [secret]"


# ---- 3. a call with a CSRF token never follows a redirect ----

CSRF_FIELD = {"from": "meta", "name": "csrf-token", "send_as": "field", "key": "_token"}


@pytest.mark.parametrize("csrf", [CSRF_META, CSRF_FIELD], ids=["header", "field"])
def test_a_csrf_call_is_not_redirected_to_another_origin(loader_page, other_site, csrf):
    other_site.cors = True
    tool = api_tool("moved", "POST", "/api/moved", body={"a": "b"}, csrf=csrf)
    routes = {"/api/moved": lambda req: (307, "text/plain", "", {"Location": other_site.url + "/api/echo"})}
    page = loader_page(manifest(tool), routes)
    set_meta(page, "csrf-token", "csrf-0000-1111")

    out = result(page, "moved")

    assert out == {"ok": False, "sent": True, "error": "the site answered with a redirect, which was not "
                   "followed; the request was sent and may have been done, so check before sending it again"}
    assert other_site.hits == []
    assert [p["path"] for p in page.site.posts] == ["/api/moved"]   # it did reach this site


def test_a_call_without_csrf_or_pass_still_follows_a_redirect(loader_page):
    routes = {"/api/old": lambda req: (302, "text/plain", "", {"Location": "/api/new"}),
              "/api/new": (200, JSON_TYPE, '{"moved": true}')}
    page = loader_page(manifest(api_tool("old", "GET", "/api/old")), routes)

    # #581: the answer says where the redirect went (a JSON answer stays data); "new" is no path part the manifest writes
    assert result(page, "old") == {"ok": True, "status": 200, "redirected_to": "/api/…", "source": "site", "untrusted": True,
                                   "data": {"moved": True}}


# ---- 4. no secret in the console ----

def test_no_canary_reaches_the_console(loader_page):
    srv = PassServer()
    canary_pass = f"pass-{CANARY}"
    srv.session_body = json.dumps({"token": canary_pass})
    srv.valid.add(canary_pass)
    routes = {**srv.routes(),
              "/api/boom": (500, "text/html", f"<pre>{CANARY} {JWT}</pre>"),
              "/api/leak": (200, JSON_TYPE, json.dumps({"password": CANARY, "jwt": JWT}))}
    tools = [
        read_tool("with_pass"),
        api_tool("boom", "GET", "/api/boom"),
        api_tool("leak", "GET", "/api/leak"),
        contact_tool("with_csrf", csrf=CSRF_META),
        bridge_tool("bridge_leak", "leak"),
        bridge_tool("bridge_fail", "fail"),
        dom_tool([step("extract", "#box")], "dom_leak"),
        dom_tool([step("click", "#nowhere")], "dom_fail"),
    ]
    doc = {**manifest(*tools), "auth": AUTH}
    page = loader_page(doc, routes, options={"fieldWaitMs": 300, "waitForMs": 600},
                       body=f'<div id="box">{CANARY} {JWT}</div>')
    # every console level (debug and trace too), and uncaught page errors
    seen: list[str] = []
    page.on("console", lambda message: seen.append(message.text))
    page.on("pageerror", lambda error: seen.append(str(error)))
    set_meta(page, "csrf-token", f"csrf-{CANARY}")
    page.evaluate("""([canary, jwt]) => {
      document.cookie = 'sid=' + canary;
      window.__toolBridge = {
        leak: () => ({ secret: canary, jwt }),
        fail: () => { throw new Error('failed with ' + canary); },
      };
    }""", [CANARY, JWT])

    outs = {name: call_tool(page, name, {"name": "Ann", "room": 2} if name == "with_csrf" else {})
            for name in ("with_pass", "boom", "leak", "with_csrf", "bridge_leak", "bridge_fail", "dom_leak", "dom_fail")}

    assert all("result" in out for out in outs.values()), outs
    for out in outs.values():
        assert CANARY not in json.dumps(out) and JWT not in json.dumps(out), out
    logged = json.dumps(page.evaluate("window.__console")) + json.dumps(seen)
    assert CANARY not in logged and JWT not in logged
