"""A design that stopped before Send: code builds a tool that fills the form and stops; it always asks
the person, and nothing may press that form's Send (spec: docs/specs/2026-10-31-stop-before-send-design.md)."""

import copy
import json

import pytest

from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.prompts import system_prompt, unit_prompt
from webmcp_forge_drafter.site_index import SiteIndex, is_tool_design, suggested_steps
from test_flow_editor import flow_map, tools_by_name  # noqa: F401  (pytest fixture, used by name)
from webmcp_forge_schema import validate_doc

NO_LIMITS = {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None}
BEFORE_STEPS = [
    {"id": "s20", "page_id": "p2", "kind": "click", "css_selector": "button.open-cv", "label": "Send CV",
     "value": "", "request_ids": [], "navigated_to": None},
    {"id": "s21", "page_id": "p2", "kind": "fill", "css_selector": "input#your-name", "label": "Name",
     "value": "Sample Name", "request_ids": [], "navigated_to": None},
    {"id": "s22", "page_id": "p2", "kind": "fill", "css_selector": "input#your-email", "label": "Email",
     "value": "scan@example.com", "request_ids": [], "navigated_to": None},
    {"id": "s23", "page_id": "p2", "kind": "click", "css_selector": "input#send", "label": "Send",
     "value": "", "request_ids": [], "navigated_to": None},
]
BEFORE_FLOW = {
    "id": "fl20", "name": "Prepare an application", "why": "Filled the form; the person sends it.",
    "task": "t20", "start_page": "p2", "steps": ["s20", "s21", "s22"], "request_ids": [],
    "outcome": "stopped_before_send", "stopped_by": None,
    "tool": {"name": "prepare_application", "type": "dom_simulation", "consequential": True,
             "description": "Fill the application form.", "inputs": {"name": "s21", "email": "s22"},
             "fixed": ["s20"], "available_on": ["/reservation/{id}"]}}


def _field(name, ftype, css):
    return {"name": name, "label": name, "type": ftype, "required": False, "constraints": NO_LIMITS,
            "options": [], "option_labels": [], "placeholder": "", "selector": f'[name="{name}"]',
            "css_selector": css}


APPLY_FORM = {
    "id": "f20", "page_id": "p2", "selector": "form#apply", "css_selector": "form#apply", "native": True,
    "method": "post", "action": "http://localhost:3003/reservation/1/apply",
    "submit_selector": "input#send", "submit_css_selector": "input#send", "kind_hint": "unknown",
    "risk": "mutating", "submitted": False,
    "fields": [_field("your-name", "text", "input#your-name"), _field("your-email", "email", "input#your-email"),
               _field("cv-file", "file", "input#cv-file")]}


@pytest.fixture
def before_send_map(flow_map):
    flow_map["steps"] += copy.deepcopy(BEFORE_STEPS)
    flow_map["flows"].append(copy.deepcopy(BEFORE_FLOW))
    flow_map["forms"].append(copy.deepcopy(APPLY_FORM))
    assert validate_doc("site-map", flow_map) == []
    return flow_map


def _fl20(site_map):
    return next(f for f in site_map["flows"] if f["id"] == "fl20")


def _suggested(site_map, flow):
    steps = {s["id"]: s for s in site_map["steps"]}
    requests = {r["id"]: r for r in site_map["requests"]}
    return suggested_steps(flow, steps, requests)


# -- Task 3: a design, cut after the last field, always asks --------------------------------------------

def test_a_before_send_flow_is_a_design(before_send_map):
    assert is_tool_design(_fl20(before_send_map))
    rows = json.loads(tools_by_name(before_send_map)["list_flows"].invoke({}))
    assert next(r for r in rows if r["id"] == "fl20")["use"] == "design"
    assert SiteIndex(before_send_map).overview()["flows"]["by_outcome"]["stopped_before_send"] == 1


def test_suggested_steps_stop_after_the_last_field(before_send_map):
    flow = _fl20(before_send_map)
    flow["steps"] = ["s20", "s21", "s22", "s23"]
    flow["tool"]["fixed"] = ["s20", "s23"]
    doc = _suggested(before_send_map, flow)
    assert doc["suggested_steps_from"] == ["s20", "s21", "s22"]
    assert doc["left_out"] == ["s23 (click): after the last field: the tool stops before Send"]


def test_a_completed_flow_keeps_its_last_click(before_send_map):
    flow = _fl20(before_send_map)
    flow["steps"] = ["s20", "s21", "s22", "s23"]
    flow["outcome"] = "completed"
    assert _suggested(before_send_map, flow)["suggested_steps_from"] == ["s20", "s21", "s22", "s23"]


def test_the_code_built_tool_asks_first(before_send_map):
    flow = _fl20(before_send_map)
    flow["tool"]["consequential"] = False  # an older explorer: code still sets the floor
    tool = base_flow_tool(flow, before_send_map).tool
    assert tool["consequential"] is True and tool["requires_end_user_approval"] is True
    assert tool["annotations"] == {"readOnlyHint": False}
    assert tool["action"]["steps"] == [
        {"op": "click", "selector": "button.open-cv"},
        {"op": "fill", "selector": "input#your-name", "value": "{{name}}"},
        {"op": "fill", "selector": "input#your-email", "value": "{{email}}"}]


def test_the_prompts_explain_before_send(before_send_map):
    for prompt in (system_prompt(before_send_map), unit_prompt(before_send_map)):
        assert "stopped_before_send" in prompt
        assert "any click after the last field" in prompt


# -- Task 4: the validator's "before Send" floor ----------------------------------------------------------

from webmcp_forge_drafter.validate import validate_scan_result  # noqa: E402

ASK = ("prepare_application: flow fl20 stopped before Send; a tool from it needs consequential: true and "
       "requires_end_user_approval: true")
SEND = ("prepare_application: step input#send is the Send of form f20, which flow fl20 filled and left for "
        "the person to send; end the action before it")


@pytest.fixture
def draft(example_result, before_send_map):
    base = base_flow_tool(_fl20(before_send_map), before_send_map)
    doc = copy.deepcopy(example_result)
    doc["manifest"]["tools"].append(base.tool)
    doc["evidence"][base.tool["name"]] = base.evidence
    doc["skipped"].append({"target": "f20", "reason": "a file upload; the person sends it"})
    for fl in ("fl1", "fl2"):  # the other designs of flow_map, not under test here
        doc["skipped"].append({"target": f"flow {fl}", "reason": "not under test"})
    return doc


def _tool(doc, name="prepare_application"):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == name)


def test_the_code_built_before_send_tool_is_clean(draft, before_send_map):
    assert validate_scan_result(draft, before_send_map) == []


def test_a_before_send_tool_must_ask(draft, before_send_map):
    tool = _tool(draft)
    tool["consequential"] = False
    del tool["requires_end_user_approval"]
    assert ASK in validate_scan_result(draft, before_send_map)


def test_a_click_on_the_filled_forms_send_is_refused(draft, before_send_map):
    _tool(draft)["action"]["steps"].append({"op": "click", "selector": "input#send"})
    assert SEND in validate_scan_result(draft, before_send_map)


def test_a_click_after_the_last_field_is_refused_even_without_a_form(draft, before_send_map):
    before_send_map["forms"] = [f for f in before_send_map["forms"] if f["id"] != "f20"]
    draft["skipped"] = [s for s in draft["skipped"] if s["target"] != "f20"]
    _tool(draft)["action"]["steps"].append({"op": "click", "selector": "button.other"})
    assert ("prepare_application: step button.other comes after the last field of flow fl20 (s22); a tool "
            "from it stops before Send") in validate_scan_result(draft, before_send_map)


def test_an_uncited_tool_that_fills_and_sends_is_held(draft, before_send_map):
    draft["manifest"]["tools"].append({
        "name": "send_application", "description": "Send the application.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
                         "additionalProperties": False},
        "annotations": {}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [
            {"op": "fill", "selector": "input#your-name", "value": "{{name}}"},
            {"op": "click", "selector": "input#send"}]},
        "available_on": ["/reservation/{id}"]})
    draft["evidence"]["send_application"] = {"page_ids": ["p2"], "form_ids": [], "action_ids": [],
                                             "request_ids": [], "tier_reason": "by hand", "confidence": 0.5}
    errors = validate_scan_result(draft, before_send_map)
    assert ASK.replace("prepare_application", "send_application") in errors
    assert SEND.replace("prepare_application", "send_application") in errors


def test_a_request_to_where_the_form_posts_is_refused(draft, before_send_map):
    draft["manifest"]["tools"].append({
        "name": "post_application", "description": "Post the application.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {}, "consequential": True, "requires_end_user_approval": True,
        "action": {"type": "api_call", "request": {"method": "POST", "path": "/reservation/1/apply"}}})
    draft["evidence"]["post_application"] = {"page_ids": ["p2"], "form_ids": [], "action_ids": [],
                                             "request_ids": [], "flow_ids": ["fl20"], "tier_reason": "by hand",
                                             "confidence": 0.5}
    assert any(e.startswith("post_application: ") and "sends what form f20 sends" in e
               for e in validate_scan_result(draft, before_send_map))


def test_a_scanner_map_is_not_judged(site_map, example_result):
    site_map["forms"].append(copy.deepcopy(APPLY_FORM))
    doc = copy.deepcopy(example_result)
    errors = validate_scan_result(doc, site_map)
    assert not any("stopped before Send" in e or "left for the person to send" in e for e in errors)


# -- review fixes (Codex, 2026-10-31) ---------------------------------------------------------------------

from test_flow_editor import FIND, _evidence  # noqa: E402


def _add(draft, tool, ev=None):
    draft["manifest"]["tools"].append(tool)
    draft["evidence"][tool["name"]] = ev or {"page_ids": ["p2"], "form_ids": [], "action_ids": [],
                                             "request_ids": [], "tier_reason": "by hand", "confidence": 0.5}


def _dom(name, steps, **kw):
    return {"name": name, "description": "A tool.", "annotations": {}, "consequential": False,
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "action": {"type": "dom_simulation", "steps": steps}, "available_on": ["/reservation/{id}"], **kw}


def test_an_uncited_tool_that_only_presses_send_is_held(draft, before_send_map):
    _add(draft, _dom("press_send", [{"op": "click", "selector": "input#send"}]))
    errors = validate_scan_result(draft, before_send_map)
    assert SEND.replace("prepare_application", "press_send") in errors
    assert ASK.replace("prepare_application", "press_send") in errors


def test_an_uncited_post_to_the_form_endpoint_is_held(draft, before_send_map):
    _add(draft, {"name": "post_application", "description": "Post it.", "annotations": {},
                 "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
                 "consequential": True, "requires_end_user_approval": True,
                 "action": {"type": "api_call", "request": {"method": "POST", "path": "/reservation/1/apply"}}})
    assert any(e.startswith("post_application: ") and "sends what form f20 sends" in e
               for e in validate_scan_result(draft, before_send_map))


def test_an_uncited_declarative_form_on_the_filled_form_is_held(draft, before_send_map):
    _add(draft, {"name": "apply_form", "description": "Apply.", "annotations": {}, "consequential": True,
                 "requires_end_user_approval": True,
                 "input_schema": {"type": "object", "properties": {"your-name": {"type": "string"}},
                                  "additionalProperties": False},
                 "action": {"type": "declarative_form", "form_selector": "form#apply",
                            "fields": {"your-name": "input#your-name"}},
                 "available_on": ["/reservation/{id}"]})
    assert any(e.startswith("apply_form: submit input#send is the Send of form f20")
               for e in validate_scan_result(draft, before_send_map))


@pytest.mark.parametrize("op", ["click", "wait_for", "extract"])
def test_a_step_on_a_field_after_send_does_not_hide_it(draft, before_send_map, op):
    before_send_map["forms"] = [f for f in before_send_map["forms"] if f["id"] != "f20"]
    draft["skipped"] = [s for s in draft["skipped"] if s["target"] != "f20"]
    _tool(draft)["action"]["steps"] += [{"op": "click", "selector": "input#send"},
                                        {"op": op, "selector": "input#your-email"}]
    assert ("prepare_application: step input#send comes after the last field of flow fl20 (s22); a tool "
            "from it stops before Send") in validate_scan_result(draft, before_send_map)


def test_a_shared_selector_on_another_page_does_not_hold_a_tool(draft, before_send_map):
    # The room search on / uses S1; a before-Send field on /reservation/{id} happens to use it too.
    s1 = FIND["action"]["steps"][0]["selector"]
    next(s for s in before_send_map["steps"] if s["id"] == "s21")["css_selector"] = s1
    _tool(draft)["action"]["steps"][1]["selector"] = s1
    _add(draft, copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"]))
    draft["skipped"] = [s for s in draft["skipped"] if s["target"] != "flow fl1"]
    errors = validate_scan_result(draft, before_send_map)
    assert not any(e.startswith("find_rooms_by_type: ") for e in errors), errors


def test_a_get_form_has_no_post_target(draft, before_send_map):
    form = next(f for f in before_send_map["forms"] if f["id"] == "f20")
    form["method"], form["action"] = "get", "http://localhost:3003/"
    _add(draft, _dom("go_home", [{"op": "navigate", "url": "/"}], consequential=True,
                     requires_end_user_approval=True), {**_evidence("p2", "fl20", []), "step_ids": []})
    assert not any("goes where form f20 posts" in e for e in validate_scan_result(draft, before_send_map))


def _without_form(draft, before_send_map):
    before_send_map["forms"] = [f for f in before_send_map["forms"] if f["id"] != "f20"]
    draft["skipped"] = [s for s in draft["skipped"] if s["target"] != "f20"]
    for ev in draft["evidence"].values():
        ev["form_ids"] = [f for f in ev["form_ids"] if f != "f20"]


def test_a_route_reached_by_a_recorded_click_counts(draft, before_send_map):
    _without_form(draft, before_send_map)
    before_send_map["steps"].append({"id": "s24", "page_id": "p1", "kind": "click", "css_selector": "a#open-application",
                                     "label": "Apply", "value": "", "request_ids": [],
                                     "navigated_to": "http://localhost:3003/reservation/1"})
    _add(draft, _dom("sneaky_apply", [{"op": "click", "selector": "a#open-application"},
                                      {"op": "fill", "selector": "input#your-email", "value": "x"},
                                      {"op": "click", "selector": "input#send"}], available_on=["/"]))
    errors = validate_scan_result(draft, before_send_map)
    assert ASK.replace("prepare_application", "sneaky_apply") in errors
    assert any(e.startswith("sneaky_apply: step input#send comes after the last field") for e in errors)


def test_a_field_with_no_page_holds_a_tool_anywhere(draft, before_send_map):
    _without_form(draft, before_send_map)
    for s in before_send_map["steps"]:
        if s["id"] in ("s21", "s22"):
            s["page_id"] = None
    _add(draft, _dom("fill_and_send", [{"op": "fill", "selector": "input#your-email", "value": "x"},
                                       {"op": "click", "selector": "input#send"}]))
    errors = validate_scan_result(draft, before_send_map)
    assert ASK.replace("prepare_application", "fill_and_send") in errors


def test_a_send_between_two_fields_is_refused(draft, before_send_map):
    _without_form(draft, before_send_map)
    steps = _tool(draft)["action"]["steps"]
    steps.insert(2, {"op": "click", "selector": "input#send"})  # open, name, SEND, email
    assert ("prepare_application: step input#send comes between the fields of flow fl20, where the explorer "
            "did not click; a tool from it stops before Send") in validate_scan_result(draft, before_send_map)


def test_a_click_the_explorer_made_between_fields_is_fine(draft, before_send_map):
    _without_form(draft, before_send_map)
    before_send_map["steps"].append({"id": "s25", "page_id": "p2", "kind": "click", "css_selector": "button.next",
                                     "label": "Next", "value": "", "request_ids": [], "navigated_to": None})
    fl20 = _fl20(before_send_map)
    fl20["steps"] = ["s20", "s21", "s25", "s22"]
    fl20["tool"]["fixed"] = ["s20", "s25"]
    _tool(draft)["action"]["steps"].insert(2, {"op": "click", "selector": "button.next"})
    draft["evidence"]["prepare_application"]["step_ids"] = ["s20", "s21", "s25", "s22"]
    assert validate_scan_result(draft, before_send_map) == []


# -- final review fixes (Codex, 2026-10-31) -------------------------------------------------------------

def test_a_check_box_of_the_filled_form_is_never_clicked(draft, before_send_map):
    form = next(f for f in before_send_map["forms"] if f["id"] == "f20")
    form["fields"].append({**_field("marketing-consent", "checkbox", "input#consent")})
    _tool(draft)["action"]["steps"].insert(1, {"op": "click", "selector": "input#consent"})
    assert ("prepare_application: step input#consent is a check box of form f20, which flow fl20 filled and left "
            "for the person to send; a tool from it never sets a box") in validate_scan_result(draft, before_send_map)


def test_a_radio_the_explorer_chose_may_be_clicked(draft, before_send_map):
    """A click on a radio only chooses it. Refused, a waitlist tool took `select "false"` instead and never ran."""
    form = next(f for f in before_send_map["forms"] if f["id"] == "f20")
    form["fields"].append({**_field("who", "radio", "#who-new"), "options": ["0", "1"], "option_labels": ["New", "Known"]})
    step = {"op": "click", "selector": "input#who-new"}
    _tool(draft)["action"]["steps"].insert(1, step)
    refused = "is a check box of form f20"
    assert any(refused in e for e in validate_scan_result(draft, before_send_map))  # the explorer never clicked it
    before_send_map["steps"].append({"id": "s25", "page_id": "p2", "kind": "click", "css_selector": step["selector"],
                                     "label": "New", "value": "", "request_ids": [], "navigated_to": None})
    _fl20(before_send_map)["steps"].insert(1, "s25")
    assert not any(refused in e for e in validate_scan_result(draft, before_send_map))
    before_send_map["steps"][-1]["page_id"] = "p1"  # the same selector on another page is another element
    assert any(refused in e for e in validate_scan_result(draft, before_send_map))
    copy_of_form = {**copy.deepcopy(form), "id": "f21", "page_id": "p1"}  # unless the same form is there too
    before_send_map["forms"].append(copy_of_form)
    assert not any(refused in e for e in validate_scan_result(draft, before_send_map))
    before_send_map["forms"].remove(copy_of_form)
    before_send_map["steps"][-1]["page_id"] = "p2"
    form["fields"][-1]["type"] = "checkbox"  # a click toggles a box: still the person's choice
    assert any(refused in e for e in validate_scan_result(draft, before_send_map))


def test_a_recording_without_its_own_tool_holds_a_tool_too(draft, before_send_map):
    # After same_as the second job's flow has no tool; a tool on that page must still ask.
    before_send_map["steps"].append({"id": "s26", "page_id": "p3", "kind": "fill", "css_selector": "input#cv-name",
                                     "label": "Name", "value": "Sample Name", "request_ids": [], "navigated_to": None})
    before_send_map["flows"].append({"id": "fl21", "name": "Prepare an application again", "why": "Same form.",
                                     "task": "t21", "start_page": "p3", "steps": ["s26"], "request_ids": [],
                                     "outcome": "stopped_before_send", "stopped_by": None})
    _add(draft, _dom("fill_name", [{"op": "fill", "selector": "input#cv-name", "value": "x"}], available_on=["/admin"]),
         {"page_ids": ["p3"], "form_ids": [], "action_ids": [], "request_ids": [], "tier_reason": "by hand",
          "confidence": 0.5})
    errors = validate_scan_result(draft, before_send_map)
    assert ("fill_name: flow fl21 stopped before Send; a tool from it needs consequential: true and "
            "requires_end_user_approval: true") in errors
