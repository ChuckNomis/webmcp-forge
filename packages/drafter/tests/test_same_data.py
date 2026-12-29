"""#614: code tells the merge step which reads return the same data (tickets.example.com's show reads)."""
import copy
import json
from itertools import permutations

import pytest

from webmcp_forge_schema.units import Unit
from webmcp_forge_drafter.models import MergeEdits
from webmcp_forge_drafter.same_data import same_data_hints, same_form_tools
from webmcp_forge_drafter.unit_flow import _join_answers, _Joined, _merge_table, _UnitRun, merge_errors

SHOW2 = {"id": "4100", "parent_id": "3100", "day": "10/02/2040", "hour": "09:45", "standing_price": "45", "sold": 80}
SHOW1 = {"id": "3100", "name": "Nurit at Ticketshop", "venue": "Ticketshop", "description": "A morning show"}


def _api(name, path, required=()):
    return {"name": name, "description": f"{name}.", "consequential": False,
            "action": {"type": "api_call", "request": {"method": "GET", "path": path}},
            "input_schema": {"type": "object", "properties": {k: {"type": "string"} for k in required},
                             "required": list(required)}}


def _dom_read(name, *selectors):
    return {"name": name, "description": f"{name}.", "consequential": False, "input_schema": {"type": "object"},
            "action": {"type": "dom_simulation", "steps": [{"op": "extract", "selector": s} for s in selectors]}}


def _req(rid, route, sample):
    return {"id": rid, "method": "GET", "url": "https://tickets.example.com" + route.replace("{id}", "4100"),
            "path_template": route, "status": 200, "response_sample": sample}


def _site_map():
    find = json.dumps({"show": [{"eventId": "4100", "eventName": "נורית בגלריה- מופע בוקר", "eventDate": "10/02/2040"},
                                {"eventId": "4200", "eventName": "Other show", "eventDate": "11/02/2040"}]})
    return {"scan": {"site_id": "ticketshop", "target_url": "https://tickets.example.com/"}, "requests": [
        _req("r2", "/api/events/list", find[:-4]),  # cut: the Hebrew stays as \u escapes
        _req("r11", "/api/events/item/{id}", json.dumps({"item": SHOW2, "parent": SHOW1})),
        _req("r13", "/api/events/seat-price/{id}", json.dumps(SHOW2)),
        _req("r20", "/api/other/{id}", json.dumps({"x": "nothing like the others"})),
    ], "steps": [
        {"id": "s3", "page_id": "p3", "kind": "extract", "css_selector": "h1", "value": "נורית בגלריה- מופע בוקר"},
        {"id": "s4", "page_id": "p3", "kind": "extract", "css_selector": "div.date", "value": "10/02/2040 | doors 09:45"},
    ]}


def _tools():
    tools = [_api("list_events", "/api/events/list"), _api("get_show", "/api/events/item/{{itemid}}", ["itemid"]),
             _api("get_show_seat_price", "/api/events/seat-price/{{tid}}", ["tid"]),
             _api("get_other", "/api/other/{{x}}", ["x"]), _dom_read("read_show", "h1", "div.date")]
    evidence = {"list_events": {"request_ids": ["r2"]}, "get_show": {"request_ids": ["r11"]},
                "get_show_seat_price": {"request_ids": ["r13"]}, "get_other": {"request_ids": ["r20"]},
                "read_show": {"step_ids": ["s3", "s4"], "flow_ids": ["fl3"], "page_ids": ["p3"]}}
    return tools, evidence


def test_a_read_inside_a_bigger_read_gets_a_hint_and_the_bigger_one_does_not():
    tools, evidence = _tools()
    hints = same_data_hints(tools, evidence, _site_map())
    assert hints["get_show_seat_price"] == "same data: 6 of 6 values of its saved answer are in get_show's saved answer"
    assert "get_show" not in hints and "get_other" not in hints


def test_a_list_with_no_input_is_never_compared_with_a_read_that_needs_an_id():
    tools, evidence = _tools()
    sm = _site_map()
    sm["requests"].append(_req("r12", "/api/events/item/{id}", sm["requests"][0]["response_sample"]))  # get_show holds the list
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
    tools[1]["input_schema"]["required"] = ["itemid", "user"]  # get_show now needs two inputs
    assert "get_show_seat_price" not in same_data_hints(tools, evidence, _site_map())


def test_numbers_and_one_character_values_count_also_in_a_cut_answer():
    tools, evidence = _tools()
    sm = _site_map()
    sm["requests"][2]["response_sample"] = '{"id": 4100, "sold": 80, "price": 45, "stock": 1, "cut'
    sm["requests"][1]["response_sample"] = json.dumps({"item": {"id": 4100, "sold": 80, "price": 45, "x": 7}})
    hints = same_data_hints(tools, evidence, sm)
    assert hints["get_show_seat_price"] == "same data: 3 of 4 values of its saved answer are in get_show's saved answer"


def test_a_dom_read_compares_its_words_also_with_a_cut_answer():
    tools, evidence = _tools()
    hint = same_data_hints(tools, evidence, _site_map())["read_show"]
    assert hint == "same data: 7 of 10 words it read are in list_events's saved answer; not in it: 09, 45"


def test_a_dom_read_that_also_reads_attributes_gets_no_hint():
    # #735: the ids it reads are not in the saved text, so the API answer may lack them; never suggest dropping it
    tools, evidence = _tools()
    tools[-1]["action"]["steps"][0]["attributes"] = ["data-id"]
    assert "read_show" not in same_data_hints(tools, evidence, _site_map())


def test_a_list_read_off_the_home_page_points_to_the_list_not_to_a_read_that_needs_an_id():
    """#3: the home page has no show id, so get_show can not take the place of a tool that reads its list."""
    tools, evidence = _tools()
    tools[-1]["available_on"] = ["/shows/{id}"]
    sm = _site_map()
    sm["steps"][1]["value"] = "10/02/2040 09:45 morning Ticketshop Nurit doors"
    assert "in get_show's" in same_data_hints(tools, evidence, sm)["read_show"]
    del tools[-1]["available_on"]  # offered on every page, also on those with no id
    assert "in list_events's" in same_data_hints(tools, evidence, sm)["read_show"]
    tools[-1]["available_on"] = ["/"]
    hint = same_data_hints(tools, evidence, sm)["read_show"]
    assert hint == "same data: 7 of 13 words it read are in list_events's saved answer; not in it: 09, 45"


def test_the_merge_table_line_carries_the_hint():
    tools, evidence = _tools()
    joined = _Joined(tools=tools, evidence=evidence, tool_unit={t["name"]: "u1" for t in tools})
    line = next(l for l in _merge_table(joined, _site_map()).splitlines() if "tool get_show_seat_price " in l)
    assert line.endswith("[same data: 6 of 6 values of its saved answer are in get_show's saved answer]")


def test_the_merge_is_asked_once_to_drop_a_dom_read_with_the_same_data():
    tools, evidence = _tools()
    site_map = _site_map()
    site_map["steps"][1]["value"] = "10/02/2040 | doors"
    joined = _Joined(tools=tools, evidence=evidence, tool_unit={t["name"]: "u1" for t in tools})
    errors = lambda **edits: [e for e in merge_errors(MergeEdits(**edits), joined, site_map) if e.startswith("read_show: ")]
    assert len(errors()) == 1 and "list_events's saved answer; drop read_show" in errors()[0]
    assert errors(drop=[{"tool": "read_show", "reason": "same data", "kept": "list_events"}]) == []
    site_map["steps"][1]["value"] = "10/02/2040 | doors 09:45"  # a time the answer does not have: the model decides
    assert errors() == []
    assert same_data_hints(tools, evidence, site_map)["read_show"].endswith("list_events's saved answer; not in it: 09, 45")


def test_a_dom_read_dropped_into_an_api_read_gives_it_pages_but_not_its_read_flow():
    tools, evidence = _tools()
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/events/list"),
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
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/events/list"),
             "u2": Unit(id="u2", kind="flow", label="flow fl3 Read a show")}  # type: ignore[arg-type]
    runs = [_UnitRun(units["u1"], {"tools": tools[:4], "evidence": {k: evidence[k] for k in list(evidence)[:4]},
                                   "review_notes": [], "skipped": []}, []),
            _UnitRun(units["u2"], {"tools": tools[4:], "evidence": {"read_show": evidence["read_show"]},
                                   "review_notes": [], "skipped": []}, [])]
    edits = MergeEdits(drop=[{"tool": "read_show", "reason": "same data as list_events", "kept": "list_events"}])
    assert merge_errors(edits, _join_answers(runs, None, units), {}) == [
        "drop read_show: it needs the end user's approval and list_events does not; keep read_show"]
    joined = _join_answers(runs, edits, units)
    assert "read_show" in joined.tool_unit and joined.evidence["read_show"]["flow_ids"] == ["fl3"]


def test_a_drop_with_no_kept_that_names_a_less_strict_tool_is_refused_too():
    tools, evidence = _tools()
    tools[4].update(consequential=True, requires_end_user_approval=True)
    units = {"u1": Unit(id="u1", kind="request", label="GET /api/events/list"),
             "u2": Unit(id="u2", kind="flow", label="flow fl3 Read a show")}  # type: ignore[arg-type]
    runs = [_UnitRun(units["u1"], {"tools": tools[:4], "evidence": {k: evidence[k] for k in list(evidence)[:4]},
                                   "review_notes": [], "skipped": []}, []),
            _UnitRun(units["u2"], {"tools": tools[4:], "evidence": {"read_show": evidence["read_show"]},
                                   "review_notes": [], "skipped": []}, [])]
    edits = MergeEdits(drop=[{"tool": "read_show", "reason": "same data as list_events"}])  # no kept
    assert merge_errors(edits, _join_answers(runs, None, units), {}) == [
        "drop read_show: it needs the end user's approval and list_events does not; keep read_show"]
    assert "read_show" in _join_answers(runs, edits, units).tool_unit


def test_answers_of_another_host_another_ending_or_another_fixed_query_do_not_count():
    tools, evidence = _tools()
    sm = _site_map()
    sm["scan"]["target_url"] = "https://tickets.example.com/"
    sm["requests"][3]["response_sample"] = json.dumps(SHOW2)  # /api/other answers the tier price's values
    assert same_data_hints(tools, evidence, sm)["get_other"].startswith("same data: 6 of 6")
    for change in ({"url": "https://other.example/api/other/4100"}, {"path_template": "/api/other/{id}.js"},
                   {"url": "https://tickets.example.com/api/other/4100?mode=b"}):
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
    sm["requests"][2]["response_sample"] = '{"ids": [4100, 80, 45, 9], "name": "Nurit at Ticketshop", "cut'
    sm["requests"][1]["response_sample"] = json.dumps({"item": {"id": 4100, "sold": 80, "price": 45, "x": 9, "y": 8}})
    assert same_data_hints(tools, evidence, sm)["get_show_seat_price"] == (
        "same data: 4 of 5 values of its saved answer are in get_show's saved answer")


def _form_tool(name, fields, route):
    return {"name": name, "description": f"{name}.", "consequential": True, "requires_end_user_approval": True,
            "approval": {"summary": "Send it."}, "available_on": [route],
            "input_schema": {"type": "object", "properties": {k: {"type": "string"} for k in fields}},
            "action": {"type": "declarative_form", "form_selector": '[name="contactForm"]', "fields": fields}}


def _contact_runs():
    """Chain-store run b38: the contact page's form has a subject list; the branch pages' form of the same name has not."""
    units = {"u1": Unit(id="u1", kind="form", label="contact form"),
             "u2": Unit(id="u2", kind="form", label="branch form")}  # type: ignore[arg-type]
    contact = _form_tool("send_contact_inquiry", {"fullname": "#fullname", "subject": '[name="subject"]'}, "/contact/")
    branch = _form_tool("contact_outlet", {"fullname": "#fullname"}, "/branch/{slug}/")
    return units, [_UnitRun(units["u1"], {"tools": [contact], "evidence": {}, "review_notes": [], "skipped": []}, []),
                   _UnitRun(units["u2"], {"tools": [branch], "evidence": {}, "review_notes": [], "skipped": []}, [])]


def test_a_drop_into_a_form_tool_that_fills_more_fields_is_sent_back_and_never_applied():
    units, runs = _contact_runs()
    edits = MergeEdits(drop=[{"tool": "contact_outlet", "reason": "same form", "kept": "send_contact_inquiry"}])
    assert merge_errors(edits, _join_answers(runs, None, units), {}) == [
        'drop contact_outlet: send_contact_inquiry also fills [name="subject"], which contact_outlet does not '
        "fill (its pages' form may not have it); keep contact_outlet"]
    joined = _join_answers(runs, edits, units)
    assert "contact_outlet" in joined.tool_unit
    assert next(t for t in joined.tools if t["name"] == "send_contact_inquiry")["available_on"] == ["/contact/"]


def test_a_drop_that_loses_a_field_is_sent_back_and_never_applied():
    """The contact page's tool went into the branch pages' tool: no topic and no branch any more."""
    units, runs = _contact_runs()
    edits = MergeEdits(drop=[{"tool": "send_contact_inquiry", "reason": "same form", "kept": "contact_outlet"}])
    errors = merge_errors(edits, _join_answers(runs, None, units), {})
    assert len(errors) == 1 and 'it fills [name="subject"], which contact_outlet does not fill' in errors[0]
    assert "send_contact_inquiry" in _join_answers(runs, edits, units).tool_unit


def test_a_drop_into_a_form_tool_that_fills_the_same_fields_is_applied():
    units, runs = _contact_runs()
    runs[1].answer["tools"][0]["action"]["fields"]["subject"] = '[name="subject"]'
    edits = MergeEdits(drop=[{"tool": "send_contact_inquiry", "reason": "same form", "kept": "contact_outlet"}])
    assert merge_errors(edits, _join_answers(runs, None, units), {}) == []
    assert "send_contact_inquiry" not in _join_answers(runs, edits, units).tool_unit


def test_another_spelling_of_the_same_field_is_no_more_field():
    """Codex review: #fullname and input#fullname are one field."""
    units, runs = _contact_runs()
    runs[1].answer["tools"][0]["action"]["fields"]["subject"] = 'select[name="subject"]'
    edits = MergeEdits(drop=[{"tool": "contact_outlet", "reason": "same form", "kept": "send_contact_inquiry"}])
    assert merge_errors(edits, _join_answers(runs, None, units), {}) == []


# -- two tools that fill one form (a ticket site: one from the form's unit, one from the explorer's flow) --------

def _waitlist(name, *steps, step_ids=(), consequential=True, required=(), **inputs):
    """Each step is (op, selector[, value]); with no value it fills {{x}}, an input named as the selector's id."""
    tool = {"name": name, "description": f"{name}.", "consequential": consequential,
            "input_schema": {"type": "object", "required": list(required),
                             "properties": {k: {"type": "string", **v} for k, v in inputs.items()}},
            "action": {"type": "dom_simulation", "steps": [
                {"op": op, "selector": sel, **({} if op == "click" else {"value": value[0] if value else "{{%s}}" % sel.split("#")[-1]})}
                for op, sel, *value in steps]}}
    return tool, {"form_ids": ["f3"], "flow_ids": ["fl7"], "step_ids": list(step_ids)}


SITE = {"forms": [{"id": "f3", "fields": [{"css_selector": s} for s in (
    "#guest", "#member", "#name", "#email", "#phone", "#subscribe", "form:has(#guest) select")]}]}
FROM_FORM = [("click", "#guest"), ("fill", "#name"), ("fill", "#email"), ("select", "form:has(#guest) select", "{{count}}")]
FROM_FLOW = [("click", "input#guest"), ("fill", "input#name"), ("fill", "input#email"), ("select", "form select.count", "{{count}}")]


def _same_form(*pairs, **ev):
    evidence = {tool["name"]: e for tool, e in pairs}
    evidence[pairs[0][0]["name"]] = {**pairs[0][1], **ev}
    return same_form_tools([tool for tool, _ in pairs], evidence, SITE)


def test_a_form_tool_and_the_tool_of_its_flow_are_one():
    """The quantity box has two spellings that code can not compare: one such field is allowed."""
    form, flow = _waitlist("join_waitlist", *FROM_FORM, step_ids=["s1"]), _waitlist("prepare_waitlist", *FROM_FLOW, step_ids=["s1", "s2"])
    assert _same_form(form, flow) == _same_form(flow, form) == {"join_waitlist": "prepare_waitlist"}
    more = _waitlist("prepare_waitlist", ("click", "div.bundles > span"), *FROM_FLOW)  # the fuller one stays
    assert _same_form(form, more) == {"join_waitlist": "prepare_waitlist"}


def test_form_tools_that_differ_are_two_tools():
    form, flow = _waitlist("a", *FROM_FORM), _waitlist("b", *FROM_FLOW)
    assert _same_form(form, flow, form_ids=["f4"]) == {} and _same_form(form, flow, flow_ids=["fl8"]) == {}
    for other in (
        [*FROM_FLOW, ("click", "#send")],                                    # one fills, the other also sends
        [("click", "#member"), *FROM_FLOW[1:]],                              # another choice
        [("click", "#subscribe"), *FROM_FLOW],                               # one more choice of the form
        [*FROM_FLOW[:-1], ("select", "form select.count", "2")],             # a fixed value is not an input
        [FROM_FLOW[0], ("fill", "#name", ""), *FROM_FLOW[2:]],               # an empty fixed value neither
        [*FROM_FLOW[:-1], ("fill", "#city")], FROM_FLOW[:-1],                # other fields
        [*FROM_FLOW[:-1], ("select", "form select.day", "{{day}}")],         # the input has another name
        [FROM_FLOW[0], ("fill", "#city"), *FROM_FLOW[2:]],                   # two fields that code can not match
    ):
        assert _same_form(form, _waitlist("b", *other)) == {}, other
    assert _same_form(form, _waitlist("b", ("click", "div.x"), *FROM_FLOW, consequential=False)) == {}  # it would not ask
    # after the last field the order counts, and what an extract reads
    send, extract = [("click", "#show"), ("click", "#send")], _waitlist("b", *FROM_FLOW, ("extract", "#result"))
    assert _same_form(_waitlist("a", *FROM_FORM, *send), _waitlist("b", *FROM_FLOW, *send))
    assert _same_form(_waitlist("a", *FROM_FORM, *send), _waitlist("b", *FROM_FLOW, *send[::-1])) == {}
    assert _same_form(_waitlist("a", *FROM_FORM, ("extract", "#result")), extract)
    extract[0]["action"]["steps"][-1]["attributes"] = ["data-id"]
    assert _same_form(_waitlist("a", *FROM_FORM, ("extract", "#result")), extract) == {}
    # two known fields are two fields, also when the input has one name
    assert _same_form(_waitlist("a", ("fill", "#name"), ("fill", "#email", "{{contact}}")),
                      _waitlist("b", ("fill", "#name"), ("fill", "#phone", "{{contact}}"))) == {}


def test_the_tool_that_stays_takes_what_the_other_one_takes():
    form = _waitlist("a", *FROM_FORM, email={}, count={"enum": ["", "1", "2"]})
    for inputs, same in ((dict(count={"enum": ["1", "2", "3"]}), True), (dict(count={"enum": ["1"]}), False),
                         (dict(email={"enum": ["staff@example.com"]}), False), (dict(required=["count"]), False)):
        assert bool(_same_form(form, _waitlist("b", *FROM_FLOW, step_ids=["s1"], **inputs))) is same, inputs


def test_a_form_tool_that_cites_no_flow_is_a_pair():
    """A ticket site's draft: the tool of the form's unit did not cite the flow, so both bundle tools stayed."""
    form, flow = _waitlist("a", *FROM_FORM), _waitlist("b", *FROM_FLOW, step_ids=["s1"])
    longer = _waitlist("a", ("click", "div.bundles > span"), *FROM_FORM)
    assert _same_form(form, flow, flow_ids=[]) == _same_form((form[0], {**form[1], "flow_ids": []}), flow) == {"a": "b"}
    assert _same_form(flow, form, flow_ids=[]) == {"a": "b"}
    assert _same_form(longer, flow, flow_ids=[]) == {"b": "a"}


@pytest.mark.parametrize("extra", [[], [("click", "div.bundles > span")]])
@pytest.mark.parametrize("order", list(permutations("abc")))
def test_a_tool_with_no_flow_never_takes_the_tools_of_two_flows(order, extra):
    """Codex review: a took b and c, so one of two recorded flows had no tool."""
    tools = {n: _waitlist(n, *(extra if n == "a" else []), *FROM_FORM) for n in "abc"}
    for name, flows in (("a", []), ("b", ["fl7"]), ("c", ["fl8"])):
        tools[name][1]["flow_ids"] = flows
    found = _same_form(*(tools[n] for n in order))
    assert len(found) == 1 and "a" in {*found, *found.values()}, found
    # the merge drops it: the tool that stays has its flow now, so the other flow's tool is not asked for
    (gone, kept), = found.items()
    joined = _Joined(tools=[tools[n][0] for n in order], evidence={n: tools[n][1] for n in order}, tool_unit=dict.fromkeys(order, "u1"))
    assert merge_errors(MergeEdits(drop=[{"tool": gone, "reason": "the same form", "kept": kept}]), joined, SITE) == []


def test_the_tool_that_stays_needs_no_input_that_the_other_one_does_not_have():
    """Codex review: the flow's tool opens /shows/{{parent_id}} first; the form's tool fills the page the person is on."""
    form, flow = _waitlist("a", *FROM_FORM), _waitlist("b", *FROM_FLOW, required=["parent_id"], parent_id={})
    flow[0]["action"]["steps"].insert(0, {"op": "navigate", "url": "/shows/{{parent_id}}"})
    assert _same_form(form, flow) == {}
    fixed = _waitlist("b", *FROM_FLOW)
    fixed[0]["action"]["steps"].insert(0, {"op": "navigate", "url": "/shows"})
    assert _same_form(form, fixed) == {"a": "b"}


def test_a_tool_for_the_whole_order_takes_the_tool_that_only_fills_its_details():
    """#3: one tool chose the bundle and one filled the name; an agent called only the second one."""
    details = _waitlist("fill_details", *FROM_FORM, consequential=False)
    order = _waitlist("prepare_order", ("click", "div.bundles > span"), *FROM_FLOW, required=["bundle"], bundle={"enum": ["5 + 1", "9 + 2"]})
    order[0]["action"]["steps"][0]["value"] = "{{bundle}}"
    assert _same_form(details, order) == {"fill_details": "prepare_order"}
    order[0]["action"]["steps"].insert(0, {"op": "navigate", "url": "/shows/{{bundle}}"})  # it opens another page
    assert _same_form(details, order) == {}


def test_two_ways_to_press_one_radio_button_are_one_step():
    """#3: the form's tool sets the group to \"0\", the flow's tool clicks that button; both waitlist tools stayed."""
    site = {"forms": [{"id": "f3", "fields": [{"css_selector": "#guest", "type": "radio", "options": ["0", "1"]},
                                              *({"css_selector": s} for s in ("#name", "#email")),
                                              {"css_selector": "form:has(#guest) select", "type": "select", "options": ["1", "2"]}]}]}
    flow = _waitlist("b", *FROM_FLOW[:-1], ("select", "form select.count", "{{ticket_count}}"), step_ids=["s1"])
    for value, found in (("0", {"a": "b"}), ("1", {})):
        form = _waitlist("a", ("select", "#guest", value), *FROM_FORM[1:])
        assert same_form_tools([form[0], flow[0]], {"a": form[1], "b": flow[1]}, site) == found, value
    form, evidence = _waitlist("a", ("select", "#guest", "0"), *FROM_FORM[1:]), {"a": form[1], "b": flow[1]}
    for extra in ({"id": "f3", "fields": [{"css_selector": "#children", "type": "select", "options": ["0"]}]},   # which list is ticket_count?
                  {"id": "f3", "fields": [{"css_selector": "#guest", "type": "radio", "options": ["1", "0"]}]}):  # another value there
        assert same_form_tools([form[0], flow[0]], evidence, {"forms": [*site["forms"], extra]}) == {}


def test_three_equal_tools_go_into_one():
    tools = [_waitlist(n, *FROM_FORM, step_ids=["s1", "s2"][:i]) for i, n in enumerate("abc")]
    assert _same_form(*tools) == {"a": "c", "b": "c"}
    joined = _Joined(tools=[t for t, _ in tools], evidence={t["name"]: e for t, e in tools}, tool_unit=dict.fromkeys("abc", "u1"))
    into_a = [{"tool": "c", "reason": "the same form", "kept": "a"}]
    assert merge_errors(MergeEdits(drop=into_a), joined, SITE) == ["a and b fill the same fields of the same form; drop a, kept b"]
    assert merge_errors(MergeEdits(drop=[*into_a, {"tool": "b", "reason": "the same form", "kept": "a"}]), joined, SITE) == []


def test_the_merge_must_drop_one_of_two_tools_for_one_form():
    form, flow = _waitlist("join_waitlist", *FROM_FORM), _waitlist("prepare_waitlist", *FROM_FLOW, step_ids=["s1"])
    joined = _Joined(tools=[form[0], flow[0]], evidence={"join_waitlist": form[1], "prepare_waitlist": flow[1]},
                     tool_unit={"join_waitlist": "u1", "prepare_waitlist": "u2"})
    assert "[same form: fills the same fields as prepare_waitlist]" in _merge_table(joined, {**_site_map(), **SITE, "steps": []})
    assert merge_errors(MergeEdits(), joined, SITE) == [
        "join_waitlist and prepare_waitlist fill the same fields of the same form; drop join_waitlist, kept prepare_waitlist"]
    for gone, kept in (("join_waitlist", "prepare_waitlist"), ("prepare_waitlist", "join_waitlist")):
        assert merge_errors(MergeEdits(drop=[{"tool": gone, "reason": "the same form", "kept": kept}]), joined, SITE) == []


def test_a_field_that_a_read_drops_is_not_data_that_it_returns():
    """#4: get_show that picks one field can not take the place of the price read."""
    tools, evidence = _tools()
    tools[1]["action"]["output"] = {"from": "item", "fields": {"show_id": "id"}}
    assert "get_show_seat_price" not in same_data_hints(tools, evidence, _site_map())
