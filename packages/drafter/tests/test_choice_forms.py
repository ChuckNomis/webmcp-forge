"""A select step on the scanner's loose choice form (radios of one name, no form, no submit: a region filter)
clicks the radio it chooses, so the form's risk counts as a click's, unless the explorer clicked one of its
options on that page and each click only read (approval._choice_risks)."""
import copy

import pytest

from webmcp_forge_drafter.validate import validate_scan_result

NEEDS = "pick_region: non-GET call or click on a risky control needs consequential and requires_end_user_approval"


def _choice(site_map, risk="mutating"):
    field = {"name": "region", "label": "North", "type": "radio", "required": False,
             "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None},
             "options": ["North", "South"], "placeholder": "", "selector": '[aria-label="North"]',
             "css_selector": '[name="region"]'}
    site_map["forms"].append({"id": "f90", "page_id": "p1", "selector": "#regions", "css_selector": "#regions",
                              "native": False, "method": None, "action": None, "fields": [field],
                              "submit_selector": None, "submit_css_selector": None, "kind_hint": "unknown",
                              "risk": risk, "submitted": False})


def _request(rid, method="POST", **extra):
    return {"id": rid, "method": method, "url": "http://localhost:3003/api/prefs", "path_template": "/api/prefs",
            "query": {}, "request_headers": {}, "content_type": None, "request_body_sample": None, "status": 200,
            "response_sample": None, "inferred_schema": {"request": None, "response": None},
            "triggered_by": "step:s1", "auth_required": False} | extra


def _click(sid, label, rids, selector='input[data-cat="1"]'):
    return {"id": sid, "kind": "click", "css_selector": selector, "label": label, "value": "", "page_id": "p1",
            "navigated_to": None, "request_ids": rids}


def _errors(example_result, site_map, clicked=None, steps=None, enum=("North", "South")):
    _choice(site_map)
    if clicked is not None:
        site_map["requests"].append(clicked)
    site_map["steps"] = steps if steps is not None else (
        [_click("s1", "North", [clicked["id"]]), _click("s2", "South", [clicked["id"]], 'input[data-cat="2"]')]
        if clicked is not None else [])
    example_result["manifest"]["tools"].append({
        "name": "pick_region", "description": "Show the branches of one region.",
        "input_schema": {"type": "object", "properties": {"region": {"type": "string", **({"enum": list(enum)} if enum else {})}},
                         "required": ["region"]},
        "annotations": {"readOnlyHint": False}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": '[name="region"]', "value": "{{region}}"}]}})
    example_result["evidence"]["pick_region"] = {"page_ids": ["p1"], "form_ids": ["f90"], "action_ids": [],
                                                 "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("pick_region:")]


def test_a_choice_with_no_proof_asks_first(example_result, site_map):
    # Codex review: a Dark/Light choice whose change handler posts a saved setting must not run without asking
    assert NEEDS in _errors(example_result, site_map)


def test_a_click_on_an_option_that_sent_a_write_asks_first(example_result, site_map):
    assert NEEDS in _errors(example_result, site_map, _request("r90"))


@pytest.mark.parametrize("read", [{"method": "GET"}, {"passive_ping": True}])
def test_a_click_on_each_option_that_only_read_is_a_read(read, example_result, site_map):
    assert NEEDS not in _errors(example_result, site_map, _request("r90", **read))


def test_a_stopped_post_to_another_site_is_no_proof(example_result, site_map):
    # Codex review: the guard stops a POST to another site in the explorer; the loader would send it
    stopped = _request("r90", url="https://outside.example/api/prefs", blocked_reason="block_origin", role="blocked")
    assert NEEDS in _errors(example_result, site_map, stopped)


def test_an_option_nobody_clicked_is_not_proven(example_result, site_map):
    # Codex review: North read, South (also in the enum) may post a setting
    site_map["requests"].append(_request("r90", method="GET"))
    assert NEEDS in _errors(example_result, site_map, steps=[_click("s1", "North", ["r90"])])


def test_a_choice_with_no_enum_is_not_proven(example_result, site_map):
    site_map["requests"].append(_request("r90", method="GET"))
    steps = [_click("s1", "North", ["r90"]), _click("s2", "South", ["r90"])]
    assert NEEDS in _errors(example_result, site_map, steps=steps, enum=None)   # any value: no proof


def test_a_link_with_the_options_label_is_no_proof(example_result, site_map):
    # Codex review: a link "North" with no requests is not a click on the radio
    steps = [_click("s1", "North", [], "a.north-nav"), _click("s2", "South", [], "a.south-nav")]
    assert NEEDS in _errors(example_result, site_map, steps=steps)


def test_clicks_on_the_radios_that_send_nothing_are_a_read(example_result, site_map):
    steps = [_click("s1", "North", []), _click("s2", "South", [], 'input[data-cat="2"]')]
    assert NEEDS not in _errors(example_result, site_map, steps=steps)


def _clicking_read(example_result, site_map, steps_extra=(), clicks=('input[data-cat="1"]', 'input[data-cat="2"]')):
    """A no-input read that clicks each region and reads the list: the explorer's design on a chain-store site."""
    _choice(site_map)
    site_map["requests"].append(_request("r90", method="GET"))
    site_map["steps"] = [_click("s1", "North", ["r90"]), _click("s2", "South", ["r90"], 'input[data-cat="2"]'),
                         {**_click("s3", "branches", []), "kind": "extract", "css_selector": "li.branch"}]
    steps = []
    for sel in clicks:
        steps += [{"op": "click", "selector": sel}, {"op": "extract", "selector": "li.branch"}]
    example_result["manifest"]["tools"].append({
        "name": "read_branches", "description": "Read the branches of each region.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": False}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": steps + list(steps_extra)}})
    example_result["evidence"]["read_branches"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [],
                                                   "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    return example_result["manifest"]["tools"][-1]


def _tool(doc, name="read_branches"):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == name)


def test_clicks_on_each_choice_become_one_choice_input(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    notes = fix_choice_reads(example_result, site_map)
    tool = _tool(example_result)
    assert tool["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]
    assert tool["action"]["steps"] == [{"op": "select", "selector": '[name="region"]', "value": "{{region}}"},
                                       {"op": "extract", "selector": "li.branch"}]
    assert notes and notes[0].startswith("code: read_branches:") and notes[0] in example_result["review_notes"]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branches:")] == []


def _east(example_result, site_map, method="GET"):
    """The model's tool clicks North and South; the explorer also clicked East on that page."""
    _clicking_read(example_result, site_map)
    site_map["forms"][-1]["fields"][0]["options"] = ["North", "South", "East"]
    site_map["requests"].append(_request("r91", method=method))
    site_map["steps"].append(_click("s4", "East", ["r91"], 'input[data-cat="3"]'))


def test_a_choice_the_explorer_also_clicked_joins_the_input(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _east(example_result, site_map)
    fix_choice_reads(example_result, site_map)
    assert _tool(example_result)["input_schema"]["properties"]["region"]["enum"] == ["North", "South", "East"]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branches:")] == []


def test_a_choice_the_explorer_clicked_that_wrote_stays_out(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _east(example_result, site_map, method="POST")
    fix_choice_reads(example_result, site_map)
    assert _tool(example_result)["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]


def test_a_choice_that_wrote_on_another_page_of_the_tool_stays_out(example_result, site_map):
    """Codex review: East only read on the cited page and wrote on the tool's other page."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _east(example_result, site_map)
    tool = _tool(example_result)
    tool["available_on"] = ["/", "/branches"]
    example_result["evidence"]["read_branches"]["form_ids"] = ["f90"]   # cites the first page's form only
    other = copy.deepcopy(site_map["forms"][-1])
    other["id"], other["page_id"] = "f91", "p9"
    site_map["forms"].append(other)
    site_map["pages"].append({**copy.deepcopy(site_map["pages"][0]), "id": "p9", "url": "http://localhost:3003/branches",
                              "route_template": "/branches"})
    site_map["requests"].append(_request("r92"))
    site_map["steps"] += [{**_click(s, lab, rid, sel), "page_id": "p9"} for s, lab, rid, sel in
                          [("s5", "North", ["r90"], 'input[data-cat="11"]'), ("s6", "South", ["r90"], 'input[data-cat="12"]'),
                           ("s7", "East", ["r92"], 'input[data-cat="13"]')]]   # other selectors there, as on the chain-store site
    notes = fix_choice_reads(example_result, site_map)
    assert "East" not in (_tool(example_result)["input_schema"].get("properties", {}).get("region") or {}).get("enum", [])
    assert not any("the explorer clicked" in n for n in notes)


def _two_filter_pages(example_result, site_map, other_options=("North", "South")):
    """The model joined the clicks of two filter pages into one tool listed on both (chain-store run b36): North is
    data-cat 1 on the first page and data-cat 11 on the second."""
    _clicking_read(example_result, site_map, clicks=('input[data-cat="1"]', 'input[data-cat="2"]',
                                                     'input[data-cat="11"]', 'input[data-cat="12"]'))
    tool = _tool(example_result)
    tool["available_on"] = ["/", "/branches"]
    other = copy.deepcopy(site_map["forms"][-1])
    other["id"], other["page_id"] = "f91", "p9"
    other["fields"][0]["options"] = list(other_options)
    site_map["forms"].append(other)
    site_map["pages"].append({**copy.deepcopy(site_map["pages"][0]), "id": "p9", "url": "http://localhost:3003/branches",
                              "route_template": "/branches"})
    site_map["steps"] += [{**_click(sid, lab, ["r90"], sel), "page_id": "p9"} for sid, lab, sel in
                          [("s5", "North", 'input[data-cat="11"]'), ("s6", "South", 'input[data-cat="12"]')]]
    return tool


def test_the_same_choice_on_two_pages_of_the_tool_becomes_one_input(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _two_filter_pages(example_result, site_map)
    assert fix_choice_reads(example_result, site_map)
    tool = _tool(example_result)
    assert tool["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]
    assert tool["action"]["steps"][0] == {"op": "select", "selector": '[name="region"]', "value": "{{region}}"}
    assert tool["available_on"] == ["/", "/branches"]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branches:")] == []


def test_a_choice_that_wrote_on_the_second_page_stays_a_click_tool(example_result, site_map):
    """Codex review: the evidence cites the first page's form only, and South wrote on the second page."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _two_filter_pages(example_result, site_map)
    example_result["evidence"]["read_branches"]["form_ids"] = ["f90"]
    site_map["requests"].append(_request("r94"))
    next(st for st in site_map["steps"] if st["id"] == "s6")["request_ids"] = ["r94"]
    assert fix_choice_reads(example_result, site_map) == []


def test_two_pages_with_other_options_change_nothing(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _two_filter_pages(example_result, site_map, other_options=("North", "South", "East"))
    assert fix_choice_reads(example_result, site_map) == []


def _with_plain_read(example_result, site_map, options=("All", "North", "South"), plain_extract=None):
    """read_branches becomes a choice of every region, "All" too; show_north only reads the list as it is."""
    _clicking_read(example_result, site_map, clicks=('input[data-cat="1"]', 'input[data-cat="2"]', 'input[data-cat="3"]'))
    site_map["forms"][-1]["fields"][0]["options"] = list(options)
    site_map["steps"].append(_click("s4", "All", ["r90"], 'input[data-cat="3"]'))
    example_result["manifest"]["tools"].append({
        "name": "show_north", "description": "Show the branches of the North region.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": True}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [plain_extract or {"op": "extract", "selector": "li.branch"}]}})
    example_result["evidence"]["show_north"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [],
                                                "request_ids": [], "tier_reason": "x", "confidence": 0.9}


def _names(doc):
    return [t["name"] for t in doc["manifest"]["tools"]]


def test_a_plain_read_of_what_a_full_choice_reads_is_dropped(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _with_plain_read(example_result, site_map)
    notes = fix_choice_reads(example_result, site_map)
    assert "show_north" not in _names(example_result) and "show_north" not in example_result["evidence"]
    assert any(n.startswith("code: dropped show_north: it only read what read_branches reads") for n in notes)


@pytest.mark.parametrize("case", ["an option nobody clicked", "no all option", "other attributes", "a page without the field"])
def test_a_plain_read_stays(case, example_result, site_map):
    """Codex review: the choice must show every state of the list, the list as the page first shows it too,
    return the same data, and be on each page of the plain read."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _with_plain_read(example_result, site_map,
                     options=(("All", "North", "South", "East") if case == "an option nobody clicked" else
                              ("Upper", "North", "South") if case == "no all option" else ("All", "North", "South")),
                     plain_extract=({"op": "extract", "selector": "li.branch", "attributes": ["data-id"]}
                                    if case == "other attributes" else None))
    if case == "a page without the field":
        for name in ("read_branches", "show_north"):
            next(t for t in example_result["manifest"]["tools"] if t["name"] == name)["available_on"] = ["/", "/admin"]
    fix_choice_reads(example_result, site_map)
    assert "show_north" in _names(example_result)


def test_the_flow_of_a_dropped_plain_read_gets_a_skip_by_its_target_only(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    from webmcp_forge_drafter.validate.common import CODE_RULE_SKIP, _skip_texts
    _with_plain_read(example_result, site_map)
    example_result["evidence"]["show_north"]["flow_ids"] = ["fl7"]
    fix_choice_reads(example_result, site_map)
    skip = next(sk for sk in example_result["skipped"] if sk["target"] == "fl7")
    assert "read_branches" in skip["reason"] and skip["reason"].endswith(CODE_RULE_SKIP)
    assert "fl7" in _skip_texts(example_result) and not any("read one state" in t for t in _skip_texts(example_result))


def test_the_whole_draft_drops_a_plain_read_of_another_unit(example_result, site_map):
    """Codex review: in the unit flow the two reads can come from two units; settle_leftovers sees both."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    from webmcp_forge_drafter.leftovers import settle_leftovers
    _with_plain_read(example_result, site_map)
    plain = example_result["manifest"]["tools"].pop()
    fix_choice_reads(example_result, site_map)                # the choice read's unit alone
    example_result["manifest"]["tools"].append(plain)         # joined with the other unit
    notes = settle_leftovers(example_result, site_map)
    assert "show_north" not in _names(example_result) and any("dropped show_north" in n for n in notes)


def test_the_note_says_the_explorer_clicked_the_added_choice(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _east(example_result, site_map)
    notes = fix_choice_reads(example_result, site_map)
    assert notes and "the choices the explorer clicked, North, South, East became the input" in notes[0]


@pytest.mark.parametrize("case", ["one click", "a fill", "unknown click"])
def test_other_tools_stay_as_they_are(case, example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _clicking_read(example_result, site_map, clicks=(('input[data-cat="1"]',) if case == "one click" else
                                                            ('input[data-cat="1"]', "a.more") if case == "unknown click"
                                                            else ('input[data-cat="1"]', 'input[data-cat="2"]')),
                          steps_extra=([{"op": "fill", "selector": "#q", "value": "x"}] if case == "a fill" else []))
    if case == "consequential":
        tool["consequential"] = True
    before = repr(tool)
    assert fix_choice_reads(example_result, site_map) == []
    assert repr(_tool(example_result)) == before


@pytest.mark.parametrize("wrote", [False, True])
def test_a_write_made_of_proven_choice_clicks_becomes_a_choice_read(wrote, example_result, site_map):
    """Chain-store run b41: the model made the region clicks a write, so the loader asked "Allow?"; with proof that
    each click only read, it is a read with one choice input, offered only where the radios are."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _clicking_read(example_result, site_map)
    tool.update(consequential=True, requires_end_user_approval=True, approval={"summary": "Read each region."},
                available_on=["/", "/about"])
    if wrote:
        site_map["requests"][-1] = _request("r90")  # a POST: no proof
    before = repr(tool)
    notes = fix_choice_reads(example_result, site_map)
    if wrote:
        assert notes == [] and repr(_tool(example_result)) == before
        return
    new = _tool(example_result)
    assert new["consequential"] is False and new["annotations"]["readOnlyHint"] is True and "approval" not in new
    assert new["available_on"] == ["/"]  # /about has no region radios
    assert new["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]
    assert "it is a read (no approval asked)" in notes[0]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branches:")] == []


def test_a_write_made_a_choice_read_never_gets_a_wider_route(example_result, site_map):
    """Codex review: the page's route is /branches/{slug}; the tool listed /branches/north only, so it keeps it."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _clicking_read(example_result, site_map)
    site_map["pages"][0].update(route_template="/branches/{slug}", url="http://localhost:3003/branches/north")
    tool.update(consequential=True, requires_end_user_approval=True, approval={"summary": "Read each region."},
                available_on=["/branches/north"])
    fix_choice_reads(example_result, site_map)
    new = _tool(example_result)
    assert new["consequential"] is False and new["available_on"] == ["/branches/north"]


def test_a_write_that_clicks_buttons_with_choice_labels_stays_a_write(example_result, site_map):
    """Codex review: button#north and button#south share the radios' labels but are other controls."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _clicking_read(example_result, site_map, clicks=("button#north", "button#south"))
    site_map["steps"] += [_click("s8", "North", [], "button#north"), _click("s9", "South", [], "button#south")]
    tool.update(consequential=True, requires_end_user_approval=True, approval={"summary": "Read each region."})
    before = repr(tool)
    assert fix_choice_reads(example_result, site_map) == []
    assert repr(_tool(example_result)) == before


def test_a_choice_that_sent_a_write_stays_a_click_tool(example_result, site_map):
    """The validator's choice rule refuses a select whose clicks wrote: code changes nothing."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    site_map["requests"][-1] = _request("r90")   # a POST, not a read
    assert fix_choice_reads(example_result, site_map) == []


def test_a_label_two_options_share_changes_nothing(example_result, site_map):
    """Codex review: options 1 and 2 both labelled North; the click can not say which value it chose."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    field = site_map["forms"][-1]["fields"][0]
    field["options"], field["option_labels"] = ["1", "2"], ["North", "North"]
    assert fix_choice_reads(example_result, site_map) == []


def test_values_keep_their_labels_and_distinct_reads_stay(example_result, site_map):
    """Codex review: opaque values say their labels; a read with attributes is not merged with a plain one."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    field = site_map["forms"][-1]["fields"][0]
    field["options"], field["option_labels"] = ["1", "2"], ["North", "South"]
    fix_choice_reads(example_result, site_map)
    tool = _tool(example_result)
    prop = tool["input_schema"]["properties"]["region"]
    assert prop["enum"] == ["1", "2"] and prop["description"] == "One of: 1 (North), 2 (South)"


def test_a_choice_selector_also_on_another_filter_page_still_becomes_an_input(example_result, site_map):
    """`input[data-cat="all"]` is on the outlet page and the service page: only the tool's own page counts."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    other = next(p for p in site_map["pages"] if p["route_template"] != "/")
    site_map["forms"].append(copy.deepcopy(site_map["forms"][-1]) | {"id": "f91", "page_id": other["id"]})
    site_map["steps"] += [{**_click("s8", "North", ["r90"], 'input[data-cat="9"]'), "page_id": other["id"]},
                          {**_click("s9", "South", ["r90"], 'input[data-cat="2"]'), "page_id": other["id"]}]
    assert fix_choice_reads(example_result, site_map)
    assert _tool(example_result)["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]


@pytest.mark.parametrize("route", ["/", "/{page}"])
def test_the_own_route_matches_by_route_rules_not_by_text(route, example_result, site_map):
    """A placeholder or another spelling of the tool's route still counts its page's clicks."""
    from webmcp_forge_drafter.choice_reads import _group
    tool = _clicking_read(example_result, site_map)
    page = next(p for p in site_map["pages"] if p["id"] == "p1")
    page["route_template"] = "/{slug}" if route == "/{page}" else page["route_template"]
    tool["available_on"] = [route]
    assert _group(tool, site_map) is not None


def _only_choose(example_result, site_map, selector='[name="region"]', risk="safe"):
    _choice(site_map, risk=risk)
    example_result["manifest"]["tools"].append({
        "name": "pick_region", "description": "Choose a region.",
        "input_schema": {"type": "object", "properties": {"region": {"type": "string", "enum": ["North"]}},
                         "required": ["region"]},
        "annotations": {"readOnlyHint": False}, "consequential": False, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "select", "selector": selector, "value": "{{region}}"}]}})
    example_result["evidence"]["pick_region"] = {"page_ids": ["p1"], "form_ids": ["f90"], "action_ids": [],
                                                 "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    return lambda: any(e.startswith("pick_region: it only chooses in a filter")
                       for e in validate_scan_result(example_result, site_map))


@pytest.mark.parametrize("selector", ['[name="region"]', 'input[name="region"]'])
def test_a_tool_that_only_chooses_in_a_filter_and_reads_nothing_is_an_error(selector, example_result, site_map):
    refused = _only_choose(example_result, site_map, selector)
    assert refused()
    example_result["manifest"]["tools"][-1]["action"]["steps"].append({"op": "extract", "selector": '[name="region"]'})
    assert not refused()


def test_a_choice_that_may_save_a_setting_is_not_called_a_filter(example_result, site_map):
    # no click proves the choice only reads: it may save Dark/Light, which an approved tool may do
    assert not _only_choose(example_result, site_map, risk="mutating")()


def test_a_text_box_of_a_form_with_no_submit_is_not_a_filter(example_result, site_map):
    refused = _only_choose(example_result, site_map)
    site_map["forms"][-1]["fields"][0]["type"] = "text"
    assert not refused()


def test_a_form_on_another_page_does_not_change_the_answer(example_result, site_map):
    refused = _only_choose(example_result, site_map)
    other = next(p for p in site_map["pages"] if p["route_template"] != "/")
    site_map["forms"].append(copy.deepcopy(site_map["forms"][-1]) | {"id": "f91", "page_id": other["id"], "native": True,
                                                                      "submit_selector": "#send"})
    assert refused()


def test_a_filter_clicked_on_one_page_only_gets_an_experiment_on_the_other(example_result, site_map):
    """Chain-store site b22: the region radios were clicked on the outlet page only; the service page gets a request."""
    from webmcp_forge_drafter.agent import filter_experiments
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _clicking_read(example_result, site_map)
    fix_choice_reads(example_result, site_map)
    other = next(p for p in site_map["pages"] if p["route_template"] != "/")
    site_map["forms"].append(copy.deepcopy(site_map["forms"][-1]) | {"id": "f91", "page_id": other["id"]})
    asks = filter_experiments(example_result, site_map)
    assert [(a["target"]["url"], a["evidence"]) for a in asks] == [(other["url"], [{"form_id": "f91"}])]
    assert "click each choice of region (North, South)" in asks[0]["reason"] and "sends nothing" not in asks[0]["reason"]
    site_map["steps"].append({**_click("s8", "South", [], "a.south-nav"), "page_id": other["id"]})
    assert filter_experiments(example_result, site_map)          # a link with the label is no click on the filter
    site_map["steps"].append({**_click("s9", "South", ["r90"]), "page_id": other["id"]})
    assert filter_experiments(example_result, site_map) == []


def test_a_filter_experiment_joins_the_models_request_for_the_same_page(example_result, site_map):
    from webmcp_forge_drafter.agent import _with_scan
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    from webmcp_forge_drafter.models import DraftResult
    from webmcp_forge_drafter.models import TokenUsage
    _clicking_read(example_result, site_map)
    fix_choice_reads(example_result, site_map)
    other = next(p for p in site_map["pages"] if p["route_template"] != "/")
    site_map["forms"].append(copy.deepcopy(site_map["forms"][-1]) | {"id": "f91", "page_id": other["id"]})
    asks = [{"kind": "explore", "target": {"url": f"/{other['url'].split('/', 3)[3]}"}, "reason": "read the hours",
             "evidence": [{"page": other["route_template"]}]}] + [
            {"kind": "explore", "target": {"url": f"/x{i}"}, "reason": "x", "evidence": [{"page": "/"}]} for i in range(6)]
    example_result["rescan_requests"] = asks
    draft = DraftResult.model_validate({k: example_result[k] for k in DraftResult.model_fields if k in example_result})
    doc = _with_scan(draft, site_map, "m", TokenUsage(input_tokens=0, output_tokens=0))
    first = doc["rescan_requests"][0]
    assert first["reason"].startswith("read the hours Also: On this page") and {"form_id": "f91"} in first["evidence"]
    assert sum(r["target"] == first["target"] for r in doc["rescan_requests"]) == 1


def _read_only_pick(example_result, site_map, read):
    _errors(example_result, site_map, _request("r90", **read))
    tool = example_result["manifest"]["tools"][-1]
    tool["action"]["steps"].append({"op": "extract", "selector": "#regions"})
    return tool


@pytest.mark.parametrize("read, ok", [({"method": "GET"}, True), ({}, False)])
def test_a_proven_choice_cited_in_the_evidence_is_no_write(read, ok, example_result, site_map):
    # chain-store site b27: the region filter's loose form, cited in the evidence, made a proven read a write
    tool = _read_only_pick(example_result, site_map, read)
    tool["annotations"]["readOnlyHint"] = True
    errors = [e for e in validate_scan_result(example_result, site_map) if "readOnlyHint true" in e]
    assert (errors == []) is ok


@pytest.mark.parametrize("read, ok", [({"method": "GET"}, True), ({}, False)])
def test_a_consequential_proven_choice_read_becomes_a_read(read, ok, example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _read_only_pick(example_result, site_map, read)
    tool.update(consequential=True, requires_end_user_approval=True,
                approval={"summary": "Show {{region}}.", "terms": ["region"]})
    notes = fix_choice_reads(example_result, site_map)
    tool = example_result["manifest"]["tools"][-1]
    assert bool(notes) is ok and (tool["consequential"] is False) is ok
    if ok:
        assert tool["annotations"]["readOnlyHint"] is True and "approval" not in tool


def _promoted(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = example_result["manifest"]["tools"][-1]
    tool.update(consequential=True, requires_end_user_approval=True,
                approval={"summary": "Show {{region}}.", "terms": ["region"]})
    return bool(fix_choice_reads(example_result, site_map))


def test_a_wait_for_on_an_element_the_explorer_clicked_is_no_write(example_result, site_map):
    """Chain-store run b35: the tool waits for the map before it reads it; the explorer's own clicks on the map sent
    POSTs to the map host. A wait_for only waits (the loader's READING_OPS), so the choice read is still a read."""
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    tool["action"]["steps"].insert(1, {"op": "wait_for", "selector": "#map"})
    site_map["requests"].append(_request("r93", url="http://localhost:3003/api/viewport"))
    site_map["steps"].append(_click("s9", "map", ["r93"], "#map"))
    assert _promoted(example_result, site_map)
    assert example_result["manifest"]["tools"][-1]["consequential"] is False
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("pick_region:")] == []


def test_a_same_choice_on_another_page_of_the_tool_that_wrote_is_no_read(example_result, site_map):
    # Codex review: the cited form was proven, but the same selector on a sibling page of the tool sent a write
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    tool["available_on"] = ["/", "/admin"]
    sibling = copy.deepcopy(site_map["forms"][-1]) | {"id": "f91", "page_id": "p3"}
    site_map["forms"].append(sibling)
    site_map["requests"].append(_request("r91"))
    site_map["steps"] += [{**_click("s3", "North", ["r91"]), "page_id": "p3"}]
    assert not _promoted(example_result, site_map)


def test_one_proven_radio_does_not_clear_a_form_with_another_field(example_result, site_map):
    _read_only_pick(example_result, site_map, {"method": "GET"})
    form = site_map["forms"][-1]
    form["fields"].append({**copy.deepcopy(form["fields"][0]), "name": "note", "type": "text",
                           "css_selector": '[name="note"]', "options": None})
    assert not _promoted(example_result, site_map)


def test_an_irreversible_choice_stays_a_write(example_result, site_map):
    _read_only_pick(example_result, site_map, {"method": "GET"})
    site_map["forms"][-1]["risk"] = "irreversible"
    assert not _promoted(example_result, site_map)


def test_a_get_the_guard_stopped_as_irreversible_is_no_proof(example_result, site_map):
    _read_only_pick(example_result, site_map, {"method": "GET", "blocked_reason": "block_irreversible",
                                               "role": "blocked", "status": 0})
    assert not _promoted(example_result, site_map)


def test_a_tool_that_reads_before_its_last_choice_is_not_promoted(example_result, site_map):
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    tool["action"]["steps"].reverse()  # extract, then select: it reads the old list
    assert not _promoted(example_result, site_map)


def _native_sibling(site_map, selector='[name="region"]'):
    native = copy.deepcopy(site_map["forms"][-1]) | {"id": "f92", "page_id": "p3", "native": True, "method": "POST"}
    native["fields"][0]["css_selector"] = selector
    site_map["forms"].append(native)
    site_map["requests"].append(_request("r92"))
    site_map["steps"] += [{**_click("s4", "North", ["r92"], "input#native-north"), "page_id": "p3"}]


@pytest.mark.parametrize("selector", ['[name="region"]', "#native-north"])
def test_a_native_radio_the_select_reaches_on_a_tool_page_blocks_the_promotion(selector, example_result, site_map):
    # Codex re-review: no cited form, a native POST radio of the same name on the tool's other page
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    tool["available_on"] = ["/admin"]
    example_result["evidence"]["pick_region"]["form_ids"] = []
    _native_sibling(site_map, selector)
    assert not _promoted(example_result, site_map)


def test_a_get_the_guard_stopped_as_a_logout_is_no_proof(example_result, site_map):
    _read_only_pick(example_result, site_map, {"method": "GET", "url": "http://localhost:3003/logout",
                                               "blocked_reason": "block_logout", "role": "blocked", "status": 0})
    assert not _promoted(example_result, site_map)


def test_a_choice_that_is_not_text_is_not_promoted(example_result, site_map):
    # Codex re-review: Python proves "True", the loader's String(true) clicks the "true" radio
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    site_map["forms"][-1]["fields"][0]["options"] = ["True", "true"]
    site_map["steps"] = [_click("s1", "True", ["r90"])]
    tool["input_schema"]["properties"]["region"] = {"type": "boolean", "enum": [True]}
    assert not _promoted(example_result, site_map)
    tool["input_schema"]["properties"]["region"] = {"type": "string", "enum": ["True"]}
    assert _promoted(example_result, site_map)  # the same proof for the text value promotes


def test_a_value_with_no_proof_is_left_out_of_the_promoted_choice(example_result, site_map):
    tool = _read_only_pick(example_result, site_map, {"method": "GET"})
    tool["input_schema"]["properties"]["region"]["enum"] = ["North", "South", "West"]
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool.update(consequential=True, requires_end_user_approval=True,
                approval={"summary": "Show {{region}}.", "terms": ["region"]})
    notes = fix_choice_reads(example_result, site_map)
    tool = example_result["manifest"]["tools"][-1]
    assert tool["consequential"] is False and "West" in notes[0]
    assert tool["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]


def test_a_choice_proven_on_one_page_only_leaves_the_read_the_other_choices(example_result, site_map):
    """A chain-store site: the explorer clicked "All" on the first of the two filter pages only, so the whole tool
    stayed a click tool with no input. Now the regions become the input and "All" stays out."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _two_filter_pages(example_result, site_map, other_options=("North", "South", "All"))
    site_map["forms"][-2]["fields"][0]["options"] = ["North", "South", "All"]
    site_map["steps"].append(_click("s7", "All", ["r90"], 'input[data-cat="3"]'))
    tool["action"]["steps"] = [st for sel in ("1", "2", "3") for st in (
        {"op": "click", "selector": f'input[data-cat="{sel}"]'}, {"op": "extract", "selector": "li.branch"})]
    notes = fix_choice_reads(example_result, site_map)
    assert _tool(example_result)["input_schema"]["properties"]["region"]["enum"] == ["North", "South"]
    assert "the choices All had no proof" in notes[0]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branches:")] == []


def test_a_choice_that_wrote_on_the_one_page_it_was_clicked_on_keeps_the_clicks(example_result, site_map):
    """Codex review: "All" sent a POST on the first page and nobody clicked it on the second one."""
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    tool = _two_filter_pages(example_result, site_map, other_options=("North", "South", "All"))
    site_map["forms"][-2]["fields"][0]["options"] = ["North", "South", "All"]
    site_map["requests"].append(_request("r95"))
    site_map["steps"].append(_click("s7", "All", ["r95"], 'input[data-cat="3"]'))
    tool["action"]["steps"] = [st for sel in ("1", "2", "3") for st in (
        {"op": "click", "selector": f'input[data-cat="{sel}"]'}, {"op": "extract", "selector": "li.branch"})]
    assert fix_choice_reads(example_result, site_map) == []


def _jump_read(example_result, site_map, read="A bike in 60 payments | Helmets", **action):
    """A click on a link "#sales" with money words, then a read of the offers: the loader asked "Allow?"."""
    link = 'a[aria-label="Models on sale: pay in 60 payments"]'
    site_map["actions"].append({"id": "a90", "page_id": "p1", "selector": link[1:], "css_selector": link[1:],
                                "role": "link", "text": "Details", "risk": "safe", "clicked": True,
                                "result": {"navigated_to": None, "request_ids": [], "dom_changed": True},
                                "fallback_css_selectors": ['a[href="#sales"]']} | action)
    site_map["pages"][0]["text_excerpt"] = "Sales\nDetails\nA bike in\n60 payments\nHelmets"
    site_map["steps"] = [_click("s1", "Models on sale: pay in 60 payments", [], link),
                         {**_click("s2", "offers", []), "kind": "extract", "css_selector": "li.offer", "value": read}]
    example_result["manifest"]["tools"].append({
        "name": "view_offers", "description": "View the offers on the sales page.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
        "annotations": {"readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
        "approval": {"summary": "Show the offers."}, "available_on": ["/"],
        "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": link},
                                                       {"op": "extract", "selector": "li.offer"}]}})
    example_result["evidence"]["view_offers"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [],
                                                 "request_ids": [], "tier_reason": "x", "confidence": 0.9}


def test_a_read_that_first_clicks_a_jump_link_loses_the_click_and_the_question(example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _jump_read(example_result, site_map)
    notes = fix_choice_reads(example_result, site_map)
    tool = _tool(example_result, "view_offers")
    assert tool["action"]["steps"] == [{"op": "extract", "selector": "li.offer"}]
    assert tool["consequential"] is False and tool["annotations"]["readOnlyHint"] is True and "approval" not in tool
    assert notes == ["code: view_offers: its clicks only jump to a place on the same page, so they were left out and it "
                     "is a read (no approval asked)"]
    assert [e for e in validate_scan_result(example_result, site_map) if e.startswith("view_offers:")] == []


@pytest.mark.parametrize("action", [
    {"read": "An offer that only shows after the click"}, {"read": ""}, {"fallback_css_selectors": ['a[href="/pay"]']}, {"fallback_css_selectors": ['a[href="#"]']}, {"role": "tab"},
    {"risk": "mutating"}, {"result": {"navigated_to": None, "request_ids": ["r1"], "dom_changed": True}}])
def test_a_click_that_may_do_more_than_jump_stays(action, example_result, site_map):
    from webmcp_forge_drafter.choice_reads import fix_choice_reads
    _jump_read(example_result, site_map, **action)
    assert fix_choice_reads(example_result, site_map) == []
    assert _tool(example_result, "view_offers")["consequential"] is True
