"""#490: a DOM tool keeps the click that opens its element. Springfield run 9: the explorer clicked the
fake search box (s1, in no flow), then typed in the real box (s2, the flow's first step); the tool
started with the fill and the click became a tool of its own (open_search_input)."""

import copy

import pytest

from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.site_index import suggested_steps
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import validate_doc

OPENER = "button.search-input-container"


def _step(sid, kind, sel, page="p30", requests=(), went=None):
    return {"id": sid, "page_id": page, "kind": kind, "css_selector": sel, "label": sid, "value": "",
            "request_ids": list(requests), "navigated_to": went}


@pytest.fixture
def search_map(site_map):
    doc = copy.deepcopy(site_map)
    page = copy.deepcopy(site_map["pages"][0])
    page.update({"id": "p30", "url": "http://localhost:3003/search", "route_template": "/search",
                 "title": "Search", "request_ids": [], "links": []})
    doc["pages"].append(page)
    doc["steps"] = [_step("s1", "click", OPENER), _step("s2", "fill", "input.q"), _step("s3", "click", "button.go")]
    doc["flows"] = [{"id": "fl1", "name": "Search", "why": "Search.", "task": "t1", "start_page": "p30",
                     "steps": ["s2", "s3"], "request_ids": [], "outcome": "completed", "stopped_by": None,
                     "tool": {"name": "search", "type": "dom_simulation", "consequential": False,
                              "description": "Search the site.", "inputs": {"q": "s2"}, "fixed": ["s3"],
                              "available_on": ["/search"]}}]
    assert validate_doc("site-map", doc) == []
    return doc


def _suggested(site_map):
    return suggested_steps(site_map["flows"][0], {s["id"]: s for s in site_map["steps"]}, flows=site_map["flows"])


def test_the_opening_click_starts_the_suggested_steps(search_map):
    doc = _suggested(search_map)
    assert doc["suggested_steps"][0] == {"op": "click", "selector": OPENER}
    assert doc["suggested_steps_from"] == ["s1", "s2", "s3"]


def test_without_flows_nothing_is_added(search_map):
    doc = suggested_steps(search_map["flows"][0], {s["id"]: s for s in search_map["steps"]})
    assert doc["suggested_steps_from"] == ["s2", "s3"]


@pytest.mark.parametrize("change", [
    {"request_ids": ["r1"]},                      # it sent a request: not only an opener
    {"navigated_to": "http://localhost:3003/x"},  # it loaded another page
    {"page_id": "p1"},                            # another page
    {"kind": "fill"},                             # not a click
])
def test_a_step_that_is_not_an_opener_is_not_added(search_map, change):
    search_map["steps"][0].update(change)
    assert _suggested(search_map)["suggested_steps_from"] == ["s2", "s3"]


def test_a_click_of_another_flow_is_not_added(search_map):
    search_map["flows"].insert(0, {**copy.deepcopy(search_map["flows"][0]), "id": "fl0", "steps": ["s1"]})
    del search_map["flows"][0]["tool"]
    assert suggested_steps(search_map["flows"][1], {s["id"]: s for s in search_map["steps"]},
                           flows=search_map["flows"])["suggested_steps_from"] == ["s2", "s3"]


def test_the_base_tool_starts_with_the_opening_click(search_map):
    tool = base_flow_tool(search_map["flows"][0], search_map).tool
    assert tool["action"]["steps"][0] == {"op": "click", "selector": OPENER}


def _with_tool(base, name, steps, step_ids, flow_ids=()):
    doc = copy.deepcopy(base)
    doc["manifest"]["tools"].append({
        "name": name, "description": "A test tool.", "consequential": False,
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": False}, "available_on": ["/search"],
        "action": {"type": "dom_simulation", "steps": steps}})
    doc["evidence"][name] = {"page_ids": ["p30"], "form_ids": [], "action_ids": [], "request_ids": [],
                             "step_ids": step_ids, "flow_ids": list(flow_ids), "tier_reason": "test",
                             "confidence": 0.8}
    return doc


def _mine(errors, name):
    assert not any(e.startswith("$") for e in errors), errors
    return [e for e in errors if e.startswith(name)]


def test_a_tool_that_only_opens_is_refused(search_map, example_result):
    doc = _with_tool(example_result, "open_search_input", [{"op": "click", "selector": OPENER}], ["s1"])
    errors = _mine(validate_scan_result(doc, search_map), "open_search_input")
    assert any("only opens part of the page" in e for e in errors), errors


def test_a_tool_that_opens_by_the_label_is_refused(search_map, example_result):
    # Springfield run 9: open_search_input used the button's aria-label, which is the recorded step's label.
    search_map["steps"][0]["label"] = "Open search"
    search_map["actions"].append({**copy.deepcopy(search_map["actions"][0]), "id": "a9", "page_id": "p30",
                                  "css_selector": '[aria-label="Open search"]', "text": "Open search"})
    doc = _with_tool(example_result, "open_search_input", [{"op": "click", "selector": '[aria-label="Open search"]'}],
                     ["s1"])
    errors = _mine(validate_scan_result(doc, search_map), "open_search_input")
    assert any("only opens part of the page" in e for e in errors), errors


def test_a_tool_that_opens_and_then_acts_is_not_refused(search_map, example_result):
    doc = _with_tool(example_result, "open_and_go", [{"op": "click", "selector": OPENER},
                                                     {"op": "click", "selector": "button.go"}], ["s1", "s3"])
    assert not any("only opens" in e for e in _mine(validate_scan_result(doc, search_map), "open_and_go"))


def test_a_read_only_flow_gets_no_opener(search_map):
    for sid in ("s2", "s3"):
        next(s for s in search_map["steps"] if s["id"] == sid)["kind"] = "extract"
    assert _suggested(search_map)["suggested_steps_from"] == ["s2", "s3"]


def test_an_opener_is_no_example_result(search_map):
    search_map["steps"][0]["css_selector"] = "button#search123456"
    search_map["flows"][0]["tool"]["inputs"] = {}
    assert "instance_specific" not in _suggested(search_map)


@pytest.mark.parametrize("steps, refused", [
    ([{"op": "fill", "selector": "input.q", "value": "{{q}}"}, {"op": "click", "selector": "button.go"}], True),
    ([{"op": "fill", "selector": "input.q", "value": "{{q}}"}, {"op": "click", "selector": OPENER}], True),
    ([{"op": "wait_for", "selector": OPENER}, {"op": "fill", "selector": "input.q", "value": "{{q}}"}], True),
    ([{"op": "click", "selector": OPENER}, {"op": "fill", "selector": "input.q", "value": "{{q}}"},
      {"op": "click", "selector": "button.go"}], False),
])
def test_a_tool_of_the_design_keeps_the_opener_first(search_map, example_result, steps, refused):
    doc = _with_tool(example_result, "search", steps, ["s1", "s2", "s3"], ["fl1"])
    doc["manifest"]["tools"][-1]["input_schema"]["properties"] = {"q": {"type": "string"}}
    errors = [e for e in validate_scan_result(doc, search_map) if "appears only after the click" in e]
    assert bool(errors) == refused, errors


def test_another_attribute_with_the_label_is_not_refused(search_map, example_result):
    search_map["steps"][0]["label"] = "Open search"
    search_map["actions"].append({**copy.deepcopy(search_map["actions"][0]), "id": "a9", "page_id": "p30",
                                  "css_selector": '[data-action="Open search"]', "text": "Open search"})
    doc = _with_tool(example_result, "other", [{"op": "click", "selector": '[data-action="Open search"]'}], [])
    assert not any("only opens" in e for e in _mine(validate_scan_result(doc, search_map), "other"))


def test_a_recording_on_another_route_does_not_free_the_opener(search_map, example_result):
    search_map["steps"].append(_step("s4", "click", OPENER, page="p1", requests=[search_map["requests"][0]["id"]]))
    doc = _with_tool(example_result, "open_search_input", [{"op": "click", "selector": OPENER}], ["s1"])
    errors = _mine(validate_scan_result(doc, search_map), "open_search_input")
    assert any("only opens part of the page" in e for e in errors), errors


def test_an_opener_with_the_same_selector_as_the_first_step(search_map, example_result):
    # a wizard: "Next" once outside the flow, then "Next" as its first step
    search_map["steps"][0]["css_selector"] = "button.next"
    search_map["steps"][1].update({"kind": "click", "css_selector": "button.next"})
    search_map["flows"][0]["tool"]["inputs"] = {}
    steps = [{"op": "click", "selector": "button.next"}, {"op": "click", "selector": "button.next"},
             {"op": "click", "selector": "button.go"}]
    doc = _with_tool(example_result, "wizard", steps, ["s1", "s2", "s3"], ["fl1"])
    assert not [e for e in validate_scan_result(doc, search_map) if "appears only after the click" in e]
    doc["manifest"]["tools"][-1]["action"]["steps"] = steps[1:]
    assert [e for e in validate_scan_result(doc, search_map) if "appears only after the click" in e]
