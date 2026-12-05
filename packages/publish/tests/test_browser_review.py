"""Open the review page from disk in a real Chromium: its script runs under its own CSP, and the filters work.

The page is a file (no server), so this is how a reviewer uses it. A wrong CSP hash would block the
script and show as a console error, and the filters would do nothing.
"""
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.cli import main

pytestmark = pytest.mark.browser


@pytest.fixture
def page(tmp_path, publish_browser):
    site = tmp_path / "out" / "site"
    site.mkdir(parents=True)
    for name, target in (("scan-result.restful-booker.json", "scan-result.json"), ("site-map.restful-booker.json", "site-map.json")):
        (site / target).write_text((EXAMPLES_DIR / name).read_text("utf-8"), "utf-8")
    out = tmp_path / "review.html"
    assert main(["review", str(tmp_path / "out"), "--out", str(out)]) == 0

    context = publish_browser.new_context()
    tab = context.new_page()
    tab.console = []
    tab.on("console", lambda m: tab.console.append(f"{m.type}: {m.text}"))
    tab.on("pageerror", lambda err: tab.console.append(f"pageerror: {err}"))
    tab.goto(out.resolve().as_uri())
    yield tab
    context.close()


def visible(tab) -> list[str]:
    return [h.text_content() for h in tab.locator("article.tool:not([hidden]) h4").all()]


def test_the_page_script_runs_without_errors(page):
    assert page.locator("#shown").text_content() == "5 of 5 tools shown"
    assert [m for m in page.console if m.startswith(("error", "pageerror"))] == []


def test_needs_a_decision_shows_only_the_tools_to_look_at(page):
    page.get_by_role("button", name="Must check").click()

    assert visible(page) == ["create_booking", "send_contact_message"]
    assert page.get_by_role("button", name="Must check").get_attribute("aria-pressed") == "true"


def test_search_narrows_the_tools(page):
    page.fill("#q", "room")

    assert visible(page) == ["search_rooms", "get_room", "get_room_unavailable_dates", "create_booking"]
    page.fill("#q", "contact message")
    assert visible(page) == ["send_contact_message"]


def test_a_filter_with_no_match_says_so(page):
    page.get_by_role("button", name="Problems").click()

    assert visible(page) == []
    assert page.locator(".none-shown").is_visible()


def test_a_link_to_a_hidden_tool_clears_the_filter(page):
    page.get_by_role("button", name="Problems").click()
    page.locator("section.decisions a", has_text="create_booking").click()

    assert page.locator("article.tool", has_text="create_booking").first.is_visible()
    assert page.locator("#shown").text_content() == "5 of 5 tools shown"


GEOMETRY = """() => {
  const rect = (sel) => document.querySelector(sel).getBoundingClientRect();
  const side = document.querySelector("aside.side"), pane = document.querySelector("main.pane");
  return {sideTop: rect("aside.side").top, sideLeft: rect("aside.side").left, sideScroll: side.scrollTop,
          paneScroll: pane.scrollTop, paneTop: rect("main.pane").top, paneLeft: rect("main.pane").left,
          pageScroll: document.scrollingElement.scrollTop, toolbar: rect(".toolbar").height,
          sideOverflow: getComputedStyle(side).overflowY, paneOverflow: getComputedStyle(pane).overflowY};
}"""


def test_clicking_a_decision_scrolls_only_the_cards_and_leaves_the_list_alone(page):
    page.set_viewport_size({"width": 1280, "height": 500})
    page.emulate_media(reduced_motion="reduce")
    before = page.evaluate(GEOMETRY)
    assert before["sideLeft"] < before["paneLeft"]                      # list on the left, cards on the right
    assert before["sideOverflow"] == before["paneOverflow"] == "auto"   # each has its own scroll
    assert before["paneScroll"] == 0

    page.locator("aside.side section.decisions a", has_text="send_contact_message").click()

    after = page.evaluate(GEOMETRY)
    card_top = page.evaluate("document.getElementById('d1-t5').getBoundingClientRect().top")
    assert after["paneScroll"] > 0                                      # the cards moved
    assert abs(card_top - (after["paneTop"] + after["toolbar"])) < 40   # and the clicked card is at the top
    assert after["sideScroll"] == before["sideScroll"] and after["sideTop"] == before["sideTop"]   # the list did not move
    assert after["pageScroll"] == 0                                     # nor did the page
    assert page.locator("aside.side a.active", has_text="send_contact_message").count() == 1


def test_a_link_in_the_overview_scrolls_the_cards_too(page):
    page.set_viewport_size({"width": 1280, "height": 500})
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("document.querySelector('main.pane').scrollTop = 0")

    page.locator(".overview a").first.click()

    assert page.evaluate(GEOMETRY)["pageScroll"] == 0


def test_the_by_page_tab_lists_tools_per_page_and_a_click_scrolls_the_cards(tmp_path, publish_browser):
    import json as _json
    draft = _json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
    draft["manifest"]["tools"][4]["available_on"] = ["/contact"]            # send_contact_message
    site = tmp_path / "out" / "site"
    site.mkdir(parents=True)
    (site / "scan-result.json").write_text(_json.dumps(draft), "utf-8")
    (site / "site-map.json").write_text((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"), "utf-8")
    assert main(["review", str(tmp_path / "out"), "--out", str(tmp_path / "r.html")]) == 0
    context = publish_browser.new_context(viewport={"width": 1280, "height": 500}, reduced_motion="reduce")
    tab = context.new_page()
    tab.goto((tmp_path / "r.html").as_uri())

    assert tab.locator("section.by-page").is_hidden()
    tab.get_by_role("tab", name="By page").click()
    assert tab.locator("section.by-page").is_visible() and tab.locator("section.decisions").first.is_hidden()
    assert tab.get_by_role("tab", name="By page").get_attribute("aria-selected") == "true"
    tab.locator("section.by-page a", has_text="send_contact_message").first.click()

    geometry = tab.evaluate(GEOMETRY)
    assert geometry["paneScroll"] > 0 and geometry["pageScroll"] == 0
    context.close()


def test_ticks_are_counted_marked_on_the_card_and_kept_after_a_reload(page):
    page.locator("aside.side input[type=checkbox]").first.check()

    assert "1 of 2 checked" in page.locator(".progress").first.text_content()
    assert page.locator("article.tool.checked").count() == 1

    page.reload()

    assert page.locator("aside.side input[type=checkbox]").first.is_checked()
    assert "1 of 2 checked" in page.locator(".progress").first.text_content()
    assert page.locator("article.tool.checked h4").text_content() == "create_booking"


def test_ticking_does_not_scroll_anything(page):
    page.set_viewport_size({"width": 1280, "height": 500})
    before = page.evaluate(GEOMETRY)

    page.locator("aside.side input[type=checkbox]").first.check()

    after = page.evaluate(GEOMETRY)
    assert after["paneScroll"] == before["paneScroll"] and after["sideScroll"] == before["sideScroll"]
