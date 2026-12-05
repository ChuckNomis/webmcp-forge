"""The small first file `loader/webmcp-forge.js` (#570): the full loader only in a browser with WebMCP.

Short story. Almost no visitor's browser has WebMCP yet, so for almost every visitor the full loader (about 60 KB
gzipped) only wrote one line and stopped. The small first file looks for WebMCP the way the full loader does. When
there is none, it writes the same line and the full loader is never downloaded. When there is one, it adds the full
loader's tag: with the hash that `webmcp-forge-publish upload-loader` writes into it, the page's nonce, and the site id.

Each test serves the small file at /loader/webmcp-forge.js and puts its tag in the page (no full loader tag). The harness
serves the full loader at /loader/webmcp-forge-loader.js, and `page.site.hits` shows whether it was asked for.
"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import pytest
from test_loader import api_tool, call_tool, console, manifest

pytestmark = pytest.mark.browser

SITE_ID = "loader-test-site"
LOADER_DIR = Path(__file__).resolve().parents[3] / "loader"
STUB = (LOADER_DIR / "webmcp-forge.js").read_text("utf-8")
HELLO = api_tool("hello", "GET", "/api/hello")
ROUTES = {"/api/hello": (200, "application/json", '{"hi": 1}')}
FAST = {"modelContextWaitMs": 100}
POLICY = "Content-Security-Policy"


def sri(data: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def with_hash(value: str) -> str:
    """The small file as `upload-loader` writes it, with this hash for the full loader."""
    assert STUB.count('const LOADER_INTEGRITY = "";') == 1
    return STUB.replace('const LOADER_INTEGRITY = "";', f'const LOADER_INTEGRITY = "{value}";')


def open_stub(loader_page, *, stub: str = STUB, tags: int = 1, nonce: str | None = None, after: str = "",
              doc: dict | None = None, **kwargs):
    nonce_attr = f' nonce="{nonce}"' if nonce else ""
    tag = f'<script src="/loader/webmcp-forge.js"{nonce_attr} data-site-id="{SITE_ID}"></script>'
    routes = {**ROUTES, "/loader/webmcp-forge.js": (200, "text/javascript; charset=utf-8", stub)}
    return loader_page(doc or manifest(HELLO), routes, loader_tags=0, body=tag * tags + after, **kwargs)


def loader_requests(page) -> int:
    return sum(1 for _, path in page.site.hits if path == "/loader/webmcp-forge-loader.js")


def test_without_webmcp_the_full_loader_is_never_downloaded(loader_page):
    page = open_stub(loader_page, native=False, options=FAST)
    page.wait_for_timeout(300)

    assert loader_requests(page) == 0
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "unsupported"
    assert page.evaluate("document.documentElement.dataset.webmcpForgeMode") == "unsupported"
    assert any("no WebMCP" in line and "The full loader was not downloaded" in line for line in console(page, "info"))


def test_with_webmcp_it_adds_the_full_loader_and_the_tools_work(loader_page):
    page = open_stub(loader_page)

    assert loader_requests(page) == 1
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert call_tool(page, "hello", {})["result"]["ok"] is True


# WebMCP that comes 300 ms after the page's load event: the small file's wait after the load event finds it
LATE = ("const mc = document.modelContext; delete document.modelContext;"
        "window.addEventListener('load', () => setTimeout(() => "
        "Object.defineProperty(document, 'modelContext', {configurable: true, value: mc}), 300));")


def test_a_webmcp_that_comes_late_still_gets_the_full_loader(loader_page):
    page = open_stub(loader_page, init_script=LATE)

    assert loader_requests(page) == 1
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"


@pytest.mark.parametrize("right", [True, False], ids=["right hash", "wrong hash"])
def test_the_hash_written_in_by_upload_loader_is_checked(loader_page, right):
    full = (LOADER_DIR / "webmcp-forge-loader.js").read_bytes()
    page = open_stub(loader_page, stub=with_hash(sri(full if right else full + b"// changed")))

    if right:
        assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
        assert page.evaluate("document.querySelector('script[src$=\"webmcp-forge-loader.js\"]').integrity") == sri(full)
    else:
        assert page.evaluate("window.__webmcpForgeLoader === undefined && window.__webmcpForgeLoaderLoaded === undefined")
        assert any("could not be loaded" in line for line in console(page, "error"))


@pytest.mark.parametrize("policy", ["script-src 'nonce-abc123'", "script-src 'nonce-abc123' 'strict-dynamic'"],
                         ids=["nonce", "nonce and strict-dynamic"])
def test_a_policy_with_a_nonce_lets_the_full_loader_in(loader_page, policy):
    page = open_stub(loader_page, nonce="abc123", page_headers={POLICY: policy})

    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert call_tool(page, "hello", {})["result"]["ok"] is True


def test_a_site_that_requires_trusted_types_gets_a_clear_line_and_no_full_loader(loader_page):
    page = open_stub(loader_page, page_headers={POLICY: "require-trusted-types-for 'script'; trusted-types 'none'"})

    assert loader_requests(page) == 0
    assert any("requires Trusted Types" in line and "full loader's tag" in line for line in console(page, "error"))


@pytest.mark.parametrize("storage", ["works", "blocked"])
def test_the_preview_flag_is_kept_when_the_router_tidies_the_address(loader_page, storage):
    """The site's own script takes ?webmcp-forge=preview out of the address right after the small file ran, long before
    the full loader starts (after the load event): the flag the small file put on the full loader's tag still gives
    the tab the tools, also when the browser blocks storage."""
    tidy = '<script>history.replaceState(null, "", "/");</script>'
    block = ("Object.defineProperty(window, 'sessionStorage', {get() { throw new DOMException('blocked', 'SecurityError'); }});"
             if storage == "blocked" else None)
    page = open_stub(loader_page, doc={**manifest(HELLO), "preview": True}, path="/?webmcp-forge=preview", after=tidy,
                     init_script=block)

    assert page.evaluate("location.search") == ""
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert call_tool(page, "hello", {})["result"]["ok"] is True


def test_two_tags_add_the_full_loader_once(loader_page):
    page = open_stub(loader_page, tags=2)

    # one tag for the full loader (the browser may answer a second request from its cache, so count the tags)
    assert page.evaluate("document.querySelectorAll('script[src$=\"/loader/webmcp-forge-loader.js\"]').length") == 1
    assert loader_requests(page) == 1
    assert any("already loaded, ignoring this copy" in line for line in console(page, "warn"))


def test_a_deleted_guard_does_not_let_a_second_copy_run(loader_page):
    """The guard cannot be deleted or overwritten by a page script, like the full loader's own (#128)."""
    reset = "<script>try { delete window.__webmcpForgeStub; } catch {} try { window.__webmcpForgeStub = false; } catch {}</script>"
    page = open_stub(loader_page, after=reset + f'<script src="/loader/webmcp-forge.js" data-site-id="{SITE_ID}"></script>')

    assert page.evaluate("document.querySelectorAll('script[src$=\"/loader/webmcp-forge-loader.js\"]').length") == 1
    assert page.evaluate("window.__webmcpForgeStub") is True


@pytest.mark.parametrize("native", [True, False], ids=["webmcp", "no webmcp"])
def test_a_full_loader_tag_on_the_page_too_is_left_alone(loader_page, native):
    """The full loader's own tag (in the head) runs first: the small file adds no second one, and never writes over
    the full loader's mode."""
    routes = {**ROUTES, "/loader/webmcp-forge.js": (200, "text/javascript; charset=utf-8", STUB)}
    stub_tag = f'<script src="/loader/webmcp-forge.js" data-site-id="{SITE_ID}"></script>'
    page = loader_page(manifest(HELLO), routes, loader_tags=1, body=stub_tag, native=native, options=FAST)
    page.wait_for_timeout(1200)

    assert page.evaluate("document.querySelectorAll('script[src$=\"/loader/webmcp-forge-loader.js\"]').length") == 1
    assert page.evaluate("window.__webmcpForgeLoader.mode") == ("native" if native else "unsupported")
    assert any("already loaded, ignoring this copy" in line for line in console(page, "warn"))


@pytest.mark.parametrize("webmcp", ["late", "none"])
def test_a_full_loader_tag_after_the_small_file_wins_while_the_small_file_waits(loader_page, webmcp):
    """The small file's tag comes first and waits for WebMCP; the full loader's own tag runs during that wait. After
    the wait the small file sees the running full loader: it adds no second one and never writes over its mode."""
    routes = {**ROUTES, "/loader/webmcp-forge.js": (200, "text/javascript; charset=utf-8", STUB)}
    tags = (f'<script src="/loader/webmcp-forge.js" data-site-id="{SITE_ID}"></script>'
            f'<script src="/loader/webmcp-forge-loader.js" data-site-id="{SITE_ID}"></script>')
    page = loader_page(manifest(HELLO), routes, loader_tags=0, body=tags, native=webmcp == "late",
                       init_script=LATE if webmcp == "late" else None, options=FAST if webmcp == "none" else None)
    page.wait_for_timeout(1500)

    assert page.evaluate("document.querySelectorAll('script[src$=\"/loader/webmcp-forge-loader.js\"]').length") == 1
    assert page.evaluate("window.__webmcpForgeLoader.mode") == ("native" if webmcp == "late" else "unsupported")
    assert not any("The full loader was not downloaded" in line for line in console(page, "info"))   # the full one spoke


def test_a_page_script_that_changes_the_tag_after_it_ran_cannot_move_the_full_loader(loader_page):
    """The address of the full loader is read when the small file runs. A script that changes the small file's src
    during the wait for WebMCP (to another server, maybe with the same full loader) changes nothing."""
    move = ("<script>document.querySelector('script[src=\"/loader/webmcp-forge.js\"]').src = "
            "'http://127.0.0.1:9/loader/webmcp-forge.js';</script>")
    page = open_stub(loader_page, init_script=LATE, after=move)

    assert loader_requests(page) == 1
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "native"
    assert page.evaluate("document.querySelector('script[src*=\"webmcp-forge-loader.js\"]').src").startswith(page.site.url)
