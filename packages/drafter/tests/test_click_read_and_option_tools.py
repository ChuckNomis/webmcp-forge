"""#305: two gaps from the demostore run (#253).

1. review_north_branch_information clicked a <summary> (opens the branch's accordion) and read it, but
   stayed consequential: the click "sent" POST /api/collect, an analytics ping the page also sends on every
   load. A <summary> click only opens or closes its section, so with only such clicks the tool reads.
2. One toggle tool per brand checkbox instead of one tool with a list input.
"""
import copy

import pytest

from webmcp_forge_drafter.validate import validate_scan_result

ASKS = {"consequential": True, "requires_end_user_approval": True, "annotations": {"readOnlyHint": False}}
READ = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "summary#branch-5"},
                                            {"op": "extract", "selector": "div.branches details"}]}


def _request(rid, trigger, method="POST", path="/api/collect"):
    return {"id": rid, "method": method, "url": f"http://localhost:3003{path}", "path_template": path, "query": {},
            "request_headers": {}, "content_type": None, "request_body_sample": None, "status": 0,
            "response_sample": None, "inferred_schema": {"request": None, "response": None},
            "triggered_by": trigger, "auth_required": False, "not_sent": True, "role": "blocked"}


def _tool(example_result, name, action, **safety):
    tool = {"name": name, "description": "Read the Dizengoff branch details on the home page.",
            "input_schema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True},
            "consequential": False, "action": copy.deepcopy(action), "available_on": ["/"]}
    example_result["manifest"]["tools"].append(tool | safety)
    example_result["evidence"][name] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [], "request_ids": [],
                                        "tier_reason": "Recorded steps.", "confidence": 0.9}


def _ping(rid, trigger):
    """A write the explorer's recorder judged the page's own passive ping (#311)."""
    return _request(rid, trigger) | {"passive_ping": True}


def _read_errors(example_result, site_map, action=READ, request=None, pings=3):
    site_map["requests"] += [_request(f"r{90 + i}", f"page_load:p{1 + i}") for i in range(pings)]
    if request:
        site_map["requests"].append(request)
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": action["steps"][0]["selector"],
                          "label": "Dizengoff", "value": "", "page_id": "p1", "navigated_to": None,
                          "request_ids": [request["id"]] if request else []}]
    _tool(example_result, "read_branch", action, **ASKS)
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branch:")]


ONLY_READS = ("read_branch: only reads (every step is on a GET form the scanner rates safe, or opens a <summary> or "
              "accordion section, or sends only an owner-listed read POST); set consequential false, leave requires_end_user_approval out and set annotations.readOnlyHint true")


def test_a_summary_click_and_a_read_is_a_read(example_result, site_map):
    assert ONLY_READS in _read_errors(example_result, site_map)


def test_a_ping_the_page_also_sends_on_load_is_not_the_clicks_write(example_result, site_map):
    errors = _read_errors(example_result, site_map, request=_ping("r99", "step:s1"), pings=0)
    assert ONLY_READS in errors
    assert not [e for e in errors if "sent a write" in e]


@pytest.mark.parametrize("pings", [0, 3])
def test_a_write_the_recorder_did_not_call_a_ping_keeps_the_tool_consequential(pings, example_result, site_map):
    """#311: the recorder's verdict, not a count: the same POST 3 times on page loads proves nothing
    (an old map, or a scanner's)."""
    errors = _read_errors(example_result, site_map, request=_request("r99", "step:s1"), pings=pings)
    assert ONLY_READS not in errors


def test_a_ping_after_a_plain_button_click_still_counts(example_result, site_map):
    """Only a <summary> click is known to do nothing but open its section."""
    button = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "button#branch-5"},
                                                  {"op": "extract", "selector": "div.branches details"}]}
    errors = _read_errors(example_result, site_map, action=button, request=_ping("r99", "step:s1"))
    assert ONLY_READS not in errors


@pytest.mark.parametrize("selector", ["button#branch-5", "summary#a, button#b", "summary.x button",
                                      "details[open] summary + a", "summary-card", "summary "])
def test_only_a_summary_element_counts(selector, example_result, site_map):
    action = {"type": "dom_simulation", "steps": [{"op": "click", "selector": selector},
                                                  {"op": "extract", "selector": "div.branches details"}]}
    assert ONLY_READS not in _read_errors(example_result, site_map, action=action)


@pytest.mark.parametrize("selector", ["details:has(#x) > summary", "summary:nth-of-type(2)", "div.branches summary"])
def test_a_summary_selector_counts(selector, example_result, site_map):
    action = {"type": "dom_simulation", "steps": [{"op": "open", "selector": selector},
                                                  {"op": "extract", "selector": "div.branches details"}]}
    assert ONLY_READS in _read_errors(example_result, site_map, action=action)


# 2. one tool per option of one checkbox group

BRAND_FORM = {
    "id": "f9", "page_id": "p1", "selector": "#filters", "css_selector": "#filters", "native": True,
    "method": "get", "own_method": "GET", "action": "http://localhost:3003/", "own_action": "http://localhost:3003/",
    "submit_selector": None, "submit_css_selector": None, "kind_hint": "search", "risk": "safe", "submitted": False,
    "fields": [{"name": "filter.brand", "label": "Brand", "type": "checkbox", "required": False,
                "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None},
                "options": [b], "placeholder": "", "selector": f"#brand-{i}", "css_selector": f"#brand-{i}"}
               for i, b in enumerate(["oakline", "cedarly", "radius"], 1)],
}
GROUP = '#filters [name="filter.brand"]'


def _option_errors(example_result, site_map, boxes):
    site_map["forms"].append(copy.deepcopy(BRAND_FORM))
    for i in boxes:
        _tool(example_result, f"toggle_brand_{i}", {"type": "dom_simulation",
                                                    "steps": [{"op": "click", "selector": f"#brand-{i}"}]})
        example_result["evidence"][f"toggle_brand_{i}"]["form_ids"] = ["f9"]
    return [e for e in validate_scan_result(example_result, site_map) if "one tool per option" in e]


def test_one_tool_per_box_of_one_group_is_flagged(example_result, site_map):
    errors = _option_errors(example_result, site_map, [1, 2, 3])
    assert errors == [f"toggle_brand_{i}: one tool per option of the checkbox group {GROUP} (toggle_brand_1, "
                      f"toggle_brand_2, toggle_brand_3); make one tool with a `select` step on {GROUP} and a list "
                      "input of the values" for i in (1, 2, 3)]


def test_one_box_tool_alone_is_not_flagged(example_result, site_map):
    assert _option_errors(example_result, site_map, [2]) == []


def test_two_clicks_on_one_box_by_one_tool_is_not_flagged(example_result, site_map):
    site_map["forms"].append(copy.deepcopy(BRAND_FORM))
    _tool(example_result, "toggle_twice", {"type": "dom_simulation", "steps": [
        {"op": "click", "selector": "#brand-1"}, {"op": "click", "selector": "#brand-2"}]})
    assert not [e for e in validate_scan_result(example_result, site_map) if "one tool per option" in e]


# Review round 1


@pytest.mark.parametrize("selector", ["summary[data-x=(] > button", "summary\tbutton", r"summary\-card",
                                      "summary[title='a > b']", "summary/*(*/ > button#delete/*)*/",
                                      "summary\n> button", "summary)"])
def test_selectors_the_parser_cannot_read_prove_nothing(selector, example_result, site_map):
    action = {"type": "dom_simulation", "steps": [{"op": "click", "selector": selector},
                                                  {"op": "extract", "selector": "div.branches details"}]}
    assert ONLY_READS not in _read_errors(example_result, site_map, action=action)


def test_a_risky_action_spelled_without_its_tag_keeps_the_approval(example_result, site_map):
    site_map["actions"].append({"id": "a99", "page_id": "p1", "selector": "#branch-5", "css_selector": "#branch-5",
                                "role": "button", "text": "Delete branch", "risk": "irreversible",
                                "clicked": False, "result": None})
    assert ONLY_READS not in _read_errors(example_result, site_map)


def test_summary_clicks_with_nothing_read_prove_nothing(example_result, site_map):
    action = {"type": "dom_simulation", "steps": [{"op": "click", "selector": "summary#branch-5"}]}
    assert ONLY_READS not in _read_errors(example_result, site_map, action=action)


def test_tools_on_other_pages_are_not_grouped(example_result, site_map):
    site_map["pages"].append(copy.deepcopy(site_map["pages"][0]) | {"id": "p9", "url": "http://localhost:3003/other",
                                                                    "route_template": "/other"})
    site_map["forms"].append(copy.deepcopy(BRAND_FORM) | {"id": "f10", "page_id": "p9", "css_selector": "#colors",
                                                          "selector": "#colors"})
    site_map["forms"][-1]["fields"] = [fld | {"name": "filter.color"} for fld in site_map["forms"][-1]["fields"]]
    errors = _option_errors(example_result, site_map, [1, 2])
    assert all('#colors' not in e for e in errors) and len(errors) == 2


def test_a_tool_that_also_selects_another_box_is_not_one_option(example_result, site_map):
    site_map["forms"].append(copy.deepcopy(BRAND_FORM))
    _tool(example_result, "filter_brands", {"type": "dom_simulation", "steps": [
        {"op": "select", "selector": "#brand-1", "value": "{{oakline}}"}, {"op": "click", "selector": "#brand-2"}]})
    _tool(example_result, "toggle_radius", {"type": "dom_simulation", "steps": [{"op": "click", "selector": "#brand-3"}]})
    assert not [e for e in validate_scan_result(example_result, site_map) if "one tool per option" in e]


def test_two_spellings_of_one_box_are_one_option(example_result, site_map):
    form = copy.deepcopy(BRAND_FORM)
    form["fields"][0]["selector"] = "input#brand-1"
    site_map["forms"].append(form)
    _tool(example_result, "toggle_a", {"type": "dom_simulation", "steps": [{"op": "click", "selector": "input#brand-1"}]})
    _tool(example_result, "toggle_b", {"type": "dom_simulation", "steps": [{"op": "click", "selector": "#brand-1"}]})
    assert not [e for e in validate_scan_result(example_result, site_map) if "one tool per option" in e]


# 3. #363: an Angular accordion header (mat-expansion-panel-header) opens its section like a <summary>

HEADER = "mat-expansion-panel-header#mat-expansion-panel-header-0"
TAX = {"type": "dom_simulation", "steps": [{"op": "extract", "selector": "div.page-summary"},
                                              {"op": "click", "selector": HEADER},
                                              {"op": "extract", "selector": "p.article-text"}]}


def _header_errors(example_result, site_map, also=None, selector=HEADER, ping=True, **safety):
    """Lakeside run 5 (read_tax_information): the header click sent only the Dynatrace ping POST /bf."""
    action = copy.deepcopy(TAX)
    action["steps"][1]["selector"] = selector
    sent = [_request("r99", "step:s1", path="/bf") | {"passive_ping": True, "blocked_reason": "block_origin"}] * ping
    sent += [also] if also else []
    site_map["requests"] += sent
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": selector, "label": "1.", "value": "",
                          "page_id": "p1", "navigated_to": None, "request_ids": [r["id"] for r in sent]}]
    _tool(example_result, "read_tax", action, **safety)
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_tax:")]


def test_an_accordion_header_click_with_only_a_ping_is_a_read(example_result, site_map):
    errors = _header_errors(example_result, site_map, **ASKS)
    assert ONLY_READS.replace("read_branch", "read_tax") in errors


def test_an_accordion_header_ping_is_not_a_write(example_result, site_map):
    assert not [e for e in _header_errors(example_result, site_map) if "sent a write" in e]


def test_a_header_ping_counts_when_the_step_sent_more_than_pings(example_result, site_map):
    """Strict: the ping is excused only when every request of the step is a passive ping."""
    errors = _header_errors(example_result, site_map, also=_request("r98", "step:s1", method="GET", path="/api/x"))
    assert any("sent a write (POST /bf)" in e for e in errors)


def test_a_header_click_that_sent_a_get_proves_no_read(example_result, site_map):
    """Codex review: the strict rule holds for the read proof too, not only for the write."""
    errors = _header_errors(example_result, site_map, also=_request("r98", "step:s1", method="GET", path="/apply"),
                            ping=False, **ASKS)
    assert ONLY_READS.replace("read_branch", "read_tax") not in errors


@pytest.mark.parametrize("selector", ["mat-expansion-panel-header-x#a", "mat-expansion-panel-header#a > button",
                                      "mat-expansion-panel-header·other#a", "mat-expansion-panel-header "])
def test_only_the_header_element_counts(selector, example_result, site_map):
    assert any("sent a write" in e for e in _header_errors(example_result, site_map, selector=selector))


# 4. #552: a plain button click whose only write is the analytics beacon (Lakeside run 12, step s45)

NH_BUTTON = "div.area-filters > section:nth-of-type(3) > button"


def _beacon_errors(example_result, site_map, url, **extra):
    """explore_area_services: the click fetched an icon (r2430) and sent POST /bf (r2431, passive_ping)."""
    icon = _request("r2430", "step:s45", method="GET", path="/assets/images/icons/info.svg") | {
        "status": 200, "not_sent": False, "role": "read"}
    ping = _request("r2431", "step:s45") | {"url": url, "path_template": "/bf", "passive_ping": True,
                                             "blocked_reason": "block_origin"} | extra
    site_map["requests"] += [icon, ping]
    site_map["steps"] = [{"id": "s45", "kind": "click", "css_selector": NH_BUTTON, "label": "Pruning", "value": "",
                          "page_id": "p1", "navigated_to": None, "request_ids": ["r2430", "r2431"]}]
    _tool(example_result, "explore_services", {"type": "dom_simulation", "steps": [{"op": "click", "selector": NH_BUTTON}]})
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("explore_services:")]


def test_a_click_whose_only_write_is_an_analytics_beacon_is_not_consequential(example_result, site_map):
    assert _beacon_errors(example_result, site_map, "https://bf12345abc.bf.dynatrace.com/bf?type=js3") == []


def test_a_passive_ping_to_the_sites_own_host_still_counts_on_a_plain_click(example_result, site_map):
    """Only an analytics host is excused on any click; another proven ping stays a write there (#363 rule)."""
    errors = _beacon_errors(example_result, site_map, "http://localhost:3003/bf")
    assert any("sent a write (POST /bf)" in e for e in errors)


def test_a_graphql_mutation_to_an_analytics_host_still_counts(example_result, site_map):
    """Codex review: a recorded mutation is a write whatever the host."""
    errors = _beacon_errors(example_result, site_map, "https://bf12345abc.bf.dynatrace.com/bf",
                            graphql=[{"operation_name": "DeleteAccount", "operation_type": "mutation"}])
    assert any("sent a write (POST /bf)" in e for e in errors)


GRANT = {"path": "/api/", "body": {"action": "search"}}


@pytest.mark.parametrize(("role", "then", "now", "write"), [
    ("read", [GRANT], [GRANT], False),
    ("read", [GRANT], [GRANT, "/other"], False),             # a wider record keeps the verdict
    ("write", [GRANT], [GRANT], True),
    ("read", [GRANT], [], True),                             # the owner took the grant back
    ("read", ["/api/"], [GRANT], True),                      # narrowed: the whole body was judged by another rule
    ("read", [], [GRANT], True),                             # no grant when the explorer ran
])
def test_a_listed_read_post_a_step_sent_is_no_write(example_result, site_map, role, then, now, write):
    """A chain-store site: typing in the search box sends POST /api/ action=search, which the owner lists in read_posts. It is a
    read only when the explorer marked it read (its whole body) and each grant it had is still in the current record."""
    search = _request("r97", "step:s1", path="/api/") | {
        "role": role, "content_type": "application/x-www-form-urlencoded", "request_body_sample": "action=<typed>"}
    site_map["scan"]["explorer"] = {"permission": {"read_posts": then}}
    site_map["scan"]["read_posts"] = now
    errors = _header_errors(example_result, site_map, also=search, ping=False)
    assert any("sent a write (POST /api/)" in e for e in errors) is write


# A click the loader always asks about (its words say pay): a chain-store site's offers read clicked
# "more about the models on sale in 10 payments", so with consequential false it never ran.

PAY_LINK = 'a[aria-label="more on the models on sale in 10 payments"]'
OFFERS = {"type": "dom_simulation", "steps": [{"op": "extract", "selector": "a.big"},
                                              {"op": "click", "selector": PAY_LINK}]}


def _pay_errors(example_result, site_map, label, **safety):
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": PAY_LINK, "label": label, "value": "",
                          "page_id": "p1", "navigated_to": None, "request_ids": []}]
    _tool(example_result, "view_offers", OFFERS, **safety)
    return [e for e in validate_scan_result(example_result, site_map) if "the loader asks the visitor before" in e]


@pytest.mark.parametrize("label", ["buy a model on sale in 10 payments", "פרטים על מבצע ב-10 תשלומים"])
def test_a_read_tool_may_not_click_what_the_loader_asks_about(label, example_result, site_map):
    errors = _pay_errors(example_result, site_map, label)
    assert len(errors) == 1 and errors[0].startswith(f"view_offers: the loader asks the visitor before the click on {PAY_LINK}")
    assert "drop that step when the tool only reads" in errors[0]


def test_a_tool_that_asks_may_click_it(example_result, site_map):
    assert _pay_errors(example_result, site_map, "buy a model on sale in 10 payments", **ASKS) == []


def test_a_plain_link_is_no_such_click(example_result, site_map):
    assert _pay_errors(example_result, site_map, "more on the models on sale") == []


def test_the_words_of_the_same_element_spelled_another_way_count(example_result, site_map):
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": PAY_LINK.replace('"', "'"),
                          "label": "buy a model on sale", "value": "", "page_id": "p1", "navigated_to": None,
                          "request_ids": []}]
    _tool(example_result, "view_offers", OFFERS)
    assert [e for e in validate_scan_result(example_result, site_map) if "the loader asks the visitor before" in e]


def test_words_on_another_page_than_the_tools_do_not_count(example_result, site_map):
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": PAY_LINK, "label": "buy a model on sale",
                          "value": "", "page_id": "p2", "navigated_to": None, "request_ids": []}]
    _tool(example_result, "view_offers", OFFERS)
    assert not [e for e in validate_scan_result(example_result, site_map) if "the loader asks the visitor before" in e]


def test_a_selector_without_its_tag_still_finds_the_words(example_result, site_map):
    site_map["steps"] = [{"id": "s1", "kind": "click", "css_selector": "a.offer", "label": "buy a model on sale",
                          "value": "", "page_id": "p1", "navigated_to": None, "request_ids": []}]
    _tool(example_result, "view_offers", {"type": "dom_simulation", "steps": [
        {"op": "extract", "selector": "a.big"}, {"op": "click", "selector": ".offer"}]})
    assert [e for e in validate_scan_result(example_result, site_map) if "the loader asks the visitor before" in e]


def test_a_summary_with_pay_words_may_ask_and_is_not_forced_to_read(example_result, site_map):
    """The loader reads a <summary>'s words too: asking is then right, and the proven-read rule keeps out."""
    errors = _read_errors(example_result, site_map)   # summary#branch-5, label "Dizengoff": forced to read
    assert ONLY_READS in errors
    example_result["manifest"]["tools"].pop()
    site_map["steps"][0]["label"] = "pay at the branch"
    _tool(example_result, "read_branch", READ, **ASKS)
    errors = [e for e in validate_scan_result(example_result, site_map) if e.startswith("read_branch:")]
    assert ONLY_READS not in errors and not [e for e in errors if "the loader asks the visitor" in e], errors
