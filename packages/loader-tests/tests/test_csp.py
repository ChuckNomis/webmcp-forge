"""Ticket #66: the loader on a page with a strict Content-Security-Policy (CSP).

Short story. A bank puts `Content-Security-Policy: default-src 'none'; script-src 'self'; connect-src 'self'`
on its pages: only its own scripts may run and the page may only talk to its own server. Would our loader
still work there? Nobody had tested it. Now: yes, as long as the policy lets the loader's own files and the
API servers the manifest names through. When a policy blocks something the loader needs, nothing leaks:
the request is never sent and the agent gets an error.

What the tests use: a strict policy with Trusted Types required (`require-trusted-types-for 'script'`), no
`unsafe-inline`, no `unsafe-eval`. The loader writes no HTML, builds no code from text and adds no
script or style, so it needs nothing of that. What it does need, and the site owner has to allow:

    script-src    the origin the loader file comes from (the page itself, or the CDN)
    connect-src   that origin again (the loader fetches its manifest from it) and every API origin
                  in the manifest's `endpoint_allowlist` that a tool calls
    form-action   where a form tool's form posts to, or a submit button a DOM tool clicks (the same
                  permission the site's own visitors need)

The page markup here has no inline scripts and no `style` attributes, because the policy would block them.
"""
from __future__ import annotations

import time

import pytest
from test_dom import dom_tool, step
from test_form import form_tool
from test_loader import api_tool, call_tool, console, manifest, refused

pytestmark = pytest.mark.browser

STRICT = ("default-src 'none'; script-src 'self'; connect-src 'self'; form-action 'self'; "
          "require-trusted-types-for 'script'; trusted-types 'none'")
POLICY = "Content-Security-Policy"
HELLO = api_tool("hello", "GET", "/api/hello")
ROUTES = {"/api/hello": (200, "application/json", '{"hi": 1}')}
FAST = {"fieldWaitMs": 300, "waitForMs": 600, "modelContextWaitMs": 100}


def wait_until(check, seconds: float = 3.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def reload_and_watch(page) -> list[str]:
    """Reload the page (so the browser's own messages about the policy are caught from the start) and
    return the list they are collected in. The browser reports a blocked request there, not to the page."""
    seen: list[str] = []
    page.on("console", lambda m: seen.append(m.text)
            if "Content Security Policy" in m.text or "Trusted" in m.text else None)   # a Trusted Types breach does not say "Content Security Policy"
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => window.__webmcpForgeLoader !== undefined || window.__console.some((m) => m.level === 'error')",
                           timeout=10_000)
    page.wait_for_timeout(200)              # the browser's message can land a moment after the loader's own
    return seen


def open_under_policy(loader_page, m, policy: str = STRICT, **kwargs):
    kwargs.setdefault("options", FAST)
    return loader_page(m, kwargs.pop("routes", ROUTES), page_headers={POLICY: policy}, **kwargs)


# ---- the loader on its own origin, under a strict policy ----

def test_the_strict_policy_is_really_applied(loader_page):
    """Without this, the tests below would also pass on a page with no policy at all."""
    page = open_under_policy(loader_page, manifest(HELLO))

    # Trusted Types: a plain string is not accepted as HTML. (Not `eval`: Playwright's own evaluate is exempt from `unsafe-eval`.)
    assert page.evaluate("() => { try { document.body.innerHTML = 'x'; return 'allowed'; } catch (e) { return e.name; } }") == "TypeError"


def test_an_api_tool_works_under_a_strict_policy(loader_page):
    page = open_under_policy(loader_page, manifest(HELLO))
    blocked = reload_and_watch(page)

    out = call_tool(page, "hello", {})

    assert page.evaluate("window.__registered") == ["hello"]
    assert out["result"] == {"ok": True, "status": 200, "source": "site", "untrusted": True, "data": {"hi": 1}}
    assert blocked == [] and console(page, "error") == []


def test_a_dom_tool_works_under_a_strict_policy(loader_page):
    tool = dom_tool([step("fill", "#who", "{{who}}"), step("extract", "#greeting")], name="greet")
    page = open_under_policy(loader_page, manifest(tool),
                             body='<input id="who" type="text"><p id="greeting">Hello</p>')
    blocked = reload_and_watch(page)

    out = call_tool(page, "greet", {"who": "Ann"})

    assert out["result"] == {"ok": True, "steps": 2, "source": "site", "untrusted": True,
                            "data": [{"selector": "#greeting", "texts": ["Hello"]}]}
    assert page.evaluate("document.getElementById('who').value") == "Ann"
    assert blocked == [] and console(page, "error") == []


def test_a_form_tool_works_under_a_strict_policy(loader_page):
    tool = form_tool(fields={"name": "#name"})
    form = '<form id="contact" method="post" action="/api/echo"><input id="name" name="name"><button>Send</button></form>'
    page = open_under_policy(loader_page, manifest(tool), body=form)
    blocked = reload_and_watch(page)

    out = call_tool(page, "send_message", {"name": "Ann"})

    assert out["result"] == {"ok": True, "submitted": True, "filled": ["name"]}
    assert wait_until(lambda: len(page.site.posts) == 1)
    assert "name=Ann" in page.site.posts[0]["body"]
    assert blocked == []


# ---- an API origin on another server ----

def away_tool(other_site):
    other_site.cors = True                  # the other server lets pages from other origins read its answers
    tool = api_tool("away", "GET", other_site.url + "/api/echo")
    return {**manifest(tool), "endpoint_allowlist": [other_site.url]}


def test_an_api_origin_the_policy_allows_is_called(loader_page, other_site):
    policy = STRICT.replace("connect-src 'self'", f"connect-src 'self' {other_site.url}")
    page = open_under_policy(loader_page, away_tool(other_site), policy)
    blocked = reload_and_watch(page)

    out = call_tool(page, "away", {})

    assert out["result"]["ok"] is True and out["result"]["data"]["method"] == "GET"
    assert [path for _, path in other_site.hits] == ["/api/echo"]
    assert blocked == []


def test_an_api_origin_the_policy_blocks_gets_nothing_and_the_agent_gets_an_error(loader_page, other_site):
    page = open_under_policy(loader_page, away_tool(other_site))      # connect-src 'self' only
    blocked = reload_and_watch(page)

    out = call_tool(page, "away", {})

    assert page.evaluate("window.__registered") == ["away"]
    assert refused(out).startswith("the request did not reach the site"), out   # an answer, not a throw (#579)
    assert other_site.hits == []
    assert wait_until(lambda: any("connect-src" in line for line in blocked)), blocked


# ---- the loader and its manifest on a CDN ----

def cdn_page(loader_page, other_site, policy: str):
    """The page loads the loader from `other_site` (a stand-in CDN), as a customer's page does."""
    other_site.cors = True
    tag = f'<script src="{other_site.url}/loader/webmcp-forge-loader.js" data-site-id="loader-test-site"></script>'
    page = loader_page(manifest(HELLO), ROUTES, loader_tags=0, body=tag, options=FAST,
                       page_headers={POLICY: policy.replace("CDN", other_site.url)})
    # The CDN's manifest must list the page's origin, which is known only now: publish it, then reload
    other_site.manifest.clear()
    other_site.manifest.update(manifest(HELLO))
    other_site.manifest["origins"] = [page.site.url]
    return page


def test_a_loader_and_manifest_from_a_cdn_need_script_src_and_connect_src(loader_page, other_site):
    page = cdn_page(loader_page, other_site, "default-src 'none'; script-src 'self' CDN; connect-src 'self' CDN")
    blocked = reload_and_watch(page)

    out = call_tool(page, "hello", {})

    assert out["result"] == {"ok": True, "status": 200, "source": "site", "untrusted": True, "data": {"hi": 1}}
    assert blocked == [] and console(page, "error") == []


def test_a_policy_that_allows_the_cdn_script_but_not_its_manifest_stops_the_loader_cleanly(loader_page, other_site):
    page = cdn_page(loader_page, other_site, "default-src 'none'; script-src 'self' CDN; connect-src 'self'")
    blocked = reload_and_watch(page)

    assert page.evaluate("window.__registered") == []
    assert len(console(page, "error")) == 1 and console(page, "error")[0].startswith("[webmcp-forge]")
    assert page.evaluate("window.__webmcpForgeLoader") is None
    assert any("connect-src" in line for line in blocked), blocked
