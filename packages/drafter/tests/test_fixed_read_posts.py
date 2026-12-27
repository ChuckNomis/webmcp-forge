"""A no-input tool whose clicks send an owner-listed read POST that the scan saw with other bodies is fixed to the
items it clicks (a chain-store site's compare tool on two fixed models): the validator asks for an api_call."""
import pytest

from webmcp_forge_drafter.validate import validate_scan_result

GRANT = {"path": "/api/ajax", "body": {"action": "compare"}}


def _setup(example_result, site_map, bodies=("action=compare&ids=1", "action=compare&ids=1%2C2"), props=None,
           note=None, other_bodies=()):
    site_map["scan"]["read_posts"] = [GRANT, {"path": "/api/ajax", "body": {"action": "cords"}}]
    site_map["scan"]["explorer"] = {"permission": {"read_posts": [GRANT, {"path": "/api/ajax", "body": {"action": "cords"}}]}}
    for i, body in enumerate(list(bodies) + list(other_bodies)):
        site_map["requests"].append({
            "id": f"r9{i}", "method": "POST", "url": "http://localhost:3003/api/ajax", "path_template": "/api/ajax",
            "query": {}, "request_headers": {}, "content_type": "application/x-www-form-urlencoded",
            "request_body_sample": body, "status": 200, "response_sample": None,
            "inferred_schema": {"request": None, "response": None}, "triggered_by": "step:s91",
            "auth_required": False, "role": "read"})
    site_map["steps"] = [{"id": "s91", "kind": "click", "css_selector": "button.add-compare", "label": "Add",
                          "value": "", "page_id": "p1", "navigated_to": None, "request_ids": ["r90"]}]
    example_result["manifest"]["tools"].append({
        "name": "compare_models", "description": "Compare the models.",
        "input_schema": {"type": "object", "properties": props or {}, "required": []},
        "annotations": {"readOnlyHint": False}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": "button.add-compare"}]}})
    example_result["evidence"]["compare_models"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [],
                                                    "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    if note:
        example_result["review_notes"].append(note)
    return [e for e in validate_scan_result(example_result, site_map) if "different bodies" in e]


def test_a_click_tool_fixed_to_one_item_of_a_read_post_is_refused(example_result, site_map):
    assert _setup(example_result, site_map)


@pytest.mark.parametrize("case", ["one body", "other grant only", "a note"])
def test_one_body_another_grant_or_a_note_keeps_it(case, example_result, site_map):
    kw = {"one body": {"bodies": ("action=compare&ids=1",), "other_bodies": ("action=cords&cat=31",)},
          "other grant only": {"bodies": ("action=compare&ids=1",), "other_bodies": ("action=cords&cat=31", "action=cords&cat=30")},
          "a note": {"note": "compare_models: each click loads more of the same list."}}[case]
    assert _setup(example_result, site_map, **kw) == []


def test_a_cut_sample_does_not_fit_a_grant_by_its_last_field(example_result, site_map):
    """Codex review: 'pad=...&action=compare_extra' cut after 'compare' is not a compare body."""
    cut = ("pad=" + "x" * 1990 + "&action=compare")[:2000]
    assert _setup(example_result, site_map, bodies=("action=compare&ids=1",), other_bodies=(cut,)) == []


def test_a_click_recorded_only_on_another_page_does_not_count(example_result, site_map):
    """Codex review: the tool runs on /; the varying POST was sent by the same selector on another page."""
    site_map["pages"].append({**site_map["pages"][0], "id": "p77", "url": "http://localhost:3003/elsewhere",
                              "route_template": "/elsewhere"})
    errors = _setup(example_result, site_map)
    assert errors   # recorded on p1, the tool's page
    site_map["steps"][0]["page_id"] = "p77"
    from webmcp_forge_drafter.validate import validate_scan_result
    assert [e for e in validate_scan_result(example_result, site_map) if "different bodies" in e] == []


def test_an_owner_path_with_an_id_still_fits(example_result, site_map):
    """Codex review: the owner lists /api/model/123; the scan stores its template /api/model/{id}."""
    global GRANT
    old, GRANT = GRANT, {"path": "/api/model/123", "body": {"action": "compare"}}
    try:
        example_result_len = len(site_map["requests"])
        _setup(example_result, site_map)
        for r in site_map["requests"][example_result_len:]:
            r["url"], r["path_template"] = "http://localhost:3003/api/model/123", "/api/model/{id}"
        from webmcp_forge_drafter.validate import validate_scan_result
        assert [e for e in validate_scan_result(example_result, site_map) if "different bodies" in e]
    finally:
        GRANT = old
