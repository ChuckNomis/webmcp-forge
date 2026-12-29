"""#3: an id input has a name a person understands, and no tool only says that the site is up."""
import json

import pytest

from webmcp_forge_drafter.schema_gen import base_tool
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_drafter.validate.api import id_name_errors, input_errors, input_name_errors, site_status_errors
from webmcp_forge_drafter.validate.output import left_out_list_errors


@pytest.mark.parametrize("key", ["kxid", "kx_id", "kxId", "kx_id2"])
def test_a_code_as_an_id_name_is_refused(key):
    [error] = id_name_errors("get_show", {"path": f"/api/v2/shows/KX/{{{{{key}}}}}"})
    assert error.startswith("get_show: ") and key in error and "show_id" in error


@pytest.mark.parametrize("key", ["id", "show_id", "show_history_id", "roomid", "uuid", "guid", "bid", "grid", "tv_id", "pdf_id", "slug", "sku"])
def test_a_clear_name_is_kept(key):
    assert id_name_errors("get_show", {"path": f"/api/v2/shows/{{{{{key}}}}}"}) == []


@pytest.mark.parametrize("template, name", [
    ("/api/v2/shows/show-history/{id}", "show_history_id"), ("/api/v2/shows/{id}", "show_id"), ("/api/room/{id}", "room_id"),
    ("/api/categories/{id}", "category_id"), ("/api/status/{id}", "status_id"), ("/{id}", "id")])
def test_code_offers_a_clear_id_name(template, name):
    schema, request = base_tool({"method": "GET", "path_template": template, "url": "https://x.example.com" + template.replace("{id}", "12")})
    assert schema["properties"] == {name: {"type": "integer"}}
    assert request["path"] == template.replace("{id}", "{{" + name + "}}")


def _get_room(result):
    return next(t for t in result["manifest"]["tools"] if "{{roomid}}" in json.dumps(t["action"]))


def test_a_path_input_can_get_a_clearer_name(example_result, site_map):
    before = validate_scan_result(example_result, site_map)
    tool = _get_room(example_result)
    renamed = json.loads(json.dumps(tool).replace("roomid", "guest_room_id"))
    tool.clear()
    tool.update(renamed)
    assert validate_scan_result(example_result, site_map) == before


def test_a_renamed_path_input_keeps_its_type(example_result, site_map):
    tool = _get_room(example_result)
    renamed = json.loads(json.dumps(tool).replace("roomid", "guest_room_id"))
    renamed["input_schema"]["properties"]["guest_room_id"]["type"] = "boolean"
    tool.clear()
    tool.update(renamed)
    assert any("type changed" in e for e in validate_scan_result(example_result, site_map))


INTEGER, STRING = {"type": "integer"}, {"type": "string"}


def test_one_input_at_two_places_of_a_path_keeps_both_types():
    base = {"properties": {"room_id": INTEGER, "person_slug": STRING}}
    request = {"path": "/rooms/{{value}}/people/{{value}}"}
    [error] = input_errors(base, {"properties": {"value": STRING}}, request, "/rooms/{{room_id}}/people/{{person_slug}}")
    assert error == "value: type changed integer -> string"


def test_a_path_input_that_is_a_query_key_too_keeps_the_type_of_the_query():
    base = {"properties": {"room_id": INTEGER, "query_room_id": STRING}}
    request = {"path": "/rooms/{{query_room_id}}", "query": {"room_id": "{{query_room_id}}"}}
    [error] = input_errors(base, {"properties": {"query_room_id": INTEGER}}, request, "/rooms/{{room_id}}")
    assert error == "query_room_id: type changed string -> integer"


@pytest.mark.parametrize("part, key", [("body", "room_id"), ("query", "room_id")])
def test_a_recorded_key_keeps_its_name_when_the_path_does_not_use_it(part, key):
    base = {"properties": {"room_id": INTEGER, f"{part}_room_id": STRING}}
    request = {"path": "/api/rooms/{{id}}", part: {key: "{{room_id}}"}}
    good = {"properties": {"id": INTEGER, "room_id": STRING}}
    assert input_errors(base, good, request, "/api/rooms/{{room_id}}") == []
    [error] = input_errors(base, {"properties": {"id": INTEGER, "room_id": INTEGER}}, request, "/api/rooms/{{room_id}}")
    assert error == "room_id: type changed string -> integer"


@pytest.mark.parametrize("path", ["/api/status/check", "/status", "/api/v1/health", "/api/site-status", "/api/maintenance"])
def test_a_site_status_tool_is_refused(path):
    [error] = site_status_errors("get_site_status", {"method": "GET", "path": path}, {})
    assert error.startswith("get_site_status: ") and "skipped" in error


@pytest.mark.parametrize("path, props", [
    ("/api/orders/status", {}), ("/api/status/{{order_id}}", {"order_id": {}}), ("/api/shows", {}), ("/api/check", {})])
def test_a_useful_read_is_kept(path, props):
    assert site_status_errors("read", {"method": "GET", "path": path}, props) == []


def test_the_validator_refuses_the_tool_and_accepts_the_skip(example_result, site_map):
    path = "/api/status/check"
    read = next(r for r in site_map["requests"] if r["method"] == "GET" and r["status"] == 200)
    site_map["requests"].append({**json.loads(json.dumps(read)), "id": "r9901", "path_template": path, "query": {},
                                 "url": site_map["scan"]["target_url"].rstrip("/") + path, "response_sample": '{"on": true}'})
    clean = validate_scan_result(example_result, site_map)
    tool = next(t for t in example_result["manifest"]["tools"] if t["action"]["type"] == "api_call")
    skipped = json.loads(json.dumps(example_result))
    skipped["skipped"].append({"target": f"GET {path}", "reason": "it only says that the site is up"})
    tool["action"]["request"] = {"method": "GET", "path": path}
    tool["input_schema"] = {"type": "object", "properties": {}}

    assert any("site is up" in e and e.startswith(tool["name"]) for e in validate_scan_result(example_result, site_map))
    assert not [e for e in validate_scan_result(skipped, site_map) if path in e], clean


@pytest.mark.parametrize("key", ["lcbnPhone", "cat", "val", "spam", "s", "extensionMulti[]", "shw_name"])
def test_a_code_as_an_input_name_is_refused(key):
    [error] = input_name_errors("ask", {key: {}})
    assert error.startswith(f"ask: the input {key} ") and "rename" in error


@pytest.mark.parametrize("key", ["phone", "category", "checkIn", "qty", "zip", "sms", "x2", "keywords", "from", "pdf_id"])
def test_a_clear_input_name_is_kept(key):
    assert input_name_errors("ask", {key: {}}) == []


@pytest.mark.parametrize("part", ["query", "body"])
def test_a_recorded_key_can_get_a_clearer_input_name(part):
    base = {"properties": {"cat": {"type": "string"}, "q": {"type": "string"}}}
    code = {part: {"cat": "{{cat}}", "q": "{{q}}"}}
    mine = {"path": "/api/list", part: {"cat": "{{category}}", "q": "{{q}}"}}
    props = {"category": {"type": "string"}, "q": {"type": "string"}}
    assert input_errors(base, {"properties": props}, mine, "/api/list", code) == []
    assert input_errors(base, {"properties": props | {"more": {}}}, mine, "/api/list", code) == ["more: not in recorded request"]
    assert "type changed" in input_errors(base, {"properties": props | {"category": {"type": "integer"}}}, mine, "/api/list", code)[0]
    swapped = {"path": "/api/list", part: {"cat": "{{q}}", "q": "{{category}}"}}
    assert input_errors(base, {"properties": props}, swapped, "/api/list", code) == ["category: not in recorded request"]


TWO_LISTS = {"type": "object", "properties": {"data": {"type": "object", "properties": {
    "items": {"type": "array", "items": {"type": "object", "properties": {"id": {}, "price": {}}}},
    "rows": {"type": "array", "items": {"type": "object", "properties": {"label": {}, "values": {}}}},
    "tags": {"type": "array", "items": {"type": "string"}}}}}}


def test_a_renamed_input_is_compared_at_each_of_its_places():
    base = {"properties": {"room_id": {"type": "integer"}, "cat": {"type": "string"}, "n": {"type": "integer"}}}
    code = {"query": {"cat": "{{cat}}", "n": "{{n}}"}}
    one = {"properties": {"x_ref": {"type": "string"}}}
    path = {"path": "/api/room/{{x_ref}}", "query": {"cat": "{{x_ref}}"}}
    assert input_errors(base, one, path, "/api/room/{{room_id}}", code) == ["x_ref: type changed integer -> string"]
    twice = {"path": "/api/room", "query": {"cat": "{{x_ref}}", "n": "{{x_ref}}"}}
    assert input_errors(base, one, twice, "/api/room", code) == ["x_ref: type changed integer -> string"]


def test_a_second_list_with_one_field_counts_too():
    shape = {"type": "object", "properties": {key: {"type": "array", "items": {"type": "object", "properties": {"name": {}}}}
                                              for key in ("items", "rows")}}
    assert left_out_list_errors("compare", {"output": {"from": "items", "fields": {"n": "name"}}}, [shape], [])


def test_a_second_list_of_the_answer_is_not_lost():
    """#4: a comparison gave names and prices in one list and the specifications in another; the tool gave the first only."""
    action = {"output": {"from": "data.items", "fields": {"id": "id"}}}
    [error] = left_out_list_errors("compare", action, [TWO_LISTS], [])
    assert "the list rows" in error and "at data" in error
    assert left_out_list_errors("compare", action, [TWO_LISTS], ["compare: rows is the filter menu"]) == []
    both = {"output": {"from": "data", "fields": {"items": "items", "rows": "rows"}}}
    assert left_out_list_errors("compare", both, [TWO_LISTS], []) == []
