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
