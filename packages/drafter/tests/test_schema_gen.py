import json

from webmcp_forge_drafter.schema_gen import base_tool, body_keys, fill_array_items, structural_errors, template_keys
from webmcp_forge_schema import EXAMPLES_DIR

BOOKING = {
    "roomid": 1, "firstname": "a", "lastname": "bbb", "email": "a@b.c", "phone": "01234567890",
    "depositpaid": False, "bookingdates": {"checkin": "x", "checkout": "y"},
}


def req(method, url, path_template, body=None, query=None, content_type=None):
    from genson import SchemaBuilder
    sb = SchemaBuilder()
    if body is not None:
        sb.add_object(body)
    schema = sb.to_schema() if body is not None else None
    if schema:
        schema.pop("$schema", None)
    return {
        "method": method, "url": url, "path_template": path_template, "query": query or {},
        "content_type": content_type, "inferred_schema": {"request": schema, "response": None},
    }


FORM = "application/x-www-form-urlencoded"


def test_base_tool_form_encoded_drops_csrf_input():
    """C3: a form-encoded POST gets encoding form; its CSRF field is not a tool input."""
    inp, tpl = base_tool(req("POST", "http://h/contact", "/contact", {"_token": "abc", "name": "x"},
                             content_type=FORM))
    assert tpl["encoding"] == "form"
    assert "_token" not in inp["properties"] and "token" not in inp["properties"]
    assert set(inp["properties"]) == {"name"}
    assert tpl["body"] == {"name": "{{name}}"}
    assert tpl["csrf_field_dropped"] == "_token"


def test_base_tool_form_encoded_with_charset_is_form():
    _, tpl = base_tool(req("POST", "http://h/x", "/x", {"q": "a"}, content_type=FORM + "; charset=UTF-8"))
    assert tpl["encoding"] == "form"
    assert "csrf_field_dropped" not in tpl


def test_base_tool_json_has_no_encoding_or_hint():
    _, tpl = base_tool(req("POST", "http://h/x", "/x", {"q": "a"}, content_type="application/json"))
    assert "encoding" not in tpl and "csrf_field_dropped" not in tpl
    _, tpl = base_tool(req("POST", "http://h/x", "/x", {"q": "a"}))  # no content_type at all
    assert "encoding" not in tpl


def test_base_tool_drops_csrf_field_from_a_json_body_too():
    inp, tpl = base_tool(req("POST", "http://h/x", "/x", {"csrfmiddlewaretoken": "abc", "title": "t"},
                             content_type="application/json"))
    assert set(inp["properties"]) == {"title"}
    assert tpl["body"] == {"title": "{{title}}"}
    assert tpl["csrf_field_dropped"] == "csrfmiddlewaretoken"
    assert "encoding" not in tpl


def test_base_tool_keeps_a_name_that_only_ends_in_token():
    inp, tpl = base_tool(req("POST", "http://h/x", "/x", {"my_token": "a"}, content_type=FORM))
    assert set(inp["properties"]) == {"my_token"}
    assert "csrf_field_dropped" not in tpl


def test_post_body_is_flattened():
    inp, tpl = base_tool(req("POST", "http://h/api/booking", "/api/booking", BOOKING))
    assert set(inp["properties"]) == {
        "roomid", "firstname", "lastname", "email", "phone", "depositpaid", "checkin", "checkout"}
    assert inp["properties"]["roomid"]["type"] == "integer"
    assert tpl["method"] == "POST" and tpl["path"] == "/api/booking"
    assert tpl["body"]["bookingdates"] == {"checkin": "{{checkin}}", "checkout": "{{checkout}}"}
    assert tpl["body"]["roomid"] == "{{roomid}}"


def test_name_clash_uses_parent_prefix():
    inp, tpl = base_tool(req("POST", "http://h/x", "/x", {"date": "a", "stay": {"date": "b"}}))
    assert set(inp["properties"]) == {"date", "stay_date"}
    assert tpl["body"]["stay"] == {"date": "{{stay_date}}"}


def test_nested_name_is_prefixed_when_it_comes_first():
    """A9: the clash is found in either order, so two body fields never share one input."""
    inp, tpl = base_tool(req("POST", "http://h/x", "/x", {"dates": {"checkin": "a"}, "checkin": "b"}))
    assert set(inp["properties"]) == {"dates_checkin", "checkin"}
    assert tpl["body"] == {"dates": {"checkin": "{{dates_checkin}}"}, "checkin": "{{checkin}}"}


def test_keys_that_snake_case_to_one_name_get_two_inputs():
    inp, tpl = base_tool(req("POST", "http://h/x", "/x", {"first_name": "a", "first-name": "b"}))
    assert set(inp["properties"]) == {"first_name", "first_name_2"}
    assert tpl["body"] == {"first_name": "{{first_name}}", "first-name": "{{first_name_2}}"}


def test_body_keys_are_dotted_leaf_paths():
    schema = req("POST", "http://h/api/booking", "/api/booking", BOOKING)["inferred_schema"]["request"]
    assert body_keys(schema) == {"roomid", "firstname", "lastname", "email", "phone", "depositpaid",
                                 "bookingdates.checkin", "bookingdates.checkout"}
    assert body_keys(None) == set()
    assert body_keys({"type": "object"}) == set()
    assert body_keys({"type": "array", "items": {"type": "object"}}) == set()


def test_template_keys_are_dotted_leaf_paths_with_their_values():
    body = {"roomid": "{{roomid}}", "depositpaid": False, "bookingdates": {"checkin": "{{checkin}}"},
            "extra": {}}
    assert template_keys(body) == {"roomid": "{{roomid}}", "depositpaid": False,
                                   "bookingdates.checkin": "{{checkin}}", "extra": {}}
    assert template_keys("{{payload}}") == {"": "{{payload}}"}


def test_path_param_named_from_previous_segment():
    inp, tpl = base_tool(req("GET", "http://h/api/room/1", "/api/room/{id}"))
    assert tpl["path"] == "/api/room/{{room_id}}"
    assert inp["properties"]["room_id"]["type"] == "integer"
    assert inp["required"] == ["room_id"]
    inp2, tpl2 = base_tool(req("GET", "http://h/api/report/room/1", "/api/report/room/{id}"))
    assert tpl2["path"] == "/api/report/room/{{room_id}}"


def test_slug_segment_is_one_string_param():
    inp, tpl = base_tool(req("GET", "http://h/p/1-1-desk-lamp.html", "/p/{id}-{slug}.html"))
    assert tpl["path"] == "/p/{{p_slug}}"
    assert inp["properties"]["p_slug"] == {"type": "string"}
    assert inp["required"] == ["p_slug"]


def test_id_with_an_ending_keeps_the_ending_in_the_path():
    # #160: /products/<handle>.js is Shopify's JSON; without the ending the tool fetched the HTML page
    inp, tpl = base_tool(req("GET", "http://h/products/1234567890123.js", "/products/{id}.js"))
    assert tpl["path"] == "/products/{{product_id}}.js"
    assert inp["properties"]["product_id"]["type"] == "integer"
    assert inp["required"] == ["product_id"]
    inp2, tpl2 = base_tool(req("GET", "http://h/api/abc12345xyz.json", "/api/{id}.json"))
    assert tpl2["path"] == "/api/{{api_id}}.json"
    assert inp2["properties"]["api_id"]["type"] == "string"


def test_non_numeric_path_param_is_string():
    inp, _ = base_tool(req("GET", "http://h/u/abc-def", "/u/{id}"))
    assert inp["properties"]["u_id"]["type"] == "string"


def test_query_keys_become_string_properties():
    inp, tpl = base_tool(req("GET", "http://h/api/room?checkin=a&checkout=b", "/api/room",
                             query={"checkin": ["a"], "checkout": ["b"]}))
    assert tpl["query"] == {"checkin": "{{checkin}}", "checkout": "{{checkout}}"}
    assert inp["properties"]["checkin"] == {"type": "string"}
    assert "body" not in tpl


def test_structural_errors():
    base, _ = base_tool(req("POST", "http://h/api/booking", "/api/booking", BOOKING))
    final = json.loads(json.dumps(base))
    final["properties"]["checkin"]["format"] = "date"
    del final["properties"]["depositpaid"]
    assert structural_errors(base, final) == []
    final["properties"]["roomid"]["type"] = "string"
    assert "roomid: type changed integer -> string" in structural_errors(base, final)
    final["properties"]["foo"] = {"type": "string"}
    assert "foo: not in recorded request" in structural_errors(base, final)


def test_example_create_booking_matches_base():
    ex = json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8"))
    tool = next(t for t in ex["manifest"]["tools"] if t["name"] == "create_booking")
    base, _ = base_tool(req("POST", "http://h/api/booking", "/api/booking", BOOKING))
    assert structural_errors(base, tool["input_schema"]) == []


def test_query_key_clash_gets_a_prefix():
    """A path input, a query key and body leaves with one name never share one input."""
    inp, tpl = base_tool(req("POST", "http://h/api/room/1?room_id=2", "/api/room/{id}",
                             {"room_id": 4, "stay": {"room_id": 5}}, query={"room_id": ["2"]}))
    assert set(inp["properties"]) == {"room_id", "query_room_id", "body_room_id", "stay_room_id"}
    assert inp["properties"]["room_id"]["type"] == "integer"
    assert inp["properties"]["query_room_id"] == {"type": "string"}
    assert tpl["path"] == "/api/room/{{room_id}}"
    assert tpl["query"] == {"room_id": "{{query_room_id}}"}
    assert tpl["body"] == {"room_id": "{{body_room_id}}", "stay": {"room_id": "{{stay_room_id}}"}}


def test_query_keys_that_snake_case_to_one_name_get_two_inputs():
    inp, tpl = base_tool(req("GET", "http://h/x?first_name=a&first-name=b", "/x",
                             query={"first_name": ["a"], "first-name": ["b"]}))
    assert tpl["query"] == {"first_name": "{{first_name}}", "first-name": "{{query_first_name}}"}
    assert set(inp["properties"]) == {"first_name", "query_first_name"}


def _request(body, rid="r1"):
    return {"id": rid, "method": "POST", "url": "http://x/api/cart/items", "path_template": "/api/cart/items",
            "query": {}, "content_type": "application/json",
            "inferred_schema": {"request": body, "response": None}}


def test_array_keeps_the_type_of_its_items_in_the_base_schema():
    body = {"type": "object", "properties": {"toppings": {"type": "array", "items": {"type": "string"}}}}
    schema, template = base_tool(_request(body))
    assert schema["properties"]["toppings"] == {"type": "array", "items": {"type": "string"}}
    assert template["body"]["toppings"] == "{{toppings}}"


def test_an_empty_array_takes_its_items_from_another_request_to_the_same_endpoint():
    empty = {"type": "object", "properties": {"toppings": {"type": "array"}}}
    filled = {"type": "object", "properties": {"toppings": {"type": "array", "items": {"type": "string"}}}}
    other = {"id": "r3", "method": "GET", "url": "http://x/api/cart", "path_template": "/api/cart",
             "query": {}, "content_type": None, "inferred_schema": {"request": json.loads(json.dumps(empty)), "response": None}}
    site_map = {"requests": [_request(json.loads(json.dumps(empty)), "r1"), other, _request(filled, "r2")]}
    fill_array_items(site_map)
    assert site_map["requests"][0]["inferred_schema"]["request"]["properties"]["toppings"]["items"] == {"type": "string"}
    assert "items" not in other["inferred_schema"]["request"]["properties"]["toppings"]  # other endpoint
    schema, _ = base_tool(site_map["requests"][0])
    assert schema["properties"]["toppings"]["items"] == {"type": "string"}
