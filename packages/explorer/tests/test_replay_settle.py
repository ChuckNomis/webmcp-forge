"""#529: every replay of `replay_draft` (preflight, both DOM replays, both API calls) waits the same `settle_ms`. No browser."""
import webmcp_forge_explorer.replay as replay


def test_every_call_of_the_replay_gets_the_settle_wait(monkeypatch):
    waits = []

    def fake(browser, site_url, tool, manifest, pages=(), writes=frozenset(), preflight=False, args=None, answer=None,
             never_touch=(), read_posts=(), pings=None, settle_ms=0, noise=frozenset()):
        waits.append((tool["name"], preflight, settle_ms))
        if answer is not None:
            answer.update({"ok": True, "status": 200, "data": len(waits)})
        return "passed", ""

    monkeypatch.setattr(replay, "replay_tool", fake)
    dom = {"name": "read_page", "description": "d", "annotations": {}, "consequential": False,
           "input_schema": {"type": "object", "properties": {}},
           "action": {"type": "dom_simulation", "steps": [{"op": "extract", "selector": "#out"}]}}
    api = {"name": "list_events", "description": "d", "annotations": {}, "consequential": False,
           "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
           "action": {"type": "api_call", "request": {"method": "GET", "path": "/api/events", "query": {"city": "{{city}}"}}}}
    draft = {"manifest": {"tools": [dom, api]}, "review_notes": []}
    site_map = {"pages": [], "requests": [{"id": f"r{c}", "method": "GET", "url": f"http://localhost:8090/api/events?city={c}", "path_template": "/api/events", "status": 200}
                                          for c in ("haifa", "eilat")]}

    out = replay.replay_draft(draft, "http://localhost:8090", None, site_map, settle_ms=1500)

    assert waits == [("read_page", True, 1500), ("read_page", False, 1500), ("read_page", False, 1500),
                     ("list_events", False, 1500), ("list_events", False, 1500)]   # both API calls
    assert out["checks"]["read_page"]["status"] == "passed" and out["checks"]["list_events"]["status"] == "passed"
