"""#460, #461: two tools that send one request are one tool too many.

Lakeside run 9: about 30 tools each read one content page of GET /api/TextPage/{id}/text-pages/{id2}
(an endpoint family). The repair round must make one tool of each. A /short path is another request
(#541: short suggestions, not the full results).
"""
import copy

from webmcp_forge_drafter.validate import validate_scan_result
from test_endpoint_families import KINDS, _family

SAME = "sends the same request as"


def _copy(result, name, new_name, path=None, query=None):
    """A second tool made from `name`, with another path or query."""
    tool = copy.deepcopy(next(t for t in result["manifest"]["tools"] if t["name"] == name))
    tool["name"] = new_name
    if path is not None:
        tool["action"]["request"]["path"] = path
    if query is not None:
        tool["action"]["request"]["query"] = query
    result["manifest"]["tools"].append(tool)
    result["evidence"][new_name] = copy.deepcopy(result["evidence"][name])
    return tool


def _same(errors):
    return [e for e in errors if SAME in e]


def test_a_fixed_member_next_to_the_family_tool_is_refused(example_result, site_map):
    _family(site_map, KINDS)
    next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")["input_schema"][
        "properties"]["roomid"]["type"] = "string"
    example_result["evidence"]["get_room"]["request_ids"] = ["r3-single"]
    tool = _copy(example_result, "get_room", "get_suite", path="/api/room/suite")
    tool["input_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    assert _same(validate_scan_result(example_result, site_map)) == [
        "get_suite: sends the same request as get_room (GET /api/room/{id}); keep one tool, with the part that "
        "changes as an input and the values seen in its examples"]


def test_two_fixed_members_of_one_family_are_refused(example_result, site_map):
    _family(site_map, KINDS)
    get_room = next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")
    get_room["action"]["request"]["path"] = "/api/room/single"
    get_room["input_schema"] = {"type": "object", "properties": {}, "additionalProperties": False}
    _copy(example_result, "get_room", "get_double", path="/api/room/double")
    assert [e.split(":")[0] for e in _same(validate_scan_result(example_result, site_map))] == ["get_double"]


def test_a_short_path_is_another_request(example_result, site_map):
    """#541: Lakeside's GET /api/lookup/he/short answers short suggestions, GET /api/lookup/he the full results."""
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    site_map["requests"].append({**r3, "id": "r3-short", "url": r3["url"] + "/short",
                                 "path_template": r3["path_template"] + "/short"})
    _copy(example_result, "get_room", "get_room_short", path="/api/room/{{roomid}}/Slim")
    _copy(example_result, "search_rooms", "search_site", path="/api/lookup/he/short")
    _copy(example_result, "search_rooms", "search_site_results", path="/api/lookup/he")
    _copy(example_result, "search_rooms", "search_site_lite", path="/api/lookup/he/Lite")
    assert _same(validate_scan_result(example_result, site_map)) == []


def test_other_fixed_values_are_other_requests(example_result, site_map):
    """status=open and status=closed stay two tools; so do two routes that are no family."""
    _copy(example_result, "search_rooms", "search_rooms_open", query={"checkin": "{{checkin}}", "status": "open"})
    _copy(example_result, "search_rooms", "search_rooms_closed", query={"checkin": "{{checkin}}", "status": "closed"})
    _copy(example_result, "get_room", "get_room_report", path="/api/report/{{roomid}}")
    assert _same(validate_scan_result(example_result, site_map)) == []


def test_other_inputs_of_one_request_are_still_one_request(example_result, site_map):
    _copy(example_result, "search_rooms", "search_rooms_by_checkin", query={"checkin": "{{checkin}}"})
    assert [e.split(":")[0] for e in _same(validate_scan_result(example_result, site_map))] == [
        "search_rooms_by_checkin"]


# ---- Codex review of #460, #461 ----

def test_a_file_ending_is_another_endpoint(example_result, site_map):
    """#160: /api/room/1.js answers JSON and /api/room/1 the HTML page."""
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    site_map["requests"].append({**r3, "id": "r3-js", "url": r3["url"] + ".js", "path_template": r3["path_template"] + ".js"})
    _copy(example_result, "get_room", "get_room_json", path="/api/room/{{roomid}}.js")
    assert _same(validate_scan_result(example_result, site_map)) == []


def test_an_empty_query_is_no_query(example_result, site_map):
    _copy(example_result, "get_room", "get_room_again", query={})
    assert [e.split(":")[0] for e in _same(validate_scan_result(example_result, site_map))] == ["get_room_again"]


def test_fixed_text_around_an_input_is_a_fixed_value(example_result, site_map):
    _copy(example_result, "search_rooms", "search_rooms_jan", query={"checkin": "2026-01-{{day}}"})
    _copy(example_result, "search_rooms", "search_rooms_feb", query={"checkin": "2026-02-{{day}}"})
    assert _same(validate_scan_result(example_result, site_map)) == []


def test_empty_and_nested_body_parts_are_fixed_values(example_result, site_map):
    for name, body in (("book_a", {"op_a": []}), ("book_b", {"op_b": []}), ("book_c", {"a.b": 1}), ("book_d", {"a": {"b": 1}})):
        tool = _copy(example_result, "create_booking", name)
        tool["action"]["request"]["body"] = body
    assert _same(validate_scan_result(example_result, site_map)) == []


# ---- Codex review round 2 ----

def test_a_whole_body_input_is_the_body_of_its_fields(example_result, site_map):
    tool = _copy(example_result, "create_booking", "create_booking_whole")
    tool["action"]["request"]["body"] = "{{booking}}"
    expanded = next(t for t in example_result["manifest"]["tools"] if t["name"] == "create_booking")
    expanded["action"]["request"]["body"] = {"firstname": "{{firstname}}"}
    assert [e.split(":")[0] for e in _same(validate_scan_result(example_result, site_map))] == ["create_booking_whole"]


def test_a_newline_after_an_input_is_fixed_text(example_result, site_map):
    _copy(example_result, "search_rooms", "search_rooms_newline", query={"checkin": "{{checkin}}\n", "checkout": "{{checkout}}"})
    assert _same(validate_scan_result(example_result, site_map)) == []


# ---- #592: one tool for each collection page (demostore run 1: 34 sort tools) ----

def _collections(example_result, site_map, handles, pages=None, sort_requests=True):
    """The collection pages the scan opened, the sort request each one sent to its own path (an HTML answer, as on
    Shopify), and a sort tool for each collection, as the model wrote them."""
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    for i, handle in enumerate(pages if pages is not None else handles):
        page = copy.deepcopy(site_map["pages"][0])
        page.update({"id": f"pc{i}", "url": f"http://localhost:3003/collections/{handle}",
                     "route_template": f"/collections/{handle}"})
        site_map["pages"].append(page)
        if sort_requests:
            site_map["requests"].append({**copy.deepcopy(r3), "id": f"rc{i}", "path_template": f"/collections/{handle}",
                                         "url": f"http://localhost:3003/collections/{handle}?section_id=grid&sort_by=price",
                                         "query": {"section_id": "grid", "sort_by": "price"}, "content_type": None,
                                         "response_sample": "<div id=grid>...</div>", "inferred_schema": None,
                                         "triggered_by": "page_load:p1"})
    for handle in handles:
        tool = _copy(example_result, "search_rooms", f"sort_collection_{handle.replace('-', '_')}",
                     path=f"/collections/{handle}", query={"section_id": "grid", "sort_by": "{{sort_by}}"})
        tool["available_on"] = [f"/collections/{handle}"]


def test_one_tool_for_each_collection_page_is_refused(example_result, site_map):
    _collections(example_result, site_map, ["garden-lamps", "routers", "laptops"])
    assert _same(validate_scan_result(example_result, site_map)) == [
        f"sort_collection_{h}: sends the same request as sort_collection_garden_lamps (GET /collections/{{id}}); keep "
        "one tool, with the part that changes as an input and the values seen in its examples" for h in ("routers", "laptops")]


def test_the_joined_tool_passes(example_result, site_map):
    """The repair the error asks for must pass: one tool with the family input, named as the family names it (collectionsid, #372)."""
    _collections(example_result, site_map, ["garden-lamps", "routers", "laptops"])
    tools = example_result["manifest"]["tools"]
    keep = next(t for t in tools if t["name"] == "sort_collection_garden_lamps")
    example_result["manifest"]["tools"] = [t for t in tools if not t["name"].startswith("sort_collection_")] + [keep]
    for name in ("sort_collection_routers", "sort_collection_laptops"):
        del example_result["evidence"][name]
    keep["action"]["request"]["path"] = "/collections/{{collectionsid}}"
    keep["input_schema"] = {"type": "object", "additionalProperties": False, "required": ["collectionsid", "sort_by"],
                            "properties": {"collectionsid": {"type": "string", "examples": ["garden-lamps", "routers"]},
                                           "sort_by": {"type": "string", "examples": ["price"]}}}
    keep["available_on"] = ["/collections/garden-lamps", "/collections/routers", "/collections/laptops"]
    example_result["evidence"]["sort_collection_garden_lamps"]["request_ids"] = ["rc0", "rc1", "rc2"]
    example_result["review_notes"].append("sort_collection_garden_lamps: section_id is pinned to grid, the product grid section")
    assert [e for e in validate_scan_result(example_result, site_map) if "sort_collection" in e] == []


def test_sibling_paths_without_their_pages_requests_stay(example_result, site_map):
    """A bare page read is no request: /collections/a and /collections/b with no recorded request to them stay two
    paths (like /account/orders and /account/wishlist); so does a path that is no page the scan opened."""
    _collections(example_result, site_map, ["a", "b"], sort_requests=False)
    _collections(example_result, site_map, ["c", "d"], pages=["c"])
    assert _same(validate_scan_result(example_result, site_map)) == []


def test_no_page_family_with_a_delete_page_or_across_hosts(example_result, site_map):
    """Round 2 review of #592: /cart/view and /cart/delete must not become /cart/{id} (a tool could then reach the
    delete page with no approval), and the same path on another host is not a member."""
    from webmcp_forge_schema.units import request_families
    _collections(example_result, site_map, ["view", "delete"])
    for page in site_map["pages"]:
        page["url"] = page["url"].replace("/collections/", "/cart/")
    for r in site_map["requests"]:
        for key in ("url", "path_template"):
            r[key] = r[key].replace("/collections/", "/cart/")
    assert not any(f.startswith("/cart/") for f, _ in request_families(site_map).values())
    site_map["requests"] = [r for r in site_map["requests"] if "/cart/" not in r["url"]]
    _collections(example_result, site_map, ["chairs", "routers"])
    other = copy.deepcopy(site_map["requests"][-1])
    other.update(id="rc-other", url="http://other.example/collections/chairs?section_id=grid&sort_by=price")
    site_map["requests"].append(other)
    families = request_families(site_map)
    assert "rc-other" not in families and families[site_map["requests"][-2]["id"]][0] == "/collections/{id}"
