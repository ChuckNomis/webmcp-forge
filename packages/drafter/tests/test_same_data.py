"""#614: code tells the merge step which reads return the same data (stagehall.co.il's show reads)."""
import copy
import json

from webmcp_forge_schema.units import Unit
from webmcp_forge_drafter.models import MergeEdits
from webmcp_forge_drafter.same_data import same_data_hints
from webmcp_forge_drafter.unit_flow import _join_answers, _Joined, _merge_table, _UnitRun, merge_errors

SHOW2 = {"id": "5483", "show_id": "5310", "m_date": "27/11/2026", "m_time": "13:00", "nochair_price": "135", "sold": 1158}
SHOW1 = {"id": "5310", "name": "Margol at Stagehall", "venue": "Stagehall", "description": "A noon show"}


def _api(name, path, required=()):
    return {"name": name, "description": f"{name}.", "consequential": False,
            "action": {"type": "api_call", "request": {"method": "GET", "path": path}},
            "input_schema": {"type": "object", "properties": {k: {"type": "string"} for k in required},
                             "required": list(required)}}


def _dom_read(name, *selectors):
    return {"name": name, "description": f"{name}.", "consequential": False, "input_schema": {"type": "object"},
            "action": {"type": "dom_simulation", "steps": [{"op": "extract", "selector": s} for s in selectors]}}


def _req(rid, route, sample):
    return {"id": rid, "method": "GET", "url": "https://stagehall.co.il" + route.replace("{id}", "5483"),
            "path_template": route, "status": 200, "response_sample": sample}


def _site_map():
    find = json.dumps({"show": [{"showId": "5483", "showName": "מרגול בבארבי- מופע צהרים", "showDate": "27/11/2026"},
                                {"showId": "5559", "showName": "Other show", "showDate": "28/11/2026"}]})
    return {"scan": {"site_id": "stagehall", "target_url": "https://stagehall.co.il/"}, "requests": [
        _req("r2", "/api/shows/find", find[:-4]),  # cut: the Hebrew stays as \u escapes
        _req("r11", "/api/shows/TS/{id}", json.dumps({"show2": SHOW2, "show1": SHOW1})),
        _req("r13", "/api/shows/tier-price/{id}", json.dumps(SHOW2)),
        _req("r20", "/api/other/{id}", json.dumps({"x": "nothing like the others"})),
    ], "steps": [
        {"id": "s3", "page_id": "p3", "kind": "extract", "css_selector": "h1", "value": "מרגול בבארבי- מופע צהרים"},
        {"id": "s4", "page_id": "p3", "kind": "extract", "css_selector": "div.date", "value": "27/11/2026 | doors 13:00"},
    ]}


def _tools():
    tools = [_api("list_events", "/api/shows/find"), _api("get_show", "/api/shows/TS/{{tsid}}", ["tsid"]),
             _api("get_show_tier_price", "/api/shows/tier-price/{{tid}}", ["tid"]),
             _api("get_other", "/api/other/{{x}}", ["x"]), _dom_read("read_show", "h1", "div.date")]
    evidence = {"list_events": {"request_ids": ["r2"]}, "get_show": {"request_ids": ["r11"]},
                "get_show_tier_price": {"request_ids": ["r13"]}, "get_other": {"request_ids": ["r20"]},
                "read_show": {"step_ids": ["s3", "s4"], "flow_ids": ["fl3"], "page_ids": ["p3"]}}
    return tools, evidence


def test_a_read_inside_a_bigger_read_gets_a_hint_and_the_bigger_one_does_not():
    tools, evidence = _tools()
    hints = same_data_hints(tools, evidence, _site_map())
    assert hints["get_show_tier_price"] == "same data: 6 of 6 values of its saved answer are in get_show's saved answer"
    assert "get_show" not in hints and "get_other" not in hints


def test_a_list_with_no_input_is_never_compared_with_a_read_that_needs_an_id():
    tools, evidence = _tools()
    sm = _site_map()
    sm["requests"].append(_req("r12", "/api/shows/TS/{id}", sm["requests"][0]["response_sample"]))  # get_show holds the list
    assert "list_events" not in same_data_hints(tools, evidence, sm)


def test_only_the_tools_own_requests_count_not_others_its_evidence_cites():
    tools, evidence = _tools()
    evidence["get_other"]["request_ids"] = ["r20", "r11"]  # r11 is get_show's request, not /api/other
    sm = _site_map()
    assert "get_other" not in same_data_hints(tools, evidence, sm)
    sm["requests"][3]["response_sample"] = json.dumps(SHOW2)  # now /api/other itself answers these values
    assert same_data_hints(tools, evidence, sm)["get_other"].startswith("same data: 6 of 6")


def test_a_read_never_points_to_one_that_needs_more_inputs():
    tools, evidence = _tools()
    tools[1]["input_schema"]["required"] = ["tsid", "user"]  # get_show now needs two inputs
    assert "get_show_tier_price" not in same_data_hints(tools, evidence, _site_map())


def test_numbers_and_one_character_values_count_also_in_a_cut_answer():
    tools, evidence = _tools()
    sm = _site_map()
    sm["requests"][2]["response_sample"] = '{"id": 5483, "sold": 1158, "price": 135, "stock": 1, "cut'
    sm["requests"][1]["response_sample"] = json.dumps({"show2": {"id": 5483, "sold": 1158, "price": 135, "x": 7}})
    hints = same_data_hints(tools, evidence, sm)
    assert hints["get_show_tier_price"] == "same data: 3 of 4 values of its saved answer are in get_show's saved answer"


def test_a_dom_read_compares_its_words_also_with_a_cut_answer():
    tools, evidence = _tools()
    hint = same_data_hints(tools, evidence, _site_map())["read_show"]
    assert hint == "same data: 7 of 10 words it read are in list_events's saved answer"


def test_a_dom_read_that_also_reads_attributes_gets_no_hint():
    # #735: the ids it reads are not in the saved text, so the API answer may lack them; never suggest dropping it
    tools, evidence = _tools()
    tools[-1]["action"]["steps"][0]["attributes"] = ["data-id"]
    assert "read_show" not in same_data_hints(tools, evidence, _site_map())


def test_the_merge_table_line_carries_the_hint():
    tools, evidence = _tools()
    joined = _Joined(tools=tools, evidence=evidence, tool_unit={t["name"]: "u1" for t in tools})
    line = next(l for l in _merge_table(joined, _site_map()).splitlines() if "tool get_show_tier_price " in l)
    assert line.endswith("[same data: 6 of 6 values of its saved answer are in get_show's saved answer]")


def test_a_dom_read_dropped_into_an_api_read_gives_it_pages_but_not_its_read_flow():
    tools, evidence = _tools()
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/shows/find"),
             "u2": Unit(id="u2", kind="flow", label="flow fl3 Read a show")}  # type: ignore[arg-type]
    runs = [_UnitRun(units["u1"], {"tools": tools[:4], "evidence": {k: evidence[k] for k in list(evidence)[:4]},
                                   "review_notes": [], "skipped": []}, []),
            _UnitRun(units["u2"], {"tools": tools[4:], "evidence": {"read_show": evidence["read_show"]},
                                   "review_notes": [], "skipped": []}, [])]
    edits = MergeEdits(drop=[{"tool": "read_show", "reason": "same data as list_events", "kept": "list_events"}])
    joined = _join_answers(runs, edits, units)
    kept = joined.evidence["list_events"]
    assert "flow_ids" not in kept and "step_ids" not in kept and kept.get("page_ids") in (None, [], ["p3"])
    assert any("fl3" in s["target"] for s in joined.skipped)  # the skip names the flow, so it is covered


def test_a_drop_into_a_less_strict_tool_is_sent_back_and_never_applied():
    tools, evidence = _tools()
    tools[4].update(consequential=True, requires_end_user_approval=True)  # a read from a consequential design
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/shows/find"),
             "u2": Unit(id="u2", kind="flow", label="flow fl3 Read a show")}  # type: ignore[arg-type]
    runs = [_UnitRun(units["u1"], {"tools": tools[:4], "evidence": {k: evidence[k] for k in list(evidence)[:4]},
                                   "review_notes": [], "skipped": []}, []),
            _UnitRun(units["u2"], {"tools": tools[4:], "evidence": {"read_show": evidence["read_show"]},
                                   "review_notes": [], "skipped": []}, [])]
    edits = MergeEdits(drop=[{"tool": "read_show", "reason": "same data as list_events", "kept": "list_events"}])
    assert merge_errors(edits, _join_answers(runs, None, units)) == [
        "drop read_show: it needs the end user's approval and list_events does not; keep read_show"]
    joined = _join_answers(runs, edits, units)
    assert "read_show" in joined.tool_unit and joined.evidence["read_show"]["flow_ids"] == ["fl3"]


def test_a_drop_with_no_kept_that_names_a_less_strict_tool_is_refused_too():
    tools, evidence = _tools()
    tools[4].update(consequential=True, requires_end_user_approval=True)
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/shows/find"),
             "u2": Unit(id="u2", kind="flow", label="flow fl3 Read a show")}  # type: ignore[arg-type]
    runs = [_UnitRun(units["u1"], {"tools": tools[:4], "evidence": {k: evidence[k] for k in list(evidence)[:4]},
                                   "review_notes": [], "skipped": []}, []),
            _UnitRun(units["u2"], {"tools": tools[4:], "evidence": {"read_show": evidence["read_show"]},
                                   "review_notes": [], "skipped": []}, [])]
    edits = MergeEdits(drop=[{"tool": "read_show", "reason": "same data as list_events"}])  # no kept
    assert merge_errors(edits, _join_answers(runs, None, units)) == [
        "drop read_show: it needs the end user's approval and list_events does not; keep read_show"]
    assert "read_show" in _join_answers(runs, edits, units).tool_unit


def test_answers_of_another_host_another_ending_or_another_fixed_query_do_not_count():
    tools, evidence = _tools()
    sm = _site_map()
    sm["scan"]["target_url"] = "https://stagehall.co.il/"
    sm["requests"][3]["response_sample"] = json.dumps(SHOW2)  # /api/other answers the tier price's values
    assert same_data_hints(tools, evidence, sm)["get_other"].startswith("same data: 6 of 6")
    for change in ({"url": "https://other.example/api/other/5483"}, {"path_template": "/api/other/{id}.js"},
                   {"url": "https://stagehall.co.il/api/other/5483?mode=b"}):
        changed = copy.deepcopy(sm)
        changed["requests"][3].update(change)
        if "mode=b" in change.get("url", ""):
            changed_tools = copy.deepcopy(tools)
            changed_tools[3]["action"]["request"]["query"] = {"mode": "a"}
        else:
            changed_tools = tools
        assert "get_other" not in same_data_hints(changed_tools, evidence, changed), change


def test_numbers_in_a_list_of_a_cut_answer_count():
    tools, evidence = _tools()
    sm = _site_map()
    sm["requests"][2]["response_sample"] = '{"ids": [5483, 1158, 135, 9], "name": "Margol at Stagehall", "cut'
    sm["requests"][1]["response_sample"] = json.dumps({"show2": {"id": 5483, "sold": 1158, "price": 135, "x": 9, "y": 8}})
    assert same_data_hints(tools, evidence, sm)["get_show_tier_price"] == (
        "same data: 4 of 5 values of its saved answer are in get_show's saved answer")
