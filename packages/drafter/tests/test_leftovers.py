"""#242: after the last repair round, code drops exact duplicates and skips forms no tool covers,
instead of failing the whole draft (the homestore run ended with exit 3 over six duplicates and two
filter forms). Each change gets a `code: ` review note."""
import copy

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.leftovers import settle_leftovers
from webmcp_forge_drafter.validate import validate_scan_result
from test_collection_filters import _doc, shop_map  # noqa: F401 (a fixture)


def tool(result, name):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


def _duplicate(result, name, new, **changes):
    copy_ = copy.deepcopy(tool(result, name)) | {"name": new} | changes
    result["manifest"]["tools"].append(copy_)
    result["evidence"][new] = copy.deepcopy(result["evidence"][name])
    return copy_


SEARCH_FORM = {
    "id": "f9", "page_id": "p1", "selector": "#sort-form", "css_selector": "#sort-form", "native": True,
    "method": "get", "own_method": "GET", "action": "http://localhost:3003/", "own_action": "http://localhost:3003/",
    "submit_selector": "#sort-form button", "submit_css_selector": "#sort-form button", "kind_hint": "search",
    "risk": "safe", "submitted": False,
    "fields": [{"name": "sort_by", "label": "Sort", "type": "select", "required": False,
                "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None},
                "options": ["price", "name"], "placeholder": "", "selector": "#sort_by", "css_selector": "#sort_by"}],
}


def test_a_duplicate_is_dropped_and_noted(example_result, site_map):
    _duplicate(example_result, "get_room", "fetch_room")
    assert "fetch_room: duplicate of get_room (same action)" in " ".join(validate_scan_result(example_result, site_map))

    notes = settle_leftovers(example_result, site_map)

    assert [t["name"] for t in example_result["manifest"]["tools"]].count("fetch_room") == 0
    assert notes == ["code: dropped fetch_room, a duplicate of get_room (same action); its pages and evidence went to get_room"]
    assert validate_scan_result(example_result, site_map) == []


def test_the_stricter_copy_is_the_one_kept(example_result, site_map):
    _duplicate(example_result, "get_room", "get_room_safely", consequential=True, requires_end_user_approval=True)
    settle_leftovers(example_result, site_map)
    names = [t["name"] for t in example_result["manifest"]["tools"]]
    assert "get_room_safely" in names and "get_room" not in names


def test_a_form_no_tool_covers_is_skipped_and_noted(example_result, site_map):
    site_map["forms"].append(copy.deepcopy(SEARCH_FORM))
    assert any("(f9" in e or "f9" in e for e in validate_scan_result(example_result, site_map))

    notes = settle_leftovers(example_result, site_map)

    assert validate_scan_result(example_result, site_map) == []
    assert len(notes) == 1 and notes[0].startswith("code: skipped form f9") and "no tool sends it" in notes[0]
    assert example_result["skipped"][-1]["reason"].endswith("(added by code, #242)")


def test_nothing_to_settle_changes_nothing(example_result, site_map):
    before = copy.deepcopy(example_result)
    assert settle_leftovers(example_result, site_map) == []
    assert example_result == before


def test_run_agent_settles_what_the_repair_round_left(site_map, example_result):
    draft = copy.deepcopy(example_result)
    _duplicate(draft, "get_room", "fetch_room")
    run = run_agent(site_map, ScriptedChatModel(responses=[final(draft), final(draft)]), model_name="m")
    assert run.errors == [] and run.result.validation_errors is None
    assert "fetch_room" not in [t.name for t in run.result.manifest.tools]
    assert any(n.startswith("code: dropped fetch_room") for n in run.result.review_notes)


def test_one_unsent_copy_of_a_sister_form_is_skipped_alone(shop_map):
    """The homestore case: f1387 and f1598 were copies of one filter form that no tool sends."""
    from webmcp_forge_drafter.family_routes import _one_tool_draft, fix_family_routes
    from webmcp_forge_drafter.site_index import SiteIndex
    from webmcp_forge_drafter.validate import coverage_errors
    from webmcp_forge_schema.units import build_units
    [unit] = [u for u in build_units(shop_map) if "f50" in u.form_ids]
    doc = _doc()
    doc["evidence"]["filter_collection"]["form_ids"] = ["f50"]
    fix_family_routes(doc, shop_map)
    doc["manifest"]["tools"][0]["available_on"] = ["/collections/a"]   # f51 and f52 have no tool
    draft = _one_tool_draft(doc["manifest"]["tools"][0], doc["evidence"], [], shop_map, SiteIndex(shop_map).origin, None)
    assert len(coverage_errors(draft, shop_map, [unit])) == 2

    notes = settle_leftovers(draft, shop_map)

    assert coverage_errors(draft, shop_map, [unit]) == []
    assert unit.id not in " ".join(s["target"] for s in draft["skipped"])   # not every copy
    assert any(n.startswith("code: skipped form f51 (a copy in") for n in notes)


# -- review round 1 ---------------------------------------------------------------------------------

def test_no_page_ids_on_either_copy_means_every_page(example_result, site_map):
    """An empty page_ids checks the tool on every page; joining a copy must not narrow that."""
    example_result["evidence"]["get_room"]["page_ids"] = []
    _duplicate(example_result, "get_room", "fetch_room")
    example_result["evidence"]["fetch_room"]["page_ids"] = ["p1"]
    settle_leftovers(example_result, site_map)
    assert example_result["evidence"]["get_room"]["page_ids"] == []


def test_a_code_form_skip_counts_only_for_form_units_and_only_its_target():
    from webmcp_forge_drafter.validate import _skip_texts
    result = {"skipped": [{"target": "f9 (u7)", "reason": "check whether visitors need it (added by code, #242)"}]}
    assert _skip_texts(result) == []
    assert _skip_texts(result, code_forms=True) == ["f9 (u7)"]


def test_other_inputs_are_not_a_duplicate(example_result, site_map):
    copy_ = _duplicate(example_result, "get_room", "get_room_two")
    copy_["input_schema"] = copy.deepcopy(copy_["input_schema"])
    copy_["input_schema"]["properties"]["roomid"]["enum"] = [2]
    assert settle_leftovers(example_result, site_map) == []
    assert "get_room_two" in [t["name"] for t in example_result["manifest"]["tools"]]


def test_a_copy_offered_everywhere_is_not_folded_into_a_limited_one(example_result, site_map):
    tool(example_result, "get_room")["available_on"] = ["/reservation/{id}"]
    _duplicate(example_result, "get_room", "fetch_room").pop("available_on")
    assert settle_leftovers(example_result, site_map) == []


def test_job_coverage_follows_the_kept_tool(example_result, site_map):
    _duplicate(example_result, "get_room", "fetch_room")
    example_result["job_coverage"] = [{"job": "inspect a room", "tool": "fetch_room"}]
    settle_leftovers(example_result, site_map)
    assert example_result["job_coverage"] == [{"job": "inspect a room", "tool": "get_room"}]


def test_two_tools_with_one_name_are_left_to_the_validator(example_result, site_map):
    _duplicate(example_result, "get_room", "get_room")
    settle_leftovers(example_result, site_map)
    assert [t["name"] for t in example_result["manifest"]["tools"]].count("get_room") == 2


def test_inputs_that_differ_only_in_words_are_a_duplicate(example_result, site_map):
    copy_ = _duplicate(example_result, "get_room", "fetch_room")
    copy_["input_schema"] = copy.deepcopy(copy_["input_schema"])
    copy_["input_schema"]["properties"]["roomid"]["description"] = "The room's number."
    assert settle_leftovers(example_result, site_map)[0].startswith("code: dropped fetch_room")


# -- review round 2 ---------------------------------------------------------------------------------

def test_the_unit_merge_keeps_every_page_when_a_copy_has_no_page_ids():
    from webmcp_forge_drafter.leftovers import join_duplicate
    kept_ev, gone_ev = {"page_ids": []}, {"page_ids": ["p1"]}
    tool = {"action": {"type": "api_call", "request": {"method": "GET", "path": "/x"}}}
    join_duplicate(tool, kept_ev, copy.deepcopy(tool), gone_ev)
    assert kept_ev["page_ids"] == []


def test_an_input_named_description_is_part_of_the_shape(example_result, site_map):
    first = tool(example_result, "get_room")
    first["input_schema"] = {"type": "object", "properties": {"description": {"type": "string", "enum": ["a"]}},
                             "additionalProperties": False}
    second = _duplicate(example_result, "get_room", "fetch_room")
    second["input_schema"] = copy.deepcopy(first["input_schema"])
    second["input_schema"]["properties"]["description"]["enum"] = ["b"]
    assert settle_leftovers(example_result, site_map) == []


def test_swapped_placeholders_are_not_a_duplicate(example_result, site_map):
    swapped = _duplicate(example_result, "search_rooms", "search_rooms_swapped")
    swapped["action"] = copy.deepcopy(swapped["action"])
    swapped["action"]["request"]["query"] = {"checkin": "{{checkout}}", "checkout": "{{checkin}}"}
    assert settle_leftovers(example_result, site_map) == []


def test_a_repeated_name_is_never_settled(example_result, site_map):
    _duplicate(example_result, "get_room", "fetch_room")
    _duplicate(example_result, "get_room", "fetch_room")
    settle_leftovers(example_result, site_map)
    assert [t["name"] for t in example_result["manifest"]["tools"]].count("fetch_room") == 2


def test_dependent_required_is_data_not_words():
    """Review round 3: its keys are input names, so a `description` key there is not the keyword."""
    from webmcp_forge_drafter.leftovers import _shape
    a = {"type": "object", "dependentRequired": {"description": ["x"]}}
    b = {"type": "object", "dependentRequired": {"description": ["y"]}}
    assert _shape(a) != _shape(b)
