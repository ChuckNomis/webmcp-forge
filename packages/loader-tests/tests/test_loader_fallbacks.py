"""#497: fallback selectors. When a selector of a read tool finds nothing on the page, the loader tries the
other selectors the manifest gives for it (`action.fallback_selectors`), in order, with the same checks, and the
result names each one it used (`fallbacks_used`). Never on a tool that needs approval, and never when the
selector finds two or more elements (the page is ambiguous then, not changed)."""
from __future__ import annotations

import pytest
from test_dom import FLOW, clicks, dom_tool, open_dom, preflight, run, step, value
from test_form import HANDLED, form_tool, open_form, submits, wait_until
from test_loader import call_tool, manifest

pytestmark = pytest.mark.browser

# The site renamed #checkin to #check-in and #search to #find: the scan's old selectors find nothing now
OLD = [step("fill", "#old-checkin", "{{checkin}}"), step("click", "#old-search"),
       step("wait_for", ".old-card"), step("extract", ".old-card")]
FALLBACKS = {"#old-checkin": ["#nothing", "#checkin"], "#old-search": ["#search"], ".old-card": [".room-card"]}


def _tool(steps=OLD, fallbacks=FALLBACKS, **kw):
    tool = dom_tool(steps, **kw)
    tool["action"]["fallback_selectors"] = fallbacks
    return tool


def test_a_selector_that_finds_nothing_runs_on_its_first_fallback_that_finds_something(loader_page):
    page = open_dom(loader_page, _tool())

    out = run(page, OLD, {"checkin": "2030-01-01"})

    assert out["ok"] is True and out["data"] == [{"selector": ".old-card", "texts": ["Room 1", "Room 2", "Room 3"]}]
    assert value(page, "#checkin") == "2030-01-01" and clicks(page) == ["search"]
    assert out["fallbacks_used"] == [{"selector": "#old-checkin", "fallback": "#checkin"},
                                     {"selector": "#old-search", "fallback": "#search"},
                                     {"selector": ".old-card", "fallback": ".room-card"}]


def test_a_selector_that_still_finds_its_element_never_uses_a_fallback(loader_page):
    page = open_dom(loader_page, _tool(FLOW[:1], {"#checkin": ["#checkout"]}))

    out = run(page, FLOW[:1], {"checkin": "2030-01-01"})

    assert out["ok"] is True and "fallbacks_used" not in out
    assert value(page, "#checkin") == "2030-01-01" and value(page, "#checkout") == ""


def test_a_selector_that_finds_two_elements_does_not_try_a_fallback(loader_page):
    steps = [step("click", "#app button:not([disabled])")]
    page = open_dom(loader_page, _tool(steps, {"#app button:not([disabled])": ["#search"]}))

    out = run(page, steps)

    assert out["ok"] is False and "matches" in out["error"] and clicks(page) == []


def test_a_tool_that_needs_approval_never_uses_a_fallback(loader_page):
    steps = [step("click", "#old-search")]
    page = open_dom(loader_page, _tool(steps, consequential=True))
    page.on("dialog", lambda dialog: dialog.accept())   # the person says yes; the fallback is still not used

    out = run(page, steps)

    assert out["ok"] is False and "is not on the page" in out["error"] and clicks(page) == []


def test_the_preflight_looks_at_the_fallback_too(loader_page):
    steps = [step("fill", "#old-checkin", "{{checkin}}"), step("click", "#old-search")]
    page = open_dom(loader_page, _tool(steps))

    out = preflight(page, args={"checkin": "2030-01-01"})

    assert out["ok"] is True and out["notes"] == []
    assert out["fallbacks_used"] == [{"selector": "#old-checkin", "fallback": "#checkin"},
                                     {"selector": "#old-search", "fallback": "#search"}]


def test_a_form_tool_finds_its_form_and_fields_by_their_fallbacks(loader_page):
    tool = form_tool(selector="#old-contact", fields={"name": "#old-name", "email": "#email"})
    tool["action"]["fallback_selectors"] = {"#old-contact": ["#contact"], "#old-name": ["#name"]}
    page = open_form(loader_page, manifest(tool), body=HANDLED)

    out = call_tool(page, "send_message", {"name": "Ada", "email": "ada@example.com"})["result"]

    assert out["ok"] is True, out
    assert out["fallbacks_used"] == [{"selector": "#old-contact", "fallback": "#contact"},
                                     {"selector": "#old-name", "fallback": "#name"}]
    assert wait_until(lambda: submits(page)) and submits(page)[0]["name"] == "Ada"
