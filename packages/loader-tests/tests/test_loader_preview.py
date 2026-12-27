"""Preview mode (#319): a manifest with "preview": true gives its tools only to the visitors who asked for them.

Short story. A pilot site adds the tag. With `webmcp-forge-publish publish --preview`, the manifest says `"preview": true`, and
a visitor gets no tools at all (one info line in the console says why). The owner, or we, open any page of the site once
with `?webmcp-forge=preview`: that tab gets the tools, on every page, until it is closed. A browser with the cookie
`webmcp_forge_preview=1` gets them too. Publishing again without `--preview` gives them to everyone.
"""
from __future__ import annotations

import pytest
from test_loader import SEARCH_ROOMS, console, manifest

pytestmark = pytest.mark.browser

PREVIEW = {**manifest(SEARCH_ROOMS), "preview": True}
INFO = ("preview mode: the tools of loader-test-site are shown only to visitors who opened a page of the site with "
        "?webmcp-forge=preview (or have the cookie webmcp_forge_preview=1)")


def wait_loader(page) -> None:
    page.wait_for_function("() => window.__webmcpForgeLoader !== undefined || window.__console.some((m) => m.level === 'error')",
                           timeout=10_000)


def test_a_preview_manifest_gives_a_visitor_no_tools_and_says_why_once(loader_page):
    page = loader_page(PREVIEW)

    assert page.evaluate("window.__registered") == []
    assert page.evaluate("window.__webmcpForgeLoader.mode") == "preview"
    assert page.evaluate("window.__webmcpForgeLoader.tools") == []
    assert page.evaluate("document.documentElement.dataset.webmcpForgeMode") == "preview"
    assert [line for line in console(page, "info") if "preview" in line] == [f"[webmcp-forge] {INFO}"]
    assert console(page, "error") == [] and console(page, "warn") == []


def test_a_page_opened_with_the_preview_flag_gets_the_tools_and_the_tab_keeps_them(loader_page):
    page = loader_page(PREVIEW, path="/?webmcp-forge=preview")
    assert page.evaluate("window.__registered") == ["search_rooms"]

    page.goto(page.site.url + "/", wait_until="networkidle")      # another page of the tab, without the flag
    wait_loader(page)

    assert page.evaluate("window.__registered") == ["search_rooms"]
    assert page.evaluate("window.__webmcpForgeLoader.mode") != "preview"


def test_another_flag_value_is_not_preview(loader_page):
    page = loader_page(PREVIEW, path="/?webmcp-forge=yes")

    assert page.evaluate("window.__registered") == []


def test_the_preview_cookie_gives_the_tools(loader_page):
    page = loader_page(PREVIEW)
    page.context.add_cookies([{"name": "webmcp_forge_preview", "value": "1", "url": page.site.url}])

    page.reload(wait_until="networkidle")
    wait_loader(page)

    assert page.evaluate("window.__registered") == ["search_rooms"]


def test_a_manifest_that_is_not_in_preview_is_for_everyone(loader_page):
    for doc in (manifest(SEARCH_ROOMS), {**manifest(SEARCH_ROOMS), "preview": False}):
        page = loader_page(doc)
        assert page.evaluate("window.__registered") == ["search_rooms"]


def test_the_flag_counts_even_when_the_browser_blocks_storage(loader_page):
    """Review of #319: "block site data" or a private mode makes sessionStorage throw; the flag in the address still counts."""
    blocked = ('<script>Object.defineProperty(window, "sessionStorage", '
               '{ get() { throw new DOMException("blocked", "SecurityError"); } });</script>')
    page = loader_page(PREVIEW, path="/?webmcp-forge=preview", body=blocked)

    assert page.evaluate("window.__registered") == ["search_rooms"]


def test_the_flag_counts_when_the_page_tidies_its_address_while_it_starts(loader_page):
    """Review of #319: a single-page app may drop unknown query parameters before the manifest has arrived."""
    page = loader_page(PREVIEW, path="/?webmcp-forge=preview", body='<script>history.replaceState({}, "", "/")</script>')

    assert page.url == page.site.url + "/"
    assert page.evaluate("window.__registered") == ["search_rooms"]
