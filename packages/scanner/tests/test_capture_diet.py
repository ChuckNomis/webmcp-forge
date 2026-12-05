"""#369: the capture diet. 3 full records per read (method, host, path, status); later reads are
short repeats that point to the first one. Response schemas are cut in depth and keys."""
from __future__ import annotations

from webmcp_forge_scanner.payloads import SCHEMA_MAX_DEPTH, SCHEMA_MAX_KEYS, cap_schema
from webmcp_forge_scanner.sitemap import slim_repeated_reads


def _req(n, url="https://api-m.example.test/api/shared/language", method="GET", status=200,
         trigger="page_load:p1", **extra):
    return {"id": f"r{n}", "method": method, "url": url, "path_template": url.split(".test", 1)[1].split("?")[0],
            "query": {}, "request_headers": {"accept": "application/json"}, "content_type": None,
            "request_body_sample": None, "status": status, "response_sample": '{"lang": "he"}',
            "inferred_schema": {"request": None, "response": {"type": "object"}},
            "triggered_by": trigger, "auth_required": False, **extra}


def test_a_read_keeps_3_full_records_and_later_ones_point_to_the_first():
    reqs = [_req(n, trigger=f"page_load:p{n}") for n in range(1, 7)]
    slim_repeated_reads(reqs)
    assert [r.get("sample_of") for r in reqs] == [None, None, None, "r1", "r1", "r1"]
    assert reqs[2]["response_sample"] == '{"lang": "he"}'
    short = reqs[5]
    assert short["id"] == "r6" and short["triggered_by"] == "page_load:p6" and short["status"] == 200
    assert short["url"] == reqs[0]["url"] and short["method"] == "GET"
    assert short["response_sample"] is None and short["request_headers"] == {}
    assert short["inferred_schema"] == {"request": None, "response": None}


def test_the_key_is_method_host_path_and_status():
    reqs = [_req(n) for n in range(1, 5)]
    reqs += [_req(5, status=400), _req(6, url="https://www.example.test/api/shared/language"),
             _req(7, url="https://api-m.example.test/api/shared/he")]
    slim_repeated_reads(reqs)
    assert [r["id"] for r in reqs if r.get("sample_of")] == ["r4"]


def test_the_query_is_kept_in_a_short_repeat():
    reqs = [_req(n, url=f"https://api-m.example.test/api/events?page={n}") for n in range(1, 5)]
    for r in reqs:
        r["query"] = {"page": [r["url"][-1]]}
    slim_repeated_reads(reqs)
    assert reqs[3]["sample_of"] == "r1" and reqs[3]["query"] == {"page": ["4"]}


def test_writes_clicks_form_submits_and_not_sent_reads_are_never_shortened():
    reqs = [_req(n) for n in range(1, 4)]  # 3 full page-load reads first
    reqs += [_req(n, method="POST") for n in range(4, 9)]
    reqs += [_req(n, trigger="form:f1") for n in range(9, 13)]
    reqs += [_req(n, trigger="action:a1") for n in range(13, 17)]  # a golden trap may read its sample
    reqs += [_req(n, not_sent=True) for n in range(17, 21)]
    slim_repeated_reads(reqs)
    assert not any("sample_of" in r for r in reqs)


def test_a_schema_is_cut_in_keys_and_depth():
    wide = {"type": "object", "properties": {f"k{i}": {"type": "string"} for i in range(SCHEMA_MAX_KEYS + 10)},
            "required": [f"k{i}" for i in range(SCHEMA_MAX_KEYS + 10)]}
    cut = cap_schema(wide)
    assert len(cut["properties"]) == SCHEMA_MAX_KEYS and cut["more_properties"] == 10
    assert set(cut["required"]) <= set(cut["properties"])
    deep = {"type": "string"}
    for _ in range(SCHEMA_MAX_DEPTH + 3):
        deep = {"type": "object", "properties": {"x": deep}, "required": ["x"]}
    cut = cap_schema(deep)
    node, depth = cut, 0
    while "properties" in node:
        node, depth = node["properties"]["x"], depth + 1
    assert depth == SCHEMA_MAX_DEPTH and node == {"type": "object", "summarized": True}
    arr = {"type": "array", "items": wide}
    assert len(cap_schema(arr)["items"]["properties"]) == SCHEMA_MAX_KEYS
    small = {"type": "object", "properties": {"a": {"type": "integer"}}}
    assert cap_schema(small) == small and cap_schema(None) is None


def test_an_answer_with_other_keys_stays_whole():
    """Codex review: the agent's validator reads the keys of every answer (a `comments` key needs
    the untrusted content hint), so only the 4th answer with that key must keep its sample."""
    reqs = [_req(n) for n in range(1, 5)]
    reqs[3]["response_sample"] = '{"lang": "he", "comments": [{"text": "hi"}]}'
    reqs.append(_req(5))
    slim_repeated_reads(reqs)
    assert "sample_of" not in reqs[3] and "comments" in reqs[3]["response_sample"]
    assert reqs[4]["sample_of"] == "r1"


def test_a_second_run_changes_nothing_and_never_points_to_a_short_repeat():
    # A rescan merge runs the diet again on a map that already has short repeats.
    reqs = [_req(n) for n in range(1, 8)]
    slim_repeated_reads(reqs)
    once = [dict(r) for r in reqs]
    reqs += [_req(n) for n in range(8, 10)]
    slim_repeated_reads(reqs)
    assert reqs[:7] == once
    assert {r.get("sample_of") for r in reqs[3:]} == {"r1"}


def test_the_schema_cap_reads_alternatives_and_arrays():
    wide = {"type": "object", "properties": {f"k{i}": {"type": "string"} for i in range(SCHEMA_MAX_KEYS + 1)}}
    cut = cap_schema({"anyOf": [wide, {"type": "null"}]})
    assert cut["anyOf"][0]["more_properties"] == 1 and cut["anyOf"][1] == {"type": "null"}
    deep = {"type": "array", "items": {"type": "string"}}
    for _ in range(SCHEMA_MAX_DEPTH):
        deep = {"type": "array", "items": deep}
    node = cap_schema(deep)
    for _ in range(SCHEMA_MAX_DEPTH):
        node = node["items"]
    assert node == {"type": "array", "summarized": True}


def test_a_cut_answer_with_a_comments_key_stays_whole():
    """Codex review round 2: a sample cut at 2000 characters is read like the validator reads it,
    so a value holding `:` cannot hide the key."""
    import json
    def cut(key):
        return json.dumps({"a": "x:", key: 0, "tail": "y" * 2100})[:2000]
    reqs = [_req(n) for n in range(1, 5)]
    for r, key in zip(reqs, ("safe", "safe", "safe", "comments")):
        r["response_sample"] = cut(key)
    slim_repeated_reads(reqs)
    assert "sample_of" not in reqs[3]
