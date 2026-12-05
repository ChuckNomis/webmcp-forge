"""#329: an api_call may go to a host of the site's own site (api-m. for www.) by writing the full
URL in request.path. Code fills endpoint_allowlist; csrf and the login pass stay on the page origin."""
import copy
import json

import pytest

from webmcp_forge_drafter.agent import fix_draft
from webmcp_forge_drafter.models import DraftResult
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.validate import validate_scan_result

WWW, API = "https://www.shop.example", "https://api-m.shop.example"


def _tool(result, name="get_room"):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


@pytest.fixture
def pair(example_result, site_map):
    """The example draft and map moved to https://www.shop.example; GET /api/room/{id} was recorded on api-m."""
    sm = json.loads(json.dumps(site_map).replace("http://localhost:3003", WWW))
    res = json.loads(json.dumps(example_result).replace("http://localhost:3003", WWW))
    for r in sm["requests"]:
        if r["path_template"] == "/api/room/{id}":
            r["url"] = r["url"].replace(WWW, API)
    tool = _tool(res)
    tool["action"]["request"]["path"] = API + "/api/room/{{roomid}}"
    res["manifest"]["endpoint_allowlist"] = [API]
    return res, sm


def _errors(res, sm):
    return [e for e in validate_scan_result(res, sm) if e.startswith("get_room") or e.startswith("scan-result")]


def test_a_tool_to_the_sister_host_is_fine(pair):
    assert _errors(*pair) == []


def test_the_allowlist_must_be_what_the_tools_use(pair):
    res, sm = pair
    res["manifest"]["endpoint_allowlist"] = []
    assert any("endpoint_allowlist must be" in e for e in _errors(res, sm))
    res["manifest"]["endpoint_allowlist"] = [API, "https://evil.example"]
    assert any("endpoint_allowlist must be" in e for e in _errors(res, sm))


def test_code_fills_the_allowlist(pair):
    res, sm = pair
    res["manifest"]["endpoint_allowlist"] = []
    fixed = fix_draft(DraftResult.model_validate({k: v for k, v in res.items() if k in DraftResult.model_fields}), sm)
    assert fixed.manifest.endpoint_allowlist == [API]


@pytest.mark.parametrize("host, why", [
    ("https://api.yotpo.example", "not the site"),
    ("http://api-m.shop.example", "another scheme"),
    ("https://api-m.shop.example:443", "default port written"),
    ("https://{{h}}.shop.example", "placeholder in host"),
    ("https://u:p@api-m.shop.example", "userinfo"),
    ("https://API-M.shop.example", "upper case"),
])
def test_a_bad_host_is_refused(pair, host, why):
    res, sm = pair
    _tool(res)["action"]["request"]["path"] = host + "/api/room/{{roomid}}"
    res["manifest"]["endpoint_allowlist"] = [host]
    assert any("get_room" in e and ("host" in e or "origin" in e) for e in _errors(res, sm)), why


def test_a_path_recorded_only_on_the_page_host_is_not_the_sister_hosts(pair):
    res, sm = pair
    for r in sm["requests"]:
        r["url"] = r["url"].replace(API, WWW)
    assert any("recorded only on another server" in e for e in _errors(res, sm))


def test_csrf_and_login_pass_stay_on_the_page_origin(pair):
    res, sm = pair
    req = _tool(res)["action"]["request"]
    req["auth"] = True
    assert any("sister host" in e and "login pass" in e for e in _errors(res, sm))
    del req["auth"]
    req["csrf"] = {"from": "cookie", "name": "XSRF-TOKEN", "send_as": "header", "key": "X-XSRF-TOKEN"}
    assert any("sister host" in e and "csrf" in e for e in _errors(res, sm))


def test_the_model_sees_the_host_of_a_sister_request(pair):
    _, sm = pair
    index = SiteIndex(sm)
    rows = [r for r in index.list_requests() if r["path_template"] == "/api/room/{id}"]
    assert rows and all(r["host"] == API for r in rows)
    assert "host" not in next(r for r in index.list_requests() if r["path_template"] == "/api/room")
    req = next(r for r in sm["requests"] if r["url"].startswith(API))
    assert index.get_request(req["id"])["request_template"]["path"].startswith(API + "/api/room/")


# ---- Codex review of #329: every check that read request.path as a bare path ----

def test_a_file_ending_is_judged_on_the_path_of_a_full_url():
    from webmcp_forge_drafter.validate import _ending_errors
    assert _ending_errors("t", API + "/api/room/{{roomid}}.js", ["/api/room/{id}.js"]) == []
    (error,) = _ending_errors("t", API + "/api/room/{{roomid}}", ["/api/room/{id}.js"])
    assert error.endswith(f"write {API}/api/room/{{{{roomid}}}}.js")


def test_two_hosts_with_one_path_are_two_tools():
    from webmcp_forge_drafter.validate import _action_signature
    one = {"type": "api_call", "request": {"method": "GET", "path": "/api/room/{{id}}"}}
    two = {"type": "api_call", "request": {"method": "GET", "path": API + "/api/room/{{id}}"}}
    assert _action_signature(one) != _action_signature(two)


def test_an_api_call_to_a_sister_host_submits_a_form_listed_for_that_host():
    from webmcp_forge_drafter.validate import _api_call_submits
    sent = {"id": "r9", "method": "POST", "url": API + "/api/message", "path_template": "/api/message"}
    form = {"id": "f1", "method": "POST", "submit_request_ids": ["r9"], "action": "/x"}
    req = {"method": "POST", "path": API + "/api/message"}
    assert _api_call_submits(req, form, WWW + "/contact", {"r9": sent})
    assert not _api_call_submits({**req, "path": "/api/message"}, form, WWW + "/contact", {"r9": sent})


def test_a_page_load_read_on_the_sister_host_vouches_for_the_full_url():
    from webmcp_forge_drafter.validate import _sent_passively
    seen = [{"method": "GET", "url": API + "/api/cancel/status", "triggered_by": "page_load:p1", "status": 200}]
    assert _sent_passively({"method": "GET", "path": API + "/api/cancel/status"}, seen, {})
    assert not _sent_passively({"method": "GET", "path": "https://other.shop.example/api/cancel/status"}, seen, {})


def test_a_full_url_is_compared_by_its_exact_origin(pair):
    res, sm = pair
    for r in sm["requests"]:   # recorded on www; the tool names the bare domain, which is another origin
        r["url"] = r["url"].replace(API, WWW)
    _tool(res)["action"]["request"]["path"] = "https://shop.example/api/room/{{roomid}}"
    res["manifest"]["endpoint_allowlist"] = ["https://shop.example"]
    assert any("recorded only on another server" in e for e in _errors(res, sm))


def test_a_skipped_older_version_on_one_host_does_not_hit_a_tool_on_another():
    from webmcp_forge_drafter.validate import _api_version_errors
    def tool(name, path):
        return {"name": name, "action": {"type": "api_call", "request": {"method": "GET", "path": path}}}
    result = {"manifest": {"tools": [tool("a", API + "/v1/items"), tool("b", "https://api-x.shop.example/v1/items")]},
              "skipped": [{"target": "GET " + API + "/v1/items", "reason": "superseded"}]}
    errors = _api_version_errors(result)
    assert [e.split(":")[0] for e in errors] == ["a"]


@pytest.mark.parametrize("origin", ["https://api-m.shop.example:08443", "https://api-m.shop.example:99999",
                                    "https://api-m.shop.example:0", "http://api-m.shop.example:80"])
def test_a_port_must_be_written_as_the_browser_writes_it(origin):
    from webmcp_forge_schema.sites import is_clean_origin
    assert not is_clean_origin(origin)
    assert is_clean_origin("https://api-m.shop.example:8443")


# ---- #347: no tool for a chat or bot host; a POST there asks the visitor ----

@pytest.mark.parametrize("host", ["https://bot.shop.example", "https://chat.shop.example",
                                  "https://chatbot-api.shop.example", "https://my-bots.shop.example"])
def test_a_chat_or_bot_host_is_refused(pair, host):
    res, sm = pair
    for r in sm["requests"]:
        r["url"] = r["url"].replace(API, host)
    _tool(res)["action"]["request"]["path"] = host + "/api/room/{{roomid}}"
    res["manifest"]["endpoint_allowlist"] = [host]
    assert any("get_room" in e and "chat" in e and "skipped" in e for e in _errors(res, sm))


@pytest.mark.parametrize("site, host", [("https://www.about.example", "https://api.about.example"),
                                        ("https://www.chateau.example", "https://api.chateau.example"),
                                        ("https://www.shop.example", "https://robots.shop.example")])
def test_only_the_hosts_own_part_counts_as_chat(pair, site, host):
    res, sm = pair
    sm, res = (json.loads(json.dumps(d).replace(API, host).replace(WWW, site)) for d in (sm, res))
    assert not any("chat" in e for e in validate_scan_result(res, sm))


def test_a_post_on_the_sister_host_asks_the_visitor(example_result, site_map):
    sm = json.loads(json.dumps(site_map).replace("http://localhost:3003", WWW))
    res = json.loads(json.dumps(example_result).replace("http://localhost:3003", WWW))
    for r in sm["requests"]:
        if r["path_template"] == "/api/booking" and r["method"] == "POST":
            r["url"] = r["url"].replace(WWW, API)
    tool = _tool(res, "create_booking")
    tool["action"]["request"]["path"] = API + "/api/booking"
    res["manifest"]["endpoint_allowlist"] = [API]
    assert not [e for e in validate_scan_result(res, sm) if e.startswith("create_booking")]
    tool["consequential"] = False
    tool.pop("requires_end_user_approval", None)
    assert any(e.startswith("create_booking") and "non-GET call" in e for e in validate_scan_result(res, sm))


def test_a_dom_or_bridge_tool_that_reaches_a_chat_host_is_refused(example_result, site_map):
    """Codex review of #347: the ban holds for any tool whose evidence, steps or form reach the host."""
    sm = json.loads(json.dumps(site_map).replace("http://localhost:3003", WWW))
    res = json.loads(json.dumps(example_result).replace("http://localhost:3003", WWW))
    bot = "https://bot.shop.example"
    msg = next(r for r in sm["requests"] if r["triggered_by"] == "form:f1")
    msg["url"] = msg["url"].replace(WWW, bot)
    tool = _tool(res, "send_contact_message")
    form = next(f for f in sm["forms"] if f["id"] == "f1")
    tool["action"] = {"type": "dom_simulation", "steps": [
        {"op": "fill", "selector": form["fields"][0]["selector"], "value": "{{name}}"},
        {"op": "click", "selector": form["submit_selector"]}]}
    hits = [e for e in validate_scan_result(res, sm) if e.startswith("send_contact_message") and "chat or bot host" in e]
    assert hits, "a DOM tool that submits the form to the bot host"
    assert not [e for e in validate_scan_result(res, sm) if "chat or bot host" in e
                and not e.startswith("send_contact_message")], "a tool that never reaches it is fine"
    tool["action"] = {"type": "bridge_call", "method": "sendMessage", "args": {}}
    res["evidence"]["send_contact_message"]["request_ids"] = [msg["id"]]
    assert any(e.startswith("send_contact_message") and "chat or bot host" in e for e in validate_scan_result(res, sm))


def test_a_dom_click_on_a_recorded_action_that_calls_a_chat_host_is_refused(example_result, site_map):
    """Codex review round 2: a request triggered by a recorded action (action:a1) counts too."""
    sm = json.loads(json.dumps(site_map).replace("http://localhost:3003", WWW))
    res = json.loads(json.dumps(example_result).replace("http://localhost:3003", WWW))
    act = next(a for a in sm["actions"] if a["id"] == "a1")
    req = next(r for r in sm["requests"] if r["triggered_by"] == "action:a1")
    req["url"] = req["url"].replace(WWW, "https://bot.shop.example")
    _tool(res, "search_rooms")["action"] = {"type": "dom_simulation", "steps": [{"op": "click", "selector": act["selector"]}]}
    res["evidence"]["search_rooms"]["request_ids"] = []
    res["evidence"]["search_rooms"]["action_ids"] = []
    assert any(e.startswith("search_rooms") and "chat or bot host" in e for e in validate_scan_result(res, sm))
