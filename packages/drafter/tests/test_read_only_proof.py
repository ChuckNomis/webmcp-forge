"""#243: a tool that code can prove only reads is not consequential and says readOnlyHint true.

The homestore run marked sort and filter tools (they only change the URL) consequential, so the loader
asked the visitor before each one. Proof here: every step touches a form the scanner rates safe (a GET
form). A recorded step is no proof (test_a_recorded_click_is_no_proof).
"""
import copy

import pytest

from webmcp_forge_drafter.validate import validate_scan_result

SORT_FORM = {
    "id": "f9", "page_id": "p1", "selector": "#sort-form", "css_selector": "#sort-form", "native": True,
    "method": "get", "own_method": "GET", "action": "http://localhost:3003/", "own_action": "http://localhost:3003/",
    "submit_selector": "#sort-form button", "submit_css_selector": "#sort-form button", "kind_hint": "search",
    "risk": "safe", "submitted": False,
    "fields": [{"name": "sort_by", "label": "Sort", "type": "select", "required": False,
                "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None},
                "options": ["price", "name"], "placeholder": "", "selector": "#sort_by", "css_selector": "#sort_by"}],
}
SCHEMA = {"type": "object", "properties": {"sort_by": {"type": "string", "enum": ["price", "name"]}},
          "required": ["sort_by"], "additionalProperties": False}
ACTIONS = {
    "form": {"type": "declarative_form", "form_selector": "#sort-form", "fields": {"sort_by": "#sort_by"}},
    "dom": {"type": "dom_simulation", "steps": [{"op": "select", "selector": "#sort_by", "value": "{{sort_by}}"},
                                               {"op": "click", "selector": "#sort-form button"}]},
}


def _draft(example_result, site_map, kind, form=None, **safety):
    site_map["forms"].append(copy.deepcopy(SORT_FORM) | (form or {}))
    tool = {"name": "sort_rooms", "description": "Sort the rooms on the home page by price or name.",
            "input_schema": SCHEMA, "annotations": {"readOnlyHint": True}, "consequential": False,
            "action": copy.deepcopy(ACTIONS[kind] if isinstance(kind, str) else kind), "available_on": ["/"], **safety}
    example_result["manifest"]["tools"].append(tool)
    example_result["evidence"]["sort_rooms"] = {"page_ids": ["p1"], "form_ids": ["f9"], "action_ids": [],
                                                "request_ids": [], "tier_reason": "A GET sort form.", "confidence": 0.9}
    return validate_scan_result(example_result, site_map)


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_read_marked_read_only_and_not_consequential_is_clean(kind, example_result, site_map):
    assert _draft(example_result, site_map, kind) == []


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_proven_read_marked_consequential_is_flagged(kind, example_result, site_map):
    errors = _draft(example_result, site_map, kind, consequential=True, requires_end_user_approval=True,
                    annotations={"readOnlyHint": False})
    assert [e for e in errors if "only reads" in e] == [
        "sort_rooms: only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or accordion section); set consequential false, "
        "leave requires_end_user_approval out and set annotations.readOnlyHint true"]


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_proven_read_with_no_read_only_hint_is_flagged(kind, example_result, site_map):
    errors = _draft(example_result, site_map, kind, annotations={})
    assert errors == ["sort_rooms: only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or accordion section); "
                      "set annotations.readOnlyHint true"]


ASKS = {"consequential": True, "requires_end_user_approval": True, "annotations": {"readOnlyHint": False}}


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_form_the_scanner_rates_mutating_proves_nothing(kind, example_result, site_map):
    errors = _draft(example_result, site_map, kind, form={"risk": "mutating"}, **ASKS)
    assert not [e for e in errors if "only reads" in e]


def test_a_click_nobody_recorded_proves_nothing(example_result, site_map):
    odd = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "#search-rooms"}]}
    errors = _draft(example_result, site_map, odd, **ASKS)
    assert not [e for e in errors if "only reads" in e]


@pytest.mark.parametrize("request_ids", [[], ["r1"]])
def test_a_recorded_click_is_no_proof(request_ids, example_result, site_map):
    """A click that sent nothing may have failed (Send on an empty form); a GET may apply for a job."""
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": "#open-branch", "label": "Dizengoff",
                          "page_id": "p1", "request_ids": request_ids}]
    recorded = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "#open-branch"},
                                                    {"op": "extract", "selector": ".branch"}]}
    errors = _draft(example_result, site_map, recorded, **ASKS)
    assert not [e for e in errors if "only reads" in e]


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_get_preview_button_in_a_post_form_proves_nothing(kind, example_result, site_map):
    """Review round 1: the scanner rates the form by its picked GET button; requestSubmit() still posts."""
    errors = _draft(example_result, site_map, kind, form={"own_method": "POST"}, **ASKS)
    assert not [e for e in errors if "only reads" in e]


def test_a_shared_field_of_an_unsafe_form_on_another_page_proves_nothing(example_result, site_map):
    """Review round 1: citing only the safe form must not hide a mutating form with the same field."""
    site_map["forms"].append(copy.deepcopy(SORT_FORM) | {"id": "f10", "page_id": "p2", "selector": "#prefs",
                                                         "css_selector": "#prefs", "risk": "mutating",
                                                         "method": "post", "own_method": "POST"})
    select_only = {"type": "dom_simulation", "steps": [{"op": "select", "selector": "#sort_by", "value": "{{sort_by}}"}]}
    errors = _draft(example_result, site_map, select_only, **ASKS)
    assert not [e for e in errors if "only reads" in e]


def test_a_tool_of_only_navigate_steps_is_not_judged(example_result, site_map):
    only_nav = {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/"}]}
    errors = _draft(example_result, site_map, only_nav, **ASKS)
    assert not [e for e in errors if "only reads" in e]


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_map_without_own_method_proves_nothing(kind, example_result, site_map):
    """Review round 2: an older map does not say what requestSubmit() sends."""
    site_map["forms"].append({k: v for k, v in SORT_FORM.items() if k not in ("own_method", "own_action")})
    errors = _draft(example_result, site_map, kind, **ASKS)
    assert not [e for e in errors if "only reads" in e]
