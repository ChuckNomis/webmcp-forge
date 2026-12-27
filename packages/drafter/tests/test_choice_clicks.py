"""#3: a click on one of several options (a ticket bundle) becomes an input, never one fixed option."""
import copy

import pytest

from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_drafter.validate.duplicates import _in_order, _step_keys
from test_before_send import _fl20, _suggested, _tool, before_send_map, draft  # noqa: F401  (fixtures)
from test_flow_editor import flow_map  # noqa: F401  (fixture)

GROUP = "div.bundles > button"
AS_INPUT = {"op": "click", "selector": GROUP, "value": "{{bundle}}"}


@pytest.fixture(autouse=True)
def _a_choice(before_send_map):  # noqa: F811
    """The first click of fl20 chooses one of two bundles."""
    step = next(s for s in before_send_map["steps"] if s["id"] == "s20")
    step.update(css_selector=f"{GROUP}:nth-of-type(1)", label="5+1",
                choices={"selector": GROUP, "labels": ["5+1", "9+2"],
                         "selectors": [f"{GROUP}:nth-of-type(1)", f"{GROUP}:nth-of-type(2)"]})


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


@pytest.mark.parametrize("labels, given, want", [
    (["5+1", "9+2"], {}, ["5+1", "9+2"]),
    (["5+1", "9+2"], {"enum": ["9+2"]}, ["9+2"]),       # the model's own choice of them
    (["Show 1/2/2030", "Show 2/2/2030"], {}, None),     # another list tomorrow
    *(([text, "5+1"], {}, None) for text in ("at 21:00", "Show on 27/12", "Jan 4, 2030", "4th January", "4th of January", "Show 27.12", "27-12", "4 בינואר", "2030-01-04")),
    (["5 + 1 - 4.50", "Maybe 2", "2 marbles"], {}, ["5 + 1 - 4.50", "Maybe 2", "2 marbles"]),
])
def test_an_input_that_chooses_an_option_gets_the_options(draft, before_send_map, labels, given, want):  # noqa: F811
    from webmcp_forge_drafter.select_options import fix_select_options
    next(s for s in before_send_map["steps"] if s["id"] == "s20")["choices"]["labels"] = labels
    tool = _as_input(draft, **given)
    fix_select_options(draft, before_send_map)
    assert tool["input_schema"]["properties"]["bundle"].get("enum") == want


def test_the_options_are_those_of_every_recording_and_of_an_input_with_one_use(draft, before_send_map):  # noqa: F811
    from webmcp_forge_drafter.select_options import fix_select_options
    step = next(s for s in before_send_map["steps"] if s["id"] == "s20")
    again = copy.deepcopy(step)
    again["id"], again["choices"]["labels"] = "s20b", ["5 + 1", "20+5"]
    before_send_map["steps"].append(again)
    tool = _as_input(draft)
    other = copy.deepcopy(tool)
    fix_select_options(draft, before_send_map)
    assert tool["input_schema"]["properties"]["bundle"]["enum"] == ["5+1"]
    other["action"]["steps"].append({"op": "navigate", "url": "/book/{{bundle}}"})
    draft["manifest"]["tools"] = [other]
    fix_select_options(draft, before_send_map)
    assert "enum" not in other["input_schema"]["properties"]["bundle"]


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


# -- review fixes (Codex, 2026-12-27) ---------------------------------------------------------------------

def test_an_option_that_is_the_forms_send_is_refused(draft, before_send_map):  # noqa: F811
    """The explorer clicked Preview; the option beside it is Send."""
    next(s for s in before_send_map["steps"] if s["id"] == "s20")["choices"]["selectors"][1] = "input#send"
    _as_input(draft)
    assert any("step input#send is the Send of form f20" in e for e in validate_scan_result(draft, before_send_map))


def test_a_risky_option_makes_the_tool_ask(before_send_map):  # noqa: F811
    next(f for f in before_send_map["forms"] if f["id"] == "f20")["risk"] = "irreversible"
    flow = _fl20(before_send_map)
    flow["outcome"] = "completed"
    flow["tool"].update(consequential=False, inputs={"bundle": "s20"}, fixed=[])
    flow["steps"] = ["s20"]
    assert base_flow_tool(flow, before_send_map).tool["consequential"] is False
    next(s for s in before_send_map["steps"] if s["id"] == "s20")["choices"]["selectors"][1] = "input#send"
    assert base_flow_tool(flow, before_send_map).tool["consequential"] is True


def test_an_enum_holds_only_the_options_of_the_tools_page(draft, before_send_map):  # noqa: F811
    step = next(s for s in before_send_map["steps"] if s["id"] == "s20")
    other = {**copy.deepcopy(step), "id": "s29", "page_id": "p1", "label": "Other"}
    other["choices"]["labels"] = ["Other", "Third"]
    before_send_map["steps"].append(other)
    _as_input(draft, enum=["Other"])
    assert any("'Other', which is not an option of" in e for e in _choice_errors(draft, before_send_map))
    _as_input(draft, enum=["9+2"])
    assert _choice_errors(draft, before_send_map) == []


def test_a_tool_with_one_option_does_not_cover_a_tool_with_two():
    steps = [AS_INPUT, {"op": "fill", "selector": "#x", "value": "a"}]
    both = _step_keys(steps, {"bundle": {"type": "string", "enum": ["5+1", "9+2"]}})
    one = _step_keys(steps, {"bundle": {"type": "string", "enum": ["5+1"]}})
    assert _in_order(one, both) and not _in_order(both, one)
