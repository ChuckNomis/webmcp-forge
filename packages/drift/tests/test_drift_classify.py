"""The rule that keeps the check read-only: which tools may be called, and which selectors are looked at.

No browser here. `call_blocker` is the one gate in front of every call, so these tests are the safety net:
only a plain GET `api_call` passes, whatever else the tool says.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import webmcp_forge_drift
from drift_support import bridge_tool, dom_tool, form_tool, get_tool, post_tool, tool
from webmcp_forge_drift.classify import ONE, ONE_FORM, ONE_OR_GROUP, SOME, call_blocker, selector_checks


def may_call(candidate: dict) -> bool:
    """The gate's own answer: no reason to refuse."""
    return call_blocker(candidate) is None


def test_a_get_that_moves_the_visitor_to_another_page_is_not_called():
    """The loader follows `navigate_to` after a good answer: the page would change under the check."""
    assert not may_call(tool("go", {"type": "api_call", "request": {"method": "GET", "path": "/api/next"}, "navigate_to": "/done"}))


def test_a_plain_get_is_the_only_tool_that_may_be_called():
    assert may_call(get_tool("get_menu", "/api/menu"))
    assert may_call(get_tool("get_dish", "/api/dishes/{{id}}", query={"lang": "{{lang}}"}, required=["id"]))


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_every_method_that_writes_is_never_called(method):
    writer = tool("send_it", {"type": "api_call", "request": {"method": method, "path": "/api/send"}})

    assert not may_call(writer)
    assert f"writes ({method} /api/send)" in call_blocker(writer)


def test_a_lower_case_method_is_not_a_way_around_the_rule():
    writer = tool("send_it", {"type": "api_call", "request": {"method": "post", "path": "/api/send"}})

    assert not may_call(writer)


def test_a_get_the_manifest_marks_consequential_or_as_needing_approval_is_never_called():
    assert not may_call(get_tool("close_it", "/api/close", consequential=True))
    assert not may_call(get_tool("close_it", "/api/close", requires_end_user_approval=True))


def test_a_get_that_needs_a_login_pass_is_not_called():
    needs_login = tool("my_orders", {"type": "api_call", "request": {"method": "GET", "path": "/api/orders", "auth": True}})

    assert "logged-in visitor" in call_blocker(needs_login)


@pytest.mark.parametrize("path", ["/api/cart/delete", "/cart/remove-item", "/api/orders/{{id}}/cancel", "/logout", "/api/sign-out"])
def test_a_get_whose_address_says_it_changes_things_is_not_called(path):
    assert not may_call(get_tool("some_tool", path))


def test_a_placeholder_does_not_count_as_the_sites_words():
    """The sample could say anything: only the manifest's fixed text decides."""
    assert may_call(get_tool("search", "/api/search", query={"q": "{{delete}}"}))
    assert not may_call(get_tool("search", "/api/search", query={"mode": "delete"}))


def test_a_tool_name_that_says_delete_is_not_called():
    assert not may_call(get_tool("delete_all_items", "/api/items"))
    assert may_call(get_tool("get_removed_items", "/api/removed"))        # "removed" is not the word "remove"


@pytest.mark.parametrize("make", [
    lambda: form_tool("subscribe", "form", {"email": "#e"}),
    lambda: dom_tool("check", [{"op": "extract", "selector": ".x"}]),
    lambda: bridge_tool("pay", "pay"),
    lambda: tool("odd", {"type": "something_new"}),
    lambda: tool("empty", {}),
])
def test_forms_dom_tools_bridge_tools_and_unknown_types_are_never_called(make):
    assert not may_call(make())


def test_only_forms_and_dom_tools_have_selectors_to_look_at():
    assert selector_checks(get_tool("get_menu", "/api/menu")) == []
    assert selector_checks(post_tool("send_it", "/api/send")) == []
    assert selector_checks(bridge_tool("pay", "pay")) == []


def test_a_form_has_its_form_selector_and_each_field_selector_inside_the_form():
    checks = selector_checks(form_tool("book", "#book", {"name": "#name", "size": '[name="size"]'}))

    assert [(c.label, c.selector, c.rule, c.within) for c in checks] == [
        ("form", "#book", ONE_FORM, None),
        ("field name", "#name", ONE_OR_GROUP, "#book"),
        ("field size", '[name="size"]', ONE_OR_GROUP, "#book"),
    ]


def test_dom_steps_get_the_rule_of_what_they_do():
    steps = [{"op": "navigate", "url": "/"}, {"op": "fill", "selector": "#a", "value": "x"}, {"op": "select", "selector": "#b", "value": "y"},
             {"op": "click", "selector": "#c"}]
    checks = selector_checks(dom_tool("wizard", steps))

    assert [(c.label, c.rule) for c in checks] == [("step 2 (fill)", ONE_OR_GROUP), ("step 3 (select)", ONE_OR_GROUP), ("step 4 (click)", ONE)]


def test_reading_steps_need_at_least_one_match():
    checks = selector_checks(dom_tool("read", [{"op": "wait_for", "selector": "#a"}, {"op": "extract", "selector": ".b"}]))

    assert [c.rule for c in checks] == [SOME, SOME]


def test_steps_after_the_first_click_are_listed_but_not_looked_at():
    steps = [{"op": "fill", "selector": "#a", "value": "x"}, {"op": "click", "selector": "#go"},
             {"op": "wait_for", "selector": "#done"}, {"op": "click", "selector": "#again"}]
    checks = selector_checks(dom_tool("wizard", steps))

    assert [c.skipped is None for c in checks] == [True, True, False, False]       # the click itself is still looked at
    assert "comes after a click" in checks[2].skipped


def test_a_tool_is_run_from_one_place_only_and_only_after_the_gate():
    """A tripwire for a later change: every `view.call(` in the package is inside `_call_read` (the second is the one retry
    after "rate_limited"), which is reached only when `call_blocker` returned nothing."""
    source = Path(webmcp_forge_drift.__file__).parent
    uses = [(path.name, line.strip()) for path in source.glob("*.py") for line in path.read_text("utf-8").splitlines()
            if "view.call(" in line or "page.call(" in line or "PageView.call(" in line]
    assert {name for name, _ in uses} == {"check.py"}, uses
    check = (source / "check.py").read_text("utf-8")
    inside = check[check.index("def _call_read("):check.index("def _finish(")]
    assert check.count("view.call(") == inside.count("view.call(") == 2
    assert check.count("_call_read(") == 2                               # its definition, and the one place it is used
    assert "blocker = classify.call_blocker(tool)\n    if blocker is None:\n        _call_read(" in check


def test_a_click_that_chooses_may_find_the_whole_group():
    """#3: the selector of a click with a value finds every option."""
    checks = selector_checks(dom_tool("pick", [{"op": "click", "selector": ".bundle", "value": "{{bundle}}"}]))
    assert [c.rule for c in checks] == [SOME]
