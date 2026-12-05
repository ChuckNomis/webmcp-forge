"""Read steps (kind extract, recorded by the explorer's read_text) become extract steps of a
read-only dom_simulation tool (spec: docs/specs/2026-11-01-read-one-item-design.md,
part 3)."""

import copy

import pytest

from webmcp_forge_drafter.family_routes import fix_family_routes
from webmcp_forge_drafter.flow_tools import base_flow_tool
from webmcp_forge_drafter.site_index import suggested_steps
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import validate_doc

READS = [("h3.job_title", "job title", "Mechanic"), ("div.job_cfields_desk", "job details", "Region Haifa"),
         ("div.desc", "description", "Fix cars")]


def _page(site_map, pid, path):
    page = copy.deepcopy(site_map["pages"][0])
    page.update({"id": pid, "url": f"http://localhost:3003{path}", "route_template": path,
                 "title": "Job", "request_ids": [], "links": []})
    return page


def _reads(first, page_id, reads=READS):
    return [{"id": f"s{first + i}", "page_id": page_id, "kind": "extract", "css_selector": sel, "label": label,
             "value": value, "request_ids": [], "navigated_to": None}
            for i, (sel, label, value) in enumerate(reads)]


def _flow(fid, page_id, step_ids, tool=None, outcome="completed"):
    flow = {"id": fid, "name": "Read one job", "why": "Read it.", "task": "t1", "start_page": page_id,
            "steps": step_ids, "request_ids": [], "outcome": outcome, "stopped_by": None}
    if tool:
        flow["tool"] = tool
    return flow


DESIGN = {"name": "read_job", "type": "dom_simulation", "consequential": False,
          "description": "Read the job's title, details and description.", "inputs": {},
          "fixed": ["s30", "s31", "s32"], "available_on": ["/jobs/a/", "/jobs/b/"]}


@pytest.fixture
def jobs_map(site_map):
    doc = copy.deepcopy(site_map)
    doc["pages"] += [_page(site_map, "p30", "/jobs/a/"), _page(site_map, "p31", "/jobs/b/"),
                     _page(site_map, "p32", "/jobs/c/")]
    doc["steps"] = _reads(30, "p30") + _reads(40, "p31")
    doc["flows"] = [_flow("fl30", "p30", ["s30", "s31", "s32"], copy.deepcopy(DESIGN)),
                    _flow("fl31", "p31", ["s40", "s41", "s42"])]
    assert validate_doc("site-map", doc) == []
    return doc


@pytest.fixture
def base_draft(example_result):
    return example_result


def _draft(base, routes=("/jobs/a/", "/jobs/b/"), selectors=tuple(r[0] for r in READS), op="extract"):
    """The example draft (restful-booker) plus the read tool, so the validator checks it for real."""
    tool = {"name": "read_job", "description": "Read the job: its title, its details (region, field) and its description.",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True}, "consequential": False,
            "action": {"type": "dom_simulation", "steps": [{"op": op, "selector": s} for s in selectors]},
            "available_on": list(routes)}
    ev = {"page_ids": ["p30", "p31"], "form_ids": [], "action_ids": [], "request_ids": [],
          "flow_ids": ["fl30", "fl31"], "step_ids": ["s30", "s31", "s32"], "tier_reason": "From fl30.",
          "confidence": 0.8}
    doc = copy.deepcopy(base)
    doc["manifest"]["tools"].append(tool)
    doc["evidence"]["read_job"] = ev
    return doc


def _read_tool(doc):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == "read_job")


def _mine(errors):
    assert not any(e.startswith("$") for e in errors), errors  # a well-formed draft: the tool rules ran
    return [e for e in errors if e.startswith("read_job")]


def test_suggested_steps_keep_read_steps(jobs_map):
    steps = {s["id"]: s for s in jobs_map["steps"]}
    doc = suggested_steps(jobs_map["flows"][0], steps)
    assert doc["suggested_steps"] == [{"op": "extract", "selector": "h3.job_title"},
                                      {"op": "extract", "selector": "div.job_cfields_desk"},
                                      {"op": "extract", "selector": "div.desc"}]
    assert "left_out" not in doc


def test_a_read_tool_validates(jobs_map, base_draft):
    assert _mine(validate_scan_result(_draft(base_draft), jobs_map)) == []


def test_two_read_recordings_make_a_family(jobs_map, base_draft):
    doc = _draft(base_draft)
    notes = fix_family_routes(doc, jobs_map)
    assert _read_tool(doc)["available_on"] == ["/jobs/{slug}/"]
    assert any(n.startswith("code: read_job: available_on") for n in notes)
    assert _mine(validate_scan_result(doc, jobs_map)) == []


def test_one_read_recording_keeps_the_literal_route(jobs_map, base_draft):
    jobs_map["flows"], jobs_map["steps"] = jobs_map["flows"][:1], jobs_map["steps"][:3]
    doc = _draft(base_draft)
    fix_family_routes(doc, jobs_map)
    assert _read_tool(doc)["available_on"] == ["/jobs/a/", "/jobs/b/"]


def test_one_listed_route_with_a_recorded_sibling_makes_a_family(jobs_map, base_draft):
    # #325: read_event_details listed only /events/<one>, but the explorer read two events
    doc = _draft(base_draft, routes=("/jobs/a/",))
    notes = fix_family_routes(doc, jobs_map)
    assert _read_tool(doc)["available_on"] == ["/jobs/{slug}/"]
    assert any(n.startswith("code: read_job: available_on /jobs/a/") and "/jobs/b/" in n for n in notes), notes
    assert _mine(validate_scan_result(doc, jobs_map)) == []


def test_one_listed_route_keeps_it_when_the_sibling_read_other_selectors(jobs_map, base_draft):
    # Springfield run1: on the second event the explorer read div.title, the tool reads div.title div
    jobs_map["steps"][4]["css_selector"] = "div.job_cfields_desk div"
    doc = _draft(base_draft, routes=("/jobs/a/",))
    assert fix_family_routes(doc, jobs_map) == []
    assert _read_tool(doc)["available_on"] == ["/jobs/a/"]


def test_a_second_group_without_a_listed_route_changes_nothing(jobs_map, base_draft):
    # Codex review: /jobs/a/one listed; a/one, b/one, c/one and a/two, a/three recorded
    jobs_map["pages"] = [p for p in jobs_map["pages"] if p["id"] not in ("p30", "p31", "p32")]
    paths = ["/jobs/a/one", "/jobs/b/one", "/jobs/c/one", "/jobs/a/two", "/jobs/a/three"]
    jobs_map["pages"] += [_page(jobs_map, f"p{30 + i}", path) for i, path in enumerate(paths)]
    jobs_map["steps"] = [s for i in range(5) for s in _reads(30 + 10 * i, f"p{30 + i}")]
    jobs_map["flows"] = [_flow(f"fl{30 + i}", f"p{30 + i}", [f"s{30 + 10 * i + k}" for k in range(3)]) for i in range(5)]
    doc = _draft(base_draft, routes=("/jobs/a/one",))
    notes = fix_family_routes(doc, jobs_map)
    assert _read_tool(doc)["available_on"] == ["/jobs/{slug}/one"]
    assert len(notes) == 1 and notes[0].endswith("recorded its steps on /jobs/b/one, /jobs/c/one"), notes


def test_a_positional_read_is_accepted_only_as_a_read(jobs_map, base_draft):
    positional = "div:nth-of-type(2) > p"
    for s in (jobs_map["steps"][1], jobs_map["steps"][4]):
        s["css_selector"] = positional
    selectors = ("h3.job_title", positional, "div.desc")
    assert _mine(validate_scan_result(_draft(base_draft, selectors=selectors), jobs_map)) == []
    clicked = _draft(base_draft, selectors=selectors)
    _read_tool(clicked)["action"]["steps"][1]["op"] = "click"
    assert any("positional selector" in e for e in _mine(validate_scan_result(clicked, jobs_map)))


def test_base_flow_tool_makes_a_read_only_tool(jobs_map):
    base = base_flow_tool(jobs_map["flows"][0], jobs_map)
    tool = base.tool
    assert tool["annotations"]["readOnlyHint"] is True and tool["consequential"] is False
    assert tool["input_schema"]["properties"] == {} and "requires_end_user_approval" not in tool
    assert [st["op"] for st in tool["action"]["steps"]] == ["extract"] * 3


def test_a_read_after_the_last_field_of_a_before_send_flow_is_left_out(jobs_map):
    fill = {"id": "s50", "page_id": "p30", "kind": "fill", "css_selector": "input#your-name", "label": "Name",
            "value": "Dana", "request_ids": [], "navigated_to": None}
    read_before, read_after = _reads(51, "p30")[:2]
    steps = {s["id"]: s for s in (read_before, fill, read_after)}
    design = {"name": "prepare", "type": "dom_simulation", "consequential": True, "description": "Fill.",
              "inputs": {"name": "s50"}, "fixed": ["s51", "s52"]}
    flow = _flow("fl50", "p30", ["s51", "s50", "s52"], design, outcome="stopped_before_send")
    doc = suggested_steps(flow, steps)
    assert [st["op"] for st in doc["suggested_steps"]] == ["extract", "fill"]
    assert any(e.startswith("s52 (extract): after the last field") for e in doc["left_out"])


def test_the_editor_prompt_names_read_tools():
    from webmcp_forge_drafter.prompts import EDITOR_SECTION
    assert "read tool" in EDITOR_SECTION and "readOnlyHint: true" in EDITOR_SECTION
    assert "in step order" in EDITOR_SECTION


# -- fixes from the second Codex review (2026-11-01) -----------------------------------------------

def _extra_tool(doc, name, steps, flow_ids, *, consequential=False):
    doc["manifest"]["tools"].append({
        "name": name, "description": "A test tool.", "consequential": consequential,
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": False},
        "action": {"type": "dom_simulation", "steps": steps}, "available_on": ["/jobs/a/"],
        **({"requires_end_user_approval": True} if consequential else {})})
    doc["evidence"][name] = {"page_ids": ["p30"], "form_ids": [], "action_ids": [], "request_ids": [],
                             "flow_ids": flow_ids, "step_ids": [], "tier_reason": "test", "confidence": 0.8}


def test_a_read_before_a_check_does_not_free_a_later_click(jobs_map, base_draft):
    steps = [{"id": "s60", "page_id": "p30", "kind": "extract", "css_selector": "button.send", "label": "send",
              "value": "Send", "request_ids": [], "navigated_to": None},
             {"id": "s61", "page_id": "p30", "kind": "check", "css_selector": "input.agree", "label": "agree",
              "value": "true", "request_ids": [], "navigated_to": None},
             {"id": "s62", "page_id": "p30", "kind": "click", "css_selector": "button.send", "label": "Send",
              "value": "", "request_ids": [], "navigated_to": None}]
    jobs_map["steps"] += steps
    design = {"name": "agree_and_send", "type": "dom_simulation", "consequential": True, "description": "Send.",
              "inputs": {}, "fixed": ["s60", "s61", "s62"], "available_on": ["/jobs/a/"]}
    jobs_map["flows"].append(_flow("fl60", "p30", ["s60", "s61", "s62"], design))
    doc = _draft(base_draft)
    _extra_tool(doc, "agree_and_send", [{"op": "click", "selector": "button.send"}], ["fl60"], consequential=True)
    errors = validate_scan_result(doc, jobs_map)
    assert any(e.startswith("agree_and_send: step button.send") and "after the check step s61" in e
               for e in errors), errors


def _write_on_the_title(jobs_map):
    """A click on h3.job_title on job b that sent a POST (as if the title were a button)."""
    req = next(r for r in jobs_map["requests"] if r["method"] == "POST")
    jobs_map["steps"].append({"id": "s70", "page_id": "p31", "kind": "click", "css_selector": "h3.job_title",
                              "label": "title", "value": "", "request_ids": [req["id"]], "navigated_to": None})


def test_a_read_takes_no_risk_from_a_click_on_the_same_element(jobs_map, base_draft):
    _write_on_the_title(jobs_map)
    assert _mine(validate_scan_result(_draft(base_draft), jobs_map)) == []
    tool = base_flow_tool(jobs_map["flows"][0], jobs_map).tool
    assert tool["annotations"]["readOnlyHint"] is True and tool["consequential"] is False


def test_a_tool_from_a_read_design_only_reads(jobs_map, base_draft):
    clicked = _draft(base_draft)
    _read_tool(clicked)["action"]["steps"][0]["op"] = "click"
    assert any("only reads" in e and "h3.job_title" in e for e in _mine(validate_scan_result(clicked, jobs_map)))
    unmarked = _draft(base_draft)
    del _read_tool(unmarked)["annotations"]["readOnlyHint"]
    assert any("only reads" in e and "readOnlyHint" in e for e in _mine(validate_scan_result(unmarked, jobs_map)))


def test_a_read_design_cited_by_an_api_call_is_refused(jobs_map, base_draft):
    doc = _draft(base_draft)
    api = next(t for t in doc["manifest"]["tools"] if t["action"]["type"] == "api_call")
    tool = _read_tool(doc)
    tool["action"], tool["input_schema"] = copy.deepcopy(api["action"]), copy.deepcopy(api["input_schema"])
    assert any("only reads" in e and "api_call" in e for e in _mine(validate_scan_result(doc, jobs_map)))
