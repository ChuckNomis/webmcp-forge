"""#3: a click on one of several options (a ticket bundle) becomes an input, never one fixed option."""
import copy

import pytest

from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.validate import validate_scan_result
from test_before_send import _fl20, _suggested, _tool, before_send_map, draft  # noqa: F401  (fixtures)
from test_flow_editor import flow_map  # noqa: F401  (fixture)

GROUP = "div.bundles > button"
AS_INPUT = {"op": "click", "selector": GROUP, "value": "{{bundle}}"}


@pytest.fixture(autouse=True)
def _a_choice(before_send_map):  # noqa: F811
    """The first click of fl20 chooses one of two bundles."""
    step = next(s for s in before_send_map["steps"] if s["id"] == "s20")
    step.update(css_selector=f"{GROUP}:nth-of-type(1)", label="5+1",
                choices={"selector": GROUP, "labels": ["5+1", "9+2"]})


def _as_input(draft, **schema):  # noqa: F811
    tool = _tool(draft)
    tool["action"]["steps"][0] = copy.deepcopy(AS_INPUT)
    tool["input_schema"]["properties"]["bundle"] = {"type": "string", "description": "The bundle.", **schema}
    return tool


def _choice_errors(draft, site_map):  # noqa: F811
    return [e for e in validate_scan_result(draft, site_map) if "click " + GROUP in e or "option of" in e]


def test_the_flow_shows_the_options_and_the_step_that_takes_one(before_send_map):  # noqa: F811
    choice = _suggested(before_send_map, _fl20(before_send_map))["choices"]
    assert choice == [{"step": "s20", "chose": "5+1", "options": ["5+1", "9+2"],
                       "as_input": {"op": "click", "selector": GROUP, "value": "{{name}}"}}]


def test_a_design_input_on_a_choice_builds_the_click_with_a_value(before_send_map):  # noqa: F811
    flow = _fl20(before_send_map)
    flow["tool"]["inputs"]["bundle"] = "s20"
    flow["tool"]["fixed"] = []
    assert base_flow_tool(flow, before_send_map).tool["action"]["steps"][0] == AS_INPUT


def test_a_fixed_click_on_one_option_is_refused(draft, before_send_map):  # noqa: F811
    assert any("always chooses '5+1', one of: 5+1 | 9+2" in e for e in _choice_errors(draft, before_send_map))


def test_a_review_note_keeps_a_fixed_option(draft, before_send_map):  # noqa: F811
    draft["review_notes"].append("prepare_application: always takes 5+1, the site owner wants it.")
    assert _choice_errors(draft, before_send_map) == []


def test_the_choice_as_an_input_is_clean(draft, before_send_map):  # noqa: F811
    _as_input(draft, enum=["5 + 1", "9+2"])  # spaces do not count, as in the loader
    assert validate_scan_result(draft, before_send_map) == []


def test_an_enum_with_an_option_the_page_does_not_have_is_refused(draft, before_send_map):  # noqa: F811
    _as_input(draft, enum=["5+1", "20+5"])
    assert any("'20+5', which is not an option of" in e for e in _choice_errors(draft, before_send_map))


@pytest.mark.parametrize("value", ["5+1", "x {{bundle}}", "{{missing}}"])
def test_the_value_is_one_whole_input(draft, before_send_map, value):  # noqa: F811
    _as_input(draft)["action"]["steps"][0]["value"] = value
    assert any("must be one whole {{input}}" in e for e in _choice_errors(draft, before_send_map))


def test_the_group_without_a_value_is_refused(draft, before_send_map):  # noqa: F811
    del _as_input(draft)["action"]["steps"][0]["value"]
    assert any("finds several options" in e for e in _choice_errors(draft, before_send_map))


def test_a_value_on_a_click_with_no_recorded_options_is_refused(draft, before_send_map):  # noqa: F811
    del next(s for s in before_send_map["steps"] if s["id"] == "s20")["choices"]
    _as_input(draft)
    assert any("recorded no options there" in e for e in _choice_errors(draft, before_send_map))


def test_a_declarative_form_on_a_filled_get_form_is_refused(draft, before_send_map):  # noqa: F811
    """A script may send a form whose method says GET, or that has no recorded Send."""
    form = next(f for f in before_send_map["forms"] if f["id"] == "f20")
    form.update(method="get", own_method="get", own_action=None, submit_selector=None, submit_css_selector=None)
    tool = _tool(draft)
    tool["action"] = {"type": "declarative_form", "form_selector": "form#apply",
                      "fields": {"name": "input#your-name", "email": "input#your-email"}}
    assert any("a declarative_form submits form f20" in e for e in validate_scan_result(draft, before_send_map))
