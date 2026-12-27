"""#243: a tool that code can prove only reads is not consequential and says readOnlyHint true.

The demostore run marked sort and filter tools (they only change the URL) consequential, so the loader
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
        "sort_rooms: only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or accordion section, or sends only an owner-listed read POST); set consequential false, "
        "leave requires_end_user_approval out and set annotations.readOnlyHint true"]


@pytest.mark.parametrize("kind", ACTIONS)
def test_a_proven_read_with_no_read_only_hint_is_flagged(kind, example_result, site_map):
    errors = _draft(example_result, site_map, kind, annotations={})
    assert errors == ["sort_rooms: only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or accordion section, or sends only an owner-listed read POST); "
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


def _region_map(site_map, role="read", extra=None):
    """A radio outside any form whose recorded click sent a listed read POST and a ping."""
    site_map["scan"].setdefault("explorer", {})["permission"] = {"read_posts": [{"path": "/ajax", "body": {"action": "list"}}]}
    site_map["requests"] += [
        {"id": "rr1", "method": "POST", "url": "http://localhost:3003/ajax", "path_template": "/ajax", "role": role},
        {"id": "rr2", "method": "POST", "url": "https://www.google-analytics.com/g/collect", "path_template": "/e", "passive_ping": True}]
    site_map["steps"] = list(site_map.get("steps") or []) + [
        {"id": "ss1", "page_id": "p1", "kind": "click", "css_selector": "input[data-cat=\"31\"]", "label": "North",
         "value": "", "request_ids": ["rr1", "rr2"] + (extra or []), "navigated_to": None}]


def _region_tool(example_result):
    example_result["manifest"]["tools"].append({
        "name": "list_region", "description": "List the branches of the north region.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
        "approval": {"summary": "List the north branches."},
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": "input[data-cat=\"31\"]"},
                                                       {"op": "extract", "selector": "input[data-cat=\"31\"]"}]},
        "available_on": ["/"]})
    example_result["evidence"]["list_region"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [], "request_ids": [],
                                                 "tier_reason": "A region filter.", "confidence": 0.9}


def test_a_click_that_sent_only_a_listed_read_post_is_a_proven_read(example_result, site_map):
    _region_map(site_map)
    _region_tool(example_result)
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("list_region: only reads") for e in errors), errors


@pytest.mark.parametrize("role,extra", [(None, None), ("read", ["rr3"])])
def test_a_click_with_an_unlisted_post_is_no_proof(role, extra, example_result, site_map):
    _region_map(site_map, role=role, extra=extra)
    site_map["requests"].append({"id": "rr3", "method": "POST", "url": "http://localhost:3003/save", "path_template": "/save"})
    _region_tool(example_result)
    errors = validate_scan_result(example_result, site_map)
    assert not any(e.startswith("list_region: only reads") for e in errors), errors


def test_a_missing_request_or_an_unrecorded_route_is_no_proof(example_result, site_map):
    _region_map(site_map, extra=["r_missing"])
    _region_tool(example_result)
    assert not any(e.startswith("list_region: only reads") for e in validate_scan_result(example_result, site_map))
    site_map["steps"][-1]["request_ids"].remove("r_missing")
    example_result["manifest"]["tools"][-1]["available_on"] = ["/", "/admin"]
    assert not any(e.startswith("list_region: only reads") for e in validate_scan_result(example_result, site_map))


def test_a_form_tool_listing_a_page_whose_form_lacks_a_field_is_refused(example_result, site_map):
    """The same form selector on another page with fewer fields: the loader refuses the call there."""
    other = copy.deepcopy(SORT_FORM) | {"id": "f10", "page_id": "p3"}
    other["fields"][0] = other["fields"][0] | {"css_selector": "#sort_by_other", "selector": "#sort_by_other"}
    site_map["forms"].append(other)
    _draft(example_result, site_map, "form")
    example_result["manifest"]["tools"][-1]["available_on"] = ["/", "/admin"]
    errors = validate_scan_result(example_result, site_map)
    assert "sort_rooms: form f10 on /admin has no field sort_by; list only the pages whose form has every field " \
           "the tool fills, or make one tool for each kind of form" in errors
    example_result["manifest"]["tools"][-1]["available_on"] = ["/"]
    assert not any("has no field" in e for e in validate_scan_result(example_result, site_map))


def _lacking(example_result, site_map):
    other = copy.deepcopy(SORT_FORM) | {"id": "f10", "page_id": "p3"}
    other["fields"][0] = other["fields"][0] | {"css_selector": "#sort_by_other", "selector": "#sort_by_other"}
    site_map["forms"].append(other)
    _draft(example_result, site_map, "form")
    example_result["manifest"]["tools"][-1]["available_on"] = ["/", "/admin"]


def test_code_keeps_only_the_pages_whose_form_has_every_field(example_result, site_map):
    from webmcp_forge_drafter.form_routes import fix_form_routes
    _lacking(example_result, site_map)
    notes = fix_form_routes(example_result, site_map)
    assert example_result["manifest"]["tools"][-1]["available_on"] == ["/"]
    assert notes and notes[0].startswith("code: sort_rooms: available_on / only")
    assert not any("has no field" in e for e in validate_scan_result(example_result, site_map))


def test_the_last_step_narrows_a_form_tool_the_merge_gave_more_pages(example_result, site_map):
    """Chain-store run b38: the merge joined a dropped tool's routes into the form tool after fix_draft ran."""
    from webmcp_forge_drafter.leftovers import settle_leftovers
    _lacking(example_result, site_map)
    notes = settle_leftovers(example_result, site_map)
    assert example_result["manifest"]["tools"][-1]["available_on"] == ["/"]
    assert any(n.startswith("code: sort_rooms: available_on / only") for n in notes)


def test_a_duplicate_join_does_not_bring_the_lacking_route_back(example_result, site_map):
    """Codex review: a duplicate of the tool on /admin only; its join came after the narrowing."""
    from webmcp_forge_drafter.leftovers import settle_leftovers
    _lacking(example_result, site_map)
    twin = copy.deepcopy(example_result["manifest"]["tools"][-1]) | {"name": "sort_rooms_admin", "available_on": ["/admin"]}
    example_result["manifest"]["tools"].append(twin)
    example_result["evidence"]["sort_rooms_admin"] = copy.deepcopy(example_result["evidence"]["sort_rooms"])
    settle_leftovers(example_result, site_map)
    assert [t["available_on"] for t in example_result["manifest"]["tools"] if t["name"].startswith("sort_rooms")] == [["/"]]


def test_code_keeps_a_template_route_whose_forms_have_every_field(example_result, site_map):
    """Codex review: a working template route stays; code only takes away the route of the lacking form."""
    from webmcp_forge_drafter.form_routes import fix_form_routes
    _lacking(example_result, site_map)
    site_map["pages"][0]["route_template"] = "/rooms/{slug}"
    example_result["manifest"]["tools"][-1]["available_on"] = ["/rooms/{slug}", "/admin"]
    fix_form_routes(example_result, site_map)
    assert example_result["manifest"]["tools"][-1]["available_on"] == ["/rooms/{slug}"]


def test_code_adds_no_route_the_tool_did_not_list(example_result, site_map):
    """Codex review: a full form on a page the tool does not list does not get a route."""
    from webmcp_forge_drafter.form_routes import fix_form_routes
    _lacking(example_result, site_map)
    site_map["forms"].append(copy.deepcopy(SORT_FORM) | {"id": "f11", "page_id": "p2"})
    fix_form_routes(example_result, site_map)
    assert example_result["manifest"]["tools"][-1]["available_on"] == ["/"]


def test_a_hidden_field_does_not_make_a_form_full(example_result, site_map):
    """Codex review: the loader never fills a hidden field, so its page is no place for the tool."""
    from webmcp_forge_drafter.form_routes import full_form_routes
    _lacking(example_result, site_map)
    lacking = next(f for f in site_map["forms"] if f["id"] == "f10")
    lacking["fields"][0] = copy.deepcopy(SORT_FORM["fields"][0]) | {"type": "hidden"}
    tool = example_result["manifest"]["tools"][-1]
    assert full_form_routes(tool, example_result["evidence"]["sort_rooms"], site_map) == ["/"]


@pytest.mark.parametrize("case", ["field spelling", "form spelling", "no available_on"])
def test_the_other_page_field_rule_reads_spellings_and_every_page(case, example_result, site_map):
    other = copy.deepcopy(SORT_FORM) | {"id": "f10", "page_id": "p3"}
    if case == "field spelling":   # the same field, another spelling: no error
        other["fields"][0] = other["fields"][0] | {"css_selector": "select#sort_by"}
    else:                          # the field is missing on /admin
        other["fields"][0] = other["fields"][0] | {"css_selector": "#sort_by_other", "selector": "#sort_by_other"}
    if case == "form spelling":
        other |= {"selector": "form#sort-form", "css_selector": "form#sort-form"}
    site_map["forms"].append(other)
    _draft(example_result, site_map, "form")
    tool = example_result["manifest"]["tools"][-1]
    if case == "no available_on":
        tool.pop("available_on")
    else:
        tool["available_on"] = ["/", "/admin"]
    refused = any("sort_rooms: form f10 on /admin has no field sort_by" in e for e in validate_scan_result(example_result, site_map))
    assert refused is (case != "field spelling")



def _compare_draft(example_result, site_map, risk="mutating", action="list"):
    """A scanner "add to compare" control (risk by its words) cited by an api_call POST /ajax that the owner lists."""
    site_map["scan"].setdefault("explorer", {})["permission"] = {"read_posts": [{"path": "/ajax", "body": {"action": "list"}}]}
    site_map["requests"].append({"id": "rs1", "method": "POST", "url": "http://localhost:3003/ajax", "path_template": "/ajax",
                                 "content_type": "application/x-www-form-urlencoded", "request_body_sample": "action=list&ids=1"})
    site_map["actions"].append({**site_map["actions"][0], "id": "a99", "text": "Add to compare", "risk": risk,
                                "clicked": True, "css_selector": "#compare-1",
                                "result": {"navigated_to": None, "request_ids": ["rs1"], "dom_changed": True}})
    example_result["manifest"]["tools"].append({
        "name": "compare", "description": "Compare models by id.",
        "input_schema": {"type": "object", "properties": {"ids": {"type": "string"}}, "required": ["ids"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True}, "consequential": False,
        "action": {"type": "api_call", "request": {"method": "POST", "path": "/ajax",
                                                   "body": {"action": action, "ids": "{{ids}}"}, "encoding": "form"}}})
    example_result["evidence"]["compare"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": ["a99"],
                                             "request_ids": ["rs1"], "tier_reason": "The compare call.", "confidence": 0.9}
    example_result["review_notes"].append("compare: action is pinned to list.")


@pytest.mark.parametrize("risk,action,refused", [("mutating", "list", False), ("irreversible", "list", True),
                                                 ("mutating", "save", True)])
def test_a_listed_read_post_is_not_made_a_write_by_a_mutating_control_it_cites(risk, action, refused, example_result,
                                                                               site_map):
    # chain-store site b25: compare_models cited the scanner's add-to-compare buttons and had to ask "Allow?"
    _compare_draft(example_result, site_map, risk, action)
    errors = [e for e in validate_scan_result(example_result, site_map) if e.startswith("compare:")]
    assert any("readOnlyHint true on a tool that changes state" in e for e in errors) is refused, errors
    if not refused:
        assert errors == [], errors
