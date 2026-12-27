"""#484: a POST the permission file lists in `read_posts` is a plain read for the replay's check. No browser."""
import itertools
import json

from webmcp_forge_schema.templating import path_template
from webmcp_forge_explorer.replay import plain_read, scan_inputs

_IDS = itertools.count()

SITE = "https://www.example.test"
LISTED = ("/api/EventBoard/he/search",)


def post_tool(path="https://api2.example.test/api/EventBoard/he/search", body=None, **extra):
    return {"name": "search_events", "description": "d", "annotations": {}, "consequential": False,
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}, "page": {"type": "integer"}},
                             "required": ["city"]},
            "action": {"type": "api_call", "request": {"method": "POST", "path": path,
                                                        "body": body if body is not None else {"city": "{{city}}", "page": "{{page}}", "kind": "event"}}},
            **extra}


def recorded(body, url="https://api2.example.test/api/EventBoard/he/search", status=200, **extra):
    return {"id": f"r{next(_IDS)}", "method": "POST", "url": url, "path_template": path_template(url), "status": status, "request_body_sample": body if isinstance(body, str) or body is None else json.dumps(body), **extra}


def test_a_listed_post_is_a_plain_read_and_nothing_else_is():
    assert plain_read(post_tool(), LISTED, SITE)
    assert not plain_read(post_tool(), (), SITE)                                     # no list: not a read
    assert not plain_read(post_tool(path="/api/other"), LISTED, SITE)
    assert not plain_read(post_tool(consequential=True), LISTED, SITE)
    other_site = post_tool(path="https://evil.example.org/api/EventBoard/he/search")
    assert not plain_read(other_site, LISTED, SITE)                                   # not a host of the site
    get = post_tool()
    get["action"]["request"] = {"method": "GET", "path": "/api/x"}
    assert plain_read(get, (), SITE)                                                  # a plain GET as before


def test_the_inputs_come_from_the_json_bodies_the_scan_sent():
    site_map = {"requests": [
        recorded({"city": "haifa", "page": 1, "kind": "event"}),
        recorded({"city": "eilat", "page": 2, "kind": "event"}),
        recorded({"city": "haifa", "page": 1, "kind": "event"}),               # the same set once
        recorded({"city": "acre", "page": 1, "kind": "news"}),                 # another fixed value: another call
        recorded({"city": "<typed>", "page": 1, "kind": "event"}),             # a redacted value is no input
        recorded({"city": "tiberias", "page": 1, "kind": "event"}, status=0),  # did not come back
        recorded("city=haifa"),                                                # not JSON
        recorded({"city": "jaffa", "page": 1, "kind": "event"}, url="https://api2.example.test/api/other"),
    ]}

    assert scan_inputs(post_tool(), site_map, SITE) == [{"city": "haifa", "page": 1}, {"city": "eilat", "page": 2}]


def test_a_hebrew_path_matches_its_listed_entry_as_the_browser_sends_it():
    listed = ("/api/אירועים/search",)
    assert plain_read(post_tool(path="https://api2.example.test/api/אירועים/search"), listed, SITE)


def test_a_post_without_a_body_takes_its_inputs_from_the_query():
    tool = post_tool(path="/api/search", body=None)
    del tool["action"]["request"]["body"]
    tool["action"]["request"]["query"] = {"city": "{{city}}"}
    site_map = {"requests": [recorded(None, url=SITE + "/api/search?city=haifa"), recorded("", url=SITE + "/api/search?city=eilat")]}

    assert scan_inputs(tool, site_map, SITE) == [{"city": "haifa"}, {"city": "eilat"}]


def test_one_input_in_the_query_and_the_body_is_one_value():
    tool = post_tool(path="/api/search", body={"city": "{{city}}", "page": "{{page}}"})
    tool["action"]["request"]["query"] = {"page": "{{page}}"}
    site_map = {"requests": [recorded({"city": "haifa", "page": 2}, url=SITE + "/api/search?page=2"),
                             recorded({"city": "eilat", "page": 3}, url=SITE + "/api/search?page=1")]}   # two values: not read back

    assert scan_inputs(tool, site_map, SITE) == [{"city": "haifa", "page": 2}]


def test_a_path_with_a_pipe_is_spelled_as_the_list_is():
    assert plain_read(post_tool(path="/api/a|b/search"), ("/api/a|b/search",), SITE)


def test_a_tool_with_no_body_takes_no_input_from_a_recorded_call_that_had_one():
    tool = post_tool(path="/api/search")
    del tool["action"]["request"]["body"]
    tool["action"]["request"]["query"] = {"city": "{{city}}"}
    site_map = {"requests": [recorded("q=parks", url=SITE + "/api/search?city=haifa"), recorded(None, url=SITE + "/api/search?city=eilat")]}

    assert scan_inputs(tool, site_map, SITE) == [{"city": "eilat"}]


def test_a_body_entry_does_not_make_a_tool_a_plain_read():
    # #712: a JSON body never matches a body entry (#749 reads only a form body)
    entry = ({"path": "/api/EventBoard/he/search", "body": {"kind": "event"}},)
    assert not plain_read(post_tool(), entry, SITE)


AJAX = ({"path": "/wp-admin/admin-ajax.php", "body": {"action": "shop_compare"}},)


def form_tool(body, **request):
    tool = post_tool(path="/wp-admin/admin-ajax.php", body=body)
    tool["action"]["request"].update(encoding="form", **request)
    return tool


def test_a_form_tool_whose_body_fixes_the_named_field_is_a_plain_read():
    """#749: the check builds the tool's form body, so a body entry (#712) makes it a plain read."""
    assert plain_read(form_tool({"action": "shop_compare", "city": "{{city}}"}), AJAX, SITE)
    assert not plain_read(form_tool({"action": "add_item_to_cart", "city": "{{city}}"}), AJAX, SITE)


def test_a_form_tool_where_an_input_can_fill_the_named_field_is_not_a_plain_read():
    for body, request in (({"action": "{{city}}"}, {}),                                       # the input is the value
                          ({"action": "shop_{{city}}"}, {}),                                    # part of the value
                          ({"action": "shop_compare", "ACTION": "{{city}}"}, {}),               # a name a server may read as it
                          ({"action": "shop_compare"}, {"query": {"action": "{{city}}"}}),      # the query holds it too
                          ({"action": "shop_compare"}, {"csrf": {"source": "cookie", "name": "t", "send_as": "field", "key": "action"}}),
                          ({"action": ["shop_compare"]}, {})):                                  # not flat
        assert not plain_read(form_tool(body, **request), AJAX, SITE), (body, request)
    json_tool = form_tool({"action": "shop_compare"})
    json_tool["action"]["request"]["encoding"] = "json"
    assert not plain_read(json_tool, AJAX, SITE)                                              # a JSON body never matches


def test_the_inputs_of_a_form_tool_come_from_the_form_bodies_the_scan_sent():
    url = SITE + "/wp-admin/admin-ajax.php"
    site_map = {"requests": [recorded("action=shop_compare&city=haifa&page=1", url=url),
                             recorded("action=shop_compare&city=eilat&page=2", url=url),
                             recorded("action=add_item_to_cart&city=acre&page=1", url=url),           # another call
                             recorded("action=shop_compare&city=" + "x" * 2000, url=url)]}             # cut by the scanner

    tool = form_tool({"action": "shop_compare", "city": "{{city}}", "page": "{{page}}"})
    assert scan_inputs(tool, site_map, SITE) == [{"city": "haifa", "page": 1}, {"city": "eilat", "page": 2}]


def test_an_input_never_matches_even_when_two_entries_allow_short_values():
    """#749 review: a field an input fills is no read, whatever values the entries allow."""
    entries = ({"path": "/wp-admin/admin-ajax.php", "body": {"action": "0"}},
               {"path": "/wp-admin/admin-ajax.php", "body": {"action": "1"}})
    assert not plain_read(form_tool({"action": "{{city}}"}), entries, SITE)
    assert plain_read(form_tool({"action": "1", "city": "{{city}}"}), entries, SITE)


def test_a_null_is_left_out_as_the_loader_does_and_an_odd_number_never_matches():
    assert plain_read(form_tool({"action": "shop_compare", "ACTION": None}, query={"action": ""}), AJAX, SITE)
    assert not plain_read(form_tool({"action": None}), ({"path": "/wp-admin/admin-ajax.php", "body": {"action": "null"}},), SITE)
    for number, text in ((1e-7, "1e-07"), (9007199254740993, "9007199254740993")):
        entry = ({"path": "/wp-admin/admin-ajax.php", "body": {"action": text}},)
        assert not plain_read(form_tool({"action": number}), entry, SITE)
    assert plain_read(form_tool({"action": 7.0}), ({"path": "/wp-admin/admin-ajax.php", "body": {"action": "7"}},), SITE)


def test_a_form_tool_with_no_body_still_takes_its_inputs_from_the_query():
    tool = post_tool(path="/api/search")
    del tool["action"]["request"]["body"]
    tool["action"]["request"].update(encoding="form", query={"city": "{{city}}"})
    site_map = {"requests": [recorded(None, url=SITE + "/api/search?city=haifa")]}

    assert scan_inputs(tool, site_map, SITE) == [{"city": "haifa"}]


def test_a_null_field_of_the_template_is_not_needed_in_the_sample():
    site_map = {"requests": [recorded("action=shop_compare&city=haifa", url=SITE + "/wp-admin/admin-ajax.php")]}
    assert scan_inputs(form_tool({"action": "shop_compare", "city": "{{city}}", "x": None}), site_map, SITE) == [{"city": "haifa"}]


def test_a_null_or_empty_query_value_is_left_out_of_the_inputs_too():
    tool = form_tool({"action": "shop_compare", "city": "{{city}}"}, query={"ACTION": None, "action": ""})
    site_map = {"requests": [recorded("action=shop_compare&city=haifa", url=SITE + "/wp-admin/admin-ajax.php")]}
    assert plain_read(tool, AJAX, SITE) and scan_inputs(tool, site_map, SITE) == [{"city": "haifa"}]


def test_a_huge_integer_is_a_probe_not_a_crash():
    assert not plain_read(form_tool({"action": 10**400}), AJAX, SITE)
