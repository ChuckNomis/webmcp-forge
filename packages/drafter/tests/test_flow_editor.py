"""Phase 4: the agent as editor of the explorer's flows (read tools, prompt, validator, unit flow)."""

import copy
import json

import pytest

from fakes import ScriptedChatModel, call, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.prompts import CHECKLIST_SECTION, EXPERIMENTS_SECTION, RESCAN_SECTION, SITE_KINDS_SECTION, SYSTEM_PROMPT, UNIT_PROMPT, system_prompt, unit_prompt
from webmcp_forge_drafter.site_index import OPTIONAL_FILE_WORDS, SiteIndex
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import validate_scan_result
from test_unit_flow import NO_EDITS, SUMMARY, unit_answers
from webmcp_forge_schema import validate_doc

S1 = "div:nth-of-type(2) > form > select"  # positional, as the explorer's step script writes a last resort
S3 = "div:nth-of-type(2) > form > button"

STEPS = [
    {"id": "s1", "page_id": "p1", "kind": "select", "css_selector": S1, "label": "Room type",
     "value": "double", "request_ids": [], "navigated_to": None},
    {"id": "s2", "page_id": "p1", "kind": "click", "css_selector": "button#cookie-accept", "label": "Accept",
     "value": "", "request_ids": [], "navigated_to": None},
    {"id": "s3", "page_id": "p1", "kind": "click", "css_selector": S3, "label": "Find rooms",
     "value": "", "request_ids": [], "navigated_to": None},
    {"id": "s4", "page_id": "p2", "kind": "fill", "css_selector": "textarea#note", "label": "Note",
     "value": "", "request_ids": [], "navigated_to": None},
    {"id": "s5", "page_id": "p2", "kind": "click", "css_selector": "button.book", "label": "Book",
     "value": "", "request_ids": [], "navigated_to": None},
]
FLOWS = [
    {"id": "fl1", "name": "Find rooms by type", "why": "Picked a room type and searched.", "task": "t1",
     "start_page": "p1", "steps": ["s1", "s2", "s3"], "request_ids": [], "outcome": "completed",
     "stopped_by": None,
     "tool": {"name": "find_rooms_by_type", "type": "dom_simulation", "consequential": False,
              "description": "Pick a room type and search.", "inputs": {"room_type": "s1"},
              "fixed": ["s2", "s3"], "available_on": ["/"]}},
    {"id": "fl2", "name": "Book a room with a note", "why": "Wrote a note and pressed Book.", "task": "t2",
     "start_page": "p2", "steps": ["s4", "s5"], "request_ids": [], "outcome": "completed",
     "stopped_by": None,
     "tool": {"name": "book_room_with_note", "type": "dom_simulation", "consequential": True,
              "description": "Book the room with a note.", "inputs": {"note": "s4"},
              "fixed": ["s5"], "available_on": ["/reservation/{id}"]}},
    {"id": "fl3", "name": "Look at the admin page", "why": "Stopped at the login.", "task": "t3",
     "start_page": "p1", "steps": ["s1"], "request_ids": [], "outcome": "unfinished", "stopped_by": None},
]

FIND = {
    "name": "find_rooms_by_type",
    "description": "Pick a room type in the search box and show the rooms of that type.",
    "input_schema": {"type": "object", "properties": {"room_type": {"type": "string",
                                                                    "description": "Room type as the site shows it"}},
                     "required": ["room_type"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True},
    "consequential": False,
    "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": S1, "value": "{{room_type}}"},
                                                   {"op": "click", "selector": S3}]},
    "available_on": ["/"],
}
BOOK = {
    "name": "book_room_with_note",
    "description": "Book the open room and add a note for the host. The person confirms first.",
    "input_schema": {"type": "object", "properties": {"note": {"type": "string", "description": "Note for the host"}},
                     "required": ["note"], "additionalProperties": False},
    "annotations": {},
    "consequential": True,
    "requires_end_user_approval": True,
    "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": "textarea#note", "value": "{{note}}"},
                                                   {"op": "click", "selector": "button.book"}]},
    "available_on": ["/reservation/{id}"],
}


def _evidence(page, flow, steps):
    return {"page_ids": [page], "form_ids": [], "action_ids": [], "request_ids": [], "flow_ids": [flow],
            "step_ids": steps, "tier_reason": "Built from the explorer's checked flow design.", "confidence": 0.8}


@pytest.fixture
def flow_map(site_map):
    doc = copy.deepcopy(site_map)
    doc["steps"] = copy.deepcopy(STEPS)
    doc["flows"] = copy.deepcopy(FLOWS)
    assert validate_doc("site-map", doc) == []
    return doc


@pytest.fixture
def flow_result(example_result):
    doc = copy.deepcopy(example_result)
    doc["manifest"]["tools"] += [copy.deepcopy(FIND), copy.deepcopy(BOOK)]
    doc["evidence"]["find_rooms_by_type"] = _evidence("p1", "fl1", ["s1", "s3"])
    doc["evidence"]["book_room_with_note"] = _evidence("p2", "fl2", ["s4", "s5"])
    return doc


def tools_by_name(site_map):
    return {t.name: t for t in make_tools(SiteIndex(site_map))}


# -- read-only tools -----------------------------------------------------------------------------

def test_a_scanner_map_gets_no_flow_tools_and_the_same_overview(site_map):
    names = list(tools_by_name(site_map))
    assert "list_flows" not in names and "get_flow" not in names and "get_step" not in names
    overview = SiteIndex(site_map).overview()
    assert "flows" not in overview and "steps" not in overview


def test_a_map_with_flows_gets_the_flow_tools(flow_map):
    names = list(tools_by_name(flow_map))
    assert names[-3:] == ["list_flows", "get_flow", "get_step"]


def test_overview_counts_flows_and_steps(flow_map):
    overview = SiteIndex(flow_map).overview()
    assert overview["steps"] == 5
    assert overview["flows"] == {"total": 3, "tool_designs": 2,
                                 "by_outcome": {"completed": 2, "unfinished": 1}}


def test_list_flows_shows_each_flow_and_its_design_in_short(flow_map):
    rows = json.loads(tools_by_name(flow_map)["list_flows"].invoke({}))
    assert [r["id"] for r in rows] == ["fl1", "fl2", "fl3"]
    assert rows[0]["outcome"] == "completed" and rows[0]["steps"] == ["s1", "s2", "s3"]
    assert rows[0]["tool"] == {"name": "find_rooms_by_type", "type": "dom_simulation", "consequential": False}
    assert rows[0]["use"] == "design"
    assert "tool" not in rows[2] and rows[2]["use"] == "evidence"


def test_get_flow_has_the_steps_in_order_and_suggested_steps(flow_map):
    out = json.loads(tools_by_name(flow_map)["get_flow"].invoke({"id": "fl1"}))
    assert [s["id"] for s in out["step_details"]] == ["s1", "s2", "s3"]
    assert out["step_details"][0]["css_selector"] == S1
    assert out["tool"]["inputs"] == {"room_type": "s1"}
    assert out["suggested_steps"] == [
        {"op": "select", "selector": S1, "value": "{{room_type}}"},
        {"op": "click", "selector": "button#cookie-accept"},
        {"op": "click", "selector": S3},
    ]
    assert out["suggested_steps_from"] == ["s1", "s2", "s3"]
    assert out["start_route"] == "/"


def test_list_flows_and_get_flow_show_same_as(flow_map):
    # #245: the explorer did the same task on a second item; the copy points at the flow with the tool.
    flow_map["flows"][2]["same_as"] = "fl1"
    assert validate_doc("site-map", flow_map) == []
    tools = tools_by_name(flow_map)
    rows = json.loads(tools["list_flows"].invoke({}))
    assert rows[2]["same_as"] == "fl1" and "same_as" not in rows[0]
    assert json.loads(tools["get_flow"].invoke({"id": "fl3"}))["same_as"] == "fl1"


def test_get_flow_and_get_step_unknown_ids(flow_map):
    tools = tools_by_name(flow_map)
    assert json.loads(tools["get_flow"].invoke({"id": "fl9"})) == {"error": "unknown id fl9"}
    assert json.loads(tools["get_step"].invoke({"id": "s9"})) == {"error": "unknown id s9"}
    assert json.loads(tools["get_step"].invoke({"id": "s4"}))["css_selector"] == "textarea#note"


def test_search_finds_flows_and_steps(flow_map):
    hits = json.loads(tools_by_name(flow_map)["search_site"].invoke({"text": "room type"}))
    assert {"type": "flow", "id": "fl1", "label": "Find rooms by type"} in hits
    assert any(h["type"] == "step" and h["id"] == "s1" for h in hits)


# -- validator -----------------------------------------------------------------------------------

def test_a_draft_built_from_the_designs_is_clean(flow_map, flow_result):
    assert validate_scan_result(flow_result, flow_map) == []


def test_a_recorded_step_selector_is_accepted_even_if_positional(flow_map, flow_result):
    errors = validate_scan_result(flow_result, flow_map)
    assert not any(S1 in e for e in errors)


def test_a_positional_selector_that_was_never_recorded_is_still_refused(flow_map, flow_result):
    flow_result["manifest"]["tools"][-2]["action"]["steps"][1]["selector"] = "div:nth-of-type(3) > form > button"
    errors = validate_scan_result(flow_result, flow_map)
    assert "find_rooms_by_type: selector div:nth-of-type(3) > form > button is not CSS-only" in errors


def test_a_selector_not_in_steps_or_scan_is_refused(flow_map, flow_result):
    flow_result["manifest"]["tools"][-2]["action"]["steps"][1]["selector"] = "button.find"
    errors = validate_scan_result(flow_result, flow_map)
    assert "find_rooms_by_type: selector button.find not in site-map" in errors


def test_step_selectors_count_only_for_dom_simulation(flow_map):
    assert "textarea#note" not in SiteIndex(flow_map).all_css_selectors()
    assert "textarea#note" in SiteIndex(flow_map).step_css_selectors()


def test_evidence_flow_and_step_ids_must_exist_and_be_the_right_kind(flow_map, flow_result):
    flow_result["evidence"]["find_rooms_by_type"]["flow_ids"] = ["fl9", "s1"]
    flow_result["evidence"]["find_rooms_by_type"]["step_ids"] = ["fl1"]
    errors = validate_scan_result(flow_result, flow_map)
    assert "find_rooms_by_type: evidence id fl9 not in site-map" in errors
    assert "find_rooms_by_type: evidence id s1 in flow_ids is not a flow" in errors
    assert "find_rooms_by_type: evidence id fl1 in step_ids is not a step" in errors


def test_the_schema_takes_flow_and_step_ids_only_as_lists(flow_map, flow_result):
    assert validate_doc("scan-result", flow_result) == []
    flow_result["evidence"]["find_rooms_by_type"]["flow_ids"] = "fl1"
    assert validate_doc("scan-result", flow_result) != []


def test_a_scanner_draft_needs_no_flow_ids(site_map, example_result):
    assert validate_scan_result(example_result, site_map) == []
    assert "flow_ids" not in json.dumps(example_result)


def test_a_completed_design_needs_a_tool_or_a_skip(flow_map, flow_result):
    flow_result["manifest"]["tools"] = [t for t in flow_result["manifest"]["tools"]
                                        if t["name"] != "find_rooms_by_type"]
    del flow_result["evidence"]["find_rooms_by_type"]
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("scan-result: flow fl1 (Find rooms by type) has a tool design "
                            "(find_rooms_by_type) and no tool and no skipped entry") for e in errors)
    assert not any("fl3" in e for e in errors)  # an unfinished flow is evidence only
    flow_result["skipped"].append({"target": "flow fl1", "reason": "the search box is gone"})
    assert validate_scan_result(flow_result, flow_map) == []


def test_each_page_a_cited_flow_read_needs_a_tool_or_a_skip(flow_map, flow_result):
    # A list read on p1, then a detail read on p2: the tool that keeps only one page loses the other read.
    flow_map["steps"] += [
        {"id": "s6", "page_id": "p1", "kind": "extract", "css_selector": "h1", "label": "List",
         "value": "Rooms", "request_ids": [], "navigated_to": None},
        {"id": "s7", "page_id": "p2", "kind": "extract", "css_selector": "h2", "label": "Detail",
         "value": "Double", "request_ids": [], "navigated_to": None}]
    flow_map["flows"][0]["steps"] += ["s6", "s7"]
    want = "scan-result: flow fl1 (Find rooms by type) reads on page p2 (s7)"
    assert [e for e in validate_scan_result(flow_result, flow_map) if "reads on page" in e][0].startswith(want)
    flow_result["skipped"].append({"target": "flow fl1, page p2", "reason": "the detail read needs a fixed room"})
    assert validate_scan_result(flow_result, flow_map) == []
    flow_result["skipped"].pop()
    flow_result["evidence"]["book_room_with_note"]["step_ids"].append("s7")  # cites fl2, not fl1: no cover
    assert any(e.startswith(want) for e in validate_scan_result(flow_result, flow_map))
    flow_result["evidence"]["find_rooms_by_type"]["step_ids"].append("s7")
    assert validate_scan_result(flow_result, flow_map) == []
    # a merge cleared page_ids and step_ids (leftovers.join_duplicate): the route still offers it there
    flow_result["evidence"]["find_rooms_by_type"].update(page_ids=[], step_ids=[])
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["available_on"] = ["/", flow_map["pages"][1]["route_template"]]
    assert not [e for e in validate_scan_result(flow_result, flow_map) if "reads on page" in e]
    # code moved the read to a tool that does not cite fl1 (choice_reads.drop_shadowed_reads): same selector
    find["available_on"] = ["/"]
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    assert any(e.startswith(want) for e in validate_scan_result(flow_result, flow_map))
    book["action"]["steps"].append({"op": "extract", "selector": "h2"})
    assert not [e for e in validate_scan_result(flow_result, flow_map) if "reads on page" in e]


def test_a_code_skip_never_stands_for_a_flow_skip(flow_map, flow_result):
    # A skip code wrote (reason "code: ...", auth_skips.py) names fl1 but decides nothing.
    flow_result["manifest"]["tools"] = [t for t in flow_result["manifest"]["tools"]
                                        if t["name"] != "find_rooms_by_type"]
    del flow_result["evidence"]["find_rooms_by_type"]
    flow_result["skipped"].append({"target": "flow fl1", "reason": "code: the search box is gone"})
    assert any("flow fl1 (Find rooms by type) has a tool design" in e
               for e in validate_scan_result(flow_result, flow_map))


def test_a_tool_never_lowers_the_design_consequential(flow_map, flow_result):
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["consequential"] = False
    del book["requires_end_user_approval"]
    errors = validate_scan_result(flow_result, flow_map)
    assert ("book_room_with_note: flow fl2's tool design is consequential; keep consequential: true "
            "and requires_end_user_approval: true") in errors


def test_a_recorded_step_that_sent_a_write_needs_approval_or_a_note(flow_map, flow_result):
    flow_map["steps"][2]["request_ids"] = ["r5"]  # "Find rooms" sent POST /api/message
    errors = validate_scan_result(flow_result, flow_map)
    assert (f"find_rooms_by_type: step {S3} sent a write (POST /api/message); mark the tool consequential "
            "or add a review note naming it") in errors
    assert "find_rooms_by_type: readOnlyHint true on a tool that changes state" in errors
    flow_result["manifest"]["tools"][-2]["annotations"] = {}
    flow_result["review_notes"].append("find_rooms_by_type: the search also posts a small log entry")
    assert validate_scan_result(flow_result, flow_map) == []


def test_a_recorded_step_the_guard_blocked_as_irreversible_needs_consequential(flow_map, flow_result):
    blocked = {**copy.deepcopy(flow_map["requests"][4]), "id": "r6", "triggered_by": "step:s3",
               "role": "blocked", "blocked_reason": "block_irreversible", "not_sent": True}
    flow_map["requests"].append(blocked)
    flow_map["steps"][2]["request_ids"] = ["r6"]
    flow_result["review_notes"].append("find_rooms_by_type: posts")
    flow_result["manifest"]["tools"][-2]["annotations"] = {}
    errors = validate_scan_result(flow_result, flow_map)
    assert "find_rooms_by_type: irreversible evidence needs consequential and requires_end_user_approval" in errors


# -- prompt --------------------------------------------------------------------------------------

def test_a_scanner_map_keeps_the_old_prompts(site_map):
    # The rescan section (#56) is for every map; the editor section only for an explorer's.
    assert system_prompt(site_map) == (SYSTEM_PROMPT + RESCAN_SECTION + EXPERIMENTS_SECTION + CHECKLIST_SECTION
                                       + SITE_KINDS_SECTION)
    assert unit_prompt(site_map) == UNIT_PROMPT + RESCAN_SECTION + EXPERIMENTS_SECTION + CHECKLIST_SECTION


def test_a_map_with_flows_adds_the_editor_section(flow_map):
    for prompt in (system_prompt(flow_map), unit_prompt(flow_map)):
        assert "## Flows from the explorer: you are the editor" in prompt
        for phrase in ("list_flows", "get_flow", "suggested_steps", "exactly as recorded",
                       "never lower", "evidence only", "flow_ids", "Merge duplicates",
                       "blocked as\n     irreversible or payment needs consequential",
                       "outcome stopped_at_payment", "Never click the step that hit the payment page",
                       "that is a design input is a select step in suggested_steps",
                       "A FIXED check step (not an input) is never in", "Never click a box",
                       "counts only on the route where it\n     was recorded", "even one that does not\n     cite the flow",
                       "`input_fields`", "make the input an enum of the option values", "`instance_specific`",
                       "end it at the submit"):
            assert phrase in prompt


# -- agent runs (scripted model) -----------------------------------------------------------------

def test_single_flow_reads_flows_and_drafts_from_the_designs(flow_map, flow_result):
    llm = ScriptedChatModel(responses=[call("list_flows", {}), call("get_flow", {"id": "fl1"}),
                                       final(flow_result)])
    run = run_agent(flow_map, llm, model_name="m")
    assert run.errors == []
    assert {"find_rooms_by_type", "book_room_with_note"} <= {t.name for t in run.result.manifest.tools}
    assert run.result.evidence["find_rooms_by_type"].flow_ids == ["fl1"]
    assert "list_flows" in [t.name for t in llm.bound_tools]
    system = next(m for m in llm.calls[0] if m.type == "system").content
    assert "## Flows from the explorer: you are the editor" in system
    tool_answer = next(m for m in llm.calls[1] if m.type == "tool").content
    assert "find_rooms_by_type" in tool_answer


def test_single_flow_on_a_scanner_map_offers_no_flow_tools(site_map, example_result):
    llm = ScriptedChatModel(responses=[final(example_result)])
    run = run_agent(site_map, llm, model_name="m")
    assert run.errors == []
    assert "list_flows" not in [t.name for t in llm.bound_tools]
    system = next(m for m in llm.calls[0] if m.type == "system").content
    assert system == SYSTEM_PROMPT + RESCAN_SECTION + EXPERIMENTS_SECTION + CHECKLIST_SECTION + SITE_KINDS_SECTION


def _flow_answer(tool, evidence):
    return {"tools": [tool], "evidence": {tool["name"]: evidence}, "review_notes": [], "skipped": []}


def test_unit_flow_gives_each_design_its_own_unit(flow_map, flow_result, site_map, example_result):
    answers = unit_answers(site_map, example_result)  # u1..u7, the scanner's units
    answers["u8"] = _flow_answer(copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"]))
    answers["u9"] = _flow_answer(copy.deepcopy(BOOK), _evidence("p2", "fl2", ["s4", "s5"]))
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, 10)], NO_EDITS]
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(flow_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    assert list(run.sections)[-3:] == ["u8", "u9", "merge"]
    names = [t.name for t in run.result.manifest.tools]
    assert "find_rooms_by_type" in names and "book_room_with_note" in names
    u8 = [m for m in run.sections["u8"] if m.type == "human"][0].content
    assert "Your unit: u8 (flow) flow fl1 Find rooms by type" in u8
    assert "suggested_steps" in u8 and S1 in u8
    system = next(m for m in llm.calls[8] if m.type == "system").content
    assert "## Flows from the explorer: you are the editor" in system


def test_unit_flow_sends_a_flow_unit_with_no_tool_back(flow_map, site_map, example_result):
    answers = unit_answers(site_map, example_result)
    answers["u8"] = _flow_answer(copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"]))
    answers["u9"] = _flow_answer(copy.deepcopy(BOOK), _evidence("p2", "fl2", ["s4", "s5"]))
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, 8)],
                 call("UnitResult", {}), call("UnitResult", answers["u8"]),
                 call("UnitResult", answers["u9"]), NO_EDITS]
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(flow_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    repair = [m for m in run.sections["u8"] if m.type == "human"][-1].content
    assert "Validation failed" in repair and "flow fl1 (Find rooms by type) has a tool design" in repair


def test_unit_flow_on_a_scanner_map_has_no_flow_units(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, 8)], NO_EDITS]
    run = run_units_agent(site_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    assert run.errors == [] and list(run.sections)[-2:] == ["u7", "merge"]


# -- review fixes: the consequential floor follows the footprint ------------------------------------

def test_an_uncited_copy_of_a_consequential_design_is_refused(flow_map, flow_result):
    """A tool that copies fl2's Book steps, does not cite fl2 and skips the flow still needs approval."""
    tools = flow_result["manifest"]["tools"]
    book = next(t for t in tools if t["name"] == "book_room_with_note")
    book["name"] = "add_note_to_room"
    book["consequential"] = False
    del book["requires_end_user_approval"]
    ev = flow_result["evidence"].pop("book_room_with_note")
    del ev["flow_ids"]
    flow_result["evidence"]["add_note_to_room"] = ev
    flow_result["skipped"].append({"target": "flow fl2", "reason": "made by hand instead"})
    errors = validate_scan_result(flow_result, flow_map)
    assert ("add_note_to_room: uses the steps of flow fl2 (its selectors or its write request), whose tool "
            "design is consequential; keep consequential: true and requires_end_user_approval: true") in errors


def test_an_api_call_on_a_consequential_design_write_request_gets_the_floor(flow_map, flow_result):
    flow_map["flows"][1]["request_ids"] = ["r5"]  # fl2 sent POST /api/message
    msg = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    msg["consequential"] = False
    del msg["requires_end_user_approval"]
    flow_result["review_notes"].append("send_contact_message: sends a message to the owner")
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("send_contact_message: uses the steps of flow fl2") for e in errors)


def test_a_tool_sharing_only_a_banner_click_with_a_consequential_design_is_not_held(flow_map, flow_result):
    """Only the design's commit steps (its last click, steps that sent a write) mark a tool as using it."""
    flow_map["flows"][1]["steps"] = ["s2", "s4", "s5"]  # fl2 also clicked the cookie banner first
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"].insert(0, {"op": "click", "selector": "button#cookie-accept"})
    assert validate_scan_result(flow_result, flow_map) == []


# -- review fixes: a positional step selector only where it was recorded -----------------------------

def test_a_positional_step_selector_is_refused_on_another_route(flow_map, flow_result):
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["available_on"] = ["/reservation/{id}"]
    errors = validate_scan_result(flow_result, flow_map)
    assert (f"find_rooms_by_type: positional selector {S1} was recorded as select s1 on /; it is accepted "
            "only for a select or fill step on that route (this step runs on /reservation/{id})") in errors
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S3} was recorded as click s3 on /")
               for e in errors)


def test_a_positional_step_selector_needs_a_matching_op(flow_map, flow_result):
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "click", "selector": S1}, {"op": "click", "selector": S3}]
    find["input_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    errors = validate_scan_result(flow_result, flow_map)
    assert (f"find_rooms_by_type: positional selector {S1} was recorded as select s1 on /; it is accepted "
            "only for a select or fill step on that route (this step runs on /)") in errors


def test_a_positional_step_selector_needs_available_on(flow_map, flow_result):
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    del find["available_on"]
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S1} was recorded as select s1 on /")
               and e.endswith("(this step runs on every page: set available_on)") for e in errors)


def test_a_positional_step_selector_after_a_navigate_counts_on_the_new_route(flow_map, flow_result):
    flow_map["steps"][3]["css_selector"] = "div:nth-of-type(3) > textarea"  # s4, recorded on p2
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["available_on"] = ["/"]
    book["action"]["steps"] = [{"op": "navigate", "url": "/reservation/1"},
                               {"op": "fill", "selector": "div:nth-of-type(3) > textarea", "value": "{{note}}"},
                               {"op": "click", "selector": "button.book"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("positional selector" in e for e in errors)


def _jobs_family(flow_map, flow_result, s1=S1, s3=S3):
    """Two job pages, /jobs/a/ and /jobs/b/; the search steps s1 and s3 recorded on /jobs/a/; the
    tool offered on the family /jobs/{slug}/."""
    for pid, route in (("p4", "/jobs/a/"), ("p5", "/jobs/b/")):
        page = copy.deepcopy(flow_map["pages"][0])
        page.update(id=pid, url=f"http://localhost:3003{route}", route_template=route)
        flow_map["pages"].append(page)
    for st, sel in ((flow_map["steps"][0], s1), (flow_map["steps"][2], s3)):
        st.update(page_id="p4", css_selector=sel)
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"][0]["selector"], find["action"]["steps"][1]["selector"] = s1, s3
    find["available_on"] = ["/jobs/{slug}/"]
    return find


def test_a_positional_step_selector_is_refused_on_a_family_route(flow_map, flow_result):
    """/jobs/{slug}/ also covers job pages nobody saw; a positional path may mean another element there."""
    _jobs_family(flow_map, flow_result)
    errors = validate_scan_result(flow_result, flow_map)
    assert (f"find_rooms_by_type: positional selector {S1} runs on /jobs/{{slug}}/, a route that also covers "
            "pages the explorer did not see; it is accepted only on the routes where it was recorded: use a "
            "pure CSS selector, or list those routes") in errors
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S3} runs on /jobs/{{slug}}/") for e in errors)


def test_a_pure_css_step_selector_is_fine_on_a_family_route(flow_map, flow_result):
    _jobs_family(flow_map, flow_result, s1="select#room-type", s3="button#find-rooms")
    errors = validate_scan_result(flow_result, flow_map)
    family = [e for e in errors if "is a family route" in e]
    assert not any("positional selector" in e or ("available_on" in e and e not in family) for e in errors), errors
    # recorded on /jobs/a/ only: the family route itself is not proven (#262)
    assert [e.split(",")[0] for e in family] == ["find_rooms_by_type: available_on /jobs/{slug}/ is a family route"]


def test_a_positional_step_selector_is_fine_on_the_literal_route_it_was_recorded_on(flow_map, flow_result):
    find = _jobs_family(flow_map, flow_result)
    find["available_on"] = ["/jobs/a/"]
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("positional selector" in e for e in errors), errors


def _click_then_positional(flow_map, flow_result, available_on):
    """On /jobs/a/ a pure CSS click (s3, button#apply) went to /apply/; the positional select s1 was
    recorded there. The tool clicks, then selects."""
    find = _jobs_family(flow_map, flow_result, s3="button#apply")
    page = copy.deepcopy(flow_map["pages"][0])
    page.update(id="p6", url="http://localhost:3003/apply/", route_template="/apply/")
    flow_map["pages"].append(page)
    flow_map["steps"][2]["navigated_to"] = "http://localhost:3003/apply/"
    flow_map["steps"][0]["page_id"] = "p6"
    find["action"]["steps"] = [{"op": "click", "selector": "button#apply"},
                               {"op": "select", "selector": S1, "value": "{{room_type}}"}]
    find["available_on"] = available_on


def test_a_click_that_moved_does_not_free_a_family_route(flow_map, flow_result):
    """The click went to /apply/ from /jobs/a/, but a job page nobody saw may not go there: the family
    route stays, so a positional selector after the click is still refused."""
    _click_then_positional(flow_map, flow_result, ["/jobs/{slug}/"])
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S1} runs on /jobs/{{slug}}/, a route that "
                            "also covers pages the explorer did not see") for e in errors), errors


def test_a_click_that_moved_from_a_literal_route_still_counts_where_it_went(flow_map, flow_result):
    _click_then_positional(flow_map, flow_result, ["/jobs/a/"])
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("positional selector" in e for e in errors), errors


# -- review fixes: stopped_at_payment designs ------------------------------------------------------

PAY_STEPS = [
    {"id": "s6", "page_id": "p2", "kind": "fill", "css_selector": "input#voucher-amount", "label": "Amount",
     "value": "50", "request_ids": [], "navigated_to": None},
    {"id": "s7", "page_id": "p2", "kind": "click", "css_selector": "button#pay", "label": "Pay",
     "value": "", "request_ids": ["r6"], "navigated_to": None},
]
PAY_FLOW = {
    "id": "fl4", "name": "Buy a gift voucher", "why": "Typed an amount and pressed Pay; the payment page was blocked.",
    "task": "t4", "start_page": "p2", "steps": ["s6", "s7"], "request_ids": ["r6"],
    "outcome": "stopped_at_payment", "stopped_by": "blocked secure.payplus.co.il",
    "tool": {"name": "buy_gift_voucher", "type": "dom_simulation", "consequential": False,
             "description": "Buy a gift voucher.", "inputs": {"amount": "s6"}, "fixed": ["s7"],
             "available_on": ["/reservation/{id}"]}}
VOUCHER = {
    "name": "prepare_gift_voucher",
    "description": "Type the voucher amount; the person then pays on the site. The person confirms first.",
    "input_schema": {"type": "object", "properties": {"amount": {"type": "string", "description": "Amount"}},
                     "required": ["amount"], "additionalProperties": False},
    "annotations": {},
    "consequential": True,
    "requires_end_user_approval": True,
    "action": {"type": "dom_simulation",
               "steps": [{"op": "fill", "selector": "input#voucher-amount", "value": "{{amount}}"}]},
    "available_on": ["/reservation/{id}"],
}


@pytest.fixture
def payment_map(flow_map):
    blocked = {**copy.deepcopy(flow_map["requests"][4]), "id": "r6", "method": "GET",
               "url": "https://secure.payplus.co.il/pay", "path_template": "/pay", "triggered_by": "step:s7",
               "role": "blocked", "blocked_reason": "block_payment", "not_sent": True, "status": 0}
    flow_map["requests"].append(blocked)
    flow_map["steps"] += copy.deepcopy(PAY_STEPS)
    flow_map["flows"].append(copy.deepcopy(PAY_FLOW))
    assert validate_doc("site-map", flow_map) == []
    return flow_map


@pytest.fixture
def payment_result(flow_result):
    flow_result["manifest"]["tools"].append(copy.deepcopy(VOUCHER))
    flow_result["evidence"]["prepare_gift_voucher"] = _evidence("p2", "fl4", ["s6"])
    flow_result["skipped"].append({"target": "r6", "reason": "the payment page; the guard blocked it"})
    return flow_result


def test_a_stopped_at_payment_flow_with_a_tool_is_a_design(payment_map):
    tools = tools_by_name(payment_map)
    row = next(r for r in json.loads(tools["list_flows"].invoke({})) if r["id"] == "fl4")
    assert row["use"] == "design"
    out = json.loads(tools["get_flow"].invoke({"id": "fl4"}))
    assert out["suggested_steps"] == [{"op": "fill", "selector": "input#voucher-amount", "value": "{{amount}}"}]
    assert out["left_out"] == ["s7 (click): the flow hit the payment page here (blocked secure.payplus.co.il); "
                               "the tool ends before it, the person pays on the site"]
    assert SiteIndex(payment_map).overview()["flows"]["tool_designs"] == 3


def test_a_tool_from_a_stopped_at_payment_design_is_clean(payment_map, payment_result):
    assert validate_scan_result(payment_result, payment_map) == []


def test_a_stopped_at_payment_design_needs_a_tool_or_a_skip(payment_map, payment_result):
    payment_result["manifest"]["tools"].pop()
    del payment_result["evidence"]["prepare_gift_voucher"]
    errors = validate_scan_result(payment_result, payment_map)
    assert any(e.startswith("scan-result: flow fl4 (Buy a gift voucher) has a tool design (buy_gift_voucher) "
                            "and no tool and no skipped entry") for e in errors)


def test_a_tool_from_a_stopped_at_payment_design_must_be_consequential(payment_map, payment_result):
    voucher = payment_result["manifest"]["tools"][-1]
    voucher["consequential"] = False
    del voucher["requires_end_user_approval"]
    errors = validate_scan_result(payment_result, payment_map)
    assert ("prepare_gift_voucher: flow fl4 stopped at payment; a tool from it needs consequential: true "
            "and requires_end_user_approval: true") in errors


def test_a_tool_from_a_stopped_at_payment_design_ends_before_the_payment_step(payment_map, payment_result):
    payment_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "click", "selector": "button#pay"})
    errors = validate_scan_result(payment_result, payment_map)
    assert ("prepare_gift_voucher: step button#pay is where flow fl4 hit the payment page (s7); end the action "
            "before it, the person pays on the site") in errors


def test_an_uncited_tool_that_clicks_the_payment_step_is_held_too(payment_map, payment_result):
    voucher = payment_result["manifest"]["tools"][-1]
    voucher["action"]["steps"].append({"op": "click", "selector": "button#pay"})
    del payment_result["evidence"]["prepare_gift_voucher"]["flow_ids"]
    payment_result["skipped"].append({"target": "flow fl4", "reason": "made by hand"})
    errors = validate_scan_result(payment_result, payment_map)
    assert any(e.startswith("prepare_gift_voucher: step button#pay is where flow fl4 hit the payment page")
               for e in errors)


def test_a_payment_design_gets_its_own_unit(payment_map):
    from webmcp_forge_drafter.unit_flow import flow_units
    assert [u.flow_id for u in flow_units(payment_map, 8)] == ["fl1", "fl2", "fl4"]


# -- review fixes: a check step is never a click ------------------------------------------------------

@pytest.fixture
def check_map(flow_map):
    flow_map["steps"].append({"id": "s6", "page_id": "p2", "kind": "check", "css_selector": "input#terms",
                              "label": "I agree", "value": "on", "request_ids": [], "navigated_to": None})
    fl2 = flow_map["flows"][1]
    fl2["steps"] = ["s4", "s6", "s5"]
    fl2["tool"]["fixed"] = ["s6", "s5"]
    return flow_map


def test_a_check_step_is_left_out_not_clicked(check_map):
    out = json.loads(tools_by_name(check_map)["get_flow"].invoke({"id": "fl2"}))
    assert {"op": "click", "selector": "input#terms"} not in out["suggested_steps"]
    assert out["suggested_steps_from"] == ["s4"]
    assert out["left_out"] == ["s6 (check): a fixed box, no safe manifest step: a click toggles it and can turn "
                               "a wanted value off, and a select step sets a box only from a true/false input; the "
                               "tool ends before it, and the flow needs a skip that names fl2",
                               "s5 (click): after the check step s6"]


def test_a_design_with_a_check_step_needs_a_skip(check_map, flow_result):
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"] = book["action"]["steps"][:1]  # the steps before the check
    errors = validate_scan_result(flow_result, check_map)
    assert any(e.startswith("scan-result: flow fl2 (Book a room with a note) has a fixed check step (s6)")
               for e in errors)
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    assert validate_scan_result(flow_result, check_map) == []


def test_a_click_on_a_recorded_check_step_is_refused(check_map, flow_result):
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"].insert(1, {"op": "click", "selector": "input#terms"})
    errors = validate_scan_result(flow_result, check_map)
    assert ("book_room_with_note: step input#terms was recorded as a check (s6); a click toggles the box and "
            "can turn a wanted value off; leave it out") in errors


# -- #264: a check step that is a design input is a select step (the loader sets a box from true/false) --

@pytest.fixture
def check_input_map(check_map):
    fl2 = check_map["flows"][1]
    fl2["tool"]["inputs"] = {"note": "s4", "agree": "s6"}
    fl2["tool"]["fixed"] = ["s5"]
    return check_map


def _book_with_box(flow_result, selector="input#terms"):
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["input_schema"]["properties"]["agree"] = {"type": "boolean", "description": "I agree"}
    book["input_schema"]["required"].append("agree")
    book["action"]["steps"].insert(1, {"op": "select", "selector": selector, "value": "{{agree}}"})
    flow_result["evidence"]["book_room_with_note"]["step_ids"] = ["s4", "s6", "s5"]
    return book


def test_an_input_check_step_is_a_select_step(check_input_map):
    out = json.loads(tools_by_name(check_input_map)["get_flow"].invoke({"id": "fl2"}))
    assert out["suggested_steps"] == [{"op": "fill", "selector": "textarea#note", "value": "{{note}}"},
                                      {"op": "select", "selector": "input#terms", "value": "{{agree}}"},
                                      {"op": "click", "selector": "button.book"}]
    assert "left_out" not in out


def test_a_tool_that_sets_an_input_check_step_needs_no_skip(check_input_map, flow_result):
    _book_with_box(flow_result)
    assert validate_scan_result(flow_result, check_input_map) == []


def test_a_select_on_a_positional_check_step_is_accepted_on_its_route(check_input_map, flow_result):
    sel = "div:nth-of-type(3) > input"
    check_input_map["steps"][-1]["css_selector"] = sel
    _book_with_box(flow_result, sel)
    assert validate_scan_result(flow_result, check_input_map) == []


@pytest.mark.parametrize("sel", ["input#terms", "div:nth-of-type(3) > input"])
def test_a_select_on_a_recorded_check_needs_one_boolean_input(check_input_map, flow_result, sel):
    # No scanned field says it is a checkbox here, so the recording does: the loader needs true or false.
    check_input_map["steps"][-1]["css_selector"] = sel
    book = _book_with_box(flow_result, sel)
    book["input_schema"]["properties"]["agree"]["type"] = "string"
    errors = validate_scan_result(flow_result, check_input_map)
    assert (f"book_room_with_note: step {sel} was recorded as a check (s6); a select step sets the box only "
            "from one boolean {{input}} (the loader needs true or false), not {{agree}}") in errors
    book["input_schema"]["properties"]["agree"]["type"] = "boolean"
    book["action"]["steps"][1]["value"] = "true"
    errors = validate_scan_result(flow_result, check_input_map)
    assert any(e.startswith(f"book_room_with_note: step {sel} was recorded as a check (s6); a select step")
               and e.endswith("not true") for e in errors)


def test_a_box_only_design_inside_a_longer_tool_is_covered(check_input_map, flow_result):
    check_input_map["steps"].append({"id": "s8", "page_id": "p2", "kind": "check", "css_selector": "input#terms",
                                     "label": "I agree", "value": "true", "request_ids": [], "navigated_to": None})
    check_input_map["flows"].append({
        "id": "fl5", "name": "Tick the terms box", "why": "Ticked it.", "task": "t5", "start_page": "p2",
        "steps": ["s8"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "tick_terms", "type": "dom_simulation", "consequential": False, "description": "Tick.",
                 "inputs": {"agree": "s8"}, "fixed": [], "available_on": ["/reservation/{id}"]}})
    _book_with_box(flow_result)
    flow_result["manifest"]["tools"].append({
        "name": "tick_terms", "description": "Tick or untick the terms box on the reservation page.",
        "input_schema": {"type": "object", "properties": {"agree": {"type": "boolean", "description": "I agree"}},
                         "required": ["agree"], "additionalProperties": False},
        "annotations": {}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": "input#terms",
                                                        "value": "{{agree}}"}]},
        "available_on": ["/reservation/{id}"]})
    flow_result["evidence"]["tick_terms"] = _evidence("p2", "fl5", ["s8"])
    errors = validate_scan_result(flow_result, check_input_map)
    assert any(e.startswith("tick_terms: covered by book_room_with_note") for e in errors)


def test_a_fixed_check_step_after_an_input_one_still_ends_the_tool(check_input_map):
    check_input_map["steps"].append({"id": "s7", "page_id": "p2", "kind": "check", "css_selector": "input#news",
                                     "label": "Send me news", "value": "true", "request_ids": [],
                                     "navigated_to": None})
    fl2 = check_input_map["flows"][1]
    fl2["steps"] = ["s4", "s6", "s7", "s5"]
    fl2["tool"]["fixed"] = ["s7", "s5"]
    out = json.loads(tools_by_name(check_input_map)["get_flow"].invoke({"id": "fl2"}))
    assert out["suggested_steps_from"] == ["s4", "s6"]
    assert out["left_out"][-1] == "s5 (click): after the check step s7"


# -- review fixes: get_flow requests and navigate steps -----------------------------------------------

def test_get_flow_requests_say_what_the_guard_blocked(payment_map):
    out = json.loads(tools_by_name(payment_map)["get_flow"].invoke({"id": "fl4"}))
    assert out["requests"] == [{"id": "r6", "method": "GET", "path_template": "/pay", "status": 0, "role": "blocked",
                                "triggered_by": "step:s7", "blocked_reason": "block_payment", "not_sent": True}]


def test_a_navigate_step_keeps_its_query_and_drops_the_fragment(flow_map):
    flow_map["steps"] += [
        {"id": "s6", "page_id": "p1", "kind": "navigate", "css_selector": "", "label": "", "value": "",
         "request_ids": [], "navigated_to": "http://localhost:3003/reservation/1?checkin=2026-11-01#top"},
        {"id": "s7", "page_id": "p1", "kind": "navigate", "css_selector": "", "label": "", "value": "",
         "request_ids": [], "navigated_to": "https://elsewhere.example/x?y=1"}]
    flow_map["flows"][0]["steps"] = ["s6", "s1", "s3", "s7"]
    out = json.loads(tools_by_name(flow_map)["get_flow"].invoke({"id": "fl1"}))
    assert out["suggested_steps"][0] == {"op": "navigate", "url": "/reservation/1?checkin=2026-11-01"}
    assert out["suggested_steps_from"] == ["s6", "s1", "s3"]
    assert out["left_out"] == ["s7 (navigate): went to another site (https://elsewhere.example); no manifest step for it"]


# -- review fixes: the job board shape: select inputs and one example result ------------------

M1 = "div:nth-of-type(2) > div > form > fieldset > div:nth-of-type(1) > label > select"
M2 = "div:nth-of-type(2) > div > form > fieldset > div:nth-of-type(2) > label > select"
M4 = "div:nth-of-type(2) > div > form > fieldset > input"
M5 = "a#\\#foldAd_heading_1000001"
JOB_FIELDS = ["all_jobs", "Food and Wine", "admin", "engineering"]
REGIONS = ["all_locations", "%d7%92%d7%95%d7%a9-%d7%93%d7%9f", "%d7%93%d7%a8%d7%95%d7%9d"]
REGION_LABELS = ["All regions", "Gush Dan", "South"]
NO_LIMITS = {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None}

BOARD_STEPS = [
    {"id": "s1", "page_id": "p1", "kind": "select", "css_selector": M1, "label": "Job field", "value": "admin",
     "request_ids": [], "navigated_to": None},
    {"id": "s2", "page_id": "p1", "kind": "select", "css_selector": M2, "label": "Pick a region",
     "value": REGIONS[1], "request_ids": [], "navigated_to": None},
    {"id": "s3", "page_id": "p1", "kind": "click", "css_selector": "button#cookie-consent-accept",
     "label": "OK", "value": "", "request_ids": [], "navigated_to": None},
    {"id": "s4", "page_id": "p1", "kind": "click", "css_selector": M4, "label": "Find jobs", "value": "",
     "request_ids": [], "navigated_to": None},
    {"id": "s5", "page_id": "p1", "kind": "click", "css_selector": M5,
     "label": "More about - Service coordinator", "value": "", "request_ids": [], "navigated_to": None},
]
BOARD_FLOW = {
    "id": "fl1", "name": "Search job openings by field and region", "why": "Searched and opened one job.",
    "task": "t1", "start_page": "p1", "steps": ["s1", "s2", "s3", "s4", "s5"], "request_ids": [],
    "outcome": "completed", "stopped_by": None,
    "tool": {"name": "search_jobs", "type": "dom_simulation", "consequential": False,
             "description": "Pick a field and a region and search.", "inputs": {"employment_field": "s1", "region": "s2"},
             "fixed": ["s3", "s4", "s5"], "available_on": ["/"]}}


def _job_form(form_id, nth):
    return {"id": form_id, "page_id": "p1", "selector": f"html > body > div > form:nth-child({nth})",
            "css_selector": None, "native": True, "method": "get", "action": "http://localhost:3003/",
            "submit_selector": f'input:has-text("Find jobs") >> nth={nth}', "submit_css_selector": None,
            "kind_hint": "search", "risk": "safe", "submitted": False,
            "fields": [
                {"name": "s", "label": "All jobs", "type": "select", "required": False, "constraints": NO_LIMITS,
                 "options": JOB_FIELDS, "option_labels": ["Job field", "Food and Wine", "Admin", "Engineering"],
                 "placeholder": "", "selector": f'[name="s"] >> nth={nth}', "css_selector": None},
                {"name": "job_region", "label": "All regions", "type": "select", "required": False,
                 "constraints": NO_LIMITS, "options": REGIONS, "option_labels": REGION_LABELS, "placeholder": "",
                 "selector": f'[name="job_region"] >> nth={nth}', "css_selector": None}]}


SEARCH = {
    "name": "search_jobs",
    "description": "Pick a job field and a region and show the open jobs that match.",
    "input_schema": {"type": "object", "properties": {
        "employment_field": {"type": "string", "enum": JOB_FIELDS, "description": "Job field"},
        "region": {"type": "string", "enum": REGIONS, "description": "Region: all, Gush Dan or South, in that order"}},
        "required": ["employment_field", "region"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True},
    "consequential": False,
    "action": {"type": "dom_simulation", "steps": [
        {"op": "select", "selector": M1, "value": "{{employment_field}}"},
        {"op": "select", "selector": M2, "value": "{{region}}"},
        {"op": "click", "selector": M4}]},
    "available_on": ["/"],
}


@pytest.fixture
def board_map(site_map):
    doc = copy.deepcopy(site_map)
    doc["forms"] += [_job_form("f4", 0), _job_form("f5", 1)]
    doc["steps"] = copy.deepcopy(BOARD_STEPS)
    doc["flows"] = [copy.deepcopy(BOARD_FLOW)]
    assert validate_doc("site-map", doc) == []
    return doc


@pytest.fixture
def board_result(example_result):
    doc = copy.deepcopy(example_result)
    doc["manifest"]["tools"].append(copy.deepcopy(SEARCH))
    doc["evidence"]["search_jobs"] = _evidence("p1", "fl1", ["s1", "s2", "s4"])
    doc["skipped"] += [{"target": "f4", "reason": "no CSS selector; the search is search_jobs"},
                       {"target": "f5", "reason": "the same search form again"}]
    return doc


def _search(result):
    return next(t for t in result["manifest"]["tools"] if t["name"] == "search_jobs")


def test_the_job_board_shaped_draft_is_clean(board_map, board_result):
    assert validate_scan_result(board_result, board_map) == []


def test_get_flow_flags_a_click_on_one_example_result(board_map):
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    assert out["suggested_steps"][-1] == {"op": "click", "selector": M5}  # kept, not dropped silently
    assert out["instance_specific"] == [
        {"step": "s5", "selector": M5, "why": "a long number in its selector: 1000001"}]


def test_the_search_submit_is_not_an_example_result(board_map):
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    assert [f["step"] for f in out["instance_specific"]] == ["s5"]


def test_a_click_that_differs_from_another_only_by_a_number_is_one_example_result(board_map):
    board_map["steps"][4]["css_selector"] = "a#job-12"
    board_map["actions"][3]["css_selector"] = "a#job-13"
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    assert out["instance_specific"] == [
        {"step": "s5", "selector": "a#job-12", "why": "it differs from another control only by a number"}]


def test_a_reusable_search_that_ends_on_one_example_result_needs_a_note(board_map, board_result):
    _search(board_result)["action"]["steps"].append({"op": "click", "selector": M5})
    _search(board_result)["annotations"] = {}
    errors = validate_scan_result(board_result, board_map)
    assert (f"search_jobs: step {M5} opens one example result (a long number in its selector: 1000001) after "
            "the tool's inputs; end the tool at the search and make the detail its own tool or a skip, or add "
            "a review note naming the tool and 1000001") in errors
    board_result["review_notes"].append("search_jobs: the cookie banner click is left out")  # names the tool only
    assert any("opens one example result" in e for e in validate_scan_result(board_result, board_map))
    board_result["review_notes"].append("search_jobs: always opens job 1000001 after the search, on purpose")
    assert validate_scan_result(board_result, board_map) == []


def test_a_detail_tool_without_inputs_may_click_one_result(board_map, board_result):
    board_result["manifest"]["tools"].append({
        "name": "open_service_coordinator_job", "description": "Open the details of the service coordinator job.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": M5}]}, "available_on": ["/"]})
    board_result["evidence"]["open_service_coordinator_job"] = _evidence("p1", "fl1", ["s5"])
    assert validate_scan_result(board_result, board_map) == []


def test_get_flow_links_each_input_to_its_form_field(board_map):
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    region = out["input_fields"]["region"]
    assert region == {"step": "s2", "form_id": "f4", "field": "job_region", "type": "select",
                      "label": "All regions", "required": False, "options": REGIONS,
                      "option_labels": REGION_LABELS, "linked_by": "value", "same_in": ["f5"]}
    assert out["input_fields"]["employment_field"]["field"] == "s"


def test_a_step_with_a_name_selector_links_by_name(board_map):
    board_map["steps"][1]["css_selector"] = 'select[name="job_region"]'
    board_map["steps"][1]["value"] = "somewhere"  # not an option: the name link wins anyway
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    assert out["input_fields"]["region"]["linked_by"] == "name"
    assert out["input_fields"]["region"]["field"] == "job_region"


def test_two_different_fields_that_match_give_no_link(board_map):
    board_map["forms"][-1]["fields"][1]["options"] = REGIONS + ["north"]  # f5's region list differs
    out = json.loads(tools_by_name(board_map)["get_flow"].invoke({"id": "fl1"}))
    assert "region" not in out["input_fields"]


def test_a_select_input_on_a_field_with_options_needs_their_enum(board_map, board_result):
    del _search(board_result)["input_schema"]["properties"]["region"]["enum"]
    errors = validate_scan_result(board_result, board_map)
    assert ("search_jobs: input region fills select job_region, whose options are fixed; give it an enum of "
            "the option values (get_flow's input_fields, or get_form f4)") in errors


def test_a_select_input_enum_must_hold_only_the_options(board_map, board_result):
    _search(board_result)["input_schema"]["properties"]["region"]["enum"] = REGIONS[:2] + ["north"]
    errors = validate_scan_result(board_result, board_map)
    assert "search_jobs: input region enum value 'north' is not an option of job_region" in errors


def _two_flow_runs():
    from webmcp_forge_drafter.unit_flow import FlowUnit, _UnitRun
    u8 = FlowUnit(id="u8", kind="flow", label="flow fl1 Find rooms by type", page_ids=["p1"], flow_id="fl1")
    u9 = FlowUnit(id="u9", kind="flow", label="flow fl5 Find rooms on a room page", page_ids=["p2"], flow_id="fl5")
    dup = {**copy.deepcopy(FIND), "name": "search_rooms_by_type", "available_on": ["/reservation/{id}"]}
    runs = [_UnitRun(u8, _flow_answer(copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"])), []),
            _UnitRun(u9, _flow_answer(dup, _evidence("p2", "fl5", ["s9"])), [])]
    return runs, {"u8": u8, "u9": u9}


def test_a_merged_duplicate_joins_its_flows_and_routes_into_the_kept_tool():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _two_flow_runs()
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    kept = next(t for t in joined.tools if t["name"] == "find_rooms_by_type")
    assert [t["name"] for t in joined.tools] == ["find_rooms_by_type"]
    assert kept["available_on"] == ["/", "/reservation/{id}"]
    ev = joined.evidence["find_rooms_by_type"]
    assert ev["flow_ids"] == ["fl1", "fl5"] and ev["step_ids"] == ["s1", "s3", "s9"] and ev["page_ids"] == ["p1", "p2"]
    assert joined.skipped[-1]["target"].startswith("flow fl5 Find rooms on a room page")


def test_a_merged_duplicate_finds_the_kept_tool_in_the_reason():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _two_flow_runs()
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type",
                                                 "reason": "duplicate of find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    assert joined.evidence["find_rooms_by_type"]["flow_ids"] == ["fl1", "fl5"]


def test_a_drop_whose_kept_tool_is_gone_after_a_repair_is_not_applied():
    # chain-store site b19: six contact tools went into contact_branch_or_repair_point; its unit's repair left it
    # out, and every contact form ended up skipped for a tool that was not there
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _two_flow_runs()
    answer = runs[0].answer
    answer["tools"][0]["name"] = "find_rooms_renamed"
    answer["evidence"] = {"find_rooms_renamed": answer["evidence"].pop("find_rooms_by_type")}
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    assert "search_rooms_by_type" in [t["name"] for t in joined.tools]
    assert not any("search_rooms_by_type" in s["target"] for s in joined.skipped)


def test_a_merge_drop_must_keep_a_real_tool():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join, merge_errors
    runs, units = _two_flow_runs()
    joined = _join(runs, None, units)
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same",
                                                 "kept": "find_rooms"}]})
    assert merge_errors(edits, joined, {}) == ["drop search_rooms_by_type: kept find_rooms is not a tool that stays"]


def test_a_merge_rename_may_take_the_name_its_own_drop_frees():
    # demostore #252: drop get_product_details, rename get_product_details_2 to it.
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join, merge_errors
    runs, units = _two_flow_runs()
    joined = _join(runs, None, units)
    edits = MergeEdits.model_validate({"drop": [{"tool": "find_rooms_by_type", "reason": "same"}],
                                       "rename": [{"tool": "search_rooms_by_type",
                                                   "new_name": "find_rooms_by_type"}]})
    assert merge_errors(edits, joined, {}) == []
    assert [t["name"] for t in _join(runs, edits, units).tools] == ["find_rooms_by_type"]
    taken = MergeEdits.model_validate({"rename": [{"tool": "search_rooms_by_type",
                                                   "new_name": "find_rooms_by_type"}]})
    assert merge_errors(taken, joined, {}) == ["rename search_rooms_by_type: find_rooms_by_type is already a tool name"]


def test_a_merge_rename_of_a_dropped_tool_is_refused_and_not_applied():
    # Codex on #252: drop a, rename b->a, rename a->c renamed the surviving tool twice.
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join, merge_errors
    runs, units = _two_flow_runs()
    joined = _join(runs, None, units)
    edits = MergeEdits.model_validate({"drop": [{"tool": "find_rooms_by_type", "reason": "same"}],
                                       "rename": [{"tool": "search_rooms_by_type", "new_name": "find_rooms_by_type"},
                                                  {"tool": "find_rooms_by_type", "new_name": "other"}]})
    assert merge_errors(edits, joined, {}) == ["rename find_rooms_by_type: this answer also drops it"]
    assert [t["name"] for t in _join(runs, edits, units).tools] == ["find_rooms_by_type"]


def test_the_merge_is_checked_for_main_jobs_against_the_tools_left():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join, merge_job_errors
    runs, units = _two_flow_runs()
    joined = _join(runs, None, units)
    site_map = {"scan": {"main_jobs": ["find a room", "pay"]}}
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same"}],
                                       "job_coverage": [{"job": "find a room", "tool": "search_rooms_by_type"}]})
    assert merge_job_errors(edits, joined, site_map) == [
        "scan-result: main job 'find a room' names tool search_rooms_by_type, which is not in the draft",
        "scan-result: main job 'pay' has no tool and no named skip in job_coverage"]
    twice = MergeEdits.model_validate({"rename": [{"tool": "find_rooms_by_type", "new_name": "a_one"},
                                                  {"tool": "find_rooms_by_type", "new_name": "a_two"}],
                                       "job_coverage": [{"job": "find a room", "tool": "a_one"},
                                                        {"job": "pay", "skip": "elsewhere"}]})
    assert merge_job_errors(twice, joined, site_map) == []   # only the first rename is applied
    ok = MergeEdits.model_validate({"job_coverage": [{"job": "find a room", "tool": "find_rooms_by_type"},
                                                     {"job": "pay", "skip": "paid on another site"}]})
    assert merge_job_errors(ok, joined, site_map) == []


def test_options_the_page_loads_need_no_enum(board_map, board_result):
    for form in board_map["forms"][-2:]:
        form["fields"][1]["loaded_by_page"] = {"what": "options", "after": ["s"]}
    del _search(board_result)["input_schema"]["properties"]["region"]["enum"]
    assert validate_scan_result(board_result, board_map) == []


# -- Hebrew paths: the model reads them decoded, code writes them back as observed (route_text.py) ------

RESULTS = "/%d7%aa%d7%95%d7%a6%d7%90%d7%95%d7%aa-%d7%97%d7%99%d7%a4%d7%95%d7%a9/"  # lower-case, as the site links it
RESULTS_TEXT = "/תוצאות-חיפוש/"
# A real run (job board): the model retyped RESULTS and mixed bytes with letters.
RESULTS_BROKEN = "/%d7%aa%d7%95%d7%a6%d7%90%d7%95%d7%ת-%d7%ח%d7%99%d7%a4%d7%95%d7%ש/"
HOT = "/%D7%9E%D7%A9%D7%A8%D7%95%D7%AA-%D7%97%D7%9E%D7%95%D7%AA/"  # upper-case, as a browser wrote it
HOT_TEXT = "/משרות-חמות/"
JOB = "/jobs/%d7%9e%d7%94%d7%a0%d7%93%d7%a1/"


def _page(page_id, path):
    return {"id": page_id, "url": "http://localhost:3003" + path, "route_template": path, "title": "Jobs",
            "headings": [], "text_excerpt": "", "links": [], "form_ids": [], "action_ids": [], "request_ids": []}


@pytest.fixture
def heb_map(board_map):
    board_map["pages"] += [_page("p4", RESULTS), _page("p5", HOT), _page("p6", JOB)]
    board_map["steps"][4]["navigated_to"] = "http://localhost:3003" + JOB
    board_map["csrf_sources"] = [{"from": "cookie", "name": "gf_csrf", "page_ids": ["p1"]}]
    assert validate_doc("site-map", board_map) == []
    return board_map


def _tool(result, name):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


def test_readable_decodes_letters_and_keeps_reserved_escapes():
    from webmcp_forge_drafter.route_text import readable
    assert readable(RESULTS) == RESULTS_TEXT
    assert readable(HOT) == HOT_TEXT
    # ASCII escapes change what a path means (%2F is not a /), so they stay; so do a broken run and
    # an invisible right-to-left mark.
    assert readable("/a%20b%2Fc%3Fd%23e%25d7/%d7%aa?q=%D7%90#x") == "/a%20b%2Fc%3Fd%23e%25d7/ת?q=א#x"
    assert readable("/%d7%20%D7%A7") == "/%d7%20ק"
    assert readable("/%E2%80%8F%d7%90") == "/%E2%80%8Fא"
    assert readable("/plain/{id}") == "/plain/{id}" and readable(None) is None


def test_the_model_reads_hebrew_paths_decoded(heb_map):
    tools = tools_by_name(heb_map)
    pages = {p["id"]: p for p in json.loads(tools["list_pages"].invoke({}))}
    assert pages["p4"]["route_template"] == RESULTS_TEXT
    assert pages["p4"]["url"] == "http://localhost:3003" + RESULTS_TEXT
    assert pages["p5"]["route_template"] == HOT_TEXT
    assert json.loads(tools["get_page"].invoke({"id": "p4"}))["route_template"] == RESULTS_TEXT
    assert json.loads(tools["get_step"].invoke({"id": "s5"}))["navigated_to"] == "http://localhost:3003/jobs/מהנדס/"
    flow = json.loads(tools["get_flow"].invoke({"id": "fl1"}))
    assert flow["step_details"][4]["navigated_to"] == "http://localhost:3003/jobs/מהנדס/"
    assert heb_map["pages"][-3]["route_template"] == RESULTS  # the site map itself is never changed


def test_unit_details_show_page_routes_decoded(heb_map):
    from webmcp_forge_drafter.unit_flow import unit_details
    from webmcp_forge_schema.units import Unit
    details = unit_details(Unit(id="u1", kind="form", label="search", page_ids=["p4"]), SiteIndex(heb_map))
    assert details["unit"]["pages"] == [{"id": "p4", "route_template": RESULTS_TEXT}]


def test_code_spells_readable_routes_as_the_site_map_has_them(heb_map):
    from webmcp_forge_drafter.route_text import fix_routes
    tool = {"name": "t", "available_on": [RESULTS_TEXT, HOT_TEXT, "/"],
            "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": RESULTS_TEXT + "?s=admin"},
                                                           {"op": "navigate", "url": "/jobs/מהנדס/"}]}}
    call_tool = {"name": "c", "action": {"type": "api_call", "navigate_to": RESULTS_TEXT}}
    fix_routes([tool, call_tool], heb_map)
    assert tool["available_on"] == [RESULTS, HOT, "/"]  # lower-case where the site map is, upper-case where it is
    assert [s["url"] for s in tool["action"]["steps"]] == [RESULTS + "?s=admin", JOB]
    assert call_tool["action"]["navigate_to"] == RESULTS


def test_a_mixed_broken_route_is_repaired_into_the_one_page_it_means(heb_map):
    from webmcp_forge_drafter.route_text import fix_routes
    tool = {"name": "t", "available_on": [RESULTS_BROKEN, "/jobs/{slug}/"], "action": {"type": "dom_simulation", "steps": []}}
    fix_routes([tool], heb_map)
    assert tool["available_on"] == [RESULTS, "/jobs/{slug}/"]


def test_a_broken_route_that_means_no_page_is_left_for_the_validator(heb_map):
    from webmcp_forge_drafter.route_text import fix_routes
    unknown = ["/%d7%aa%d7ז/", "/תוצאות/", "/%d7%aa%d7%95%d7%a6%d7%90%d7%95%d7ת/"]  # no page is any of these
    tool = {"name": "t", "available_on": list(unknown), "action": {"type": "dom_simulation", "steps": []}}
    fix_routes([tool], heb_map)
    assert tool["available_on"] == unknown


# A page token keeps the api_call's routes (api_routes.py, #325), so they stay to be spelled.
PAGE_TOKEN = {"from": "cookie", "name": "gf_csrf", "send_as": "header", "key": "x-csrf-token"}


def _hebrew_routes(result):
    _tool(result, "send_contact_message")["available_on"] = [RESULTS_BROKEN, HOT_TEXT]
    _tool(result, "send_contact_message")["action"]["request"]["csrf"] = dict(PAGE_TOKEN)
    _tool(result, "search_rooms")["action"]["navigate_to"] = RESULTS_TEXT


def _assert_spelled(run):
    doc = run.result.model_dump(mode="json", exclude_none=True)
    assert _tool(doc, "send_contact_message")["available_on"] == [RESULTS, HOT]
    assert _tool(doc, "search_rooms")["action"]["navigate_to"] == RESULTS


def test_single_flow_spells_routes_before_validation(heb_map, board_result):
    _hebrew_routes(board_result)
    run = run_agent(heb_map, ScriptedChatModel(responses=[final(board_result)]), model_name="m")
    assert run.errors == [] and run.repairs == 0  # no repair round was spent on it
    _assert_spelled(run)


def test_unit_flow_spells_routes_before_validation(heb_map, board_result, example_result):
    from webmcp_forge_schema.units import build_units
    answers = unit_answers(heb_map, example_result)
    for answer in answers.values():
        for tool in answer["tools"]:
            if tool["name"] == "send_contact_message":
                tool["available_on"] = [RESULTS_BROKEN, HOT_TEXT]
                tool["action"]["request"]["csrf"] = dict(PAGE_TOKEN)
            if tool["name"] == "search_rooms":
                tool["action"]["navigate_to"] = RESULTS_TEXT
    flow_unit = f"u{len(build_units(heb_map)) + 1}"
    answers[flow_unit] = _flow_answer(copy.deepcopy(_search(board_result)), _evidence("p1", "fl1", ["s1", "s2", "s4"]))
    answers["u6"]["skipped"] += board_result["skipped"][-2:]
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, int(flow_unit[1:]) + 1)],
                 NO_EDITS]
    run = run_units_agent(heb_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    assert run.errors == [] and run.repairs == 0
    _assert_spelled(run)


def test_the_prompt_says_readable_paths_are_fine():
    assert "readable" in SYSTEM_PROMPT and "spells" in SYSTEM_PROMPT


# -- notes about a tool the merge dropped -----------------------------------------------------------------

def _runs_with_notes(notes):
    runs, units = _two_flow_runs()
    runs[1].answer["review_notes"] = list(notes)
    return runs, units


def test_a_note_about_a_merged_away_tool_follows_the_kept_tool():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _runs_with_notes([
        "search_rooms_by_type: room_type enum set from the form's options (the draft had 2 values that are not options)",
        "search_rooms_by_type and find_rooms_by_type share the room type box",  # names a tool that stays: kept
        "The site shows prices per night.",  # names no tool: kept
    ])
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}],
                                       "review_notes": ["search_rooms_by_type was a duplicate"]})
    joined = _join(runs, edits, units)
    assert joined.review_notes == [
        "code: find_rooms_by_type (note about search_rooms_by_type, merged into it): room_type enum set from the "
        "form's options (the draft had 2 values that are not options)",
        "search_rooms_by_type and find_rooms_by_type share the room type box",
        "The site shows prices per night.",
        "search_rooms_by_type was a duplicate",  # the merge's own note knows about the drop
    ]


def test_a_note_about_a_dropped_tool_with_no_kept_tool_is_dropped():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _runs_with_notes(["search_rooms_by_type: omitted the cookie banner click"])
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "not useful"}]})
    assert _join(runs, edits, units).review_notes == []


def test_a_note_about_a_covered_tool_follows_the_tool_that_covers_it(sub_map, sub_result):
    from webmcp_forge_drafter.unit_flow import _join, _UnitRun, flow_units
    units = {u.id: u for u in flow_units(sub_map, 8)}
    by_flow = {u.flow_id: u for u in units.values()}
    runs = []
    for name in ("search_jobs", "select_job_category", "select_job_search_region"):
        tool = next(t for t in sub_result["manifest"]["tools"] if t["name"] == name)
        ev = sub_result["evidence"][name]
        answer = _flow_answer(copy.deepcopy(tool), copy.deepcopy(ev))
        answer["review_notes"] = [f"{name}: the values are encoded slugs"]
        runs.append(_UnitRun(by_flow[ev["flow_ids"][0]], answer, []))
    joined = _join(runs, None, units, sub_map)
    assert joined.review_notes == [
        "search_jobs: the values are encoded slugs",
        "code: search_jobs (note about select_job_category, which it covers): the values are encoded slugs",
        "code: search_jobs (note about select_job_search_region, which it covers): the values are encoded slugs",
    ]


def test_selector_key_treats_provably_equal_selectors_as_one():
    from webmcp_forge_drafter.validate import selector_key
    assert selector_key("button#book") == selector_key("#book") == "#book"
    assert selector_key("div > form#f > button#go.primary") == "#go"  # the last part names the id
    assert selector_key(M5) == "#\\#foldAd_heading_1000001"
    assert selector_key("  div>form   >  select ") == "div > form > select"
    assert selector_key("[name=x]") == selector_key("[name='x']") == selector_key('[name="x"]')
    assert selector_key("button.book") != selector_key(".book")  # no id: another element may match
    assert selector_key("#a, #b") == "#a, #b"  # a list is never rewritten
    assert selector_key("#a ~ li") == "#a ~ li"  # the id is not on the element itself
    assert selector_key("li:has(#a)") == "li:has(#a)"
    assert selector_key('[label="a  b"]') == '[label="a  b"]'  # spaces inside quotes stay


def _book_as(flow_map, flow_result, recorded, used):
    """fl2's Book step recorded as `recorded`; an uncited, skipped copy of the tool clicks `used`."""
    flow_map["steps"][4]["css_selector"] = recorded
    flow_map["actions"][3]["css_selector"] = used  # the scanner saw the button under this selector
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"][1]["selector"] = used
    book["consequential"] = False
    del book["requires_end_user_approval"]
    del flow_result["evidence"]["book_room_with_note"]["flow_ids"]
    flow_result["skipped"].append({"target": "flow fl2", "reason": "made by hand instead"})
    return book


def test_an_equivalent_selector_does_not_slip_past_the_consequential_floor(flow_map, flow_result):
    _book_as(flow_map, flow_result, "button#book", "#book")
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("book_room_with_note: uses the steps of flow fl2") for e in errors)


def test_a_tagless_copy_of_a_named_commit_button_is_held_too(flow_map, flow_result):
    _book_as(flow_map, flow_result, 'button[name="book"]', '[name="book"]')
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("book_room_with_note: uses the steps of flow fl2") for e in errors)


def test_an_equivalent_selector_of_the_payment_step_is_refused(payment_map, payment_result):
    payment_map["actions"][3]["css_selector"] = "#pay"
    payment_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "click", "selector": "#pay"})
    errors = validate_scan_result(payment_result, payment_map)
    assert any(e.startswith("prepare_gift_voucher: step #pay is where flow fl4 hit the payment page (s7)")
               for e in errors)


def test_an_equivalent_selector_of_a_check_step_is_refused(check_map, flow_result):
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    check_map["actions"][3]["css_selector"] = "#terms"
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"] = [book["action"]["steps"][0], {"op": "click", "selector": "#terms"}]
    errors = validate_scan_result(flow_result, check_map)
    assert ("book_room_with_note: step #terms was recorded as a check (s6); a click toggles the box and "
            "can turn a wanted value off; leave it out") in errors


def test_an_equivalent_selector_carries_the_write_its_step_sent(flow_map, flow_result):
    flow_map["steps"][2]["css_selector"] = "button#find"
    flow_map["steps"][2]["request_ids"] = ["r5"]
    flow_map["actions"][0]["css_selector"] = "#find"
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"][1]["selector"] = "#find"
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: step #find sent a write (POST /api/message); mark the tool consequential "
            "or add a review note naming it") in errors


# -- review fixes, round 2: the payment stop is a route and a request too ---------------------------------

@pytest.fixture
def pay_page_map(payment_map):
    """fl4 ends on a navigate to the site's own /pay page (the last step: the payment stop)."""
    page = {**copy.deepcopy(payment_map["pages"][2]), "id": "p9", "url": "http://localhost:3003/pay",
            "route_template": "/pay", "title": "Pay", "request_ids": []}
    payment_map["pages"].append(page)
    nav = {"id": "s8", "page_id": "p2", "kind": "navigate", "css_selector": "", "label": "", "value": "",
           "request_ids": [], "navigated_to": "http://localhost:3003/pay?order=7"}
    payment_map["steps"].append(nav)
    fl4 = payment_map["flows"][-1]
    fl4["steps"] = ["s6", "s8"]
    fl4["request_ids"] = []
    fl4["tool"]["fixed"] = ["s8"]
    assert validate_doc("site-map", payment_map) == []
    return payment_map


def test_a_navigate_to_the_payment_stop_is_refused(pay_page_map, payment_result):
    voucher = payment_result["manifest"]["tools"][-1]
    assert validate_scan_result(payment_result, pay_page_map) == []
    voucher["action"]["steps"].append({"op": "navigate", "url": "/pay?order=7"})
    errors = validate_scan_result(payment_result, pay_page_map)
    assert ("prepare_gift_voucher: navigate /pay?order=7 goes where flow fl4 hit the payment page (s8); end "
            "the action before it, the person pays on the site") in errors


def test_an_uncited_navigate_to_the_payment_stop_is_held_too(pay_page_map, payment_result):
    voucher = payment_result["manifest"]["tools"][-1]
    voucher["action"]["steps"].append({"op": "navigate", "url": "/pay"})
    voucher["consequential"] = False
    del voucher["requires_end_user_approval"]
    del payment_result["evidence"]["prepare_gift_voucher"]["flow_ids"]
    payment_result["skipped"].append({"target": "flow fl4", "reason": "made by hand"})
    errors = validate_scan_result(payment_result, pay_page_map)
    assert any(e.startswith("prepare_gift_voucher: flow fl4 stopped at payment; a tool from it needs") for e in errors)
    assert any(e.startswith("prepare_gift_voucher: navigate /pay goes where flow fl4 hit the payment page")
               for e in errors)


PAY_CALL = {
    "name": "pay_for_voucher",
    "description": "Open the payment for a gift voucher. The person confirms first.",
    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {},
    "consequential": True,
    "requires_end_user_approval": True,
    "action": {"type": "api_call", "request": {"method": "GET", "path": "/pay"}},
}


def test_an_approved_api_call_that_replays_the_payment_request_is_refused(payment_map, payment_result):
    payment_result["manifest"]["tools"].append(copy.deepcopy(PAY_CALL))
    payment_result["evidence"]["pay_for_voucher"] = {
        "page_ids": ["p2"], "form_ids": [], "action_ids": [], "request_ids": ["r6"],
        "tier_reason": "The request the voucher flow sent.", "confidence": 0.5}
    errors = validate_scan_result(payment_result, payment_map)
    assert ("pay_for_voucher: request GET /pay is what flow fl4 sent at the payment page (s7); a tool never "
            "sends it, the person pays on the site") in errors


def test_an_api_call_whose_navigate_to_is_the_payment_stop_is_refused(pay_page_map, payment_result):
    send = next(t for t in payment_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    send["action"]["navigate_to"] = "/pay"
    payment_result["evidence"]["send_contact_message"]["flow_ids"] = ["fl4"]
    errors = validate_scan_result(payment_result, pay_page_map)
    assert ("send_contact_message: navigate_to /pay goes where flow fl4 hit the payment page (s8); end the "
            "action before it, the person pays on the site") in errors


# -- review fixes, round 2: a positional selector on every route the tool runs on --------------------------

def test_a_positional_step_selector_needs_a_recording_on_each_route(flow_map, flow_result):
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["available_on"] = ["/", "/reservation/{id}"]
    errors = validate_scan_result(flow_result, flow_map)
    assert (f"find_rooms_by_type: positional selector {S1} was recorded as select s1 on /; it is accepted "
            "only for a select or fill step on that route (this step runs on /reservation/{id})") in errors


def test_a_merged_route_union_is_checked_route_by_route(flow_map, flow_result):
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _two_flow_runs()  # the same steps, offered on /reservation/{id} by the dropped copy
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    kept = joined.tools[0]
    assert kept["available_on"] == ["/", "/reservation/{id}"]
    flow_result["manifest"]["tools"] = [t if t["name"] != "find_rooms_by_type" else kept
                                        for t in flow_result["manifest"]["tools"]]
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S1} was recorded as select s1 on /")
               and e.endswith("(this step runs on /reservation/{id})") for e in errors)


def test_a_merge_does_not_offer_other_positional_steps_on_the_dropped_tools_routes():
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _two_flow_runs()
    runs[1].answer["tools"][0]["action"]["steps"] = [{"op": "click", "selector": "button.book"}]
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    assert joined.tools[0]["available_on"] == ["/"]  # its own steps were recorded only there
    assert joined.evidence["find_rooms_by_type"]["flow_ids"] == ["fl1", "fl5"]


# -- review fixes, round 2: a select input is linked on the route where its step runs ----------------------

AREAS = ["north-a", "north-b"]


@pytest.fixture
def two_route_map(board_map):
    """The same positional select (M2) recorded on / (job_region) and on /reservation/{id} (area)."""
    form = _job_form("f6", 0)
    form["page_id"] = "p2"
    form["fields"][1] = {**form["fields"][1], "name": "area", "label": "Area", "options": AREAS,
                         "option_labels": ["North A", "North B"]}
    board_map["forms"].append(form)
    board_map["steps"].append({"id": "s6", "page_id": "p2", "kind": "select", "css_selector": M2, "label": "Area",
                             "value": "north-a", "request_ids": [], "navigated_to": None})
    assert validate_doc("site-map", board_map) == []
    return board_map


def _add_area_tool(result, routes, enum):
    result["manifest"]["tools"].append({
        "name": "pick_area", "description": "Pick an area in the room page's search box.",
        "input_schema": {"type": "object", "properties": {"area": {"type": "string", "enum": enum,
                                                                   "description": "Area"}},
                         "required": ["area"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": M2, "value": "{{area}}"}]},
        "available_on": routes})
    result["evidence"]["pick_area"] = _evidence("p2", "fl1", ["s6"])
    result["skipped"].append({"target": "f6", "reason": "the same search form on the room page"})


def test_a_select_input_links_to_the_field_on_its_own_route(two_route_map, board_result):
    _add_area_tool(board_result, ["/reservation/{id}"], AREAS)
    assert validate_scan_result(board_result, two_route_map) == []


def test_a_select_input_on_two_routes_must_fit_both_fields(two_route_map, board_result):
    _add_area_tool(board_result, ["/", "/reservation/{id}"], AREAS)
    errors = validate_scan_result(board_result, two_route_map)
    assert "pick_area: input area enum value 'north-a' is not an option of job_region" in errors


def test_a_select_input_that_could_not_be_linked_needs_an_enum_or_a_note(board_map, board_result):
    board_map["forms"][-1]["fields"][1]["options"] = REGIONS + ["north"]  # two different region fields: no link
    del _search(board_result)["input_schema"]["properties"]["region"]["enum"]
    errors = validate_scan_result(board_result, board_map)
    assert ("search_jobs: input region fills a select that could not be linked to one form field; give it an "
            "enum of the values the site takes, or add a review note naming the tool and region") in errors
    board_result["review_notes"].append("search_jobs: region takes the site's region slug; check it by hand")
    assert validate_scan_result(board_result, board_map) == []


# -- review fixes, round 2: the editor's rules leave a scanner map as it was --------------------------------

def test_a_scanner_map_gets_no_instance_specific_rule(site_map, example_result):
    site_map["actions"][0]["css_selector"] = "button#search1000"
    example_result["manifest"]["tools"].append({
        "name": "search_by_name", "description": "Type a name in the contact form and press the search button.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string", "description": "Name"}},
                         "required": ["name"], "additionalProperties": False},
        "annotations": {}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#name", "value": "{{name}}"},
                                                       {"op": "click", "selector": "button#search1000"}]}})
    example_result["evidence"]["search_by_name"] = {
        "page_ids": ["p1"], "form_ids": ["f1"], "action_ids": ["a1"], "request_ids": [],
        "tier_reason": "The scanner's form and button.", "confidence": 0.5}
    errors = validate_scan_result(example_result, site_map)
    assert not any("opens one example result" in e for e in errors)


# -- review fixes, round 2: a tool from a design with a check step ends before it ------------------------

def test_a_tool_from_a_design_with_a_check_step_ends_before_it(check_map, flow_result):
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    errors = validate_scan_result(flow_result, check_map)
    assert ("book_room_with_note: step button.book (s5) is at or after the check step s6 of flow fl2; a tool "
            "from that design ends before the check (no manifest step sets the box)") in errors
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"] = book["action"]["steps"][:1]
    assert validate_scan_result(flow_result, check_map) == []


def test_get_flow_ends_the_suggested_steps_before_a_check_step(check_map):
    out = json.loads(tools_by_name(check_map)["get_flow"].invoke({"id": "fl2"}))
    assert out["suggested_steps_from"] == ["s4"]
    assert out["left_out"][-1] == "s5 (click): after the check step s6"


# -- review fixes, round 2: a merge never lowers a joined consequential flow --------------------------------

def test_a_merged_tool_that_lowers_a_joined_consequential_flow_is_refused(flow_map, flow_result):
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import FlowUnit, _join, _UnitRun
    u8 = FlowUnit(id="u8", kind="flow", label="flow fl1 Find rooms by type", page_ids=["p1"], flow_id="fl1")
    u9 = FlowUnit(id="u9", kind="flow", label="flow fl2 Book a room with a note", page_ids=["p2"], flow_id="fl2")
    runs = [_UnitRun(u8, _flow_answer(copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"])), []),
            _UnitRun(u9, _flow_answer(copy.deepcopy(BOOK), _evidence("p2", "fl2", ["s4", "s5"])), [])]
    edits = MergeEdits.model_validate({"drop": [{"tool": "book_room_with_note", "reason": "same as find",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, {"u8": u8, "u9": u9})
    assert joined.evidence["find_rooms_by_type"]["flow_ids"] == ["fl1", "fl2"]
    flow_result["manifest"]["tools"] = [t for t in flow_result["manifest"]["tools"]
                                        if t["name"] not in ("find_rooms_by_type", "book_room_with_note")]
    flow_result["manifest"]["tools"] += joined.tools
    for name in ("find_rooms_by_type", "book_room_with_note"):
        del flow_result["evidence"][name]
    flow_result["evidence"].update(joined.evidence)
    flow_result["skipped"] += joined.skipped
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: flow fl2's tool design is consequential; keep consequential: true and "
            "requires_end_user_approval: true") in errors


# -- review fixes, round 3: a whole CSS escape is one character ----------------------------------------

def test_selector_key_reads_a_whole_css_escape():
    from webmcp_forge_drafter.validate import selector_key
    # CSS.escape("1pay") is `\31 pay`: the space ends the hex escape, it is not a descendant combinator.
    assert (selector_key(r"button#\31 pay") == selector_key(r"#\31 pay") == selector_key(r"#\31pay")
            == selector_key(r"#\000031 pay") == r"#\31 pay")
    assert selector_key(r"form > button#\31 pay.go") == r"#\31 pay"
    assert selector_key("#\\31\tpay") == r"#\31 pay"
    # A non-hex escape is one character, so a space after it is a combinator again.
    assert selector_key(r"button#\!pay") == selector_key(r"#\!pay") == r"#\!pay"
    assert selector_key(r"#\! pay") == r"#\! pay"


def test_a_hex_escaped_id_does_not_slip_past_the_consequential_floor(flow_map, flow_result):
    _book_as(flow_map, flow_result, r"button#\31 book", r"#\31 book")
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("book_room_with_note: uses the steps of flow fl2") for e in errors)


@pytest.mark.parametrize("recorded, used", [(r"button#\31 pay", r"#\31 pay"), (r"button#\!pay", r"#\!pay")])
def test_an_escaped_id_of_the_payment_step_is_refused(payment_map, payment_result, recorded, used):
    payment_map["steps"][-1]["css_selector"] = recorded  # s7, the step that hit the payment page
    payment_map["actions"][3]["css_selector"] = used
    payment_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "click", "selector": used})
    errors = validate_scan_result(payment_result, payment_map)
    assert any(e.startswith(f"prepare_gift_voucher: step {used} is where flow fl4 hit the payment page (s7)")
               for e in errors)


# -- review fixes, round 3: a click that navigated on one route leaves the other routes where they were -------

def _next_then_pick(flow_map, flow_result, routes):
    """A recorded button#next that went from the reservation page to /, then the positional select S1."""
    flow_map["steps"].append({"id": "s6", "page_id": "p2", "kind": "click", "css_selector": "button#next",
                              "label": "Next", "value": "", "request_ids": [],
                              "navigated_to": "http://localhost:3003/"})
    tool = copy.deepcopy(FIND)
    tool["name"] = "next_then_pick_room"
    tool["action"]["steps"] = [{"op": "click", "selector": "button#next"},
                               {"op": "select", "selector": S1, "value": "{{room_type}}"}]
    tool["available_on"] = routes
    flow_result["manifest"]["tools"].append(tool)
    flow_result["evidence"]["next_then_pick_room"] = _evidence("p2", "fl1", ["s6", "s1"])


NOT_ON_ADMIN = (f"next_then_pick_room: positional selector {S1} was recorded as select s1 on /; it is accepted "
                "only for a select or fill step on that route (this step runs on /admin)")


def test_a_click_that_navigated_on_one_route_moves_only_that_route(flow_map, flow_result):
    _next_then_pick(flow_map, flow_result, ["/reservation/{id}"])
    assert not any("next_then_pick_room: positional" in e for e in validate_scan_result(flow_result, flow_map))
    flow_result["manifest"]["tools"][-1]["available_on"] = ["/reservation/{id}", "/admin"]
    assert NOT_ON_ADMIN in validate_scan_result(flow_result, flow_map)  # never recorded on /admin: it stays there
    flow_map["steps"].append({"id": "s7", "page_id": "p3", "kind": "click", "css_selector": "button#next",
                              "label": "Next", "value": "", "request_ids": [], "navigated_to": None})
    assert NOT_ON_ADMIN in validate_scan_result(flow_result, flow_map)  # recorded on /admin, did not navigate


# -- review fixes, round 3: the check cutoff holds for navigations and requests too -------------------------

@pytest.fixture
def check_nav_map(check_map):
    """fl2's Book step (after the check) sent POST /api/message and went to /admin."""
    s5 = check_map["steps"][4]
    s5["request_ids"] = ["r5"]
    s5["navigated_to"] = "http://localhost:3003/admin"
    assert validate_doc("site-map", check_map) == []
    return check_map


def _before_the_check(flow_result):
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"] = book["action"]["steps"][:1]
    return book


CHECK_END = "a tool from that design ends before the check (no manifest step sets the box)"


def test_a_navigate_to_where_the_flow_went_after_the_check_is_refused(check_nav_map, flow_result):
    book = _before_the_check(flow_result)
    assert validate_scan_result(flow_result, check_nav_map) == []
    book["action"]["steps"].append({"op": "navigate", "url": "/admin"})
    errors = validate_scan_result(flow_result, check_nav_map)
    assert (f"book_room_with_note: navigate /admin goes where flow fl2 went at or after the check step s6 (s5); "
            f"{CHECK_END}") in errors


def test_an_api_call_navigate_to_where_the_flow_went_after_the_check_is_refused(check_nav_map, flow_result):
    _before_the_check(flow_result)
    send = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    send["action"]["navigate_to"] = "/admin"
    flow_result["evidence"]["send_contact_message"]["flow_ids"] = ["fl2"]
    errors = validate_scan_result(flow_result, check_nav_map)
    assert (f"send_contact_message: navigate_to /admin goes where flow fl2 went at or after the check step s6 "
            f"(s5); {CHECK_END}") in errors


def test_an_api_call_that_replays_a_request_sent_after_the_check_is_refused(check_nav_map, flow_result):
    _before_the_check(flow_result)
    flow_result["evidence"]["send_contact_message"]["flow_ids"] = ["fl2"]
    message = (f"send_contact_message: request POST /api/message is what flow fl2 sent at or after the check "
               f"step s6 (s5); {CHECK_END}")
    assert message in validate_scan_result(flow_result, check_nav_map)
    check_nav_map["steps"][3]["request_ids"] = ["r5"]  # s4, before the check, sent it already
    check_nav_map["steps"][3]["navigated_to"] = "http://localhost:3003/admin"  # and went to /admin already
    errors = validate_scan_result(flow_result, check_nav_map)
    assert not any("at or after the check step" in e for e in errors)


# -- review fixes, round 4: an escape is the character it stands for -------------------------------------

def test_selector_key_decodes_escapes_to_one_form():
    from webmcp_forge_drafter.validate import selector_key
    # A literal, a hex and a simple escape of one character give one key.
    assert selector_key("#book") == selector_key(r"#\62 ook") == selector_key(r"#\62ook") == selector_key(r"#b\ook")
    assert selector_key(r"#\!pay") == selector_key(r"#\21 pay") == selector_key(r"#\000021pay")
    assert selector_key(r"button#\31 pay") == selector_key(r"#\31 pa\79") == selector_key(r"#\31 p\61y")
    assert selector_key(r".\62 ook") == selector_key(".book")
    # A decoded character that is syntax stays escaped: `#a\ b` is one id, `#a b` is two parts.
    assert selector_key(r"#a\ b") != selector_key("#a b")
    assert selector_key(r"#a\.b") != selector_key("#a.b")
    # Attribute names and values: quoted or not, escaped or not.
    assert (selector_key('[name="book"]') == selector_key(r"[name=b\6f ok]") == selector_key(r"[n\61me='bo\ok']")
            == selector_key(r'[name="\62 ook"]'))
    assert selector_key(r'[name="a\"b"]') == selector_key(r"[name='a\22 b']")
    assert selector_key('[name="a b"]') != selector_key('[name="a"] b')


@pytest.mark.parametrize("recorded, used", [
    ("button#book", r"#\62 ook"),
    (r"button#\!pay", r"#\21 pay"),
    (r"button#\31 pay", r"#\31 pa\79"),
])
def test_a_decoded_escape_does_not_slip_past_the_consequential_floor(flow_map, flow_result, recorded, used):
    _book_as(flow_map, flow_result, recorded, used)
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith("book_room_with_note: uses the steps of flow fl2") for e in errors)


def test_a_decoded_escape_of_the_payment_step_is_refused(payment_map, payment_result):
    payment_map["steps"][-1]["css_selector"] = r"button#\31 pay"  # s7, the step that hit the payment page
    used = r"#\31 pa\79"
    payment_map["actions"][3]["css_selector"] = used
    payment_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "click", "selector": used})
    errors = validate_scan_result(payment_result, payment_map)
    assert any(e.startswith(f"prepare_gift_voucher: step {used} is where flow fl4 hit the payment page (s7)")
               for e in errors)


# -- review fixes, round 4: a native form submit has a footprint too ---------------------------------------

CONTACT_FORM = {
    "name": "submit_contact_note",
    "description": "Send a note to the owner with the site's contact form.",
    "input_schema": {"type": "object", "properties": {
        "name": {"type": "string", "description": "Your name"},
        "email": {"type": "string", "format": "email", "description": "Your email"},
        "phone": {"type": "string", "description": "Your phone"},
        "subject": {"type": "string", "description": "Subject"},
        "description": {"type": "string", "description": "The note"}},
        "required": ["name", "email", "phone", "subject", "description"], "additionalProperties": False},
    "annotations": {"readOnlyHint": False},
    "consequential": False,
    "action": {"type": "declarative_form", "form_selector": "#contact-form",
               "fields": {"name": "#name", "email": "#email", "phone": "#phone", "subject": "#subject",
                          "description": "#description"}},
    "available_on": ["/"],
}


def _contact_form_tool(site_map, result, flow_ids=None, **form):
    """f1 as a native form (POST /api/message unless `form` says else) and a declarative_form tool on it
    that cites `flow_ids` (none by default)."""
    f1 = site_map["forms"][0]
    f1.update({"native": True, "method": "post", "action": "http://localhost:3003/api/message", **form})
    result["manifest"]["tools"].append(copy.deepcopy(CONTACT_FORM))
    ev = _evidence("p1", None, [])
    ev["form_ids"] = ["f1"]
    if flow_ids:
        ev["flow_ids"] = flow_ids
    else:
        del ev["flow_ids"]
    result["evidence"]["submit_contact_note"] = ev
    return result["manifest"]["tools"][-1]


def _approve(tool):
    tool["consequential"] = True
    tool["requires_end_user_approval"] = True


FORM_FLOOR = ("submit_contact_note: uses the steps of flow fl2 (its selectors or its write request), whose tool "
              "design is consequential; keep consequential: true and requires_end_user_approval: true")


def test_a_native_form_tool_is_clean_when_it_touches_no_design(flow_map, flow_result):
    _contact_form_tool(flow_map, flow_result)
    assert not any(e.startswith("submit_contact_note:") for e in validate_scan_result(flow_result, flow_map))


def test_an_uncited_native_form_that_sends_a_consequential_write_is_held(flow_map, flow_result):
    flow_map["flows"][1]["request_ids"] = ["r5"]  # fl2 sent POST /api/message
    tool = _contact_form_tool(flow_map, flow_result)
    assert FORM_FLOOR in validate_scan_result(flow_result, flow_map)
    _approve(tool)
    assert not any(e.startswith("submit_contact_note:") for e in validate_scan_result(flow_result, flow_map))


def test_an_uncited_native_form_whose_submit_is_the_commit_button_is_held(flow_map, flow_result):
    _contact_form_tool(flow_map, flow_result, submit_css_selector="button.book", action="/contact")
    assert FORM_FLOOR in validate_scan_result(flow_result, flow_map)


def test_a_native_form_whose_submit_is_the_payment_step_is_refused(payment_map, payment_result):
    _contact_form_tool(payment_map, payment_result, submit_css_selector="#pay", action="/contact")
    errors = validate_scan_result(payment_result, payment_map)
    assert ("submit_contact_note: flow fl4 stopped at payment; a tool from it needs consequential: true and "
            "requires_end_user_approval: true") in errors
    assert ("submit_contact_note: submit #pay is where flow fl4 hit the payment page (s7); end the action before "
            "it, the person pays on the site") in errors


def test_a_native_form_that_sends_the_payment_request_is_refused(payment_map, payment_result):
    tool = _contact_form_tool(payment_map, payment_result, method="get", action="https://secure.payplus.co.il/pay")
    _approve(tool)
    errors = validate_scan_result(payment_result, payment_map)
    assert ("submit_contact_note: form #contact-form (GET /pay) is what flow fl4 sent at the payment page (s7); "
            "a tool never sends it, the person pays on the site") in errors


def test_a_cited_native_form_that_sends_what_the_flow_sent_after_the_check_is_refused(check_nav_map, flow_result):
    _before_the_check(flow_result)
    _approve(_contact_form_tool(check_nav_map, flow_result, flow_ids=["fl2"]))
    errors = validate_scan_result(flow_result, check_nav_map)
    assert (f"submit_contact_note: form #contact-form (POST /api/message) is what flow fl2 sent at or after the "
            f"check step s6 (s5); {CHECK_END}") in errors


def test_a_cited_native_form_whose_submit_is_after_the_check_is_refused(check_map, flow_result):
    _before_the_check(flow_result)
    _approve(_contact_form_tool(check_map, flow_result, flow_ids=["fl2"], submit_css_selector="#contact-form .book",
                                action="/contact"))
    check_map["steps"][4]["css_selector"] = "#contact-form .book"  # s5 Book, after the check
    errors = validate_scan_result(flow_result, check_map)
    assert (f"submit_contact_note: submit #contact-form .book (s5) is at or after the check step s6 of flow fl2; "
            f"{CHECK_END}") in errors


# -- review fixes, round 5: an escaped `#` is never an id ------------------------------------------------

TRICK = r".a\23 foo"  # the class `a#foo`: its `#` is escaped, so it is no id


def test_selector_key_takes_the_id_only_from_a_real_hash():
    from webmcp_forge_drafter.validate import selector_key
    assert selector_key(TRICK + "#pay") == "#pay"
    assert selector_key(TRICK + "#pay") == selector_key("button#pay")
    assert selector_key(TRICK) != selector_key("#foo")
    assert selector_key(TRICK) == r".a\#foo"
    assert selector_key(r"#\23 foo") == r"#\#foo"  # an escaped `#` inside an id stays part of it


def test_an_escaped_hash_does_not_slip_past_the_consequential_floor(flow_map, flow_result):
    _book_as(flow_map, flow_result, "button#book", TRICK + "#book")
    errors = validate_scan_result(flow_result, flow_map)
    assert ("book_room_with_note: uses the steps of flow fl2 (its selectors or its write request), whose tool "
            "design is consequential; keep consequential: true and requires_end_user_approval: true") in errors


def test_an_escaped_hash_does_not_slip_past_the_payment_step(payment_map, payment_result):
    used = TRICK + "#pay"  # s7 is button#pay
    payment_map["actions"][3]["css_selector"] = used
    payment_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "click", "selector": used})
    errors = validate_scan_result(payment_result, payment_map)
    assert (f"prepare_gift_voucher: step {used} is where flow fl4 hit the payment page (s7); end the action "
            "before it, the person pays on the site") in errors


def test_an_escaped_hash_does_not_slip_past_the_check_cutoff(check_map, flow_result):
    check_map["steps"][4]["css_selector"] = "button#book"  # s5 Book, after the check s6
    used = TRICK + "#book"
    check_map["actions"][3]["css_selector"] = used
    book = _before_the_check(flow_result)
    book["action"]["steps"].append({"op": "click", "selector": used})
    errors = validate_scan_result(flow_result, check_map)
    assert (f"book_room_with_note: step {used} (s5) is at or after the check step s6 of flow fl2; {CHECK_END}"
            ) in errors


def test_an_escaped_hash_does_not_slip_past_the_check_box_click(check_map, flow_result):
    flow_result["skipped"].append({"target": "flow fl2", "reason": "the terms box needs a person"})
    used = TRICK + "#terms"  # s6 is input#terms
    check_map["actions"][3]["css_selector"] = used
    book = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "book_room_with_note")
    book["action"]["steps"] = [book["action"]["steps"][0], {"op": "click", "selector": used}]
    errors = validate_scan_result(flow_result, check_map)
    assert (f"book_room_with_note: step {used} was recorded as a check (s6); a click toggles the box and "
            "can turn a wanted value off; leave it out") in errors


# -- review fixes, round 5: the loader submits a form with its own method and action ----------------------

def test_a_form_whose_own_endpoint_is_the_payment_request_is_held(payment_map, payment_result):
    """The picked button overrides to GET /preview, but the loader calls requestSubmit() with no
    submitter, so the browser sends the form's own POST /pay."""
    payment_map["requests"][-1]["method"] = "POST"  # r6: fl4's payment step sent POST /pay
    tool = _contact_form_tool(payment_map, payment_result, method="get", action="http://localhost:3003/preview",
                              own_method="post", own_action="http://localhost:3003/pay")
    _approve(tool)
    assert validate_doc("site-map", payment_map) == []
    errors = validate_scan_result(payment_result, payment_map)
    assert ("submit_contact_note: form #contact-form (POST /pay, the form's own method and action, which the "
            "loader sends) is what flow fl4 sent at the payment page (s7); a tool never sends it, the person "
            "pays on the site") in errors


def test_a_form_whose_own_endpoint_is_a_consequential_write_is_held(flow_map, flow_result):
    flow_map["flows"][1]["request_ids"] = ["r5"]  # fl2 sent POST /api/message
    _contact_form_tool(flow_map, flow_result, method="get", action="http://localhost:3003/preview",
                       own_method="post", own_action="http://localhost:3003/api/message")
    assert FORM_FLOOR in validate_scan_result(flow_result, flow_map)


def test_a_form_with_no_own_endpoint_recorded_matches_its_path_with_any_method(payment_map, payment_result):
    """An older site map has no own_method / own_action: the button may have overridden the method, so
    the recorded path counts with any method (and the page's path, the form's action when it has none)."""
    payment_map["requests"][-1]["method"] = "POST"  # r6: POST /pay
    tool = _contact_form_tool(payment_map, payment_result, method="get", action="http://localhost:3003/pay")
    _approve(tool)
    errors = validate_scan_result(payment_result, payment_map)
    assert ("submit_contact_note: form #contact-form (any method to /pay: the site map has no own method and "
            "action for the form) is what flow fl4 sent at the payment page (s7); a tool never sends it, the "
            "person pays on the site") in errors


def test_a_form_with_its_own_endpoint_recorded_is_not_held_by_another_method(payment_map, payment_result):
    payment_map["requests"][-1]["method"] = "POST"  # r6: POST /pay
    tool = _contact_form_tool(payment_map, payment_result, method="get", action="http://localhost:3003/pay",
                              own_method="get", own_action="http://localhost:3003/pay")
    _approve(tool)
    assert not any(e.startswith("submit_contact_note:") for e in validate_scan_result(payment_result, payment_map))


# -- review fixes, round 6: the method the browser really uses ---------------------------------------------

def test_a_form_whose_own_method_is_invalid_is_held_as_a_get(payment_map, payment_result):
    """method="put" is not a form method, so the browser sends GET: the loader's requestSubmit() with no
    submitter sends GET /pay (r6, fl4's payment step), even though the button overrides to POST /preview.
    A site map from before the scanner wrote GET keeps the raw "put"; the validator reads it as GET."""
    tool = _contact_form_tool(payment_map, payment_result, method="post", action="http://localhost:3003/preview",
                              own_method="put", own_action="http://localhost:3003/pay")
    _approve(tool)
    errors = validate_scan_result(payment_result, payment_map)
    assert ("submit_contact_note: form #contact-form (GET /pay, the form's own method and action, which the "
            "loader sends) is what flow fl4 sent at the payment page (s7); a tool never sends it, the person "
            "pays on the site") in errors


def test_a_dialog_form_sends_nothing_of_its_own(payment_map, payment_result):
    """method="dialog" only closes its <dialog>: requestSubmit() with no submitter sends no request."""
    tool = _contact_form_tool(payment_map, payment_result, method="post", action="http://localhost:3003/preview",
                              own_method="DIALOG", own_action="http://localhost:3003/pay")
    _approve(tool)
    assert not any(e.startswith("submit_contact_note:") for e in validate_scan_result(payment_result, payment_map))


# -- file uploads: the loader cannot set an <input type=file> ----------------------------------------

def _cv_form():
    return {"id": "f6", "page_id": "p1", "selector": "form#apply", "css_selector": "form#apply", "native": True,
            "method": "post", "action": "http://localhost:3003/apply", "submit_selector": "#send",
            "submit_css_selector": "#send", "kind_hint": "unknown", "risk": "mutating", "submitted": False,
            "fields": [
                {"name": "your-name", "label": "Name", "type": "text", "required": False, "constraints": NO_LIMITS,
                 "options": [], "placeholder": "", "selector": '[name="your-name"]', "css_selector": '[name="your-name"]'},
                {"name": "cv-file", "label": "", "type": "file", "required": False, "constraints": NO_LIMITS,
                 "options": [], "placeholder": "", "selector": '[name="cv-file"]', "css_selector": '[name="cv-file"]'}]}


@pytest.fixture
def cv_map(board_map):
    board_map["forms"].append(_cv_form())
    board_map["steps"].append({"id": "s6", "page_id": "p1", "kind": "fill", "css_selector": 'input[name="cv-file"]',
                             "label": "CV", "value": "", "request_ids": [], "navigated_to": None})
    board_map["flows"].append({"id": "fl2", "name": "Attach a CV", "why": "Picked the CV box.", "task": "t2",
                             "start_page": "p1", "steps": ["s6"], "request_ids": [], "outcome": "completed",
                             "stopped_by": None,
                             "tool": {"name": "attach_cv", "type": "dom_simulation", "consequential": False,
                                      "description": "Attach a CV.", "inputs": {"cv": "s6"}, "fixed": [],
                                      "available_on": ["/"]}})
    assert validate_doc("site-map", board_map) == []
    return board_map


def test_get_form_and_list_forms_mark_a_file_field(cv_map):
    tools = tools_by_name(cv_map)
    form = json.loads(tools["get_form"].invoke({"id": "f6"}))
    cv = next(f for f in form["fields"] if f["name"] == "cv-file")
    assert cv["file_upload"] is True
    assert "file_upload" not in next(f for f in form["fields"] if f["name"] == "your-name")
    assert "file_upload" not in next(f for f in cv_map["forms"][-1]["fields"] if f["name"] == "cv-file")  # a copy
    rows = json.loads(tools["list_forms"].invoke({}))
    rows = rows["items"] if isinstance(rows, dict) else rows
    row = next(r for r in rows if r["id"] == "f6")
    assert row["file_fields"] == ["cv-file"]


def test_get_flow_marks_an_input_linked_to_a_file_field(cv_map):
    out = json.loads(tools_by_name(cv_map)["get_flow"].invoke({"id": "fl2"}))
    assert out["input_fields"]["cv"]["file_upload"] is True
    fl1 = json.loads(tools_by_name(cv_map)["get_flow"].invoke({"id": "fl1"}))
    assert "file_upload" not in fl1["input_fields"]["region"]


def test_a_dom_step_on_a_recorded_file_step_is_refused(cv_map, board_result):
    board_result["manifest"]["tools"].append({
        "name": "attach_cv", "description": "Attach a CV to the application.",
        "input_schema": {"type": "object", "properties": {"cv": {"type": "string"}}, "required": ["cv"],
                         "additionalProperties": False},
        "annotations": {}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": 'input[name="cv-file"]',
                                                        "value": "{{cv}}"}]}})
    board_result["evidence"]["attach_cv"] = _evidence("p1", "fl2", ["s6"])
    errors = validate_scan_result(board_result, cv_map)
    assert ('attach_cv: step fill input[name="cv-file"] is the file upload field cv-file; the loader cannot '
            "attach a file; skip this form (a skipped entry that names it) until the loader supports files") in errors


def test_the_prompt_says_to_skip_a_form_that_needs_a_file():
    for phrase in ("`file_upload: true`", "the loader cannot attach a file", "until the loader supports files"):
        assert phrase in SYSTEM_PROMPT


def test_the_prompt_says_to_skip_a_form_with_an_optional_file_field_too():
    prompt = " ".join(SYSTEM_PROMPT.split())
    assert "A form with a file field, required or not, gets no tool that sends it" in prompt
    assert "unless the page says the file is optional" in prompt
    for word in OPTIONAL_FILE_WORDS:
        assert word in prompt


def test_a_job_application_that_leaves_the_optional_cv_out_is_refused(cv_map, board_result):
    """jobs.example.com: cv-file is required: false (Contact Form 7 checks it on the server) and has
    an empty label, and a draft sent applications without a CV, with a review note (that says
    "optional", which does not count: only the page's words do). Refused."""
    board_result["manifest"]["tools"].append({
        "name": "submit_job_application", "description": "Apply for the job.",
        "input_schema": {"type": "object", "properties": {"your-name": {"type": "string"}},
                         "additionalProperties": False},
        "annotations": {}, "consequential": True, "requires_end_user_approval": True, "available_on": ["/"],
        "action": {"type": "declarative_form", "form_selector": "form#apply",
                   "fields": {"your-name": '[name="your-name"]'}}})
    board_result["evidence"]["submit_job_application"] = {
        "page_ids": ["p1"], "form_ids": ["f6"], "action_ids": [], "request_ids": [],
        "tier_reason": "The application form.", "confidence": 0.8}
    board_result["review_notes"].append("submit_job_application: the optional cv-file upload is omitted; "
                                      "no CV file is sent.")
    board_result["skipped"].append({"target": "fl2", "reason": "a file upload; skip until the loader supports files"})
    assert validate_scan_result(board_result, cv_map) == [
        "submit_job_application: form field cv-file is a file upload; it is not required in the site map, but "
        "the page does not say it is optional, so the site may still need the file (a CV box is often checked "
        "only by the server); the loader cannot "
        "attach a file; skip this form (a skipped entry that names it) until the loader supports files"]


# -- covered designs: a design that only repeats the first steps of a longer tool ---------------------
# The real job board: the explorer made "Choose a job category" (one select) and "Choose a region"
# (one select) next to the search (both selects and Find), and the agent made three tools.

def _one_step_design(flow_id, step_id, name, selector, value, input_name, **tool):
    step = {"id": step_id, "page_id": "p1", "kind": "select", "css_selector": selector, "label": name,
            "value": value, "request_ids": [], "navigated_to": None}
    flow = {"id": flow_id, "name": name, "why": "Picked one value and did not search.", "task": "t9",
            "start_page": "p1", "steps": [step_id], "request_ids": [], "outcome": "completed", "stopped_by": None,
            "tool": {"name": input_name, "type": "dom_simulation", "consequential": False, "description": name,
                     "inputs": {input_name: step_id}, "fixed": [], "available_on": ["/"], **tool}}
    return step, flow


def _one_step_tool(name, selector, input_name, enum):
    return {"name": name, "description": f"Choose {input_name} in the job search form without searching.",
            "input_schema": {"type": "object", "properties": {input_name: {"type": "string", "enum": enum}},
                             "required": [input_name], "additionalProperties": False},
            "annotations": {"readOnlyHint": True}, "consequential": False, "available_on": ["/"],
            "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": selector,
                                                            "value": "{{" + input_name + "}}"}]}}


@pytest.fixture
def sub_map(board_map):
    for step, flow in (_one_step_design("fl10", "s10", "Choose a job category", M1, "admin", "employment_field"),
                       _one_step_design("fl11", "s11", "Choose a region", M2, REGIONS[1], "region")):
        board_map["steps"].append(step)
        board_map["flows"].append(flow)
    assert validate_doc("site-map", board_map) == []
    return board_map


@pytest.fixture
def sub_result(board_result):
    for name, sel, inp, enum, flow, step in (("select_job_category", M1, "employment_field", JOB_FIELDS, "fl10", "s10"),
                                             ("select_job_search_region", M2, "region", REGIONS, "fl11", "s11")):
        board_result["manifest"]["tools"].append(_one_step_tool(name, sel, inp, enum))
        board_result["evidence"][name] = _evidence("p1", flow, [step])
    return board_result


def _covered(name, flow_id, cover="search_jobs"):
    return (f"{name}: covered by {cover}: every step of flow {flow_id}'s design is in {cover}, in order and on "
            f"the same routes, and {name} does not submit or write on its own; drop {name} and add a skipped "
            f"entry that names {flow_id} and {cover}")


def test_a_design_inside_a_longer_tool_is_covered(sub_map, sub_result):
    errors = validate_scan_result(sub_result, sub_map)
    assert _covered("select_job_category", "fl10") in errors
    assert _covered("select_job_search_region", "fl11") in errors  # in order, not only a prefix
    assert [e for e in errors if "covered by" not in e] == []


def test_a_covered_design_is_dropped_by_the_unit_flow_with_a_skip(sub_map, sub_result):
    from webmcp_forge_drafter.unit_flow import _join, flow_units
    units = {u.id: u for u in flow_units(sub_map, 8)}
    by_flow = {u.flow_id: u for u in units.values()}
    runs = []
    from webmcp_forge_drafter.unit_flow import _UnitRun
    for name in ("search_jobs", "select_job_category", "select_job_search_region"):
        tool = next(t for t in sub_result["manifest"]["tools"] if t["name"] == name)
        ev = sub_result["evidence"][name]
        runs.append(_UnitRun(by_flow[ev["flow_ids"][0]], _flow_answer(copy.deepcopy(tool), copy.deepcopy(ev)), []))
    joined = _join(runs, None, units, sub_map)
    assert [t["name"] for t in joined.tools] == ["search_jobs"]
    assert set(joined.evidence) == {"search_jobs"}
    targets = [s["target"] for s in joined.skipped]
    assert "flow fl10 Choose a job category (u9, tool select_job_category)" in targets
    assert any("fl11" in s["target"] and "covered by search_jobs" in s["reason"] for s in joined.skipped)
    # The whole draft is clean: flow coverage takes the skip, and nothing else is missing.
    draft = copy.deepcopy(sub_result)
    draft["manifest"]["tools"] = [t for t in draft["manifest"]["tools"] if t["name"] not in
                                  ("select_job_category", "select_job_search_region")]
    for name in ("select_job_category", "select_job_search_region"):
        del draft["evidence"][name]
    draft["skipped"] += joined.skipped
    assert validate_scan_result(draft, sub_map) == []


def test_a_design_that_ends_in_its_own_submit_is_not_covered(sub_map, sub_result):
    # "Add to cart" inside "add to cart and check out": a prefix, but it presses its own button.
    category = next(t for t in sub_result["manifest"]["tools"] if t["name"] == "select_job_category")
    category["action"]["steps"].append({"op": "click", "selector": M4})
    sub_map["steps"].append({"id": "s12", "page_id": "p1", "kind": "click", "css_selector": M4, "label": "Find jobs",
                             "value": "", "request_ids": [], "navigated_to": None})
    flow = next(f for f in sub_map["flows"] if f["id"] == "fl10")
    flow["steps"].append("s12")
    flow["tool"]["fixed"] = ["s12"]
    errors = validate_scan_result(sub_result, sub_map)
    assert not any(e.startswith("select_job_category: covered by") for e in errors), errors


def test_a_design_step_that_sent_a_write_is_not_covered(sub_map, sub_result):
    sub_map["requests"].append({**copy.deepcopy(sub_map["requests"][0]), "id": "r90", "method": "POST",
                                "path_template": "/api/prefs", "url": "http://localhost:3003/api/prefs"})
    next(s for s in sub_map["steps"] if s["id"] == "s10")["request_ids"] = ["r90"]
    errors = validate_scan_result(sub_result, sub_map)
    assert not any(e.startswith("select_job_category: covered by") for e in errors), errors


def test_a_consequential_design_is_never_covered_by_a_tool_that_is_not(sub_map, sub_result):
    next(f for f in sub_map["flows"] if f["id"] == "fl10")["tool"]["consequential"] = True
    category = next(t for t in sub_result["manifest"]["tools"] if t["name"] == "select_job_category")
    category.update(consequential=True, requires_end_user_approval=True, annotations={})
    errors = validate_scan_result(sub_result, sub_map)
    assert not any(e.startswith("select_job_category: covered by") for e in errors), errors
    _search(sub_result).update(consequential=True, requires_end_user_approval=True, annotations={})
    assert _covered("select_job_category", "fl10") in validate_scan_result(sub_result, sub_map)


def test_a_design_on_a_route_the_longer_tool_is_not_on_is_not_covered(sub_map, sub_result):
    _search(sub_result)["available_on"] = ["/reservation/{id}"]
    errors = validate_scan_result(sub_result, sub_map)
    assert not any("covered by" in e for e in errors), errors


def test_the_prompt_says_a_covered_design_gets_a_skip(flow_map):
    for prompt in (system_prompt(flow_map), unit_prompt(flow_map)):
        for phrase in ("is covered by that tool", "ends with its own click or write",
                       "never covered by a tool that is not consequential"):
            assert phrase in prompt


def test_the_prompt_says_an_item_read_is_not_on_the_list_page(flow_map):
    # #620: ticketshop's read_past_show_details kept the archive list /event/archive, which has no h1.event-card-title
    for prompt in (system_prompt(flow_map), unit_prompt(flow_map)):
        assert "never the list page" in prompt and "only its item page routes" in prompt and "the list page does not have the item's selectors" in prompt


# -- review fixes: a declarative_form on a family route -------------------------------------------------

def _job_forms(site_map, result, b_route="/jobs/b/", **b_form):
    """Two job pages with a native #contact-form each (f8 on /jobs/a/, f9 on `b_route`), each posting to
    its own page plus a #fragment, as the real job board does; `b_form` changes f9. The contact form tool
    is offered on /jobs/{slug}/ and cites f8."""
    tool = _contact_form_tool(site_map, result)
    for pid, fid, route, extra in (("p4", "f8", "/jobs/a/", {}), ("p5", "f9", b_route, b_form)):
        url = f"http://localhost:3003{route}"
        page = copy.deepcopy(site_map["pages"][0])
        page.update(id=pid, url=url, route_template=route)
        site_map["pages"].append(page)
        form = copy.deepcopy(site_map["forms"][0])
        form.update({"id": fid, "page_id": pid, "method": "post", "action": f"{url}#wpcf7-{pid}",
                     "own_method": "post", "own_action": f"{url}#wpcf7-{pid}", **extra})
        site_map["forms"].append(form)
    tool["available_on"] = ["/jobs/{slug}/"]
    result["evidence"]["submit_contact_note"]["form_ids"] = ["f8"]
    result["evidence"]["submit_contact_note"]["page_ids"] = ["p4", "p5"]
    assert validate_doc("site-map", site_map) == []
    return tool


def _form_errors(result, site_map):
    return [e for e in validate_scan_result(result, site_map) if e.startswith("submit_contact_note:")]


def test_a_form_tool_on_a_family_route_is_clean_when_each_page_posts_to_itself(flow_map, flow_result):
    """Each job page's form posts to its own page (/jobs/a/#wpcf7-p4, /jobs/b/#wpcf7-p5): one pattern."""
    _job_forms(flow_map, flow_result)
    assert _form_errors(flow_result, flow_map) == []


def test_a_form_tool_on_a_family_route_is_refused_when_a_sibling_form_pays(payment_map, payment_result):
    """/jobs/apply-now/ has a #contact-form too, but it sends GET /pay with the payment button: the tool
    would run there as well, so the forms must agree, and the payment rules see both."""
    _approve(_job_forms(payment_map, payment_result, "/jobs/apply-now/", method="get", own_method="get",
                        action="https://secure.payplus.co.il/pay", own_action="https://secure.payplus.co.il/pay",
                        submit_css_selector="#pay"))
    errors = _form_errors(payment_result, payment_map)
    assert ("submit_contact_note: form_selector #contact-form is not the same form on every page /jobs/{slug}/ "
            "covers: f8 on /jobs/a/ sends POST to its own page with fields description, email, name, phone, "
            "subject; f9 on /jobs/apply-now/ sends GET secure.payplus.co.il/pay with fields description, email, "
            "name, phone, subject; a page published later may differ too: list the pages' own routes") in errors
    assert ("submit_contact_note: submit #pay is where flow fl4 hit the payment page (s7); end the action before "
            "it, the person pays on the site") in errors
    assert ("submit_contact_note: form #contact-form (GET /pay) is what flow fl4 sent at the payment page (s7); "
            "a tool never sends it, the person pays on the site") in errors


def test_a_form_tool_on_a_family_route_is_refused_when_the_fields_differ(flow_map, flow_result):
    fields = [f for f in flow_map["forms"][0]["fields"] if f["name"] != "phone"]
    _job_forms(flow_map, flow_result, fields=copy.deepcopy(fields))
    errors = _form_errors(flow_result, flow_map)
    assert any(e.startswith("submit_contact_note: form_selector #contact-form is not the same form on every page")
               and "f9 on /jobs/b/ sends POST to its own page with fields description, email, name, subject;" in e
               for e in errors), errors


def test_a_form_tool_on_a_family_route_is_refused_when_a_sibling_posts_elsewhere(flow_map, flow_result):
    _job_forms(flow_map, flow_result, action="http://localhost:3003/api/message",
               own_action="http://localhost:3003/api/message")
    errors = _form_errors(flow_result, flow_map)
    assert any("f9 on /jobs/b/ sends POST /api/message with fields" in e for e in errors), errors


# -- covered designs compare values too: a fixed value covers only the same value ---------------------

def _category_tool(result):
    return next(t for t in result["manifest"]["tools"] if t["name"] == "select_job_category")


def _fix_search_category(result, value="admin"):
    search = _search(result)
    search["action"]["steps"][0]["value"] = value
    del search["input_schema"]["properties"]["employment_field"]
    search["input_schema"]["required"] = ["region"]


def test_a_tool_that_fixes_a_value_does_not_cover_a_tool_that_takes_any(sub_map, sub_result):
    # search_jobs always picks "admin"; select_job_category takes any of the categories.
    _fix_search_category(sub_result)
    errors = validate_scan_result(sub_result, sub_map)
    assert _covered("select_job_category", "fl10") not in errors
    assert _covered("select_job_search_region", "fl11") in errors  # the region input still takes every value


def test_a_fixed_value_is_covered_by_the_same_value_or_an_input_that_takes_it(sub_map, sub_result):
    category = _category_tool(sub_result)
    category["action"]["steps"][0]["value"] = "admin"
    category["input_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    assert _covered("select_job_category", "fl10") in validate_scan_result(sub_result, sub_map)  # admin is in the enum
    _fix_search_category(sub_result, "admin")
    # The design fl10 still takes any category, so search_jobs (always admin) does not do its job.
    assert _covered("select_job_category", "fl10") not in validate_scan_result(sub_result, sub_map)
    design = next(f for f in sub_map["flows"] if f["id"] == "fl10")["tool"]
    design.update(inputs={}, fixed=["s10"])  # the design picks the recorded "admin" too
    assert _covered("select_job_category", "fl10") in validate_scan_result(sub_result, sub_map)
    _search(sub_result)["action"]["steps"][0]["value"] = "engineering"
    assert _covered("select_job_category", "fl10") not in validate_scan_result(sub_result, sub_map)


@pytest.mark.parametrize("mine, theirs, covered", [
    ({"type": "string", "enum": JOB_FIELDS[:2]}, {"type": "string", "enum": JOB_FIELDS}, True),  # a subset
    ({"type": "string", "enum": JOB_FIELDS}, {"type": "string", "enum": JOB_FIELDS[:2]}, False),  # wider
    ({"type": "string"}, {"type": "string", "enum": JOB_FIELDS}, False),  # free string, not only the enum
    ({"type": "string", "enum": JOB_FIELDS}, {"type": "string"}, False),  # free string covers only free string
    ({"type": "string"}, {"type": "string"}, True),
    ({"type": "string"}, {"type": "string", "maxLength": 5}, False),  # the longer tool takes less
])
def test_an_input_is_covered_only_by_an_input_that_takes_every_value(sub_map, sub_result, mine, theirs, covered):
    _category_tool(sub_result)["input_schema"]["properties"]["employment_field"] = mine
    _search(sub_result)["input_schema"]["properties"]["employment_field"] = theirs
    assert (_covered("select_job_category", "fl10") in validate_scan_result(sub_result, sub_map)) is covered


def test_the_unit_flow_keeps_a_tool_the_longer_tool_does_not_cover(sub_map, sub_result):
    from webmcp_forge_drafter.validate import covered_tools
    _fix_search_category(sub_result)
    found = covered_tools(sub_result["manifest"]["tools"], sub_result["evidence"], sub_map)
    assert [c.tool for c in found] == ["select_job_search_region"]


# -- file uploads: a click on another spelling of the file field, and where the step runs ------------

def test_a_click_on_another_spelling_of_a_file_field_is_refused(cv_map, board_result):
    # The field is [name="cv-file"]; the explorer recorded a click on input[name=cv-file].
    step = next(s for s in cv_map["steps"] if s["id"] == "s6")
    step.update(kind="click", css_selector="input[name=cv-file]")
    board_result["manifest"]["tools"].append({
        "name": "attach_cv", "description": "Open the CV box of the application.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": "input[name=cv-file]"}]}})
    board_result["evidence"]["attach_cv"] = _evidence("p1", "fl2", ["s6"])
    errors = validate_scan_result(board_result, cv_map)
    assert ("attach_cv: step click input[name=cv-file] is the file upload field cv-file; the loader cannot attach "
            "a file; skip this form (a skipped entry that names it) until the loader supports files") in errors


# -- file uploads: a click on another recorded spelling of the submit or of the file box -------------

CV_HINT = ("the loader cannot attach a file; skip this form (a skipped entry that names it) until the loader "
           "supports files")
CV_OPTIONAL = ("is a file upload; it is not required in the site map, but the page does not say it is optional, "
               "so the site may still need the file (a CV box is often checked only by the server)")


def _record_click(site_map, selector, label="", request_ids=()):
    site_map["steps"].append({"id": "s7", "page_id": "p1", "kind": "click", "css_selector": selector,
                              "label": label, "value": "", "request_ids": list(request_ids),
                              "navigated_to": None})


def _send_application(result, selector):
    result["manifest"]["tools"].append({
        "name": "send_application", "description": "Press the button of the job application.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {}, "consequential": True, "requires_end_user_approval": True, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": selector}]}})
    result["evidence"]["send_application"] = _evidence("p1", "fl2", ["s7"])


def _apply_request(site_map):
    """The application form's own submission (POST /apply), sent by the recorded click s7."""
    site_map["requests"].append({**copy.deepcopy(site_map["requests"][0]), "id": "r9", "method": "POST",
                                 "url": "http://localhost:3003/apply", "path_template": "/apply",
                                 "triggered_by": "step:s7", "role": "write"})


@pytest.mark.parametrize("selector, label, sends", [
    ("button#send", "", False),  # the submit with a tag in front (already caught)
    ("form#apply input[type=submit]", "", False),  # inside the form's own selector
    ("#apply > button", "", False),
    ("main form#apply button.primary", "", False),
    ("div.actions > button.primary", "Send", False),  # the submit's own text
    ("button.go", "", True),  # the click sent the form's own request
])
def test_a_click_on_another_recorded_spelling_of_the_submit_is_refused(cv_map, board_result, selector, label,
                                                                       sends):
    form = next(f for f in cv_map["forms"] if f["id"] == "f6")
    form["submit_selector"] = 'button:has-text("Send")'
    _record_click(cv_map, selector, label, ["r9"] if sends else [])
    if sends:
        _apply_request(cv_map)
    _send_application(board_result, selector)
    errors = validate_scan_result(board_result, cv_map)
    assert (f"send_application: step click {selector} submits form f6, whose form field cv-file {CV_OPTIONAL}; "
            f"{CV_HINT}") in errors, errors


@pytest.mark.parametrize("selector, label", [
    ("button#cookie-later", "Later"),  # another button on the page
    ('form#apply [name="your-name"]', ""),  # a text box of the form, inside its selector
])
def test_a_click_that_is_not_the_submit_is_not_refused(cv_map, board_result, selector, label):
    _record_click(cv_map, selector, label)
    _send_application(board_result, selector)
    errors = validate_scan_result(board_result, cv_map)
    assert not any(e.startswith("send_application:") and "file upload" in e for e in errors), errors


@pytest.mark.parametrize("selector, label", [
    ("form#apply input[type=file]", ""),  # inside the form, a file box
    ('#apply [name="cv-file"]', ""),  # inside the form, the CV box by name
    ("span.upload", "Upload CV"),  # the CV box's own label
])
def test_a_click_on_another_recorded_spelling_of_the_file_box_is_refused(cv_map, board_result, selector, label):
    cv = next(fld for f in cv_map["forms"] if f["id"] == "f6" for fld in f["fields"] if fld["name"] == "cv-file")
    cv["label"] = "Upload CV"
    _record_click(cv_map, selector, label)
    _send_application(board_result, selector)
    errors = validate_scan_result(board_result, cv_map)
    assert f"send_application: step click {selector} is the file upload field cv-file; {CV_HINT}" in errors, errors


# -- file uploads: a request says "this click sends the form" only when it is the form's own request -------

def _click_that_sent(site_map, result, url, action="http://localhost:3003/apply"):
    """The CV form f6 posts to `action`; the click on button.go (recorded as s7) sent POST `url`."""
    next(f for f in site_map["forms"] if f["id"] == "f6")["action"] = action
    _record_click(site_map, "button.go", "", ["r9"])
    _apply_request(site_map)
    site_map["requests"][-1]["url"] = url
    _send_application(result, "button.go")


def _skip_the_cv_form(result, *more):
    """Skipped entries for the CV form f6 (it needs a file) and `more`: so the draft has no error of its own."""
    result["skipped"] += [{"target": "f6", "reason": "needs a CV file; the loader cannot attach one"},
                          *({"target": t, "reason": "not a tool of its own"} for t in more)]


@pytest.mark.parametrize("action, url", [
    ("http://localhost:3003/apply?operation=send", "http://localhost:3003/apply?operation=preview"),
    ("http://localhost:3003/apply", "https://metrics.example/apply"),  # another origin, the same path
    ("http://localhost:3003/apply", "http://localhost:3003/apply?operation=preview"),
    ("http://localhost:3003/apply?op=a&op=b", "http://localhost:3003/apply?op=b&op=a"),  # a repeated key's order
])
def test_a_click_that_sent_another_request_does_not_submit_the_file_form(cv_map, board_result, action, url):
    # At the parent commit (before the spellings rule) this draft had no error at all.
    _click_that_sent(cv_map, board_result, url, action)
    _skip_the_cv_form(board_result, "r9")
    assert validate_scan_result(board_result, cv_map) == []


@pytest.mark.parametrize("action, url", [
    ("http://localhost:3003/apply?a=1&b=2", "http://localhost:3003/apply?b=2&a=1"),  # keys in any order
    ("http://localhost:3003/jobs/%d7%91/", "http://localhost:3003/jobs/%D7%91/"),  # hex digits in any case
    ("/apply", "http://localhost:3003/apply"),  # an action read against the form's page
])
def test_a_click_that_sent_the_form_own_request_submits_it(cv_map, board_result, action, url):
    _click_that_sent(cv_map, board_result, url, action)
    errors = validate_scan_result(board_result, cv_map)
    assert (f"send_application: step click button.go submits form f6, whose form field cv-file {CV_OPTIONAL}; "
            f"{CV_HINT}") in errors, errors


# -- file uploads: a GET form puts its fields in the query, in place of the action's own query -------------
#
# The guard only cares about a form with a file box. A browser that sends such a form by GET always puts
# the file box's name in the query (`cv-file=`, empty or with the file's name). So a GET is the form's
# submit when the scanner saw the form send that very request, or when it goes to the form's action
# (origin and path) and its query has a file box's name.

def _get_click_that_sent(site_map, result, url, action="/apply?operation=send", own=False):
    """The CV form f6 sends GET to `action` (its own method, or the picked button's when not `own`);
    the click on button.go (s7) sent GET `url`."""
    form = next(f for f in site_map["forms"] if f["id"] == "f6")
    if own:
        form.update(own_method="get", own_action=action)
    else:
        form.update(method="get", action=action)
    _click_that_sent(site_map, result, url, form["action"])
    site_map["requests"][-1].update(method="GET", role="read")


CV_SUBMIT_ERROR = (f"send_application: step click button.go submits form f6, whose form field cv-file {CV_OPTIONAL}; "
                   f"{CV_HINT}")


@pytest.mark.parametrize("url, own", [
    ("http://localhost:3003/apply?your-name=Alice&cv-file=", False),  # the browser's own query, not ?operation=send
    ("http://localhost:3003/apply?cv-file=&your-name=Alice", True),  # the form's own method is GET
    ("http://localhost:3003/apply?your-name=&cv-file=", False),  # every field, all of them empty
    ("http://localhost:3003/apply?cv-file=cv.pdf", False),  # only the file box (the other field is disabled)
    ("http://localhost:3003/apply?your-name=Alice&cv-file=&submit=send", False),  # a named submit button adds its name
    ("http://localhost:3003/apply?your-name=Alice&cv-file=&submit=send&lang=en", False),  # more keys: still the file box
])
def test_a_click_that_sent_a_get_form_with_its_file_box_submits_it(cv_map, board_result, url, own):
    _get_click_that_sent(cv_map, board_result, url, own=own)
    errors = validate_scan_result(board_result, cv_map)
    assert CV_SUBMIT_ERROR in errors, errors


@pytest.mark.parametrize("url", [
    "http://localhost:3003/apply?page=2",  # not a field of the form
    "http://localhost:3003/apply?your-name=Alice&page=2",  # no file box name
    "http://localhost:3003/apply?your-name=Alice",  # no file box name: the browser always sends cv-file=
    "http://localhost:3003/apply",  # no query: no field sent
    "http://localhost:3003/apply?operation=send",  # the action as written, but no file box name
    "http://localhost:3003/apply/?cv-file=",  # another path
    "https://metrics.example/apply?cv-file=",  # another origin
])
def test_a_get_request_without_the_file_box_does_not_submit_the_get_form(cv_map, board_result, url):
    _get_click_that_sent(cv_map, board_result, url)
    _skip_the_cv_form(board_result, "r9")
    assert validate_scan_result(board_result, cv_map) == []


def test_an_outside_link_to_the_get_form_action_does_not_submit_it(cv_map, board_result):
    # The form says GET /apply; a link outside it (button.go) opens GET /apply, with no field at all.
    # The same URL as the declared action is not enough: a real submit would send cv-file=.
    _get_click_that_sent(cv_map, board_result, "http://localhost:3003/apply", action="/apply")
    _skip_the_cv_form(board_result, "r9")
    assert validate_scan_result(board_result, cv_map) == []


def test_a_get_form_submit_with_a_disabled_field_left_out_submits_it(cv_map, board_result):
    # your-name is disabled, so the browser does not send it: GET /apply?cv-file= is still the form.
    _get_click_that_sent(cv_map, board_result, "http://localhost:3003/apply?cv-file=", action="/apply")
    assert CV_SUBMIT_ERROR in validate_scan_result(board_result, cv_map)


def test_a_request_the_scanner_saw_the_get_form_send_always_counts(cv_map, board_result):
    # No file box name in the query, but the scanner saw form f6 send this very request: the same one is f6.
    url = "http://localhost:3003/apply?your-name=Alice"
    _get_click_that_sent(cv_map, board_result, url)
    cv_map["requests"].append({**copy.deepcopy(cv_map["requests"][-1]), "id": "r10", "triggered_by": "form:f6"})
    assert CV_SUBMIT_ERROR in validate_scan_result(board_result, cv_map)


def test_a_get_with_only_a_field_named_page_does_not_submit_the_get_form(cv_map, board_result):
    # The form has a field `page`, but a real submit also sends cv-file: ?page=2 is a pager link.
    form = next(f for f in cv_map["forms"] if f["id"] == "f6")
    form["fields"].append({**copy.deepcopy(form["fields"][0]), "name": "page", "label": "Page",
                           "selector": '[name="page"]', "css_selector": '[name="page"]'})
    _get_click_that_sent(cv_map, board_result, "http://localhost:3003/apply?page=2")
    _skip_the_cv_form(board_result, "r9")
    assert validate_scan_result(board_result, cv_map) == []


def test_a_post_with_the_form_fields_in_the_query_is_not_a_get_submission(cv_map, board_result):
    # Only GET swaps the query: a POST form keeps the action's own query, so another query is another request.
    _click_that_sent(cv_map, board_result, "http://localhost:3003/apply?your-name=Alice",
                     "http://localhost:3003/apply?operation=send")
    _skip_the_cv_form(board_result, "r9")
    assert validate_scan_result(board_result, cv_map) == []


# -- file uploads: a selector recorded on another page says nothing about this page's form ----------------

@pytest.mark.parametrize("page, refused", [("p2", False), ("p1", True)])
def test_a_scanner_action_inside_the_form_counts_only_on_the_form_page(cv_map, board_result, page, refused):
    # The tool clicks #info on / (outside form#apply there). The scanner saw `form#apply #info` on `page`.
    _record_click(cv_map, "#info", "More about the job")
    cv_map["actions"].append({**copy.deepcopy(cv_map["actions"][0]), "id": "a9", "page_id": page,
                              "css_selector": "form#apply #info", "text": "More about the job",
                              "result": {"navigated_to": None, "request_ids": [], "dom_changed": True}})
    _send_application(board_result, "#info")
    _skip_the_cv_form(board_result, "a9")
    errors = validate_scan_result(board_result, cv_map)
    if refused:
        assert (f"send_application: step click #info submits form f6, whose form field cv-file {CV_OPTIONAL}; "
                f"{CV_HINT}") in errors, errors
    else:  # at the parent commit this draft had no error at all
        assert errors == []


def test_a_file_field_on_another_route_does_not_refuse_a_text_field(cv_map, board_result):
    # A text box on /reservation/{id} has the same selector as the CV box on /.
    f2 = next(f for f in cv_map["forms"] if f["id"] == "f2")
    f2["fields"].append({"name": "cv-file", "label": "File number", "type": "text", "required": False,
                         "constraints": NO_LIMITS, "options": [], "placeholder": "",
                         "selector": 'input[name="cv-file"]', "css_selector": 'input[name="cv-file"]'})
    board_result["manifest"]["tools"].append({
        "name": "fill_file_number", "description": "Write the file number in the reservation form.",
        "input_schema": {"type": "object", "properties": {"number": {"type": "string"}}, "required": ["number"],
                         "additionalProperties": False},
        "annotations": {}, "consequential": False, "available_on": ["/reservation/{id}"],
        "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": 'input[name="cv-file"]',
                                                        "value": "{{number}}"}]}})
    ev = {**_evidence("p2", "fl2", []), "flow_ids": [], "form_ids": ["f2"]}
    board_result["evidence"]["fill_file_number"] = ev
    assert not any(e.startswith("fill_file_number:") and "file upload" in e
                   for e in validate_scan_result(board_result, cv_map))
    ev["form_ids"] = []  # the route alone is enough
    assert not any(e.startswith("fill_file_number:") and "file upload" in e
                   for e in validate_scan_result(board_result, cv_map))


# -- review fixes, second round: family routes ----------------------------------------------------------

def test_a_click_on_a_check_after_a_moving_click_is_judged_on_each_route(flow_map, flow_result):
    """After the click from /jobs/a/ the next step runs on /apply/ or still on the family. input#accept was
    recorded only as a check on /apply/; a click recording of it on /jobs/a/ must not hide that."""
    _click_then_positional(flow_map, flow_result, ["/jobs/{slug}/"])
    flow_map["steps"] += [
        {"id": "s6", "page_id": "p6", "kind": "check", "css_selector": "input#accept", "label": "I agree",
         "value": "on", "request_ids": [], "navigated_to": None},
        {"id": "s7", "page_id": "p4", "kind": "click", "css_selector": "input#accept", "label": "Accept",
         "value": "", "request_ids": [], "navigated_to": None}]
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "click", "selector": "button#apply"},
                               {"op": "click", "selector": "input#accept"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: step input#accept was recorded as a check (s6); a click toggles the box and "
            "can turn a wanted value off; leave it out") in errors


def test_a_click_recorded_as_a_click_on_every_route_is_fine(flow_map, flow_result):
    _click_then_positional(flow_map, flow_result, ["/jobs/{slug}/"])
    flow_map["steps"] += [
        {"id": "s6", "page_id": "p6", "kind": "click", "css_selector": "input#accept", "label": "I agree",
         "value": "", "request_ids": [], "navigated_to": None}]
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "click", "selector": "button#apply"},
                               {"op": "click", "selector": "input#accept"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("recorded as a check" in e for e in errors), errors


def _job_form_actions(site_map, a_action, b_action):
    for fid, action in (("f8", a_action), ("f9", b_action)):
        form = next(f for f in site_map["forms"] if f["id"] == fid)
        form.update(action=action, own_action=action)


def test_a_form_tool_on_a_family_route_is_refused_when_a_sibling_query_differs(flow_map, flow_result):
    """?operation=send and ?operation=delete post to the same path but do different things."""
    _job_forms(flow_map, flow_result)
    _job_form_actions(flow_map, "http://localhost:3003/api/message?operation=send",
                      "http://localhost:3003/api/message?operation=delete")
    errors = _form_errors(flow_result, flow_map)
    assert any("f8 on /jobs/a/ sends POST /api/message?operation=send with fields" in e
               and "f9 on /jobs/b/ sends POST /api/message?operation=delete with fields" in e for e in errors), errors


def test_a_form_tool_on_a_family_route_ignores_query_order_and_fragment(flow_map, flow_result):
    _job_forms(flow_map, flow_result)
    _job_form_actions(flow_map, "http://localhost:3003/api/message?a=1&b=2#top",
                      "http://localhost:3003/api/message?b=2&a=1")
    assert _form_errors(flow_result, flow_map) == []


def test_a_form_tool_on_a_family_route_is_refused_when_a_page_has_no_such_form(flow_map, flow_result):
    """/jobs/c/ is a job page too but has no #contact-form: the loader would find no form there."""
    _job_forms(flow_map, flow_result)
    page = copy.deepcopy(flow_map["pages"][0])
    page.update(id="p6", url="http://localhost:3003/jobs/c/", route_template="/jobs/c/")
    flow_map["pages"].append(page)
    errors = _form_errors(flow_result, flow_map)
    assert ("submit_contact_note: form_selector #contact-form finds no native form on /jobs/c/ (p6), a page "
            "/jobs/{slug}/ covers; the loader would not find the form there: list the pages' own routes") in errors


def test_a_form_tool_on_a_family_route_is_refused_when_a_sibling_form_is_not_native(flow_map, flow_result):
    _job_forms(flow_map, flow_result, native=False)
    errors = _form_errors(flow_result, flow_map)
    assert ("submit_contact_note: form_selector #contact-form finds no native form on /jobs/b/ (p5), a page "
            "/jobs/{slug}/ covers; the loader would not find the form there: list the pages' own routes") in errors


def _followed_link(site_map, url="http://localhost:3003/jobs/123/"):
    """A link the scan followed: path_template makes /jobs/123/ the template /jobs/{id}/."""
    link = copy.deepcopy(site_map["actions"][0])
    link.update(id="a90", result={**(link.get("result") or {}), "navigated_to": url})
    site_map["actions"].append(link)


def test_a_followed_link_does_not_free_a_form_family_route_from_its_checks(flow_map, flow_result):
    """#307: /jobs/{slug}/ is /jobs/{id}/ normalised, but no page the scan opened has that template,
    so it is still a family: /jobs/c/ with no #contact-form refuses it."""
    _job_forms(flow_map, flow_result, native=False)
    _followed_link(flow_map)
    errors = _form_errors(flow_result, flow_map)
    assert any(e.startswith("submit_contact_note: form_selector #contact-form finds no native form on /jobs/b/")
               for e in errors), errors


def test_a_followed_link_does_not_free_a_dom_family_route_from_the_positional_rule(flow_map, flow_result):
    """#307: the same for a positional step selector on /jobs/{slug}/."""
    _jobs_family(flow_map, flow_result)
    _followed_link(flow_map)
    errors = validate_scan_result(flow_result, flow_map)
    assert any(e.startswith(f"find_rooms_by_type: positional selector {S1} runs on /jobs/{{slug}}/") for e in errors)


# -- review fixes, third round: limits beside a list, and file and select checks on family routes ------

@pytest.mark.parametrize("limit, covered", [
    ({"maxLength": 5}, False),  # "Food and Wine" and "engineering" are longer
    ({"minLength": 6}, False),  # "admin" is shorter
    ({"pattern": "^[a-z_]+$"}, False),  # "Food and Wine" has capitals and spaces
    ({"format": "email"}, False),  # no category is an e-mail address
    ({"format": "job-slug"}, False),  # a format nobody can check: not covered, to be safe
    ({"not": {"const": "admin"}}, False),  # any other keyword that leaves a value out
    ({"maxLength": 50}, True),  # every category fits
])
def test_a_limit_beside_the_list_of_the_longer_tool_counts(sub_map, sub_result, limit, covered):
    _category_tool(sub_result)["input_schema"]["properties"]["employment_field"] = {
        "type": "string", "enum": JOB_FIELDS}
    _search(sub_result)["input_schema"]["properties"]["employment_field"] = {
        "type": "string", "enum": JOB_FIELDS, **limit}
    assert (_covered("select_job_category", "fl10") in validate_scan_result(sub_result, sub_map)) is covered


def _submit_form_on(site_map, fid, pid, file_field):
    """A copy of the contact form on page `pid`, submitted by #send; with a required CV box when `file_field`."""
    form = copy.deepcopy(site_map["forms"][0])
    form.update(id=fid, page_id=pid, submit_selector="#send", submit_css_selector="#send")
    if file_field:
        form["fields"].append({"name": "cv", "label": "Your CV", "type": "file", "required": True,
                               "constraints": {}, "options": [], "placeholder": "", "selector": "#cv",
                               "css_selector": "#cv"})
    site_map["forms"].append(form)


def test_a_file_submit_after_a_moving_click_on_a_family_route_is_refused(flow_map, flow_result):
    """The click went to /apply/ from /jobs/a/, but on a job page nobody saw it may stay; the job page's
    form needs a CV, so a click on #send is refused even though /apply/'s form needs none."""
    _click_then_positional(flow_map, flow_result, ["/jobs/{slug}/"])
    _submit_form_on(flow_map, "f8", "p4", file_field=True)  # /jobs/a/
    _submit_form_on(flow_map, "f9", "p6", file_field=False)  # /apply/
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "click", "selector": "button#apply"}, {"op": "click", "selector": "#send"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: step click #send submits form f8, whose required field cv is a file upload; the "
            "loader cannot attach a file; skip this form (a skipped entry that names it) until the loader "
            "supports files") in errors


def test_a_linked_select_after_a_moving_click_on_a_family_route_checks_the_job_page_too(flow_map, flow_result):
    """select#region was recorded on /apply/ and on /jobs/a/, with other options; after a click that
    moved from a family the step may run on both, so the enum must be options of both."""
    _click_then_positional(flow_map, flow_result, ["/jobs/{slug}/"])
    for fid, pid, options in (("f8", "p4", ["north", "south"]), ("f9", "p6", ["north", "east"])):
        form = copy.deepcopy(flow_map["forms"][0])
        form.update(id=fid, page_id=pid)
        form["fields"] = [{"name": "region", "label": "Region", "type": "select", "required": True,
                           "constraints": NO_LIMITS, "options": options, "placeholder": "",
                           "selector": "select#region", "css_selector": "select#region"}]
        flow_map["forms"].append(form)
    flow_map["steps"] += [
        {"id": f"s{n}", "page_id": pid, "kind": "select", "css_selector": "select#region", "label": "Region",
         "value": "north", "request_ids": [], "navigated_to": None} for n, pid in ((6, "p6"), (7, "p4"))]
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "click", "selector": "button#apply"},
                               {"op": "select", "selector": "select#region", "value": "{{room_type}}"}]
    find["input_schema"]["properties"]["room_type"] = {"type": "string", "enum": ["north", "east"]}
    errors = validate_scan_result(flow_result, flow_map)
    assert "find_rooms_by_type: input room_type enum value 'east' is not an option of region" in errors


# -- select options are filled by code (select_options.py) ---------------------------------------------------
# A real run on the job board: the model retyped the region slugs and broke them
# (`%d7%92%d7%95%d7%aש-...`), and the repair round broke them again. Code copies them from the form.

MISCOPIED = ["all_locations", "%d7%92%d7%95%d7%aש-%d7%ד%d7%ן", "%d7%ד%d7%a8%d7%ו%d7%9ם"]
MISCOPIED_NOTE = ("code: search_jobs: region enum set from the form's options (the draft had 2 values that are not "
                  "options)")


def _region(result):
    return _search(result)["input_schema"]["properties"]["region"]


def test_select_options_miscopied_by_the_model_are_set_from_the_form(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    _region(board_result)["enum"] = list(MISCOPIED)
    assert any("is not an option of job_region" in e for e in validate_scan_result(board_result, board_map))
    assert fix_select_options(board_result, board_map) == [MISCOPIED_NOTE]
    assert _region(board_result)["enum"] == REGIONS  # every option, in the form's order
    assert MISCOPIED_NOTE in board_result["review_notes"]
    # The model's description held the same broken copies, so it is written again from the labels.
    assert _region(board_result)["description"] == (
        "Values (what the page shows): all_locations = All regions; %d7%92%d7%95%d7%a9-%d7%93%d7%9f = Gush Dan; "
        "%d7%93%d7%a8%d7%95%d7%9d = South")
    assert validate_scan_result(board_result, board_map) == []
    assert fix_select_options(board_result, board_map) == []  # a second pass changes nothing


def test_a_valid_restricted_select_subset_is_kept(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    _region(board_result)["enum"] = REGIONS[1:]  # the model left out "all regions" on purpose
    before = copy.deepcopy(board_result)
    assert fix_select_options(board_result, board_map) == []
    assert board_result == before


def test_a_restricted_select_subset_loses_only_its_invalid_values(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    _region(board_result)["enum"] = [REGIONS[2], "north"]  # fewer values than options: a choice to restrict
    assert fix_select_options(board_result, board_map) == [
        "code: search_jobs: region enum kept the draft's own choice of options; 1 value that is not an option was "
        "removed: 'north'"]
    assert _region(board_result)["enum"] == [REGIONS[2]]
    assert validate_scan_result(board_result, board_map) == []


def test_a_select_subset_with_no_valid_value_gets_every_option(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    _region(board_result)["enum"] = ["north"]
    assert fix_select_options(board_result, board_map) == [
        "code: search_jobs: region enum set from the form's options (the draft had 1 value that is not an option)"]
    assert _region(board_result)["enum"] == REGIONS


def test_a_missing_select_enum_is_filled_with_the_labels_and_no_note(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    del _region(board_result)["enum"]
    _region(board_result)["description"] = "Region"
    assert fix_select_options(board_result, board_map) == []
    assert _region(board_result)["enum"] == REGIONS
    assert _region(board_result)["description"].startswith("Region. Values (what the page shows): all_locations = ")
    assert validate_scan_result(board_result, board_map) == []


def test_an_ambiguous_select_link_is_left_alone(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    board_map["forms"][-1]["fields"][1]["options"] = REGIONS + ["north"]  # f5's list differs: no one field
    _region(board_result)["enum"] = list(MISCOPIED)
    before = copy.deepcopy(board_result)
    assert fix_select_options(board_result, board_map) == []
    assert board_result == before


def test_select_options_the_page_loads_are_left_alone_by_code(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    for form in board_map["forms"][-2:]:
        form["fields"][1]["loaded_by_page"] = {"what": "options", "after": ["s"]}
    del _region(board_result)["enum"]
    before = copy.deepcopy(board_result)
    assert fix_select_options(board_result, board_map) == []
    assert board_result == before


def test_an_input_used_outside_its_select_step_is_left_alone(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    _region(board_result)["enum"] = list(MISCOPIED)
    _search(board_result)["action"]["steps"].append({"op": "navigate", "url": "/?job_region={{region}}"})
    before = copy.deepcopy(board_result)
    assert fix_select_options(board_result, board_map) == []
    assert board_result == before


def test_a_declarative_form_select_enum_is_cleaned_but_never_added(flow_map, flow_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    tool = _contact_form_tool(flow_map, flow_result)
    subject = flow_map["forms"][0]["fields"][3]
    subject.update(type="select", options=["booking", "other"], option_labels=["Booking", "Something else"])
    tool["input_schema"]["properties"]["subject"]["enum"] = ["bookng", "other"]
    assert fix_select_options(flow_result, flow_map) == [
        "code: submit_contact_note: subject enum set from the form's options (the draft had 1 value that is not "
        "an option)"]
    assert tool["input_schema"]["properties"]["subject"]["enum"] == ["booking", "other"]
    del tool["input_schema"]["properties"]["subject"]["enum"]  # a list of names may be a catalog: no enum added
    assert fix_select_options(flow_result, flow_map) == []
    assert "enum" not in tool["input_schema"]["properties"]["subject"]


def test_single_flow_sets_select_options_before_validation(board_map, board_result):
    _region(board_result)["enum"] = list(MISCOPIED)
    run = run_agent(board_map, ScriptedChatModel(responses=[final(board_result)]), model_name="m")
    assert run.errors == [] and run.repairs == 0  # no repair round was spent on it
    region = _search(run.result.model_dump(mode="json", exclude_none=True))["input_schema"]["properties"]["region"]
    assert region["enum"] == REGIONS
    assert MISCOPIED_NOTE in run.result.review_notes


def test_unit_flow_sets_select_options_before_validation(board_map, board_result, site_map, example_result):
    from webmcp_forge_schema.units import build_units
    answers = unit_answers(board_map, example_result)
    flow_unit = f"u{len(build_units(board_map)) + 1}"
    search = copy.deepcopy(_search(board_result))
    search["input_schema"]["properties"]["region"]["enum"] = list(MISCOPIED)
    answers[flow_unit] = _flow_answer(search, _evidence("p1", "fl1", ["s1", "s2", "s4"]))
    answers["u6"]["skipped"] += board_result["skipped"][-2:]
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, int(flow_unit[1:]) + 1)],
                 NO_EDITS]
    run = run_units_agent(board_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    assert run.errors == [] and run.repairs == 0
    region = _search(run.result.model_dump(mode="json", exclude_none=True))["input_schema"]["properties"]["region"]
    assert region["enum"] == REGIONS
    assert MISCOPIED_NOTE in run.result.review_notes


# -- review fixes, fourth round: check clicks per observed page, query value order, code notes ---------

def _accept_on_job_pages(flow_map, flow_result, available_on):
    """input#accept: a click recording on /jobs/a/ (s6), only a check on /jobs/b/ (s7). The tool clicks it."""
    find = _jobs_family(flow_map, flow_result, s1="select#room-type", s3="button#find-rooms")
    flow_map["steps"] += [
        {"id": "s6", "page_id": "p4", "kind": "click", "css_selector": "input#accept", "label": "Accept",
         "value": "", "request_ids": [], "navigated_to": None},
        {"id": "s7", "page_id": "p5", "kind": "check", "css_selector": "input#accept", "label": "I agree",
         "value": "on", "request_ids": [], "navigated_to": None}]
    find["action"]["steps"] = [{"op": "click", "selector": "input#accept"}]
    if available_on is None:
        del find["available_on"]
    else:
        find["available_on"] = available_on


@pytest.mark.parametrize("available_on", [["/jobs/{slug}/"], None])
def test_a_click_on_a_check_is_judged_per_observed_page_inside_a_family(flow_map, flow_result, available_on):
    """/jobs/{slug}/ covers /jobs/a/ (a click there) and /jobs/b/ (only a check there); a tool with no
    available_on runs on both too. The click recording on /jobs/a/ must not hide the check on /jobs/b/."""
    _accept_on_job_pages(flow_map, flow_result, available_on)
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: step input#accept was recorded as a check (s7); a click toggles the box and "
            "can turn a wanted value off; leave it out") in errors


@pytest.mark.parametrize("available_on", [["/jobs/{slug}/"], None])
def test_a_select_on_a_check_is_judged_per_observed_page_inside_a_family(flow_map, flow_result, available_on):
    """#264: a select recording of input#accept on /jobs/a/ must not hide the check-only page /jobs/b/,
    where the loader needs true or false."""
    _accept_on_job_pages(flow_map, flow_result, available_on)
    flow_map["steps"][-2].update(kind="select", value="double")
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["action"]["steps"] = [{"op": "select", "selector": "input#accept", "value": "{{room_type}}"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert ("find_rooms_by_type: step input#accept was recorded as a check (s7); a select step sets the box only "
            "from one boolean {{input}} (the loader needs true or false), not {{room_type}}") in errors


def test_check_recordings_on_two_job_pages_prove_a_box_tool_on_the_family(flow_map, flow_result):
    """#264: a check recording proves a select step on that page, as a select recording does."""
    _accept_on_job_pages(flow_map, flow_result, ["/jobs/{slug}/"])
    flow_map["steps"][-2].update(kind="check", value="true")
    flow_map["flows"] += [{"id": fid, "name": "Tick the box", "why": "Ticked it.", "task": "t9", "start_page": pid,
                           "steps": [sid], "request_ids": [], "outcome": "unfinished", "stopped_by": None}
                          for fid, pid, sid in (("fl6", "p4", "s6"), ("fl7", "p5", "s7"))]
    find = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "find_rooms_by_type")
    find["input_schema"]["properties"] = {"agree": {"type": "boolean", "description": "I agree"}}
    find["input_schema"]["required"] = ["agree"]
    find["action"]["steps"] = [{"op": "select", "selector": "input#accept", "value": "{{agree}}"}]
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("family route" in e or "recorded as a check" in e for e in errors), errors


def test_a_click_recorded_as_a_click_on_every_observed_page_is_fine(flow_map, flow_result):
    _accept_on_job_pages(flow_map, flow_result, ["/jobs/{slug}/"])
    flow_map["steps"][-1].update(kind="click", value="")
    errors = validate_scan_result(flow_result, flow_map)
    assert not any("recorded as a check" in e for e in errors), errors


def test_a_form_tool_on_a_family_route_keeps_the_order_of_a_repeated_query_key(flow_map, flow_result):
    """?operation=send&operation=delete and ?operation=delete&operation=send are not one form: a server
    may read the first value, or the last."""
    _job_forms(flow_map, flow_result)
    _job_form_actions(flow_map, "http://localhost:3003/api/message?operation=send&operation=delete&x=1",
                      "http://localhost:3003/api/message?x=1&operation=delete&operation=send")
    errors = _form_errors(flow_result, flow_map)
    assert any("f8 on /jobs/a/ sends POST /api/message?operation=send&operation=delete&x=1 with fields" in e
               and "f9 on /jobs/b/ sends POST /api/message?operation=delete&operation=send&x=1 with fields" in e
               for e in errors), errors


def test_select_option_notes_are_marked_as_written_by_code(board_map, board_result):
    from webmcp_forge_drafter.select_options import fix_select_options
    from webmcp_forge_drafter.validate import CODE_NOTE
    _region(board_result)["enum"] = list(MISCOPIED)
    notes = fix_select_options(board_result, board_map)
    assert notes and all(n.startswith(CODE_NOTE) for n in notes)


def test_a_code_note_naming_the_tool_does_not_stand_for_a_review_note(board_map, board_result):
    """The search click sent a write. The note select_options wrote names search_jobs, but nobody looked
    at that write: the rule still wants a note from the model (and so a person reads it)."""
    from webmcp_forge_drafter.select_options import fix_select_options
    board_map["steps"][3]["request_ids"] = ["r5"]  # POST /api/message
    _region(board_result)["enum"] = list(MISCOPIED)
    expected = (f"search_jobs: step {M4} sent a write (POST /api/message); mark the tool consequential or add a "
                "review note naming it")
    assert fix_select_options(board_result, board_map) == [MISCOPIED_NOTE]
    assert expected in validate_scan_result(board_result, board_map)
    board_result["review_notes"].append("search_jobs: the search also logs the query with POST /api/message")
    assert expected not in validate_scan_result(board_result, board_map)


def test_the_prompts_never_ask_for_the_code_note_mark():
    from webmcp_forge_drafter.validate import CODE_NOTE
    assert CODE_NOTE.strip() not in SYSTEM_PROMPT and CODE_NOTE.strip() not in UNIT_PROMPT


# -- review fixes, fifth round: code checks its own values, code notes stay code notes ------------------

@pytest.mark.parametrize("region", [
    {"type": "integer", "enum": [1, 2]},  # the site's strings are not integers
    {"type": "string", "enum": ["north"], "pattern": "^north$"},  # nor do they match this pattern
    {"type": "integer"},  # no enum: the options would be added, and they are not integers either
])
def test_select_options_that_fail_the_rest_of_the_input_schema_are_left_alone(board_map, board_result, region):
    """Code must not write values the input's own schema refuses: the draft would pass the enum check
    with an input nobody can fill. The model's input stays, and the validator still sees it."""
    from webmcp_forge_drafter.select_options import fix_select_options
    _search(board_result)["input_schema"]["properties"]["region"] = copy.deepcopy(region)
    before = copy.deepcopy(board_result)
    assert fix_select_options(board_result, board_map) == []
    assert board_result == before
    assert validate_scan_result(board_result, board_map) != []


def _code_tool_runs(note):
    """Two units: u8's tool is named `code`, u9's tool is named `code` too (so it is joined as code_2)."""
    runs, units = _two_flow_runs()
    for run in runs:
        tool = run.answer["tools"][0]
        run.answer["evidence"] = {"code": run.answer["evidence"].pop(tool["name"])}
        tool["name"] = "code"
    runs[1].answer["review_notes"] = [note]
    return runs, units


ROOM_NOTE = "room_type enum set from the form's options (the draft had 2 values that are not options)"


def test_joining_a_duplicate_name_keeps_the_code_note_mark():
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _code_tool_runs(f"code: code: {ROOM_NOTE}")
    joined = _join(runs, None, units)
    assert [t["name"] for t in joined.tools] == ["code", "code_2"]
    assert joined.review_notes == [f"code: code_2: {ROOM_NOTE}"]


def test_a_merge_rename_keeps_the_code_note_mark(flow_map, flow_result):
    """Renaming a tool named `code` must not turn a code note into a review note: the recorded write of
    find_rooms_by_type still needs a note from the model."""
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _code_tool_runs("The site shows prices per night.")
    runs[0].answer["review_notes"] = [f"code: code: {ROOM_NOTE}"]
    edits = MergeEdits.model_validate({"rename": [{"tool": "code", "new_name": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    assert f"code: find_rooms_by_type: {ROOM_NOTE}" in joined.review_notes
    flow_map["steps"][2]["request_ids"] = ["r5"]  # "Find rooms" sent POST /api/message
    flow_result["manifest"]["tools"][-2]["annotations"] = {}
    flow_result["review_notes"] += joined.review_notes
    assert (f"find_rooms_by_type: step {S3} sent a write (POST /api/message); mark the tool consequential "
            "or add a review note naming it") in validate_scan_result(flow_result, flow_map)


def test_a_note_moved_to_the_kept_tool_does_not_stand_for_its_review_note(flow_map, flow_result):
    """The note was written about search_rooms_by_type. Moved onto find_rooms_by_type it is marked as
    written by code, so the kept tool's recorded write still needs its own note."""
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join
    runs, units = _runs_with_notes(["search_rooms_by_type: the search also posts a small log entry",
                                    f"code: search_rooms_by_type: {ROOM_NOTE}"])
    edits = MergeEdits.model_validate({"drop": [{"tool": "search_rooms_by_type", "reason": "same job",
                                                 "kept": "find_rooms_by_type"}]})
    joined = _join(runs, edits, units)
    assert joined.review_notes == [
        "code: find_rooms_by_type (note about search_rooms_by_type, merged into it): the search also posts a "
        "small log entry",
        f"code: find_rooms_by_type (note about search_rooms_by_type, merged into it): {ROOM_NOTE}",  # one mark
    ]
    flow_map["steps"][2]["request_ids"] = ["r5"]
    flow_result["manifest"]["tools"][-2]["annotations"] = {}
    flow_result["review_notes"] += joined.review_notes
    assert (f"find_rooms_by_type: step {S3} sent a write (POST /api/message); mark the tool consequential "
            "or add a review note naming it") in validate_scan_result(flow_result, flow_map)


# -- sibling routes become a family by code (family_routes.py) -----------------------------------------

# Five job pages as on the real job board: /jobs/<hebrew slug>/, each with the same native form.
JOB_SLUGS = ["%d7%91%d7%a0%d7%90%d7%99", "%d7%9e%d7%94%d7%a0%d7%93%d7%a1", "%d7%9e%d7%a0%d7%94%d7%9c",
             "%d7%a8%d7%9b%d7%96", "%d7%a6%d7%95%d7%a8"]
JOB_ROUTES = [f"/jobs/{slug}/" for slug in JOB_SLUGS]
FAMILY_TAIL = ("became the family route /jobs/{slug}/, which also covers pages published there later (it "
               "passed every check the listed routes passed)")
FAMILY_NOTE = ("code: submit_contact_note: available_on /jobs/בנאי/, /jobs/מהנדס/, /jobs/מנהל/, /jobs/רכז/, "
               f"/jobs/צור/ {FAMILY_TAIL}")


def _five_job_forms(site_map, result, listed=None, odd=None, routes=JOB_ROUTES, **odd_form):
    """The five job pages p20..p24 (or one page per route of `routes`), each with a native
    #contact-form (f20..f24) posting to its own page; `odd_form` changes the form of page number `odd`.
    The contact form tool lists `listed` (default: all the literal routes) and cites f20."""
    tool = _contact_form_tool(site_map, result)
    for n, route in enumerate(routes):
        url = f"http://localhost:3003{route}"
        page = copy.deepcopy(site_map["pages"][0])
        page.update(id=f"p{20 + n}", url=url, route_template=route)
        site_map["pages"].append(page)
        form = copy.deepcopy(site_map["forms"][0])
        form.update({"id": f"f{20 + n}", "page_id": f"p{20 + n}", "method": "post", "action": f"{url}#wpcf7",
                     "own_method": "post", "own_action": f"{url}#wpcf7", **(odd_form if n == odd else {})})
        site_map["forms"].append(form)
    tool["available_on"] = list(routes if listed is None else listed)
    result["evidence"]["submit_contact_note"]["form_ids"] = ["f20"]
    result["evidence"]["submit_contact_note"]["page_ids"] = [f"p{20 + n}" for n in range(len(routes))]
    assert validate_doc("site-map", site_map) == []
    return tool


def test_sibling_job_routes_become_one_family_route_by_code(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result)
    assert _form_errors(flow_result, flow_map) == []
    assert fix_family_routes(flow_result, flow_map) == [FAMILY_NOTE]
    assert tool["available_on"] == ["/jobs/{slug}/"]
    assert FAMILY_NOTE in flow_result["review_notes"]
    assert _form_errors(flow_result, flow_map) == []
    assert fix_family_routes(flow_result, flow_map) == []  # a second pass changes nothing


def test_sibling_job_routes_keep_the_other_literal_routes(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=["/", *JOB_ROUTES[:3]])
    # The home page's form posts to its own page too: on / and under the family it is one form.
    flow_map["forms"][0].update(action="http://localhost:3003/#wpcf7", own_method="post",
                                own_action="http://localhost:3003/#wpcf7")
    before = validate_scan_result(flow_result, flow_map)
    assert len(fix_family_routes(flow_result, flow_map)) == 1
    assert tool["available_on"] == ["/", "/jobs/{slug}/"]
    assert set(validate_scan_result(flow_result, flow_map)) <= set(before)


def test_listed_job_routes_become_a_family_when_every_sibling_has_the_same_form(flow_map, flow_result):
    """The model listed three of the five job pages: the family covers all five, and all five agree."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:3])
    fix_family_routes(flow_result, flow_map)
    assert tool["available_on"] == ["/jobs/{slug}/"]


@pytest.mark.parametrize("listed", [JOB_ROUTES, JOB_ROUTES[:3]])
def test_sibling_job_routes_stay_literal_when_one_sibling_has_another_form(flow_map, flow_result, listed):
    """The fifth job page's form has no phone field: /jobs/{slug}/ would submit another form there. Also
    when the model did not list that page: the family would cover it all the same."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    fields = [f for f in flow_map["forms"][0]["fields"] if f["name"] != "phone"]
    tool = _five_job_forms(flow_map, flow_result, listed=listed, odd=4, fields=copy.deepcopy(fields))
    before = copy.deepcopy(flow_result)
    assert fix_family_routes(flow_result, flow_map) == []
    assert flow_result == before and tool["available_on"] == list(listed)


def test_sibling_job_routes_stay_literal_when_a_sibling_page_has_no_such_form(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:4], odd=4, native=False)
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_sibling_job_routes_of_a_consequential_tool_stay_literal_when_a_sibling_pays(payment_map, payment_result):
    """The fifth job page reuses the form for a payment: the family would add the payment errors."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(payment_map, payment_result, listed=JOB_ROUTES[:4], odd=4, method="get",
                           own_method="get", action="https://secure.payplus.co.il/pay",
                           own_action="https://secure.payplus.co.il/pay", submit_css_selector="#pay")
    _approve(tool)
    assert not any("payment" in e for e in _form_errors(payment_result, payment_map))
    assert fix_family_routes(payment_result, payment_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_a_single_job_route_stays_literal(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:1])
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:1]


def _steps_on_both_job_pages(flow_map, flow_result, s1=S1, s3=S3):
    """find_rooms_by_type's steps s1 and s3 recorded on /jobs/a/ and again on /jobs/b/ (s1b, s3b); the
    tool lists both literal routes."""
    find = _jobs_family(flow_map, flow_result, s1=s1, s3=s3)
    for st in (flow_map["steps"][0], flow_map["steps"][2]):
        flow_map["steps"].append({**copy.deepcopy(st), "id": st["id"] + "b", "page_id": "p5"})
    find["available_on"] = ["/jobs/a/", "/jobs/b/"]
    return find


def test_sibling_routes_stay_literal_for_a_positional_step_selector(flow_map, flow_result):
    """A positional path recorded on both job pages is fine there, but a job page nobody saw may have
    another element at that place: the family would add an error, so the routes stay."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    find = _steps_on_both_job_pages(flow_map, flow_result)
    assert not any("positional selector" in e for e in validate_scan_result(flow_result, flow_map))
    assert fix_family_routes(flow_result, flow_map) == []
    assert find["available_on"] == ["/jobs/a/", "/jobs/b/"]


@pytest.mark.parametrize("extra_route", [None, "/jobs/search/"])
def test_sibling_routes_of_a_dom_tool_stay_literal_even_with_pure_css_selectors(flow_map, flow_result,
                                                                                extra_route):
    """Only a declarative_form's routes become a family: for a dom_simulation tool code cannot check
    that the steps' controls are on every page the family covers (/jobs/search/ has none of them)."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    find = _steps_on_both_job_pages(flow_map, flow_result, s1="select#room-type", s3="button#find-rooms")
    if extra_route:
        page = copy.deepcopy(flow_map["pages"][0])
        page.update(id="p6", url=f"http://localhost:3003{extra_route}", route_template=extra_route)
        flow_map["pages"].append(page)
    _approve(find)
    assert fix_family_routes(flow_result, flow_map) == []
    assert find["available_on"] == ["/jobs/a/", "/jobs/b/"]


def test_sibling_routes_of_an_api_call_tool_stay_literal(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    _jobs_family(flow_map, flow_result)
    search = _tool(flow_result, "search_rooms")
    search["available_on"] = ["/jobs/a/", "/jobs/b/"]
    assert fix_family_routes(flow_result, flow_map) == []
    assert search["available_on"] == ["/jobs/a/", "/jobs/b/"]


def _navigation_to_a_job(site_map):
    """A click went to /jobs/123/: its route /jobs/{id}/ is a template the scan made, and /jobs/{slug}/
    normalises to it."""
    site_map["actions"][0]["result"]["navigated_to"] = "http://localhost:3003/jobs/123/"


def test_sibling_routes_stay_literal_for_a_positional_selector_when_a_navigation_made_the_template(
        flow_map, flow_result):
    """The validator does not see /jobs/{slug}/ as a family when /jobs/{id}/ is a known template, so it
    would not refuse the positional selectors: code must not lean on that."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    find = _steps_on_both_job_pages(flow_map, flow_result)
    _navigation_to_a_job(flow_map)
    assert fix_family_routes(flow_result, flow_map) == []
    assert find["available_on"] == ["/jobs/a/", "/jobs/b/"]


@pytest.mark.parametrize("odd_form", ["no_native_form", "no_phone_field"])
def test_sibling_job_routes_stay_literal_when_a_navigation_made_the_template(flow_map, flow_result, odd_form):
    """With /jobs/{id}/ known, the validator skips the family form checks for /jobs/{slug}/; code runs
    them itself, so the fifth job page (no native form, or another form) still keeps the routes literal."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    fields = [f for f in flow_map["forms"][0]["fields"] if f["name"] != "phone"]
    odd = {"native": False} if odd_form == "no_native_form" else {"fields": copy.deepcopy(fields)}
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:4], odd=4, **odd)
    _navigation_to_a_job(flow_map)
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_sibling_job_routes_still_become_a_family_when_a_navigation_made_the_template(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result)
    _navigation_to_a_job(flow_map)
    assert fix_family_routes(flow_result, flow_map) == [FAMILY_NOTE]
    assert tool["available_on"] == ["/jobs/{slug}/"]


def test_sibling_job_routes_stay_literal_when_a_sibling_pays_and_a_navigation_made_the_template(
        payment_map, payment_result):
    """The fifth job page's form looks the same (it posts to its own page, same fields), but its submit is
    the payment button #pay. With /jobs/{id}/ known the validator does not see /jobs/{slug}/ as a family,
    so it would not look at the sibling forms' payment stop: code must."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(payment_map, payment_result, listed=JOB_ROUTES[:4], odd=4, submit_css_selector="#pay")
    _approve(tool)
    _navigation_to_a_job(payment_map)
    assert fix_family_routes(payment_result, payment_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_sibling_job_routes_stay_literal_when_a_sibling_uses_a_consequential_step_and_a_navigation_made_the_template(
        flow_map, flow_result):
    """The fifth job page's form has the same fields by name, but its note box is textarea#note, the step
    of flow fl2 (a consequential design) that sent the booking write. Under the family the tool would type
    into it there, so the floor holds: a tool that is not consequential keeps its literal routes."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    flow_map["steps"][3]["request_ids"] = ["r5"]  # s4 (textarea#note) sent POST /api/message
    fields = copy.deepcopy(flow_map["forms"][0]["fields"])
    next(f for f in fields if f["name"] == "description")["css_selector"] = "textarea#note"
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:4], odd=4, fields=fields)
    _navigation_to_a_job(flow_map)
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


@pytest.mark.parametrize("navigation", [False, True])
def test_sibling_job_routes_stay_literal_when_a_sibling_posts_to_another_id(flow_map, flow_result, navigation):
    """POST /api/actions/101 and POST /api/actions/202 are one template (/api/actions/{id}) but two
    handlers: the family would send the fifth page's form to the other one."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    other = "http://localhost:3003/api/actions/202"
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:4], odd=4, action=other, own_action=other)
    for form in flow_map["forms"][-5:-1]:
        form.update(action="http://localhost:3003/api/actions/101", own_action="http://localhost:3003/api/actions/101")
    if navigation:
        _navigation_to_a_job(flow_map)
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_a_consequential_tool_does_not_spread_onto_a_search_page_that_posts_to_another_id(flow_map, flow_result):
    """Listed on /jobs/a/ and /jobs/b/ (POST /api/actions/101); /jobs/search/ is observed, not listed, and
    its #contact-form posts to /api/actions/202. /jobs/{slug}/ would cover it."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=["/jobs/a/", "/jobs/b/"], odd=2,
                           routes=["/jobs/a/", "/jobs/b/", "/jobs/search/"],
                           action="http://localhost:3003/api/actions/202",
                           own_action="http://localhost:3003/api/actions/202")
    for form in flow_map["forms"][-3:-1]:
        form.update(action="http://localhost:3003/api/actions/101", own_action="http://localhost:3003/api/actions/101")
    _approve(tool)
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == ["/jobs/a/", "/jobs/b/"]


def test_sibling_job_routes_stay_literal_when_a_sibling_has_another_submit_control(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=JOB_ROUTES[:4], odd=4,
                           submit_css_selector="#contact-form button#delete-account",
                           submit_selector="#contact-form button#delete-account")
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == JOB_ROUTES[:4]


def test_sibling_job_routes_become_a_family_when_each_page_posts_to_itself_with_its_own_fragment(
        flow_map, flow_result):
    """/jobs/a/#wpcf7-f20 and /jobs/b/#wpcf7-f21: each its own page, the fragment does not count."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result)
    for form in flow_map["forms"][-5:]:
        page_url = next(p["url"] for p in flow_map["pages"] if p["id"] == form["page_id"])
        form.update(action=f"{page_url}#wpcf7-{form['id']}", own_action=f"{page_url}#wpcf7-{form['id']}")
    assert fix_family_routes(flow_result, flow_map) == [FAMILY_NOTE]
    assert tool["available_on"] == ["/jobs/{slug}/"]


@pytest.mark.parametrize("listed", [["/jobs/a/", "/jobs/b/"], ["/jobs/a/", "/jobs/b/", "/jobs/c/"]])
def test_sibling_job_routes_stay_literal_when_a_sibling_posts_to_its_path_without_the_slash(
        flow_map, flow_result, listed):
    """/jobs/a/ and /jobs/b/ post to themselves; /jobs/c/ posts to /jobs/c, another URL (a server may
    answer it with another handler). It is not "its own page", so the family is not made."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, listed=listed, odd=2, routes=["/jobs/a/", "/jobs/b/", "/jobs/c/"],
                           action="http://localhost:3003/jobs/c#wpcf7", own_action="http://localhost:3003/jobs/c#wpcf7")
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == listed


def test_sibling_job_routes_become_a_family_when_a_page_writes_its_own_url_with_capital_hex(flow_map, flow_result):
    """%d7%91 and %D7%91 are one spelling of the same byte: still its own page."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    url = f"http://localhost:3003{JOB_ROUTES[1].upper().replace('/JOBS/', '/jobs/')}#wpcf7"
    tool = _five_job_forms(flow_map, flow_result, odd=1, action=url, own_action=url)
    assert fix_family_routes(flow_result, flow_map) == [FAMILY_NOTE]
    assert tool["available_on"] == ["/jobs/{slug}/"]


def test_routes_under_a_language_code_alone_stay_literal(flow_map, flow_result):
    """/en/jobs/ and /en/contact/ have the same form, but /en/{slug}/ would cover every English page
    (/en/admin/ too, once it is published): a parent of only a language code is not enough."""
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, routes=["/en/jobs/", "/en/contact/"])
    assert fix_family_routes(flow_result, flow_map) == []
    assert tool["available_on"] == ["/en/jobs/", "/en/contact/"]


def test_routes_under_a_language_code_and_a_name_become_a_family(flow_map, flow_result):
    from webmcp_forge_drafter.family_routes import fix_family_routes
    tool = _five_job_forms(flow_map, flow_result, routes=["/en/jobs/a/", "/en/jobs/b/"])
    assert fix_family_routes(flow_result, flow_map) == [
        "code: submit_contact_note: available_on /en/jobs/a/, /en/jobs/b/ became the family route "
        "/en/jobs/{slug}/, which also covers pages published there later (it passed every check the listed "
        "routes passed)"]
    assert tool["available_on"] == ["/en/jobs/{slug}/"]


def test_single_flow_turns_sibling_routes_into_a_family_before_validation(flow_map, flow_result):
    _five_job_forms(flow_map, flow_result)
    flow_result["evidence"]["submit_contact_note"]["form_ids"] = [f"f{20 + n}" for n in range(5)]  # coverage
    run = run_agent(flow_map, ScriptedChatModel(responses=[final(flow_result)]), model_name="m")
    doc = run.result.model_dump(mode="json", exclude_none=True)
    assert _tool(doc, "submit_contact_note")["available_on"] == ["/jobs/{slug}/"]
    assert FAMILY_NOTE in run.result.review_notes
    assert run.errors == [] and run.repairs == 0  # no repair round was spent on it


def test_unit_flow_turns_sibling_routes_into_a_family_before_validation(flow_map, flow_result, example_result):
    tool = copy.deepcopy(_five_job_forms(flow_map, flow_result))
    ev = copy.deepcopy(flow_result["evidence"]["submit_contact_note"])
    ev["form_ids"] = [f"f{20 + n}" for n in range(5)]  # coverage
    # u1..u8, the scanner's units: u7 is f20..f24, one form on five sister pages (#240)
    answers = unit_answers(flow_map, example_result)
    answers["u7"] = {"tools": [tool], "evidence": {tool["name"]: ev}, "review_notes": [], "skipped": []}
    answers["u9"] = _flow_answer(copy.deepcopy(FIND), _evidence("p1", "fl1", ["s1", "s3"]))
    answers["u10"] = _flow_answer(copy.deepcopy(BOOK), _evidence("p2", "fl2", ["s4", "s5"]))
    responses = [SUMMARY, *[call("UnitResult", answers[f"u{i}"]) for i in range(1, 11)], NO_EDITS]
    run = run_units_agent(flow_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    doc = run.result.model_dump(mode="json", exclude_none=True)
    assert _tool(doc, "submit_contact_note")["available_on"] == ["/jobs/{slug}/"]
    assert run.errors == [] and run.repairs == 0
    assert FAMILY_NOTE in run.result.review_notes


def test_a_write_endpoint_floor_is_fail_closed_about_the_file_ending(flow_map, flow_result):
    """#164: fl2 sent POST /api/message/1.js; the approval checks hold the tool for either spelling."""
    flow_map["flows"][1]["request_ids"] = ["r5"]
    flow_map["requests"][4]["path_template"] = "/api/message/{id}.js"
    msg = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    msg["consequential"] = False
    del msg["requires_end_user_approval"]
    for path in ("/api/message/{{mid}}.js", "/api/message/{{mid}}"):
        msg["action"]["request"]["path"] = path
        assert any(e.startswith("send_contact_message: uses the steps of flow fl2")
                   for e in validate_scan_result(flow_result, flow_map)), path


def test_a_slug_route_write_with_an_ending_in_the_tool_path_still_gets_the_floor(flow_map, flow_result):
    """#164 Codex round 2: /p/{id}-{slug}.html is {} and the tool's /{{x}}.html is {}.html; the approval
    checks must still see one endpoint (fail closed)."""
    flow_map["flows"][1]["request_ids"] = ["r5"]
    flow_map["requests"][4]["path_template"] = "/api/message/{id}-{slug}.html"
    msg = next(t for t in flow_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    msg["consequential"] = False
    del msg["requires_end_user_approval"]
    msg["action"]["request"]["path"] = "/api/message/{{mid}}.html"
    assert any(e.startswith("send_contact_message: uses the steps of flow fl2")
               for e in validate_scan_result(flow_result, flow_map))


@pytest.mark.parametrize("options, labels, kept", [
    (["0", "1", "2"], ["*Tickets*", "1", "2"], ["1", "2"]),
    (["0", "1", "2"], ["- Choose -", "1", "2"], ["1", "2"]),
    (["0", "1", "2"], ["בחר כמות", "1", "2"], ["1", "2"]),
    (["", "1", "2"], ["בחר כמות", "1", "2"], ["1", "2"]),
    (["", "1", "2"], ["", "1", "2"], ["1", "2"]),
    (["", "1", "2"], ["All sizes", "1", "2"], ["", "1", "2"]),
    *((["0", "1", "2"], [real, "1", "2"], ["0", "1", "2"])
      for real in ("No children", " No children", "- None -", "$0 (free)", "Pick up at store", "Selected none")),
    (["0", "1", "2"], ["0", "1", "2"], ["0", "1", "2"]),
])
def test_an_empty_first_quantity_is_no_option(options, labels, kept):
    from webmcp_forge_drafter.select_options import _fix_input, _fixed_options
    found = _fixed_options([{"type": "select", "options": options, "option_labels": labels}])
    for schema in ({}, {"enum": list(options)}):
        _fix_input("prepare_order", "quantity", schema, *found, add=True)
        assert schema["enum"] == kept


@pytest.mark.parametrize("change, kind", [({}, "array"), ({"default": True}, "boolean"), ({"type": "string"}, "string")])
def test_select_options_make_a_yes_no_consent_box_the_list_the_loader_needs(change, kind):
    from webmcp_forge_drafter.select_options import fill_select_options
    box = {"name": "spam", "type": "checkbox", "options": ["on"], "css_selector": "#spam"}
    site_map = {"pages": [], "forms": [{"id": "f1", "page_id": "p1", "css_selector": "#f", "fields": [box]}]}
    schema = {"type": "boolean", "description": "Whether you agree to messages; true checks the box."} | change
    tool = {"name": "prepare", "input_schema": {"type": "object", "properties": {"consent": schema}}, "action": {
        "type": "dom_simulation", "steps": [{"op": "select", "selector": '#f [name="spam"]', "value": "{{consent}}"}]}}
    fill_select_options([tool], site_map)
    assert schema["type"] == kind
    if kind == "array":
        assert schema["items"] == {"type": "string", "enum": ["on"]}
        assert schema["description"] == 'Whether you agree to messages. Give ["on"] for yes, [] for no.'


@pytest.mark.parametrize("other, enum", [(["", "070", "075"], ["070", "075"]), (["", "070"], None)])
def test_select_options_come_from_the_scanned_field_when_no_step_was_recorded(other, enum):
    from webmcp_forge_drafter.select_options import fill_select_options
    def form(fid, options):
        return {"id": fid, "page_id": "p1", "css_selector": "#f", "fields": [{
            "name": "showroom", "type": "select", "css_selector": "#f select", "options": options,
            "option_labels": ["Choose a showroom", "Azor", "Jerusalem"][:len(options)]}]}
    site_map = {"pages": [{"id": "p1", "route_template": "/", "url": "https://example.com/"}],
                "forms": [form("f1", ["", "070", "075"]), form("f2", other)]}
    schema = {"type": "string", "description": "Showroom code, for example 070 for Azor."}
    tool = {"name": "prepare", "input_schema": {"type": "object", "properties": {"showroom": schema}}, "action": {
        "type": "dom_simulation", "steps": [{"op": "select", "selector": "#f select", "value": "{{showroom}}"}]}}
    fill_select_options([tool], site_map)
    assert schema.get("enum") == enum and ("075 = Jerusalem" in schema["description"]) is bool(enum)


def test_select_options_leave_a_yes_no_input_on_two_boxes_with_one_value():
    from webmcp_forge_drafter.select_options import fill_select_options
    boxes = [{"name": "spam", "type": "checkbox", "options": ["on"], "css_selector": f"#spam{i}"} for i in (1, 2)]
    site_map = {"pages": [], "forms": [{"id": "f1", "page_id": "p1", "css_selector": "#f", "fields": boxes}]}
    schema = {"type": "boolean", "description": "Whether you agree."}
    tool = {"name": "prepare", "input_schema": {"type": "object", "properties": {"consent": schema}}, "action": {
        "type": "dom_simulation", "steps": [{"op": "select", "selector": '#f [name="spam"]', "value": "{{consent}}"}]}}
    fill_select_options([tool], site_map)
    assert schema["type"] == "boolean"  # ["on"] would check both boxes
