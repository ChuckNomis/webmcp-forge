"""#374: the inputs the check takes from the scan, and how it judges two page loads (no browser)."""
from webmcp_forge_schema.templating import path_template
from webmcp_forge_explorer.replay import FAILED, NOT_CHECKED, PASSED, _not_run_reason, dom_check, plain_get, scan_inputs

SITE = "http://localhost:8090"


def api(path, query=None, method="GET", props=None, required=(), **extra):
    return {"name": "t", "consequential": False, **extra,
            "input_schema": {"type": "object", "properties": props or {}, "required": list(required),
                             "additionalProperties": False},
            "action": {"type": "api_call", "request": {"method": method, "path": path, **({"query": query} if query else {})}}}


def recorded(*urls, method="GET"):
    return {"requests": [{"id": f"r{i}", "method": method, "url": u, "path_template": path_template(u)}
                         for i, u in enumerate(urls)]}


def test_path_and_query_inputs_come_typed_from_the_recorded_gets():
    tool = api("/api/events/{{id}}", {"city": "{{city}}", "lang": "he"},
               props={"id": {"type": "integer"}, "city": {"type": "string"}}, required=["id"])
    site_map = recorded(f"{SITE}/api/events/7?city=haifa&lang=he", f"{SITE}/api/events/7?city=haifa&lang=he",
                        f"{SITE}/api/events/9?city=tel%20aviv&lang=he",
                        f"{SITE}/api/events/8?city=x&lang=en",       # another fixed value: another call
                        f"{SITE}/api/events/abc?lang=he",            # not an integer
                        f"http://other.example/api/events/5?lang=he",  # another host
                        f"{SITE}/api/events/6/more?lang=he")         # another path
    assert scan_inputs(tool, site_map, SITE) == [{"id": 7, "city": "haifa"}, {"id": 9, "city": "tel aviv"}]
    assert scan_inputs(tool, recorded(f"{SITE}/api/events/7?lang=he", method="POST"), SITE) == []


def test_a_sister_host_path_and_a_missing_required_input():
    tool = api("https://api-m.example/v1/events", {"q": "{{q}}"}, props={"q": {"type": "string"}}, required=["q"])
    site_map = recorded("https://api-m.example/v1/events?q=a", "https://api-m.example/v1/events", f"{SITE}/v1/events?q=b")
    assert scan_inputs(tool, site_map, SITE) == [{"q": "a"}]


def test_an_input_inside_a_query_value_gives_no_inputs():
    part = api("/api/s", {"q": "name:{{q}}"}, props={"q": {"type": "string"}})
    assert scan_inputs(part, recorded(f"{SITE}/api/s?q=name:x"), SITE) == []


def test_an_input_used_twice_needs_one_value():
    # Codex: /api/events/7?other=9 must not become the call /api/events/9?other=9, which the scan never sent.
    twice = api("/api/events/{{id}}", {"other": "{{id}}"}, props={"id": {"type": "string"}})
    assert scan_inputs(twice, recorded(f"{SITE}/api/events/7?other=9", f"{SITE}/api/events/8?other=8"), SITE) == [
        {"id": "8"}]
    # Round 2: /api/events/7 alone would be sent as /api/events/7?other=7, so it is no input either.
    assert scan_inputs(twice, recorded(f"{SITE}/api/events/7"), SITE) == []
    two_keys = api("/api/s", {"a": "{{q}}", "b": "{{q}}"}, props={"q": {"type": "string"}})
    assert scan_inputs(two_keys, recorded(f"{SITE}/api/s?a=x", f"{SITE}/api/s?b=y&a=y"), SITE) == [{"q": "y"}]


def test_a_request_the_scan_did_not_see_come_back_is_no_input():
    tool = api("/api/events", {"city": "{{city}}"}, props={"city": {"type": "string"}})
    site_map = recorded(f"{SITE}/api/events?city=a", f"{SITE}/api/events?city=b", f"{SITE}/api/events?city=c",
                        f"{SITE}/api/events?city=d")
    site_map["requests"][0]["not_sent"] = True
    site_map["requests"][1]["role"] = "blocked"
    site_map["requests"][2]["status"] = 0
    assert scan_inputs(tool, site_map, SITE) == [{"city": "d"}]


def test_a_value_the_recorder_redacted_is_no_input():
    tool = api("/api/{{code}}", {"q": "{{q}}"}, props={"code": {"type": "string"}, "q": {"type": "string"}})
    site_map = recorded(f"{SITE}/api/7?q=%3Ctyped%3E", f"{SITE}/api/7?q=REDACTED", f"{SITE}/api/%7Btoken%7D?q=a",
                        f"{SITE}/api/7?q=jazz")
    assert scan_inputs(tool, site_map, SITE) == [{"code": "7", "q": "jazz"}]


def test_a_hebrew_path_and_a_numeric_input_name():
    hebrew = api("/he/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/{{id}}", props={"id": {"type": "integer"}}, required=["id"])
    assert scan_inputs(hebrew, recorded(f"{SITE}/he/%D7%90%D7%99%D7%A8%D7%95%D7%A2%D7%99%D7%9D/4"), SITE) == [{"id": 4}]
    brackets = api("/api/a[b]/{{id}}", props={"id": {"type": "integer"}})   # Chrome keeps [ and ] in a path
    assert scan_inputs(brackets, recorded(f"{SITE}/api/a[b]/4"), SITE) == [{"id": 4}]
    numeric = api("/api/{{123}}", props={"123": {"type": "integer"}}, required=["123"])   # a valid name, no crash
    assert scan_inputs(numeric, recorded(f"{SITE}/api/5"), SITE) == [{"123": 5}]


def test_only_a_get_that_asks_nobody_is_called():
    assert plain_get(api("/api/x"))
    assert not plain_get(api("/api/x", method="POST"))
    assert not plain_get(api("/api/x", consequential=True, requires_end_user_approval=True))
    with_login = api("/api/me")
    with_login["action"]["request"]["auth"] = True   # the check opens a new tab with no login (Codex)
    assert not plain_get(with_login)
    assert _not_run_reason(with_login) == "it sends the visitor's login pass, and the check has no login"
    assert _not_run_reason(api("/api/x", method="POST")) == ("it sends a POST, so the check never runs it "
                                                             "(a POST that only reads can be listed in the permission file's read_posts, by its exact path, "
                                                             "with no placeholder in it)")
    assert _not_run_reason({"action": {"type": "declarative_form"}}).startswith("a form tool sends its form")


def test_two_page_loads():
    assert dom_check(("passed", ""), ("passed", "")) == {"status": PASSED, "reason": "passed on two new page loads"}
    assert dom_check(("failed", "selector matches 2 elements"), None) == {
        "status": FAILED, "reason": "page load 1: selector matches 2 elements"}
    second = dom_check(("passed", ""), ("failed", "selector #b2 matches 0 elements"))
    assert second["status"] == FAILED and "failed on page load 2" in second["reason"]
    assert dom_check(("blocked", "POST /api/save"), None) == {
        "status": NOT_CHECKED, "reason": "it tried to send POST /api/save"}
    assert dom_check(("passed", ""), ("unverified", "no sample input"))["status"] == NOT_CHECKED


def test_a_dom_check_names_the_page_it_opened():
    # #620: a too-wide available_on opened the list page; the reason must say which page failed
    assert dom_check(("failed", "step 1 (extract h1.x) found nothing"), None, "/show/history") == {
        "status": FAILED, "reason": "on /show/history: page load 1: step 1 (extract h1.x) found nothing"}
    assert dom_check(("passed", ""), ("passed", ""), "/") == {"status": PASSED, "reason": "on /: passed on two new page loads"}
    second = dom_check(("passed", ""), ("failed", "selector #b2 matches 0 elements"), "/a")
    assert second["reason"].startswith("on /a: passed on page load 1, failed on page load 2")
    assert dom_check(("blocked", "POST /api/save"), None, "/a")["reason"] == "on /a: it tried to send POST /api/save"
