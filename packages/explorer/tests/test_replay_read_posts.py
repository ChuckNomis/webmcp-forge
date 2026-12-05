"""#484: a POST the permission file lists in `read_posts` is a plain read for the replay's check. No browser."""
import itertools
import json

from webmcp_forge_schema.templating import path_template
from webmcp_forge_explorer.replay import plain_read, scan_inputs

_IDS = itertools.count()

SITE = "https://www.example.test"
LISTED = ("/api/EventLobby/he/search",)


def post_tool(path="https://api-m.example.test/api/EventLobby/he/search", body=None, **extra):
    return {"name": "search_events", "description": "d", "annotations": {}, "consequential": False,
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}, "page": {"type": "integer"}},
                             "required": ["city"]},
            "action": {"type": "api_call", "request": {"method": "POST", "path": path,
                                                        "body": body if body is not None else {"city": "{{city}}", "page": "{{page}}", "kind": "event"}}},
            **extra}


def recorded(body, url="https://api-m.example.test/api/EventLobby/he/search", status=200, **extra):
    return {"id": f"r{next(_IDS)}", "method": "POST", "url": url, "path_template": path_template(url), "status": status, "request_body_sample": body if isinstance(body, str) or body is None else json.dumps(body), **extra}


def test_a_listed_post_is_a_plain_read_and_nothing_else_is():
    assert plain_read(post_tool(), LISTED, SITE)
    assert not plain_read(post_tool(), (), SITE)                                     # no list: not a read
    assert not plain_read(post_tool(path="/api/other"), LISTED, SITE)
    assert not plain_read(post_tool(consequential=True), LISTED, SITE)
    other_site = post_tool(path="https://evil.example.org/api/EventLobby/he/search")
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
        recorded({"city": "jaffa", "page": 1, "kind": "event"}, url="https://api-m.example.test/api/other"),
    ]}

    assert scan_inputs(post_tool(), site_map, SITE) == [{"city": "haifa", "page": 1}, {"city": "eilat", "page": 2}]


def test_a_hebrew_path_matches_its_listed_entry_as_the_browser_sends_it():
    listed = ("/api/אירועים/search",)
    assert plain_read(post_tool(path="https://api-m.example.test/api/אירועים/search"), listed, SITE)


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
    # #712: the check would need the body the tool sends; only the replay's route reads it (a page's own request)
    entry = ({"path": "/api/EventLobby/he/search", "body": {"kind": "event"}},)
    assert not plain_read(post_tool(), entry, SITE)
