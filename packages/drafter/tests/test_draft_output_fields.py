"""#4: code reads the saved shape and the saved sample of an answer through a tool's `output`."""
import json
import re

import pytest

from webmcp_forge_schema import EXAMPLES_DIR
from webmcp_forge_drafter.output_fields import kept_sample, picked_shape, shape_at
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_drafter.validate.output import SECRET_KEY_ENDS, SECRET_KEYS, output_errors

ITEM = {"type": "object", "properties": {
    "id": {"type": "integer"}, "title": {"type": "string"},
    "venue": {"type": "object", "properties": {"id": {"type": "integer"}}}}}
SHAPE = {"type": "object", "properties": {"data": {"type": "object", "properties": {
    "shows": {"type": "array", "items": ITEM}}}}}
OUTPUT = {"from": "data.shows", "fields": {"show_id": "id"}}
ACTION = {"type": "api_call", "output": OUTPUT}


def test_shape_at_follows_a_path():
    assert shape_at(SHAPE, "data.shows.0.venue.id") == {"type": "integer"}
    assert shape_at(SHAPE, "data.shows.id") is None      # a list needs an index
    assert shape_at(SHAPE, "data.gone") is None


def test_shape_at_reads_each_alternative():
    either = {"anyOf": [{"type": "null"}, {"type": "object", "properties": {"id": {"type": "string"}}}]}
    assert shape_at(either, "id") == {"type": "string"}


def test_picked_shape_has_the_new_names():
    assert picked_shape(SHAPE, OUTPUT) == {"type": "array", "items": {
        "type": "object", "properties": {"show_id": {"type": "integer"}}}}
    assert picked_shape(ITEM, {"fields": {"venue_id": "venue.id", "gone": "gone"}}) == {
        "type": "object", "properties": {"venue_id": {"type": "integer"}}}


def test_picked_shape_reads_a_list_that_can_be_null():
    shape = {"type": "object", "properties": {"shows": {"anyOf": [{"type": "null"}, {"type": "array", "items": ITEM}]}}}
    assert picked_shape(shape, {"from": "shows", "fields": {"show_id": "id"}})["type"] == "array"


@pytest.mark.parametrize("source", ["data.gone", "data.shows.0.title"])
def test_picked_shape_needs_a_list_of_objects_or_an_object(source):
    assert picked_shape(SHAPE, {"from": source, "fields": {"x": "id"}}) is None


FULL = '{"data": {"shows": [{"id": 4100, "venue": {"id": 77}}, {"id": 4200, "venue": {"id": 88}}]}}'


@pytest.mark.parametrize("sample", [FULL, FULL[:-3], FULL[:-12]])
def test_a_cut_sample_keeps_only_the_picked_place(sample):
    """The same key at two places: venue.id is not the show_id."""
    assert json.loads(kept_sample(sample, ACTION)) == [{"show_id": 4100}, {"show_id": 4200}]


def test_a_half_value_of_a_cut_sample_is_not_kept():
    assert json.loads(kept_sample('{"data": {"shows": [{"id": 4100}, {"id": 42', ACTION)) == [{"show_id": 4100}, {}]
    text = '{"data": {"shows": [{"id": "a, ]} \\" b"}, {"id": "cut he'
    assert json.loads(kept_sample(text, ACTION)) == [{"show_id": 'a, ]} " b'}, {}]


def test_a_sample_that_can_not_be_read():
    assert kept_sample("not json", ACTION) == "" and kept_sample("", ACTION) == ""
    assert kept_sample('{"other": 1}', ACTION) == ""
    assert kept_sample("not json", {"type": "api_call"}) == "not json"     # no output: as saved


# ---- the validator's rules ----


def _errors(fields, source="data.shows", shapes=(SHAPE,), is_read=True):
    output = {"fields": fields, **({"from": source} if source else {})}
    return output_errors("X", {"type": "api_call", "output": output}, list(shapes), is_read)


def test_good_output_has_no_error():
    assert _errors({"show_id": "id", "venue_id": "venue.id"}) == []
    assert output_errors("X", {"type": "api_call"}, [], False) == []        # no output, nothing to check


def test_only_a_read_tool_has_output():
    [error] = _errors({"show_id": "id"}, is_read=False)
    assert error.startswith("X: only a read tool can have output")


def test_output_needs_a_saved_answer():
    [error] = _errors({"show_id": "id"}, shapes=())
    assert error.startswith("X: output needs a saved JSON answer")


@pytest.mark.parametrize("source", ["data.gone", "data.shows.0.title"])
def test_from_must_be_a_list_or_an_object_of_the_saved_answer(source):
    [error] = _errors({"show_id": "id"}, source)
    assert error.startswith(f"X: output.from {source} is not a list or an object in the saved answer")


def test_the_answer_itself_must_be_a_list_or_an_object_without_from():
    [error] = _errors({"show_id": "id"}, None, shapes=({"type": "string"},))
    assert error.startswith("X: the saved answer itself is not a list or an object")


def test_a_field_must_be_in_the_saved_answer():
    [error] = _errors({"show_id": "id", "price": "cost"})
    assert error.startswith("X: output field price (cost) is not in the saved answer") and "40 keys" not in error


@pytest.mark.parametrize("item, path", [
    ({"type": "object", "properties": {"id": {}}, "more_properties": 3}, "cost"),
    ({"type": "object", "properties": {"id": {}, "deep": {"type": "object", "summarized": True}}}, "deep.cost")])
def test_the_error_says_when_the_saved_shape_was_shortened(item, path):
    [error] = _errors({"price": path}, "shows", shapes=({"type": "object", "properties": {
        "shows": {"type": "array", "items": item}}},))
    assert "the saved shape keeps 40 keys and 6 levels" in error


def test_a_path_does_not_go_through_a_list():
    item = {"type": "object", "properties": {"dates": {"type": "array", "items": {
        "type": "object", "properties": {"day": {"type": "string"}}}}}}
    [error] = _errors({"d": "dates.day"}, None, shapes=(item,))
    assert error.startswith("X: output field d (dates.day) goes through a list")
    assert _errors({"d": "dates.0.day", "dates": "dates"}, None, shapes=(item,)) == []


def test_a_field_of_one_of_two_shapes_is_enough():
    other = {"type": "object", "properties": {"error": {"type": "string"}}}
    assert _errors({"show_id": "id"}, shapes=(other, SHAPE)) == []


@pytest.mark.parametrize("key", ["api_key", "password", "sessionid", "set-cookie", "jwt", "access_token"])
def test_a_secret_is_never_a_field(key):
    item = {"type": "object", "properties": {key: {"type": "string"}, "id": {}}}
    [error] = _errors({"code": key}, None, shapes=(item,))
    assert error == f"X: output field code ({key}) looks like a secret: leave it out"
    if re.fullmatch("[a-z_]+", key):       # the loader would hide a value under such a new name
        assert _errors({key: "id"}, None, shapes=(item,)) == [f"X: output field {key} (id) looks like a secret: leave it out"]


def test_a_page_token_and_a_list_of_sessions_are_no_secret():
    item = {"type": "object", "properties": {"next_token": {}, "sessions": {}, "session": {}}}
    assert _errors({"next_token": "next_token", "sessions": "sessions", "session": "session"}, None, shapes=(item,)) == []


def test_the_secret_keys_are_the_loaders():
    loader = (EXAMPLES_DIR.parents[2] / "loader" / "src" / "05-secrets.js").read_text("utf-8")
    keys = re.search(r"const SECRET_KEYS = new Set\(\[(.*?)\]\)", loader, re.S)[1]
    ends = re.search(r"const SECRET_KEY_ENDS = \[(.*?)\]", loader, re.S)[1]
    assert set(re.findall(r'"(\w+)"', keys)) == SECRET_KEYS and set(re.findall(r'"(\w+)"', ends)) == set(SECRET_KEY_ENDS)


def test_the_validator_checks_the_output_of_a_draft(example_result, site_map):
    tools = {t["name"]: t for t in example_result["manifest"]["tools"]}
    room = next(r for r in site_map["requests"] if r["path_template"] == "/api/room/{id}")
    room["inferred_schema"]["response"] = {"type": "object", "properties": {"roomPrice": {"type": "integer"}}}
    tools["get_room"]["action"]["output"] = {"fields": {"price": "no_such_field"}}
    tools["create_booking"]["action"]["output"] = {"fields": {"booking_id": "bookingid"}}
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("get_room: output field price (no_such_field)") for e in errors)
    assert any(e.startswith("create_booking: only a read tool can have output") for e in errors)
    tools["get_room"]["action"]["output"] = {"fields": {"price": "roomPrice"}}
    del tools["create_booking"]["action"]["output"]
    assert validate_scan_result(example_result, site_map) == []


def test_a_post_that_the_owner_lists_as_a_read_may_have_output(example_result, site_map):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "create_booking")
    tool["action"]["output"] = {"fields": {"booking_id": "bookingid"}}
    site_map["scan"]["read_posts"] = [tool["action"]["request"]["path"]]
    assert not [e for e in validate_scan_result(example_result, site_map) if "only a read tool" in e]


# ---- Codex review ----


@pytest.mark.parametrize("output", [{"fields": {"name": "pass\u200bword"}}, {"from": "pass\u200bword", "fields": {"name": "x"}}])
def test_a_secret_key_with_a_hidden_character_is_refused(output):
    shape = {"type": "object", "properties": {"pass\u200bword": {"type": "object", "properties": {"x": {}}}}}
    [error] = output_errors("X", {"type": "api_call", "output": output}, [shape], True)
    assert "looks like a secret" in error


@pytest.mark.parametrize("index", ["00", "\u0660"])
def test_an_index_is_written_as_javascript_reads_it(index):
    assert shape_at({"type": "array", "items": ITEM}, f"{index}.id") is None
    assert json.loads(kept_sample('[{"id": 3}]', {"output": {"fields": {"x": f"{index}.id"}}})) == [{}]
    assert kept_sample('{"xs": [{"id": 3}]}', {"output": {"fields": {"x": f"xs.{index}.id"}}}) == "{}"
    assert shape_at({"type": "object", "properties": {index: {"type": "string"}}}, index) == {"type": "string"}


def test_an_item_that_is_not_an_object_gives_nothing_as_in_the_loader():
    action = {"output": {"fields": {"show_id": "0"}}}
    assert json.loads(kept_sample('[[4100], [4200], {"0": 11}]', action)) == [{}, {}, {"show_id": 11}]


def test_a_path_through_null_is_null_as_in_the_loader():
    assert json.loads(kept_sample('{"a": null}', {"output": {"fields": {"x": "a.b"}}})) == {"x": None}


def test_a_list_and_an_object_at_from_are_both_read():
    one = {"type": "object", "properties": {"id": {"type": "integer"}}}
    many = {"type": "array", "items": {"type": "object", "properties": {"code": {"type": "string"}}}}
    shape = {"type": "object", "properties": {"payload": {"anyOf": [one, many]}}}
    output = {"from": "payload", "fields": {"show_id": "id", "code": "code"}}
    assert picked_shape(shape, output) == {"anyOf": [
        {"type": "object", "properties": {"show_id": {"type": "integer"}}},
        {"type": "array", "items": {"type": "object", "properties": {"code": {"type": "string"}}}}]}
    assert output_errors("X", {"type": "api_call", "output": output}, [shape], True) == []


# ---- #6: a list with page numbers, and a new name that says html ----

PAGED = {"type": "object", "properties": {"items": {"type": "array", "items": ITEM}, "page": {}, "total": {},
                                          "hasMore": {}, "nextCursor": {}, "city": {"type": "string"},
                                          "tags": {"type": "array", "items": {"type": "string"}}}}


@pytest.mark.parametrize("extra", [{}, {"page": "page", "total": "total", "has_more": "hasMore"}])
def test_a_whole_list_with_only_page_numbers_is_refused(extra):
    [error] = _errors({"shows": "items", **extra}, None, shapes=(PAGED,))
    assert error.startswith('X: output field shows (items) is a whole list') and '"from": "items"' in error


def test_the_message_names_the_full_path_of_the_list():
    [error] = _errors({"shows": "shows"}, "data")
    assert '"from": "data.shows"' in error


@pytest.mark.parametrize("fields", [
    {"shows": "items", "city": "city"},                # another fact of the answer: `from` would lose it
    {"shows": "items", "next_cursor": "nextCursor"},   # the next call needs it
    {"tags": "tags"}, {"first_id": "items.0.id"}])
def test_a_list_that_from_can_not_replace_is_good(fields):
    assert _errors(fields, None, shapes=(PAGED,)) == []


def test_a_new_name_never_says_html():
    [error] = _errors({"title_html": "title"})
    assert error == "X: output field title_html (title): the tool returns plain text, so leave html out of the new name"


def test_a_page_object_with_a_cursor_keeps_the_whole_list():
    shape = {"type": "object", "properties": {"items": {"type": "array", "items": ITEM}, "page": {
        "type": "object", "properties": {"nextCursor": {"type": "string"}}}}}
    assert _errors({"shows": "items", "paging": "page"}, None, shapes=(shape,)) == []


def test_a_list_inside_each_item_of_a_list_is_good():
    """`from` can not name it, so the message would ask for something impossible."""
    group = {"type": "object", "properties": {"items": {"type": "array", "items": ITEM}}}
    shape = {"type": "object", "properties": {"groups": {"type": "array", "items": group}}}
    assert _errors({"shows": "items"}, "groups", shapes=(shape,)) == []
