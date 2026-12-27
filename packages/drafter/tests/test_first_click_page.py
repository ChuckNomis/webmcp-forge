"""A click the explorer recorded on one page is not offered on another literal page where the explorer worked and
nobody saw it (chain-store site b30: North of the outlet page, input[data-cat="31"], on the repair-point page)."""
from webmcp_forge_drafter.validate import validate_scan_result


def _errors(example_result, site_map, other_steps=True, route="/admin", first=(), recorded_as='input[data-cat="31"]'):
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": recorded_as, "label": "North",
                          "value": "", "page_id": "p1", "navigated_to": None, "request_ids": []}]
    if other_steps:
        site_map["steps"].append({"id": "s2", "kind": "click", "css_selector": 'input[data-cat="52"]', "label": "North",
                                  "value": "", "page_id": "p3", "navigated_to": None, "request_ids": []})
    example_result["manifest"]["tools"].append({
        "name": "read_region", "description": "Read one region.", "available_on": ["/", route],
        "input_schema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True},
        "consequential": False, "action": {"type": "dom_simulation", "steps": [
            *first, {"op": "click", "selector": 'input[data-cat="31"]'}, {"op": "extract", "selector": "#name"}]}})
    example_result["evidence"]["read_region"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [],
                                                 "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    return [e for e in validate_scan_result(example_result, site_map) if "never seen on" in e]


def test_a_click_never_seen_on_a_worked_page_of_the_tool_is_an_error(example_result, site_map):
    errors = _errors(example_result, site_map)
    assert len(errors) == 1 and "/admin" in errors[0]


def test_no_error_when_the_explorer_did_not_work_there(example_result, site_map):
    assert _errors(example_result, site_map, other_steps=False) == []


def test_no_error_on_a_family_route(example_result, site_map):
    assert _errors(example_result, site_map, route="/reservation/{id}") == []


def test_a_trailing_slash_or_another_spelling_does_not_hide_it(example_result, site_map):
    # Codex review: /admin/ for the page /admin, and the selector recorded as input[data-cat=31]
    assert len(_errors(example_result, site_map, route="/admin/", recorded_as="input[data-cat=31]")) == 1


def test_a_click_after_a_select_is_not_judged(example_result, site_map):
    # Codex review: the select may make the option it then clicks
    first = [{"op": "select", "selector": "#name", "value": "x"}]
    assert _errors(example_result, site_map, first=first) == []


def test_an_opener_the_scanner_saw_on_that_page_counts(example_result, site_map):
    form = next(f for f in site_map["forms"] if f["page_id"] == "p3") if any(
        f["page_id"] == "p3" for f in site_map["forms"]) else None
    if form is None:
        form = dict(site_map["forms"][0], id="f99", page_id="p3")
        site_map["forms"].append(form)
    form["opener_css_selector"] = 'input[data-cat="31"]'
    assert _errors(example_result, site_map) == []
