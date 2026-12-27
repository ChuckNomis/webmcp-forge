"""Ticket #126 (risk 4 of the security plan): no tools inside another site's frame.

Short story. A visitor is logged in to the shop. Another site, `evil.example`, opens the shop in a
hidden iframe. If the shop's tools registered inside that frame, whatever can reach the frame could
make the visitor's agent buy something. So the loader looks at the pages above it: it registers its
tools in a frame only when every one of them is the site itself (an origin in the manifest's
`origins`) or an origin the manifest lists in `allow_in_frames_from`. Otherwise it registers nothing
and its mode is `framed`.

How the tests frame the shop: `loader_page(...)` opens the shop on top first (it makes the site and
the browser context), then the test goes to a page that holds `<iframe src=shop>`: the second site
(`other_site`, another port, so another origin) or a page of the shop itself. The iframe's loader is
the one under test.
"""
from __future__ import annotations

from urllib.parse import quote

import pytest
from test_loader import HIDE_TAB, api_tool, call_tool, console, dismiss, manifest

pytestmark = pytest.mark.browser

HELLO = api_tool("hello", "GET", "/api/hello")
BUY = api_tool("buy", "POST", "/api/buy", consequential=True)

# The loader is done when it published its object or logged an error
LOADER_DONE = "() => window.__webmcpForgeLoader !== undefined || window.__console.some((m) => m.level === 'error')"

# The shop's own page that frames the shop: an iframe of "/" (the page with the loader)
SELF_FRAMER = {"/framer": (200, "text/html", '<!doctype html><iframe src="/"></iframe>')}
# ... and one that frames that page, so the shop sits in a frame in a frame
SELF_FRAMER_TWICE = {**SELF_FRAMER, "/framer2": (200, "text/html", '<!doctype html><iframe src="/framer"></iframe>')}


def frame_in(other_site, shop_url: str, *, path: str = "/") -> None:
    """Make the second site's page hold the shop (at `path`) in an iframe, and keep it free of its own loader."""
    other_site.loader_tags = 0
    other_site.body = f'<iframe src="{shop_url}{path}"></iframe>'


def open_in_frame(page, framer_url: str, depth: int = 1):
    """Go to the page that holds the shop in a frame, `depth` frames down, and wait for the shop's loader."""
    page.goto(framer_url, wait_until="networkidle")
    frame = page
    for _ in range(depth):
        frame = frame.query_selector("iframe").content_frame()
    frame.wait_for_function(LOADER_DONE, timeout=10_000)
    return frame


def loader(frame) -> dict:
    return frame.evaluate("({mode: window.__webmcpForgeLoader.mode, tools: window.__webmcpForgeLoader.tools,"
                          " attribute: document.documentElement.dataset.webmcpForgeMode})")


def assert_registers(frame, *names: str) -> None:
    assert loader(frame) == {"mode": "native", "tools": list(names), "attribute": "native"}
    assert frame.evaluate("window.__registered") == list(names)


def assert_refused(frame) -> None:
    """Nothing registered, the mode says why, and the loader did not call the site."""
    assert loader(frame) == {"mode": "framed", "tools": [], "attribute": "framed"}
    assert frame.evaluate("window.__registered") == []
    assert frame.evaluate("window.__tools") == {}
    assert [f for f in frame.evaluate("window.__fetches") if "/api/" in f["url"]] == []
    assert [m for m in console(frame, "info") if "[webmcp-forge]" in m and "framed" in m] != []


def test_a_page_at_the_top_registers_its_tools(loader_page):
    page = loader_page(manifest(HELLO, BUY))

    assert_registers(page, "hello", "buy")


def test_a_shop_framed_by_another_site_registers_nothing(loader_page, other_site):
    page = loader_page(manifest(HELLO, BUY))
    frame_in(other_site, page.site.url)

    frame = open_in_frame(page, other_site.url)

    assert_refused(frame)
    # The message names the site that framed the shop and says how to allow it
    [message] = [m for m in console(frame, "info") if "framed" in m]
    assert other_site.url in message
    assert "allow_in_frames_from" in message


def test_the_refused_frame_has_a_harmless_unregister_all(loader_page, other_site):
    page = loader_page(manifest(HELLO))
    frame_in(other_site, page.site.url)

    frame = open_in_frame(page, other_site.url)

    assert frame.evaluate("typeof window.__webmcpForgeLoader.unregisterAll") == "function"
    assert frame.evaluate("window.__webmcpForgeLoader.unregisterAll()") is None   # harmless, like the unsupported mode
    assert frame.evaluate("Object.isFrozen(window.__webmcpForgeLoader)") is True


def test_a_shop_framed_by_itself_registers_its_tools(loader_page):
    page = loader_page(manifest(HELLO, BUY), SELF_FRAMER)

    frame = open_in_frame(page, page.site.url + "/framer")

    assert_registers(frame, "hello", "buy")


def test_a_shop_framed_by_its_own_other_origin_registers_its_tools(loader_page, other_site):
    # A second origin of the same site (a checkout host, say) that is listed in `origins`
    shop = manifest(HELLO)
    shop["origins"] = [other_site.url]
    page = loader_page(shop)
    frame_in(other_site, page.site.url)

    frame = open_in_frame(page, other_site.url)

    assert_registers(frame, "hello")


def test_a_shop_framed_by_a_listed_partner_registers_its_tools(loader_page, other_site):
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = [other_site.url]
    page = loader_page(shop)
    frame_in(other_site, page.site.url)

    frame = open_in_frame(page, other_site.url)

    assert_registers(frame, "hello")


def test_a_consequential_tool_in_a_listed_partners_frame_still_asks_first(loader_page, other_site):
    shop = manifest(HELLO, BUY)
    shop["allow_in_frames_from"] = [other_site.url]
    page = loader_page(shop, {"/api/buy": (200, "application/json", '{"bought": true}')})
    frame_in(other_site, page.site.url)
    answers = iter([False, True])   # the person says no, then yes
    asked = []

    def answer(dialog):
        asked.append(dialog.message)
        dialog.accept() if next(answers) else dismiss(dialog)

    page.on("dialog", answer)
    frame = open_in_frame(page, other_site.url)

    call_tool(frame, "buy", {})
    assert len(asked) == 1 and "buy" in asked[0]
    assert page.site.posts == []          # "no" sent nothing

    call_tool(frame, "buy", {})
    assert len(asked) == 2
    assert [p["path"] for p in page.site.posts] == ["/api/buy"]


def test_a_box_not_shown_in_a_partners_frame_says_the_frame_may_be_why(loader_page, other_site):
    # #33: in a frame the browser may never show the box, so "bring the tab to the front" alone would not help
    shop = manifest(HELLO, BUY)
    shop["allow_in_frames_from"] = [other_site.url]
    page = loader_page(shop, {"/api/buy": (200, "application/json", '{"bought": true}')})
    frame_in(other_site, page.site.url)
    frame = open_in_frame(page, other_site.url)
    frame.evaluate(HIDE_TAB)   # the loader shows no box

    out = call_tool(frame, "buy", {})["result"]

    assert out["ok"] is False and out["approval_unavailable"] is True, out
    assert "runs in a frame of another site" in out["error"] and "a tab of its own" in out["error"]
    assert "reload the page" in out["error"]
    assert page.site.posts == []


def test_a_box_not_shown_in_the_shops_own_frame_does_not_blame_the_frame(loader_page):
    # #33: a frame of the shop's own origin shows the box like the page above, so the frame is not the reason
    page = loader_page(manifest(HELLO, BUY), {**SELF_FRAMER, "/api/buy": (200, "application/json", '{"bought": true}')})
    frame = open_in_frame(page, page.site.url + "/framer")
    frame.evaluate(HIDE_TAB)

    out = call_tool(frame, "buy", {})["result"]

    assert out["approval_unavailable"] is True and "frame" not in out["error"], out


def test_a_list_of_other_partners_does_not_let_this_site_in(loader_page, other_site):
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = ["https://partner.example"]
    page = loader_page(shop)
    frame_in(other_site, page.site.url)

    assert_refused(open_in_frame(page, other_site.url))


def test_the_partner_must_match_the_whole_origin(loader_page, other_site):
    # The same host on another port, and `localhost` for 127.0.0.1: neither is the listed origin
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = [other_site.url.rsplit(":", 1)[0] + ":1", other_site.url.replace("127.0.0.1", "localhost")]
    page = loader_page(shop)
    frame_in(other_site, page.site.url)

    assert_refused(open_in_frame(page, other_site.url))


def test_every_page_above_the_frame_must_be_allowed(loader_page, other_site):
    # evil -> shop's own page -> shop: the nearest parent is the site, the top page is not
    page = loader_page(manifest(HELLO), SELF_FRAMER)
    frame_in(other_site, page.site.url, path="/framer")

    assert_refused(open_in_frame(page, other_site.url, depth=2))


def test_a_listed_partner_may_frame_the_shop_through_the_shops_own_page(loader_page, other_site):
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = [other_site.url]
    page = loader_page(shop, SELF_FRAMER)
    frame_in(other_site, page.site.url, path="/framer")

    frame = open_in_frame(page, other_site.url, depth=2)

    assert_registers(frame, "hello")


def test_the_shop_in_two_of_its_own_frames_registers_its_tools(loader_page):
    page = loader_page(manifest(HELLO), SELF_FRAMER_TWICE)

    frame = open_in_frame(page, page.site.url + "/framer2", depth=2)

    assert_registers(frame, "hello")


def test_a_page_with_no_origin_is_never_allowed_even_if_the_list_says_null(loader_page, other_site):
    # evil -> a data: page -> shop. A data: page has no origin; the browser calls it "null", and every such
    # page is "null": it names nobody, so a list cannot let it in (the top page is listed and is not enough)
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = ["null", other_site.url]
    page = loader_page(shop, validate=False)   # the schema refuses "null"; the loader must still not trust it
    inner = quote(f'<iframe src="{page.site.url}/"></iframe>', safe="")
    other_site.loader_tags = 0
    other_site.body = f'<iframe src="data:text/html,{inner}"></iframe>'

    frame = open_in_frame(page, other_site.url, depth=2)

    assert_refused(frame)
    assert frame.evaluate("Array.from(location.ancestorOrigins)") == ["null", other_site.url]
    [message] = [m for m in console(frame, "info") if "framed" in m]
    assert "no origin" in message and "allow_in_frames_from" not in message   # listing cannot help, so it is not suggested


def test_a_browser_that_does_not_say_who_frames_the_page_gets_no_tools(loader_page):
    # Firefox has no location.ancestorOrigins. Chromium does, and the property cannot be taken off,
    # so the test serves the loader with that one name replaced by `undefined`.
    page = loader_page(manifest(HELLO), SELF_FRAMER)
    seen = []

    def without_ancestor_origins(route):
        response = route.fetch()
        text = response.text()
        seen.append(text.count("location.ancestorOrigins"))
        route.fulfill(response=response, body=text.replace("location.ancestorOrigins", "undefined"))

    page.context.route("**/loader/webmcp-forge-loader.js", without_ancestor_origins)

    # Even the shop framed by itself gets nothing: with no list there is no way to tell it from evil.example
    frame = open_in_frame(page, page.site.url + "/framer")

    assert seen and seen[0] >= 1, "the loader no longer reads location.ancestorOrigins: update this test"
    assert_refused(frame)
    [message] = [m for m in console(frame, "info") if "framed" in m]
    assert "does not say" in message
    assert "allow_in_frames_from" not in message   # no list can help in a browser that does not say


def test_a_top_level_page_does_not_need_ancestor_origins(loader_page):
    page = loader_page(manifest(HELLO))

    def without_ancestor_origins(route):
        response = route.fetch()
        route.fulfill(response=response, body=response.text().replace("location.ancestorOrigins", "undefined"))

    page.context.route("**/loader/webmcp-forge-loader.js", without_ancestor_origins)

    page.reload(wait_until="networkidle")
    page.wait_for_function(LOADER_DONE, timeout=10_000)

    assert_registers(page, "hello")


def test_a_list_that_is_not_a_list_lets_nobody_in(loader_page, other_site):
    # The schema refuses this manifest, so a person cannot publish it; the loader still must not choke on it
    # (an error here would leave no `framed` mode behind) and must refuse the frame
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = other_site.url
    page = loader_page(shop, validate=False)
    frame_in(other_site, page.site.url)

    assert_refused(open_in_frame(page, other_site.url))


def test_a_list_with_other_things_in_it_only_counts_its_strings(loader_page, other_site):
    shop = manifest(HELLO)
    shop["allow_in_frames_from"] = [None, 5, {"url": other_site.url}, ["x"]]
    page = loader_page(shop, validate=False)
    frame_in(other_site, page.site.url)

    assert_refused(open_in_frame(page, other_site.url))
