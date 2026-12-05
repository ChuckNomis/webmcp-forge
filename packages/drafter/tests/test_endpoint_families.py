"""#372: requests whose paths differ in one word (/api/room/single, /double, /suite) with answers of
one shape are one endpoint family: one unit, and one api_call with that part as an input passes."""
import pytest

from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.unit_flow import unit_details
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema.units import build_units

KINDS = ("single", "double", "suite")


def _family(site_map, kinds, keys=("roomName",)):
    """GET /api/room/{id} (r3) recorded as GET /api/room/<kind> for each kind, with answers of `keys`."""
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    r3["inferred_schema"]["response"] = {"type": "object", "properties": {k: {"type": "string"} for k in keys}}
    site_map["requests"] = [r for r in site_map["requests"] if r["id"] != "r3"] + [
        {**r3, "id": f"r3-{kind}", "url": f"http://localhost:3003/api/room/{kind}", "path_template": f"/api/room/{kind}"}
        for kind in kinds]


@pytest.fixture
def pair(example_result, site_map):
    """r3 recorded as three room kinds, words, not ids; get_room (a string input) cites one of them."""
    _family(site_map, KINDS)
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")
    tool["input_schema"]["properties"]["roomid"] = {"type": "string", "description": "Room kind"}
    example_result["evidence"]["get_room"]["request_ids"] = ["r3-single"]
    return example_result, site_map


def test_one_tool_with_a_path_input_covers_the_family(pair):
    res, sm = pair
    assert [e for e in validate_scan_result(res, sm) if "room" in e] == []


def test_the_family_is_one_unit_that_shows_its_values(pair):
    _, sm = pair
    [unit] = [u for u in build_units(sm) if u.label == "GET /api/room/{id}"]
    assert unit.request_ids == [f"r3-{kind}" for kind in KINDS]
    assert unit_details(unit, SiteIndex(sm))["unit"]["path_values"] == list(KINDS)


def test_a_literal_tool_for_one_member_still_passes(pair):
    res, sm = pair
    tool = next(t for t in res["manifest"]["tools"] if t["name"] == "get_room")
    tool["action"]["request"]["path"] = "/api/room/suite"
    tool["input_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    assert [e for e in validate_scan_result(res, sm) if e.startswith("get_room")] == []


# ---- Codex review of #372 ----

def test_a_family_of_review_paths_still_needs_the_untrusted_hint(example_result, site_map):
    res, sm = example_result, site_map
    next(t for t in res["manifest"]["tools"] if t["name"] == "get_room")["input_schema"]["properties"]["roomid"]["type"] = "string"
    _family(sm, ("reviews", "comments", "articles"))
    res["evidence"]["get_room"]["request_ids"] = ["r3-reviews"]
    assert any(e.startswith("get_room: its path names reviews or comments") for e in validate_scan_result(res, sm))


@pytest.mark.parametrize("kinds", [("single", "double", "123"), ("123", "single", "double")])
def test_a_number_among_the_values_does_not_make_the_input_a_number(example_result, site_map, kinds):
    res, sm = example_result, site_map
    next(t for t in res["manifest"]["tools"] if t["name"] == "get_room")["input_schema"]["properties"]["roomid"] = {"type": "string"}
    _family(sm, kinds)
    res["evidence"]["get_room"]["request_ids"] = ["r3-single"]
    assert [e for e in validate_scan_result(res, sm) if e.startswith("get_room")] == []


def test_an_api_call_on_the_family_route_submits_a_form_sent_to_one_member():
    from webmcp_forge_drafter.validate import _api_call_submits
    sent = {"id": "r9", "method": "GET", "url": "http://x/api/room/single", "path_template": "/api/room/single"}
    form = {"id": "f1", "method": "GET", "submit_request_ids": ["r9"], "action": "/api/room/single"}
    req = {"method": "GET", "path": "/api/room/{{roomid}}"}
    assert not _api_call_submits(req, form, "http://x/rooms", {"r9": sent})
    assert _api_call_submits(req, form, "http://x/rooms", {"r9": sent}, {"r9": "/api/room/{id}"})


def test_a_family_route_reaches_a_protected_request_on_its_route():
    from webmcp_forge_drafter.validate import _Footprint
    fp = _Footprint([], [], [("GET", "/api/room/{}", "request GET /api/room/{{roomid}}")])
    assert fp.sent({("GET", "/api/room/voucher"): "s7"}) == ("request GET /api/room/{{roomid}}", ("GET", "/api/room/voucher"))
    assert fp.sent({("POST", "/api/room/voucher"): "s7"}) is None


def test_a_fixed_ending_does_not_reach_a_protected_request_without_it():
    from webmcp_forge_drafter.validate import _Footprint
    fp = _Footprint([], [], [("GET", "/api/room/{}.json", "request GET /api/room/{{roomid}}.json")])
    assert fp.sent({("GET", "/api/room/voucher"): "s7"}) is None
    assert fp.sent({("GET", "/api/room/voucher.json"): "s7"}) is not None


# ---- #477: a family that differs in two segments ----

def test_one_tool_with_two_path_inputs_covers_a_two_part_family(example_result, site_map):
    res, sm = example_result, site_map
    r3 = next(r for r in sm["requests"] if r["id"] == "r3")
    r3["inferred_schema"]["response"] = {"type": "object", "properties": {"roomName": {"type": "string"}}}
    pairs = (("single", "sea"), ("double", "park"), ("suite", "sea"))
    sm["requests"] = [r for r in sm["requests"] if r["id"] != "r3"] + [
        {**r3, "id": f"r3-{k}", "url": f"http://localhost:3003/api/room/{k}/{v}", "path_template": f"/api/room/{k}/{v}"}
        for k, v in pairs]
    [unit] = [u for u in build_units(sm) if u.label == "GET /api/room/{id}/{id2}"]
    assert unit.path_values == ["single / sea", "double / park", "suite / sea"]
    tool = next(t for t in res["manifest"]["tools"] if t["name"] == "get_room")
    # the names base_tool gives the route: roomid, then id (no name segment before the second part)
    tool["input_schema"]["properties"] = {"roomid": {"type": "string"}, "id": {"type": "string"}}
    tool["input_schema"]["required"] = ["roomid", "id"]
    tool["action"]["request"]["path"] = "/api/room/{{roomid}}/{{id}}"
    res["evidence"]["get_room"]["request_ids"] = ["r3-single"]
    assert [e for e in validate_scan_result(res, sm) if e.startswith("get_room")] == []


# ---- #460: the family's input names (Springfield run on the run 9 map) ----

def test_get_request_of_a_member_shows_the_family_template(site_map):
    """The model saw only /api/room/single, wrote {{room_kind}}, and the validator wanted roomid."""
    _family(site_map, KINDS)
    doc = SiteIndex(site_map).get_request("r3-single")
    assert doc["family_request_template"]["path"] == "/api/room/{{roomid}}"
    assert list(doc["family_input_schema"]["properties"]) == ["roomid"]


def test_a_wrong_input_name_is_told_the_recorded_names(pair):
    res, sm = pair
    tool = next(t for t in res["manifest"]["tools"] if t["name"] == "get_room")
    tool["action"]["request"]["path"] = "/api/room/{{room_kind}}"
    tool["input_schema"]["properties"] = {"room_kind": {"type": "string", "description": "Room kind"}}
    tool["input_schema"]["required"] = ["room_kind"]
    assert "get_room: room_kind: not in recorded request (its inputs: roomid)" in validate_scan_result(res, sm)


def test_the_family_schema_takes_a_word_when_one_member_is_a_number(site_map):
    """Codex review: /api/room/123 alone gives an integer, but the validator wants the string the words need."""
    _family(site_map, ("single", "double", "123"))
    assert SiteIndex(site_map).get_request("r3-123")["family_input_schema"]["properties"]["roomid"]["type"] == "string"
