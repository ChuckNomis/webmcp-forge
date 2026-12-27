"""Code builds a flow's tool from the recording (flow_tools.base_flow_tool); the model only names it.

Plan: docs/plans/2026-10-30-code-built-flow-tools.md, step 1 (dom_simulation designs).
"""

import copy

import pytest

from webmcp_forge_drafter.flow_tools import OptionalStep, base_errors, base_flow_tool
from webmcp_forge_drafter.validate import validate_scan_result
from test_flow_editor import (  # noqa: F401  (pytest fixtures, used by name)
    M1, M2, M4, M5, REGION_LABELS, REGIONS, JOB_FIELDS, check_map, flow_map, board_map, pay_page_map, payment_map)


def _flow(site_map, flow_id):
    return next(f for f in site_map["flows"] if f["id"] == flow_id)


def _draft(example_result, *bases, skipped=()):
    """The example draft plus the tools code built (and their evidence)."""
    doc = copy.deepcopy(example_result)
    for base in bases:
        doc["manifest"]["tools"].append(copy.deepcopy(base.tool))
        doc["evidence"][base.tool["name"]] = copy.deepcopy(base.evidence)
    doc["skipped"] += list(skipped)
    return doc


BOARD_SKIPS = [{"target": "f4", "reason": "no CSS selector; the search is search_jobs"},
             {"target": "f5", "reason": "the same search form again"}]


# -- the job board: selects with fixed options, a cookie click, one example result ---------------

def test_the_job_board_search_is_built_from_the_recording(board_map):
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert base.skip is None
    tool = base.tool
    assert tool["name"] == "search_jobs"
    assert tool["action"] == {"type": "dom_simulation", "steps": [
        {"op": "select", "selector": M1, "value": "{{employment_field}}"},
        {"op": "select", "selector": M2, "value": "{{region}}"},
        {"op": "click", "selector": "button#cookie-consent-accept"},
        {"op": "click", "selector": M4},
        {"op": "click", "selector": M5}]}
    assert tool["available_on"] == ["/"]
    assert tool["consequential"] is False and "requires_end_user_approval" not in tool
    assert tool["annotations"] == {"readOnlyHint": True}


def test_select_inputs_get_the_options_as_their_enum(board_map):
    schema = base_flow_tool(_flow(board_map, "fl1"), board_map).tool["input_schema"]
    assert schema["required"] == ["employment_field", "region"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["region"]["enum"] == REGIONS  # the encoded slugs, copied, never retyped
    assert schema["properties"]["employment_field"]["enum"] == JOB_FIELDS
    assert schema["properties"]["region"]["type"] == "string"


def test_the_evidence_cites_the_flow_and_the_steps_it_uses(board_map):
    ev = base_flow_tool(_flow(board_map, "fl1"), board_map).evidence
    assert ev["flow_ids"] == ["fl1"]
    assert ev["step_ids"] == ["s1", "s2", "s3", "s4", "s5"]
    assert ev["page_ids"] == ["p1"]
    assert ev["form_ids"] == ["f4", "f5"]  # the form fields the inputs fill
    assert ev["tier_reason"].startswith("code: built from the explorer's flow fl1")


def test_the_cookie_click_and_the_example_result_are_the_only_optional_steps(board_map):
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert base.optional == [
        OptionalStep("s3", "a click that only closes a cookie or consent banner", with_later=False),
        OptionalStep("s5", "opens one example result (a long number in its selector: 1000001)", with_later=True)]


def test_the_job_board_tool_without_its_example_click_passes_the_validator(board_map, example_result):
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    base.tool["action"]["steps"].pop()  # leave out s5, as the model may (step 2 applies it)
    base.evidence["step_ids"].remove("s5")
    assert validate_scan_result(_draft(example_result, base, skipped=BOARD_SKIPS), board_map) == []


# -- consequential designs, writes, payment stops -------------------------------------------------------

def test_a_consequential_design_gets_approval_and_no_read_only_hint(flow_map, example_result):
    find = base_flow_tool(_flow(flow_map, "fl1"), flow_map)
    book = base_flow_tool(_flow(flow_map, "fl2"), flow_map)
    assert book.tool["consequential"] is True and book.tool["requires_end_user_approval"] is True
    assert book.tool["annotations"] == {"readOnlyHint": False}
    assert book.tool["available_on"] == ["/reservation/{id}"]
    assert validate_scan_result(_draft(example_result, find, book), flow_map) == []


def test_a_step_that_sent_a_write_makes_the_tool_consequential(flow_map, example_result):
    flow_map["steps"] += [
        {"id": "s8", "page_id": "p1", "kind": "fill", "css_selector": "#name", "label": "Name", "value": "Dana",
         "request_ids": [], "navigated_to": None},
        {"id": "s9", "page_id": "p1", "kind": "click", "css_selector": "button#send", "label": "Send",
         "value": "", "request_ids": ["r5"], "navigated_to": None}]
    flow_map["flows"].append({
        "id": "fl6", "name": "Send a short note", "why": "Typed a name and pressed Send.", "task": "t6",
        "start_page": "p1", "steps": ["s8", "s9"], "request_ids": ["r5"], "outcome": "completed",
        "stopped_by": None,
        "tool": {"name": "send_short_note", "type": "dom_simulation", "consequential": False,
                 "description": "Send a note.", "inputs": {"name": "s8"}, "fixed": ["s9"], "available_on": ["/"]}})
    base = base_flow_tool(_flow(flow_map, "fl6"), flow_map)
    assert base.tool["consequential"] is True and base.tool["requires_end_user_approval"] is True
    assert base.tool["annotations"] == {"readOnlyHint": False}
    assert base.evidence["request_ids"] == ["r5"]
    # The contact form's field limits come with the input.
    name = base.tool["input_schema"]["properties"]["name"]
    assert name["minLength"] == 3 and name["maxLength"] == 40 and "enum" not in name
    find = base_flow_tool(_flow(flow_map, "fl1"), flow_map)
    book = base_flow_tool(_flow(flow_map, "fl2"), flow_map)
    assert validate_scan_result(_draft(example_result, find, book, base), flow_map) == []


def test_a_cited_form_that_changes_state_turns_the_read_only_hint_off(board_map, example_result):
    # The newsletter box on golden: the input fills a field of a "mutating" form, and the evidence
    # cites that form, so the validator counts its risk.
    for form in board_map["forms"][-2:]:
        form["risk"] = "mutating"
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert base.tool["annotations"] == {"readOnlyHint": False}
    assert base.tool["consequential"] is False  # "mutating" alone does not ask for approval
    base.tool["action"]["steps"].pop()
    base.evidence["step_ids"].remove("s5")
    assert validate_scan_result(_draft(example_result, base, skipped=BOARD_SKIPS), board_map) == []


def test_a_payment_stop_is_consequential_and_ends_before_the_payment_step(payment_map, example_result):
    base = base_flow_tool(_flow(payment_map, "fl4"), payment_map)
    assert base.tool["action"]["steps"] == [{"op": "fill", "selector": "input#voucher-amount", "value": "{{amount}}"}]
    assert base.tool["consequential"] is True and base.tool["requires_end_user_approval"] is True
    assert base.evidence["step_ids"] == ["s6"]
    find = base_flow_tool(_flow(payment_map, "fl1"), payment_map)
    book = base_flow_tool(_flow(payment_map, "fl2"), payment_map)
    skips = [{"target": "r6", "reason": "the payment page; the guard blocked it"}]
    assert validate_scan_result(_draft(example_result, find, book, base, skipped=skips), payment_map) == []


def test_a_flow_that_ends_before_the_payment_button_keeps_its_last_field(payment_map, example_result):
    """A ticket package: the explorer filled the email and did not press Pay, so no step hit the payment page."""
    flow = _flow(payment_map, "fl4")
    flow["steps"], flow["stopped_by"], flow["request_ids"] = flow["steps"][:1], None, []
    base = base_flow_tool(flow, payment_map)
    assert base.tool["action"]["steps"] == [{"op": "fill", "selector": "input#voucher-amount", "value": "{{amount}}"}]
    assert base.tool["consequential"] is True and base.tool["requires_end_user_approval"] is True
    assert not any("payment page" in e for e in validate_scan_result(_draft(example_result, base), payment_map))
    base.tool["action"]["steps"].append({"op": "click", "selector": "button#pay"})
    errors = validate_scan_result(_draft(example_result, base), payment_map)
    assert any("step button#pay comes after the last field of flow fl4" in e for e in errors)


def test_a_flow_that_ends_on_a_box_before_the_payment_button_still_cuts_it(payment_map, example_result):
    """The terms box is the last step and no text field was filled: no before-Send rule holds a tool from it."""
    flow = _flow(payment_map, "fl4")
    flow["steps"], flow["stopped_by"], flow["request_ids"] = flow["steps"][:1], None, []
    next(s for s in payment_map["steps"] if s["id"] == flow["steps"][0])["kind"] = "check"
    assert base_flow_tool(flow, payment_map).tool is None


def test_a_guard_stop_that_no_step_holds_still_cuts_the_last_field(payment_map):
    """The page went to the payment host by itself after the last field: the guard's stop is on the flow only."""
    flow = _flow(payment_map, "fl4")
    flow["steps"] = flow["steps"][:1]
    assert base_flow_tool(flow, payment_map).tool is None


def test_an_irreversible_control_counts_when_no_page_is_known(flow_map):
    # A flow with no start page and a step with no page: the validator then looks at every page's
    # controls, and so does code.
    flow_map["actions"][0]["risk"] = "irreversible"
    flow_map["steps"].append({"id": "s11", "page_id": None, "kind": "click",
                              "css_selector": '[data-testid="check-availability"]', "label": "Check",
                              "value": "", "request_ids": [], "navigated_to": None})
    flow_map["flows"].append({
        "id": "fl8", "name": "Check", "why": "Pressed Check.", "task": "t8", "start_page": None,
        "steps": ["s11"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "check_rooms", "type": "dom_simulation", "consequential": False, "description": "Check.",
                 "inputs": {}, "fixed": ["s11"], "available_on": ["/"]}})
    base = base_flow_tool(_flow(flow_map, "fl8"), flow_map)
    assert base.evidence["page_ids"] == []
    assert base.tool["consequential"] is True and base.tool["annotations"] == {"readOnlyHint": False}
    assert base_errors(base, flow_map) == []


def test_a_navigate_to_where_another_flow_hit_the_payment_page_raises_the_floor(pay_page_map):
    pay_page_map["steps"].append({"id": "s12", "page_id": "p1", "kind": "navigate", "css_selector": "",
                                  "label": "", "value": "", "request_ids": [],
                                  "navigated_to": "http://localhost:3003/pay?order=7"})
    pay_page_map["flows"].append({
        "id": "fl9", "name": "Open the pay page", "why": "Went to /pay.", "task": "t9", "start_page": "p1",
        "steps": ["s12"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "open_pay_page", "type": "dom_simulation", "consequential": False, "description": "Pay.",
                 "inputs": {}, "fixed": ["s12"], "available_on": ["/"]}})
    base = base_flow_tool(_flow(pay_page_map, "fl9"), pay_page_map)
    assert base.tool["consequential"] is True and base.tool["requires_end_user_approval"] is True
    assert base.tool["annotations"] == {"readOnlyHint": False}
    # The navigate itself stays refused: the validator has the last word.
    assert base_errors(base, pay_page_map) == [
        "open_pay_page: navigate /pay?order=7 goes where flow fl4 hit the payment page (s8); end the action "
        "before it, the person pays on the site"]


@pytest.mark.parametrize("selector,label", [
    ("button#cookie-settings", "Open cookie settings"),
    ("button#consent-preferences", "Manage choices"),
    ("a#gdpr-more", "Read more about GDPR"),
    ("button#give-consent", "Continue"),
])
def test_a_cookie_click_that_does_not_close_the_banner_is_not_optional(board_map, selector, label):
    board_map["steps"][2]["css_selector"] = selector
    board_map["steps"][2]["label"] = label
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert [o.step for o in base.optional] == ["s5"]


@pytest.mark.parametrize("selector,label", [
    ("button#CybotCookiebotDialogBodyButtonAccept", "אישור"),
    ("button#consent-reject", "Reject"),
    ("button.close", "Close the cookie notice"),
])
def test_a_click_that_accepts_rejects_or_closes_the_banner_is_optional(board_map, selector, label):
    board_map["steps"][2]["css_selector"] = selector
    board_map["steps"][2]["label"] = label
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert [o.step for o in base.optional] == ["s3", "s5"]


def test_base_errors_keeps_an_error_outside_the_tool(board_map):
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    base.tool["action"]["steps"].pop()
    base.evidence["confidence"] = 2
    assert any("confidence" in e for e in base_errors(base, board_map))


# -- the validator has the last word: base_errors -----------------------------------------------------------

def test_base_errors_is_empty_for_a_clean_tool(flow_map):
    assert base_errors(base_flow_tool(_flow(flow_map, "fl1"), flow_map), flow_map) == []


def test_base_errors_names_the_example_result_click(board_map):
    errors = base_errors(base_flow_tool(_flow(board_map, "fl1"), board_map), board_map)
    assert errors == [f"search_jobs: step {M5} opens one example result (a long number in its selector: 1000001) "
                      "after the tool's inputs; end the tool at the search and make the detail its own tool or a "
                      "skip, or add a review note naming the tool and 1000001"]


def test_base_errors_finds_another_flows_payment_step(payment_map):
    # Golden had this: a job form's button is where another flow hit the payment page.
    payment_map["steps"].append({"id": "s10", "page_id": "p2", "kind": "click", "css_selector": "button#pay",
                                 "label": "Pay", "value": "", "request_ids": [], "navigated_to": None})
    payment_map["flows"].append({
        "id": "fl7", "name": "Press pay", "why": "Pressed Pay.", "task": "t7", "start_page": "p2",
        "steps": ["s10"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "press_pay", "type": "dom_simulation", "consequential": False, "description": "Pay.",
                 "inputs": {}, "fixed": ["s10"], "available_on": ["/reservation/{id}"]}})
    base = base_flow_tool(_flow(payment_map, "fl7"), payment_map)
    assert base.tool["consequential"] is True  # it uses fl4's steps: fl4's floor holds
    assert base_errors(base, payment_map) == [
        "press_pay: step button#pay is where flow fl4 hit the payment page (s7); end the action before it, the "
        "person pays on the site"]


def test_base_errors_of_a_skip_is_empty(flow_map):
    _flow(flow_map, "fl1")["tool"]["type"] = "api_call"
    assert base_errors(base_flow_tool(_flow(flow_map, "fl1"), flow_map), flow_map) == []


# -- what code cannot build: a skip with code's reason ----------------------------------------------------

def test_a_check_step_ends_the_tool_and_asks_for_a_skip(check_map, example_result):
    base = base_flow_tool(_flow(check_map, "fl2"), check_map)
    assert base.tool["action"]["steps"] == [{"op": "fill", "selector": "textarea#note", "value": "{{note}}"}]
    assert base.skip is None
    assert base.also_skip == ("code: flow fl2 has a fixed check step (s6): no manifest step sets a fixed "
                              "checkbox safely, so the tool does only the steps before it")
    find = base_flow_tool(_flow(check_map, "fl1"), check_map)
    # A skip code wrote ("code: ...") does not count for coverage yet; wiring it in is step 3.
    skips = [{"target": "flow fl2", "reason": "the terms box needs a person"}]
    assert validate_scan_result(_draft(example_result, find, base, skipped=skips), check_map) == []


def test_an_input_check_step_becomes_a_boolean_select_step(check_map, example_result):
    fl2 = _flow(check_map, "fl2")
    fl2["tool"]["inputs"] = {"note": "s4", "agree": "s6"}
    fl2["tool"]["fixed"] = ["s5"]
    base = base_flow_tool(fl2, check_map)
    assert base.tool["action"]["steps"] == [{"op": "fill", "selector": "textarea#note", "value": "{{note}}"},
                                            {"op": "select", "selector": "input#terms", "value": "{{agree}}"},
                                            {"op": "click", "selector": "button.book"}]
    assert base.tool["input_schema"]["properties"]["agree"] == {"type": "boolean", "description": "I agree"}
    assert base.also_skip is None
    find = base_flow_tool(_flow(check_map, "fl1"), check_map)
    assert validate_scan_result(_draft(example_result, find, base), check_map) == []


@pytest.mark.parametrize("as_input", [True, False])
def test_a_check_after_the_payment_stop_asks_for_no_check_skip(payment_map, as_input):
    # The tool already ends at the payment step; the validator asks no check skip there either.
    payment_map["steps"].append({"id": "s19", "page_id": "p2", "kind": "check", "css_selector": "input#gift",
                                 "label": "Gift wrap", "value": "true", "request_ids": [], "navigated_to": None})
    fl4 = _flow(payment_map, "fl4")
    fl4["steps"].append("s19")
    if as_input:
        fl4["tool"]["inputs"]["gift"] = "s19"
    else:
        fl4["tool"]["fixed"].append("s19")
    base = base_flow_tool(fl4, payment_map)
    assert base.tool["action"]["steps"] == [{"op": "fill", "selector": "input#voucher-amount", "value": "{{amount}}"}]
    assert base.also_skip is None


def test_a_design_that_is_not_a_dom_simulation_is_skipped(flow_map):
    _flow(flow_map, "fl1")["tool"]["type"] = "api_call"
    base = base_flow_tool(_flow(flow_map, "fl1"), flow_map)
    assert base.tool is None and base.evidence is None
    assert base.skip == "code: flow fl1's design is an api_call; code builds only dom_simulation designs so far"


def test_a_design_with_no_step_left_is_skipped(payment_map):
    flow = _flow(payment_map, "fl4")
    flow["steps"] = ["s7"]  # only the payment step: nothing comes before it
    flow["tool"]["inputs"] = {}
    base = base_flow_tool(flow, payment_map)
    assert base.tool is None
    assert base.skip.startswith("code: flow fl4 has no step a tool can do: s7 (click): the flow hit the payment page")


def test_an_input_that_fills_a_file_box_is_skipped(board_map):
    field = board_map["forms"][-2]["fields"][1]
    field["type"] = "file"
    board_map["forms"][-1]["fields"][1]["type"] = "file"
    board_map["steps"][1]["kind"] = "fill"
    board_map["steps"][1]["css_selector"] = "input#cv"
    field["css_selector"] = "input#cv"
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    assert base.tool is None
    assert base.skip == ("code: flow fl1's input region fills the file box job_region; the loader cannot attach "
                         "a file")


def test_options_the_page_loads_later_give_no_enum(board_map):
    for form in board_map["forms"][-2:]:
        form["fields"][1]["loaded_by_page"] = {"what": "options", "after": ["s"]}
    schema = base_flow_tool(_flow(board_map, "fl1"), board_map).tool["input_schema"]
    assert "enum" not in schema["properties"]["region"]
    assert schema["properties"]["employment_field"]["enum"] == JOB_FIELDS


def test_the_site_map_is_not_changed(board_map):
    before = copy.deepcopy(board_map)
    base = base_flow_tool(_flow(board_map, "fl1"), board_map)
    base.tool["action"]["steps"].clear()
    base.tool["input_schema"]["properties"]["region"]["enum"].clear()
    assert board_map == before


def test_a_flow_that_is_not_a_design_is_refused(flow_map):
    with pytest.raises(ValueError, match="fl3 is not a tool design"):
        base_flow_tool(_flow(flow_map, "fl3"), flow_map)
