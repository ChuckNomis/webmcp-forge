"""#242: after the last repair round, code drops exact duplicates and skips forms no tool covers,
instead of failing the whole draft (the demostore run ended with exit 3 over six duplicates and two
filter forms). Each change gets a `code: ` review note."""
import copy
import json

import pytest
from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.leftovers import _joined_schema, _same_action, settle_leftovers
from webmcp_forge_drafter.select_options import fill_select_options
from webmcp_forge_drafter.unit_flow import _follow_jobs, _Joined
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
    """The demostore case: f1387 and f1598 were copies of one filter form that no tool sends."""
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
    tool(example_result, "get_room")["input_schema"]["properties"]["roomid"]["enum"] = [1]
    assert settle_leftovers(example_result, site_map) == []
    assert "get_room_two" in [t["name"] for t in example_result["manifest"]["tools"]]


def test_a_limited_copy_is_folded_into_the_one_offered_everywhere(example_result, site_map):
    tool(example_result, "get_room")["available_on"] = ["/reservation/{id}"]
    _duplicate(example_result, "get_room", "fetch_room").pop("available_on")
    settle_leftovers(example_result, site_map)
    names = [t["name"] for t in example_result["manifest"]["tools"]]
    assert "fetch_room" in names and "get_room" not in names
    assert "available_on" not in tool(example_result, "fetch_room")


def test_a_copy_offered_everywhere_is_not_folded_into_a_stricter_limited_one(example_result, site_map):
    tool(example_result, "get_room").update(available_on=["/reservation/{id}"], consequential=True, requires_end_user_approval=True)
    _duplicate(example_result, "get_room", "fetch_room", consequential=False, requires_end_user_approval=False).pop("available_on")
    settle_leftovers(example_result, site_map)
    assert {"get_room", "fetch_room"} <= {t["name"] for t in example_result["manifest"]["tools"]}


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


def _form_tool(name, names, props, **more):
    """A tool that fills three boxes; `names` are its inputs, in the order of the boxes."""
    steps = [{"op": "fill", "selector": sel, "value": "{{" + n + "}}"} for sel, n in zip(("#a", "#b", "#c"), names)]
    return {"name": name, "description": name, "input_schema": {"type": "object", "properties": props, "required": [names[0]]},
            "annotations": {}, "consequential": True, "requires_end_user_approval": True,
            "action": {"type": "dom_simulation", "steps": steps}, "available_on": ["/"], **more}


TEXT = {"type": "string"}


def test_copies_of_one_form_with_other_names_and_limits_are_joined():
    """#3: one said spam, one marketing_consent, and their patterns differed: 18 copies stayed and publish refused."""
    a = _form_tool("ask", ["full_name", "phone", "marketing_consent"], {
        "full_name": TEXT, "phone": TEXT | {"minLength": 9, "maxLength": 10, "pattern": "^[0-9]{9,10}$"},
        "marketing_consent": TEXT | {"enum": ["1", "2"]}})
    b = _form_tool("ask_2", ["fullname", "phone", "spam"], {
        "fullname": TEXT, "phone": TEXT | {"minLength": 8, "maxLength": 10}, "spam": TEXT | {"enum": ["1", "2", "3"]}},
        available_on=["/bikes/"])
    assert _same_action(a)[0] == _same_action(b)[0]
    assert _joined_schema(a, b)["properties"] == {
        "full_name": TEXT, "phone": TEXT | {"minLength": 8, "maxLength": 10}, "marketing_consent": TEXT | {"enum": ["1", "2"]}}
    b["input_schema"] |= {"required": ["fullname", "spam"], "additionalProperties": False}
    assert _joined_schema(a, b)["required"] == ["full_name", "marketing_consent"]   # what one page needs, the tool needs
    assert _joined_schema(a, b)["additionalProperties"] is False


@pytest.mark.parametrize("names, change", [
    (["phone", "full_name", "marketing_consent"], {}),                                   # two names swapped
    (["full_name", "phone", "marketing_consent"], {"phone": {"type": "integer"}}),
    (["full_name", "phone", "marketing_consent"], {"marketing_consent": TEXT | {"enum": ["9"]}}),
    (["full_name", "phone", "marketing_consent"], {"extra": TEXT})])
def test_tools_that_are_not_the_same_are_not_joined(names, change):
    props = {"full_name": TEXT, "phone": TEXT, "marketing_consent": TEXT | {"enum": ["1"]}}
    a = _form_tool("ask", ["full_name", "phone", "marketing_consent"], props)
    assert _joined_schema(a, _form_tool("ask_2", names, props | change)) is None


def test_a_job_follows_a_renamed_copy_to_the_tool_that_stays(example_result, site_map):
    twin = _duplicate(example_result, "get_room", "fetch_room")
    renamed = json.loads(json.dumps(twin).replace("roomid", "guest_room_id"))
    twin.clear()
    twin.update(renamed)
    example_result["job_coverage"] = [{"job": "see a room", "tool": "fetch_room"}]
    settle_leftovers(example_result, site_map)
    assert "fetch_room" not in [t["name"] for t in example_result["manifest"]["tools"]]
    assert example_result["job_coverage"] == [{"job": "see a room", "tool": "get_room"}]


def test_a_rescan_request_for_a_page_the_scan_does_not_know_is_dropped(example_result, site_map):
    good = {"id": "r1", "kind": "page", "target": {"url": site_map["scan"]["target_url"]}, "reason": "x", "evidence": [{"page": "/"}]}
    bad = {**good, "id": "r2", "evidence": [{"page": "/never-seen"}]}
    example_result["rescan_requests"] = [good, bad]
    notes = settle_leftovers(example_result, site_map)
    assert example_result["rescan_requests"] == [good]
    assert len(notes) == 1 and "never-seen" in notes[0]


def test_a_main_job_follows_a_tool_its_repaired_unit_renamed():
    def joined(name):
        return _Joined(tools=[_form_tool(name, ["a", "b", "c"], {})], tool_unit={name: "u1"},
                       job_coverage=[{"job": "ask", "tool": "ask_old"}])
    now = joined("ask_new")
    _follow_jobs(now, joined("ask_old"))
    assert now.job_coverage == [{"job": "ask", "tool": "ask_new"}]
    other = joined("ask_new")
    other.tools[0]["action"]["steps"].pop()   # it does something else now: the job keeps its error
    _follow_jobs(other, joined("ask_old"))
    assert other.job_coverage == [{"job": "ask", "tool": "ask_old"}]


@pytest.mark.parametrize("label, left", [("- Choose a branch -", ["7", "8"]), ("All branches", ["", "7", "8"])])
def test_the_empty_choice_goes_also_when_no_step_tells_the_field(label, left):
    field = {"name": "branch", "type": "select", "selector": "#c", "css_selector": "#c", "options": ["", "7", "8"],
             "option_labels": [label, "North", "South"]}
    ask = _form_tool("ask", ["a", "b", "branch"], {"branch": TEXT | {"enum": ["", "7", "8"]}})
    fill_select_options([ask], {"forms": [{"id": "f1", "page_id": "p1", "fields": [field]}], "pages": [], "steps": []})
    assert ask["input_schema"]["properties"]["branch"]["enum"] == left
