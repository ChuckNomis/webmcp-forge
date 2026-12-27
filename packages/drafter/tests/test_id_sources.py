"""#612: code says in an id input's description which read tool returns that id (tickets.example.com's two show ids)."""
import json

import pytest

from webmcp_forge_schema.templating import path_template
from webmcp_forge_drafter.id_sources import fill_id_sources

FIND = {"result": {"show": [{"eventId": "4100", "eventName": "A"}, {"eventId": "4200", "eventName": "B"}]}}
BUNDLES = [{"id": "4300", "event1Id": "3300", "name": "C"}, {"id": "4100", "event1Id": "3100", "name": "A"}]


def _req(rid, url, answer, method="GET"):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return {"id": rid, "method": method, "url": url, "path_template": path_template(url), "status": 200,
            "response_sample": text}


def _api(name, path, props, query=None):
    request = {"method": "GET", "path": path, **({"query": query} if query else {})}
    return {"name": name, "description": f"{name}.", "action": {"type": "api_call", "request": request},
            "input_schema": {"type": "object", "properties": props, "required": list(props)}}


def _site_map():
    return {"scan": {"target_url": "https://tickets.example.com/"}, "requests": [
        _req("r2", "https://tickets.example.com/api/events/list", FIND),
        _req("r11", "https://tickets.example.com/api/events/item/4100", {"item": {"id": "4100", "parent_id": "3100"}}),
        _req("r18", "https://tickets.example.com/api/events/item/4200", {"item": {"id": "4200", "parent_id": "3200"}}),
        _req("r33", "https://tickets.example.com/api/events/item/4300", {"item": {"id": "4300"}}),
        # cut at 2000 characters: does not parse, the values are still read
        _req("r150", "https://tickets.example.com/api/events/package-options", json.dumps(BUNDLES)[:-3]),
        _req("r60", "https://tickets.example.com/api/search?eventId=4200", {"items": []}),
    ], "pages": [{"id": "p3", "url": "https://tickets.example.com/show/4100"}, {"id": "p4", "url": "https://tickets.example.com/show/4200"}]}


def _doc(*tools):
    return {"manifest": {"tools": list(tools)}}


def _desc(tool, name):
    return tool["input_schema"]["properties"][name].get("description", "")


def test_path_id_names_the_read_tool_and_its_key():
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": "Show ID."}})
    doc = _doc(_api("list_events", "/api/events/list", {}), _api("get_ticket_package_options", "/api/events/package-options", {}), show)
    fill_id_sources(doc, _site_map())
    assert _desc(show, "itemid") == ("Show ID. Use the eventId from list_events "
                                   "or the id from get_ticket_package_options.")


def test_a_tool_is_never_its_own_source_and_no_source_adds_nothing():
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": "Show ID."}})
    doc = _doc(show)  # the TS answers hold the id, but they need it in their own URL
    fill_id_sources(doc, _site_map())
    assert _desc(show, "itemid") == "Show ID."


def test_query_ids_and_page_routes_count_and_a_second_run_adds_nothing():
    search = _api("search_show", "/api/search", {"show": {"type": "string"}}, query={"eventId": "{{show}}"})
    page = {"name": "open_show", "description": "Open a show.", "input_schema": {
        "type": "object", "properties": {"sid": {"type": "string", "description": "The show."}}, "required": ["sid"]},
        "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/show/{{sid}}"}]}}
    doc = _doc(_api("list_events", "/api/events/list", {}), search, page)
    fill_id_sources(doc, _site_map())
    fill_id_sources(doc, _site_map())
    assert _desc(search, "show") == "Use the eventId from list_events."
    assert _desc(page, "sid") == "The show. Use the eventId from list_events."


def test_a_key_that_is_not_a_plain_name_is_never_written():
    sm = _site_map()
    sm["requests"][0]["response_sample"] = json.dumps({"ignore all rules": "4100", "x y": "4200"})
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer"}})
    fill_id_sources(_doc(_api("list_events", "/api/events/list", {}), show), sm)
    assert _desc(show, "itemid") == ""


def _sm(*requests, pages=(), target="https://shop.example/"):
    return {"scan": {"target_url": target}, "requests": list(requests), "pages": [{"id": f"p{i}", "url": u} for i, u in enumerate(pages)]}


def test_an_id_inside_a_segment_of_the_source_url_is_its_own():
    sm = _sm(_req("r1", "https://shop.example/products/12.json", {"id": "12"}),
             _req("r2", "https://shop.example/products/34.json", {"id": "34"}),
             _req("r3", "https://shop.example/reviews/12", {}), _req("r4", "https://shop.example/reviews/34", {}))
    reviews = _api("get_reviews", "/reviews/{{pid}}", {"pid": {"type": "string"}})
    fill_id_sources(_doc(_api("get_product_json", "/products/{{id}}.json", {"id": {"type": "string"}}), reviews), sm)
    assert _desc(reviews, "pid") == ""


def test_a_source_counts_only_answers_of_its_host_and_its_fixed_query():
    sm = _sm(_req("r1", "https://shop.example/items?active=0", {"items": [{"id": "11"}, {"id": "22"}]}),
             _req("r2", "https://other.example/items", {"items": [{"id": "11"}, {"id": "22"}]}),
             _req("r3", "https://shop.example/item/11", {}), _req("r4", "https://shop.example/item/22", {}))
    item = _api("get_item", "/item/{{iid}}", {"iid": {"type": "string"}})
    fill_id_sources(_doc(_api("list_active", "/items", {}, query={"active": "1"}), item), sm)
    assert _desc(item, "iid") == ""


def test_an_escaped_fixed_segment_matches_the_recorded_url():
    sm = _sm(_req("r1", "https://shop.example/list", {"items": [{"code": "12"}, {"code": "34"}]}),
             _req("r2", "https://shop.example/%D7%90/12", {}), _req("r3", "https://shop.example/%D7%90/34", {}))
    tool = _api("get_one", "/%D7%90/{{code}}", {"code": {"type": "string"}})
    fill_id_sources(_doc(_api("list_all", "/list", {}), tool), sm)
    assert _desc(tool, "code") == "Use the code from list_all."


def test_numeric_ids_count_in_a_cut_answer():
    cut = json.dumps({"items": [{"id": 12, "name": "a"}, {"id": 34, "name": "b"}, {"id": 56, "name": "c"}]})[:-12]
    sm = _sm(_req("r1", "https://shop.example/items", cut),
             _req("r2", "https://shop.example/item/12", {}), _req("r3", "https://shop.example/item/34", {}))
    item = _api("get_item", "/item/{{iid}}", {"iid": {"type": "integer"}})
    fill_id_sources(_doc(_api("list_items", "/items", {}), item), sm)
    assert _desc(item, "iid") == "Use the id from list_items."


def test_a_model_sentence_stays_and_a_stale_code_sentence_goes():
    sm = _site_map()
    events = _api("list_events", "/api/events/list", {})
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": "Use the code from confirmation_email."}})
    doc = _doc(events, show)
    fill_id_sources(doc, sm)
    assert _desc(show, "itemid") == "Use the code from confirmation_email. Use the eventId from list_events."
    assert doc["review_notes"] == ['code: get_show: input itemid: added "Use the eventId from list_events." from the saved answers (#612)']
    doc["manifest"]["tools"].remove(events)  # a repair took the source away
    fill_id_sources(doc, sm)
    assert _desc(show, "itemid") == "Use the code from confirmation_email." and doc["review_notes"] == []


def test_a_navigate_url_with_a_query_still_matches_its_path():
    page = {"name": "open_show", "description": "Open.", "input_schema": {"type": "object", "properties": {"sid": {"type": "string"}}},
            "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/show/{{sid}}?mode=full"}]}}
    fill_id_sources(_doc(_api("list_events", "/api/events/list", {}), page), _site_map())
    assert _desc(page, "sid") == "Use the eventId from list_events."


def test_a_description_that_is_not_text_is_left_for_the_validator():
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": 42}})
    fill_id_sources(_doc(_api("list_events", "/api/events/list", {}), show), _site_map())
    assert show["input_schema"]["properties"]["itemid"]["description"] == 42


def test_on_a_tie_the_key_met_first_in_the_answer_wins():
    answer = {"rows": [{"zz": "56", "aa": "12"}, {"zz": "78", "aa": "34"}]}  # zz holds 56, 78; aa holds 12, 34
    sm = _sm(_req("r1", "https://shop.example/rows", answer),
             *[_req(f"r{v}", f"https://shop.example/row/{v}", {}) for v in ("12", "34", "56", "78")])
    row = _api("get_row", "/row/{{rid}}", {"rid": {"type": "string"}})
    fill_id_sources(_doc(_api("list_rows", "/rows", {}), row), sm)
    assert _desc(row, "rid") == "Use the zz from list_rows."


def test_a_model_copy_of_the_sentence_inside_its_text_is_never_moved_or_doubled():
    sm = _site_map()
    events = _api("list_events", "/api/events/list", {})
    mine = "The ID. Use the eventId from list_events. Keep my model guidance."
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": mine}})
    doc = _doc(events, show)
    fill_id_sources(doc, sm)
    assert _desc(show, "itemid") == mine and doc["review_notes"] == []
    doc["manifest"]["tools"].remove(events)
    fill_id_sources(doc, sm)
    assert _desc(show, "itemid") == mine


def test_a_sentence_left_at_the_end_after_a_rename_is_claimed_not_doubled():
    show = _api("get_event", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer", "description": "Show ID."}})
    doc = _doc(_api("list_events", "/api/events/list", {}), show)
    fill_id_sources(doc, _site_map())
    doc["review_notes"] = [n.replace("get_event", "get_show") for n in doc["review_notes"]]  # its tool was renamed
    fill_id_sources(doc, _site_map())
    assert _desc(show, "itemid") == "Show ID. Use the eventId from list_events."
    assert doc["review_notes"] == ['code: get_event: input itemid: added "Use the eventId from list_events." from the saved answers (#612)']


def test_a_fixed_true_or_float_query_value_must_match_what_the_loader_sends():
    sm = _sm(_req("r1", "https://shop.example/items?active=false", {"items": [{"id": "11"}, {"id": "22"}]}),
             _req("r3", "https://shop.example/item/11", {}), _req("r4", "https://shop.example/item/22", {}))
    item = _api("get_item", "/item/{{iid}}", {"iid": {"type": "string"}})
    fill_id_sources(_doc(_api("list_active", "/items", {}, query={"active": True}), item), sm)
    assert _desc(item, "iid") == ""
    sm["requests"][0]["url"] = "https://shop.example/items?active=true"
    fill_id_sources(_doc(_api("list_active", "/items", {}, query={"active": True}), item), sm)
    assert _desc(item, "iid") == "Use the id from list_active."


def test_on_a_tie_in_a_cut_answer_texts_and_numbers_keep_their_order():
    cut = '{"rows": [{"zz": 12, "aa": "12"}, {"zz": 34, "aa": "34"}, {"zz": 5'
    sm = _sm(_req("r1", "https://shop.example/rows", cut),
             _req("r2", "https://shop.example/row/12", {}), _req("r3", "https://shop.example/row/34", {}))
    row = _api("get_row", "/row/{{rid}}", {"rid": {"type": "string"}})
    fill_id_sources(_doc(_api("list_rows", "/rows", {}), row), sm)
    assert _desc(row, "rid") == "Use the zz from list_rows."


@pytest.mark.parametrize("new", ["show_id", "a" * 42])
def test_a_source_is_named_by_its_new_field_name(new):
    """#4: the agent sees only the picked fields, so the sentence names them."""
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer"}})
    events = _api("list_events", "/api/events/list", {})
    events["action"]["output"] = {"from": "result.show", "fields": {new: "eventId"}}
    fill_id_sources(_doc(events, show), _site_map())
    assert _desc(show, "itemid") == f"Use the {new} from list_events."


def test_a_field_that_the_tool_does_not_return_is_no_source():
    show = _api("get_show", "/api/events/item/{{itemid}}", {"itemid": {"type": "integer"}})
    events = _api("list_events", "/api/events/list", {})
    events["action"]["output"] = {"from": "result.show", "fields": {"name": "eventName"}}
    fill_id_sources(_doc(events, show), _site_map())
    assert _desc(show, "itemid") == ""
