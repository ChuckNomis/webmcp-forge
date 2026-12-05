"""#292: a tool whose first step clicks a submit the page hides on load always fails.

homestore's clear_collection_filters clicked the "Remove all" pills link, which a Shopify collection
shows only once a filter is set. The scanner now records such a submit as `submit_shown: false`.
"""
import copy

from webmcp_forge_drafter.validate import validate_scan_result

PILLS = {
    "id": "f9", "page_id": "p1", "selector": "#pills", "css_selector": "#pills", "native": True,
    "method": None, "own_method": "GET", "action": "http://localhost:3003/", "own_action": "http://localhost:3003/",
    "submit_selector": "#pills a", "submit_css_selector": "#pills a", "submit_shown": False,
    "kind_hint": "unknown", "risk": "safe", "submitted": False, "fields": [],
}
ERROR = ("clear_filters: its first step clicks #pills a, the submit of form f9, which the page hides when it "
         "loads (shown only after something else, such as a set filter), so the tool always fails; drop it and "
         "skip form f9, or first do what shows it")


def _errors(example_result, site_map, steps, form=None, drop=()):
    site_map["forms"].append({k: v for k, v in copy.deepcopy(PILLS | (form or {})).items() if k not in drop})
    example_result["manifest"]["tools"].append({
        "name": "clear_filters", "description": "Clear the active filters on the home page.",
        "input_schema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True},
        "consequential": False, "action": {"type": "dom_simulation", "steps": steps}, "available_on": ["/"]})
    example_result["evidence"]["clear_filters"] = {"page_ids": ["p1"], "form_ids": ["f9"], "action_ids": [],
                                                   "request_ids": [], "tier_reason": "The pills form.", "confidence": 0.8}
    return validate_scan_result(example_result, site_map)


def test_a_first_click_on_a_hidden_submit_is_flagged(example_result, site_map):
    errors = _errors(example_result, site_map, [{"op": "click", "selector": "#pills a"}])
    assert ERROR in errors


def test_a_shown_submit_is_not_flagged(example_result, site_map):
    errors = _errors(example_result, site_map, [{"op": "click", "selector": "#pills a"}], drop=("submit_shown",))
    assert not [e for e in errors if "hides when it loads" in e]


def test_a_step_before_the_click_may_show_it(example_result, site_map):
    steps = [{"op": "click", "selector": "#search-rooms"}, {"op": "click", "selector": "#pills a"}]
    assert not [e for e in _errors(example_result, site_map, steps) if "hides when it loads" in e]


def test_a_form_in_a_drawer_is_left_to_the_opener_rule(example_result, site_map):
    errors = _errors(example_result, site_map, [{"op": "click", "selector": "#pills a"}],
                     form={"opener_selector": "#filters > summary", "opener_css_selector": "#filters > summary"})
    assert not [e for e in errors if "hides when it loads" in e]


def test_list_forms_shows_a_hidden_submit(site_map):
    from webmcp_forge_drafter.site_index import SiteIndex
    site_map["forms"].append(copy.deepcopy(PILLS))
    listed = [f for f in SiteIndex(site_map).list_forms() if f.get("id") == "f9" or "f9" in str(f)]
    assert listed and "'submit_shown': False" in str(listed)


def _other_page(site_map):
    site_map["pages"].append(copy.deepcopy(site_map["pages"][0]) | {"id": "p9", "url": "http://localhost:3003/other",
                                                                    "route_template": "/other"})


def _offered_on_other(example_result, site_map):
    _errors(example_result, site_map, [{"op": "click", "selector": "#pills a"}])
    example_result["manifest"]["tools"][-1]["available_on"] = ["/other"]
    return [e for e in validate_scan_result(example_result, site_map) if "hides when it loads" in e]


def test_a_hidden_copy_on_another_page_does_not_reject_a_tool_offered_elsewhere(example_result, site_map):
    """Review round 1: the click runs only on the tool's own pages (f9 is hidden on /, the tool runs on /other)."""
    _other_page(site_map)
    assert _offered_on_other(example_result, site_map) == []


def test_a_visible_action_with_that_selector_on_the_tools_page_is_not_rejected(example_result, site_map):
    _other_page(site_map)
    site_map["forms"].append(copy.deepcopy(PILLS) | {"id": "f10", "page_id": "p9"})
    site_map["actions"].append({"id": "a99", "page_id": "p9", "selector": "#pills a", "css_selector": "#pills a",
                                "role": "link", "text": "Remove all", "risk": "safe", "clicked": False, "result": None})
    assert _offered_on_other(example_result, site_map) == []


def test_list_forms_keeps_a_shown_copy_apart(site_map):
    from webmcp_forge_drafter.site_index import SiteIndex
    for fid, extra in (("f9", {}), ("f10", {"page_id": "p1"})):
        form = copy.deepcopy(PILLS) | {"id": fid} | extra
        if fid == "f10":
            form.pop("submit_shown")
        site_map["forms"].append(form)
    rows = [r for r in SiteIndex(site_map).list_forms() if {"f9", "f10"} & set(r.get("ids", []))]
    assert sorted((r["ids"], r.get("submit_shown")) for r in rows) == [(["f10"], None), (["f9"], False)]
