"""#483: which tools the replay never runs because of the permission file's never_touch paths. No browser: these are
decided before any page opens (the browser is never asked for)."""
from webmcp_forge_explorer.replay import never_touch_reason, replay_draft


def dom(name, routes=None):
    t = {"name": name, "description": "d", "input_schema": {"type": "object", "properties": {}}, "annotations": {},
         "consequential": False, "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": "#x"}]}}
    if routes is not None:
        t["available_on"] = routes
    return t


def api(name, path):
    return {"name": name, "description": "d", "input_schema": {"type": "object", "properties": {}}, "annotations": {},
            "consequential": False, "action": {"type": "api_call", "request": {"method": "GET", "path": path}}}


PATHS = ("/my-account", "/payment")


def test_any_page_of_the_tool_counts_not_only_the_one_the_replay_would_open():
    assert never_touch_reason(dom("t", ["/", "/my-account"]), PATHS) == "it is on a never_touch path (/my-account)"
    assert never_touch_reason(dom("t", ["/my-account/{id}"]), PATHS) == "it is on a never_touch path (/my-account/{id})"
    assert never_touch_reason(dom("t", ["/{lang}/events"]), PATHS) is None             # only a fixed start under the list
    assert never_touch_reason(dom("t", ["/search?cat={c}"]), PATHS) is None           # a query is not the path
    assert never_touch_reason(dom("t", ["/events"]), PATHS) is None
    assert never_touch_reason(dom("t"), PATHS) is None and never_touch_reason(dom("t"), ("/",)) is not None   # no available_on: "/"


def test_a_request_path_counts_also_on_a_sister_host():
    assert never_touch_reason(api("t", "/payment/status"), PATHS) == "it sends to a never_touch path (/payment/status)"
    assert never_touch_reason(api("t", "https://api2.example.test/my-account/{{id}}"), PATHS) is not None
    assert never_touch_reason(api("t", "https://api2.example.test/events"), PATHS) is None
    assert never_touch_reason(api("t", "/events?page={{page}}"), PATHS) is None
    assert never_touch_reason(api("t", "https://api2.example.test?q={{q}}"), PATHS) is None
    assert never_touch_reason(api("t", "/payment?x=1#top"), PATHS) is not None


def test_nothing_is_kept_out_without_a_list():
    assert never_touch_reason(dom("t", ["/my-account"]), ()) is None


def test_replay_draft_never_asks_the_browser_for_such_tools():
    draft = {"manifest": {"tools": [dom("private", ["/", "/my-account"]), api("pay", "/payment/status")]}, "review_notes": []}

    out = replay_draft(draft, "http://localhost:1", browser=None, never_touch=PATHS)   # None: any browser use would fail

    assert out["checks"] == {"private": {"status": "not checked", "reason": "it is on a never_touch path (/my-account)"},
                             "pay": {"status": "not checked", "reason": "it sends to a never_touch path (/payment/status)"}}
    assert out["review_notes"] == ["private: not replayed: it is on a never_touch path (/my-account)",
                                   "pay: not replayed: it sends to a never_touch path (/payment/status)"]


def test_replay_draft_writes_the_hash_of_the_manifest_it_checked():   # #485
    from webmcp_forge_schema.rescan import site_map_sha256
    draft = {"manifest": {"tools": [dom("private", ["/my-account"])]}, "review_notes": []}

    out = replay_draft(draft, "http://localhost:1", browser=None, never_touch=PATHS)

    assert out["checks_manifest_sha256"] == site_map_sha256(draft["manifest"])
