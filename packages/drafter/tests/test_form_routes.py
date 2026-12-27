"""A form tool with no available_on gets the routes of the pages where its form was seen (#442)."""

import copy
import json

import pytest

from webmcp_forge_drafter import form_routes
from webmcp_forge_drafter.form_routes import fix_form_routes
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import EXAMPLES_DIR


def _tool(doc):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == "submit_contact_form")


@pytest.fixture
def pair(site_map):
    """The tiers draft: submit_contact_form fills #contact-form, seen on / only (of /, /reservation/{id}, /admin)."""
    site_map["forms"][0]["native"] = True
    doc = json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text("utf-8"))
    assert "available_on" not in _tool(doc)
    return doc, site_map


def test_the_form_tool_gets_the_page_of_its_form(pair):
    doc, sm = pair
    notes = fix_form_routes(doc, sm)
    assert _tool(doc)["available_on"] == ["/"]
    assert notes == [n for n in doc["review_notes"] if n.startswith("code: submit_contact_form")]
    assert "the pages where its form #contact-form was seen" in notes[0]
    assert validate_scan_result(doc, sm) == []          # adds no error
    assert all("available_on" not in t for t in doc["manifest"]["tools"] if t["name"] != "submit_contact_form")


def test_a_form_seen_on_two_pages_gets_both_routes_once(pair):
    doc, sm = pair
    extra = copy.deepcopy(sm["forms"][0])
    extra.update(id="f9", page_id="p3")
    sm["forms"] += [extra, copy.deepcopy(extra) | {"id": "f10"}]
    for i in range(4):                                     # more pages, so 2 of them is not more than half
        sm["pages"].append(copy.deepcopy(sm["pages"][2]) | {"id": f"p{20 + i}", "url": f"http://localhost:3003/x{i}",
                                                              "route_template": f"/x{i}", "form_ids": []})
    fix_form_routes(doc, sm)
    assert _tool(doc)["available_on"] == ["/", "/admin"]


def test_a_form_on_more_than_half_the_pages_stays_offered_everywhere(pair):
    doc, sm = pair
    sm["forms"].append(copy.deepcopy(sm["forms"][0]) | {"id": "f12", "page_id": "p2"})   # on 2 of 3 pages
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_a_form_without_an_id_selector_is_left_alone(pair):
    # golden's footer form is form:has([name="email"]) on / and form:has(#newsletter-email) elsewhere
    doc, sm = pair
    sm["forms"][0]["css_selector"] = sm["forms"][0]["selector"] = 'form:has(#name)'
    _tool(doc)["action"]["form_selector"] = 'form:has(#name)'
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_a_form_on_a_template_route_is_left_alone(pair):
    doc, sm = pair
    sm["forms"][0]["page_id"] = "p2"                       # /reservation/{id}
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_a_tool_with_routes_or_an_unseen_form_is_left_alone(pair):
    doc, sm = pair
    _tool(doc)["available_on"] = ["/admin"]
    assert fix_form_routes(doc, sm) == [] and _tool(doc)["available_on"] == ["/admin"]
    del _tool(doc)["available_on"]
    _tool(doc)["action"]["form_selector"] = "#never-seen"
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_more_routes_than_the_limit_are_not_written(pair, monkeypatch):
    doc, sm = pair
    monkeypatch.setattr(form_routes, "MAX_ROUTES", 0)
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_routes_that_would_add_an_error_are_not_written(pair, monkeypatch):
    doc, sm = pair
    real = form_routes.validate_scan_result

    def stricter(draft, site_map, **kw):
        tool = draft["manifest"]["tools"][0]
        return real(draft, site_map, **kw) + (["routed: refused"] if "available_on" in tool else [])

    monkeypatch.setattr(form_routes, "validate_scan_result", stricter)
    assert fix_form_routes(doc, sm) == [] and "available_on" not in _tool(doc)


def test_fix_draft_runs_it(pair):
    from webmcp_forge_drafter.agent import fix_draft
    from webmcp_forge_drafter.models import DraftResult

    doc, sm = pair
    fixed = fix_draft(DraftResult.model_validate({k: v for k, v in doc.items() if k in DraftResult.model_fields}), sm)
    tool = next(t for t in fixed.manifest.tools if t.name == "submit_contact_form")
    assert tool.available_on == ["/"]


# ---- #6: a DOM tool offered only on the page where its flow started ----

def _dom_draft(site_map, routes, steps=None, evidence_page="p2"):
    """A flow that started on / (p1), opened /reservation/{id} (p2) and chose a quantity there."""
    def step(sid, page, kind, sel):
        return {"id": sid, "kind": kind, "css_selector": sel, "label": "", "value": "2" if kind == "select" else "",
                "page_id": page, "navigated_to": None, "request_ids": []}
    site_map["steps"] = [step("s1", "p1", "click", "#accept-cookies"), step("s2", "p2", "select", "form select.quantity"),
                         step("s3", "p2", "click", "#continue"), step("s4", "p3", "select", "form select.quantity")]
    site_map["flows"] = [{"id": "fl1", "name": "order", "why": "", "task": "t1", "start_page": "p1", "request_ids": [],
                          "steps": ["s1", "s2", "s3"], "outcome": "completed", "stopped_by": None},
                         {"id": "fl2", "name": "admin", "why": "", "task": "t2", "start_page": "p3", "request_ids": [],
                          "steps": ["s4"], "outcome": "completed", "stopped_by": None}]
    return {"manifest": {"tools": [{
        "name": "prepare_order", "description": "Choose a quantity and continue, before any payment.",
        "input_schema": {"type": "object", "properties": {"quantity": {"type": "string"}}, "required": ["quantity"]},
        "annotations": {"readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
        "approval": {"summary": "Choose {{quantity}}.", "terms": ["quantity"]}, "available_on": routes,
        "action": {"type": "dom_simulation", "steps": steps or [
            {"op": "select", "selector": "form select.quantity", "value": "{{quantity}}"},
            {"op": "click", "selector": "#continue"}]}}]},
        "evidence": {"prepare_order": {"page_ids": [evidence_page], "form_ids": [], "action_ids": [], "request_ids": [],
                                       "flow_ids": ["fl1"], "tier_reason": "x", "confidence": 0.9}}, "review_notes": []}


def test_a_dom_tool_gets_the_page_where_its_first_step_was_recorded(site_map):
    doc = _dom_draft(site_map, ["/"])
    [note] = fix_form_routes(doc, site_map)
    assert doc["manifest"]["tools"][0]["available_on"] == ["/reservation/{id}"]
    assert note.startswith("code: prepare_order: available_on /reservation/{id}, the pages where its first step "
                           "form select.quantity was recorded (it had /, where nobody saw it)")


@pytest.mark.parametrize("routes, steps", [
    (["/reservation/{id}"], None), (["/", "/reservation/{id}"], None),       # a good route is there
    (["/admin"], None),                                                      # another flow recorded it there
    (["/"], [{"op": "click", "selector": "#accept-cookies"}]),               # recorded there
    (["/"], [{"op": "navigate", "url": "/reservation/1"}, {"op": "click", "selector": "#continue"}]),
    (["/"], [{"op": "select", "selector": "#never-recorded", "value": "{{quantity}}"}])])
def test_a_dom_tool_that_code_can_not_judge_keeps_its_pages(site_map, routes, steps):
    doc = _dom_draft(site_map, routes, steps)
    assert fix_form_routes(doc, site_map) == [] and doc["manifest"]["tools"][0]["available_on"] == routes


def test_a_dom_tool_whose_field_the_scanner_saw_on_the_listed_page_keeps_it(site_map):
    doc = _dom_draft(site_map, ["/"])
    form = next(f for f in site_map["forms"] if f["page_id"] == "p1")
    form["fields"][0]["css_selector"] = "form select.quantity"
    assert fix_form_routes(doc, site_map) == []


def test_a_positional_first_step_moves_too(site_map):
    path = "div:nth-of-type(2) > select"
    doc = _dom_draft(site_map, ["/"], [{"op": "select", "selector": path, "value": "{{quantity}}"}])
    site_map["steps"][1]["css_selector"] = path
    assert len(fix_form_routes(doc, site_map)) == 1
    assert doc["manifest"]["tools"][0]["available_on"] == ["/reservation/{id}"]


def test_a_dom_tool_that_cites_no_flow_keeps_its_pages(site_map):
    doc = _dom_draft(site_map, ["/"])
    doc["evidence"]["prepare_order"]["flow_ids"] = []
    assert fix_form_routes(doc, site_map) == []
