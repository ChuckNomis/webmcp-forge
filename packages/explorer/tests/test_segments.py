"""merge_segments: the data of several runs (the first, then each resume) into one segment."""
import copy

from webmcp_forge_schema import validate_doc

from webmcp_forge_explorer.segments import merge_segments
from webmcp_forge_explorer.sitemap_out import build_site_map


def _req(rid, method, path, trig, role="read"):
    return {"id": rid, "method": method, "url": "http://127.0.0.1:9" + path, "path_template": path,
            "query": {}, "request_headers": {}, "content_type": None, "request_body_sample": None,
            "status": 200, "response_sample": None,
            "inferred_schema": {"request": None, "response": None},
            "triggered_by": trig, "auth_required": False, "role": role}


def _segment(page_urls=("http://127.0.0.1:9/shop.html",), flow_name="order"):
    pages = [{"id": f"p{i}", "url": u} for i, u in enumerate(page_urls, 1)]
    steps = [
        {"id": "s1", "page_id": "p1", "kind": "select", "css_selector": "select#q", "label": "",
         "value": "2", "request_ids": ["r2"], "navigated_to": None},
        {"id": "s2", "page_id": f"p{len(pages)}", "kind": "click", "css_selector": "button.send",
         "label": "Send", "value": "", "request_ids": ["r3"], "navigated_to": None},
    ]
    requests = [_req("r1", "GET", "/api/status", "page_load:p1", "background"),
                _req("r2", "GET", "/api/price", "step:s1"),
                _req("r3", "POST", "/api/order", "step:s2", "write")]
    flows = [{"id": "fl1", "name": flow_name, "why": "w", "task": "t1", "start_page": "p1",
              "steps": ["s1", "s2"], "request_ids": ["r2", "r3"], "outcome": "completed",
              "stopped_by": None,
              "tool": {"name": flow_name, "type": "dom_simulation", "consequential": True,
                       "description": "d", "inputs": {"quantity": "s1"}, "fixed": ["s2"],
                       "available_on": ["/shop.html"]}}]
    return {"pages": pages, "steps": steps, "requests": requests, "flows": flows}


def test_merge_one_segment_is_unchanged():
    seg = _segment()
    assert merge_segments([copy.deepcopy(seg)]) == seg


def test_merge_two_segments_renumbers_steps_and_requests():
    merged = merge_segments([_segment(), _segment()])
    assert [s["id"] for s in merged["steps"]] == ["s1", "s2", "s3", "s4"]
    assert [r["id"] for r in merged["requests"]] == ["r1", "r2", "r3", "r4", "r5", "r6"]
    second = merged["steps"][2:]
    assert second[0]["request_ids"] == ["r5"] and second[1]["request_ids"] == ["r6"]
    by_id = {r["id"]: r for r in merged["requests"]}
    assert by_id["r5"]["triggered_by"] == "step:s3"
    assert by_id["r6"]["triggered_by"] == "step:s4"


def test_merge_remaps_flow_references():
    merged = merge_segments([_segment(), _segment(page_urls=("http://127.0.0.1:9/other.html",),
                                                  flow_name="order_again")])
    second = merged["flows"][1]
    assert [f["id"] for f in merged["flows"]] == ["fl1", "fl2"]
    assert second["steps"] == ["s3", "s4"]
    assert second["request_ids"] == ["r5", "r6"]
    assert second["start_page"] == "p2"
    assert second["tool"]["inputs"] == {"quantity": "s3"} and second["tool"]["fixed"] == ["s4"]
    assert merged["flows"][0]["steps"] == ["s1", "s2"]   # the first segment is not shifted


def test_merge_pages_by_url():
    a = _segment(page_urls=("http://127.0.0.1:9/shop.html",))
    b = _segment(page_urls=("http://127.0.0.1:9/thanks.html", "http://127.0.0.1:9/shop.html#top"))
    merged = merge_segments([a, b])
    assert [(p["id"], p["url"]) for p in merged["pages"]] == [
        ("p1", "http://127.0.0.1:9/shop.html"), ("p2", "http://127.0.0.1:9/thanks.html")]
    s3, s4 = merged["steps"][2:]
    assert s3["page_id"] == "p2"          # thanks.html, new
    assert s4["page_id"] == "p1"          # shop.html again (fragment ignored): the old id
    by_id = {r["id"]: r for r in merged["requests"]}
    assert by_id["r4"]["triggered_by"] == "page_load:p2"


def test_merged_segments_build_a_valid_site_map():
    merged = merge_segments([_segment(), _segment(page_urls=("http://127.0.0.1:9/b.html",),
                                                  flow_name="order_b")])
    doc = build_site_map(None, merged["steps"], merged["flows"], merged["requests"],
                         {"site_id": "shop", "target_url": "http://127.0.0.1:9/",
                          "pages": merged["pages"], "model": "m", "limits": {},
                          "permission": None, "stop_reason": "all tasks done"})
    assert validate_doc("site-map", doc) == []
    assert len(doc["steps"]) == 4 and len({s["id"] for s in doc["steps"]}) == 4


def test_a_later_visit_gives_the_newest_frame_headers():
    # #278: a resume that loads a page again keeps its page id and takes its new document answer
    open_ = {"x_frame_options": None, "frame_ancestors": None}
    first = {"pages": [{"id": "p1", "url": "http://h/a"}, {"id": "p2", "url": "http://h/b",
                                                           "frame_policy": {"x_frame_options": "DENY", "frame_ancestors": None},
                                                           "status": 200}],
             "steps": [], "requests": [], "flows": []}
    later = {"pages": [{"id": "p1", "url": "http://h/a", "frame_policy": open_, "status": 200},
                       {"id": "p2", "url": "http://h/b", "frame_policy": open_, "status": 200}],
             "steps": [], "requests": [], "flows": []}
    pages = merge_segments([first, later])["pages"]
    assert [(p["id"], p["frame_policy"]) for p in pages] == [("p1", open_), ("p2", open_)]
