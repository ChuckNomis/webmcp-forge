"""#332: a dom_simulation must not click a link to another page and then go on.

Lakeside's browse_events_list clicked the "all events" link on / first; the page changed, the loader's
run died ("Execution context was destroyed") and its other 5 steps never ran.
"""
import copy

from webmcp_forge_drafter.validate import validate_scan_result

LINK = {"id": "s1", "page_id": "p1", "kind": "click", "css_selector": "section > a.all", "label": "All",
        "value": "", "request_ids": [], "navigated_to": "http://localhost:3003/lobby/"}
FILTER = {"id": "s2", "page_id": "p2", "kind": "click", "css_selector": "button.filter", "label": "Filter",
          "value": "", "request_ids": [], "navigated_to": None}
FLOW = {"id": "fl1", "name": "Browse", "why": "Opened the lobby and its filter.", "task": "t1",
        "start_page": "p1", "steps": ["s1", "s2"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "browse", "type": "dom_simulation", "consequential": True,
                 "description": "Browse.", "inputs": {}, "fixed": ["s1", "s2"], "available_on": ["/"]}}
LINK_FIRST = [{"op": "click", "selector": "section > a.all"}, {"op": "click", "selector": "button.filter"}]
ERROR = ("browse: step section > a.all goes to another page (/lobby) and the tool has steps after it, which "
         "never run on the new page; start the tool on that page instead: available_on [\"/lobby\"] without "
         "this click, or make the click the last step")


def _draft(example_result, site_map, steps, available_on, recorded=(LINK, FILTER)):
    site_map["pages"].append(dict(site_map["pages"][1], id="p9", url="http://localhost:3003/lobby/",
                                  route_template="/lobby/"))
    site_map["steps"], site_map["flows"] = copy.deepcopy(list(recorded)), [copy.deepcopy(FLOW)]
    example_result["manifest"]["tools"].append({
        "name": "browse", "description": "Browse the lobby.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
        "action": {"type": "dom_simulation", "steps": steps}, "available_on": available_on})
    if available_on is None:
        del example_result["manifest"]["tools"][-1]["available_on"]
    example_result["evidence"]["browse"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [], "request_ids": [],
                                            "flow_ids": ["fl1"], "step_ids": ["s1", "s2"],
                                            "tier_reason": "The explorer used the lobby.", "confidence": 0.8}
    return [e for e in validate_scan_result(example_result, site_map) if e.startswith("browse:")]


def test_a_link_click_with_steps_after_it_is_flagged(example_result, site_map):
    assert _draft(example_result, site_map, LINK_FIRST, ["/"]) == [ERROR]


def test_starting_on_the_target_page_without_the_click_is_clean(example_result, site_map):
    assert _draft(example_result, site_map, LINK_FIRST[1:], ["/lobby"]) == []


def test_the_link_click_as_the_last_step_is_clean(example_result, site_map):
    # the filter button was recorded on another page only, so its first click on / is its own error (b30)
    errors = _draft(example_result, site_map, LINK_FIRST[::-1], ["/"])
    assert len(errors) == 1 and errors[0].startswith("browse: step click button.filter was never seen on /")


def test_a_navigate_after_the_click_is_flagged_too(example_result, site_map):
    steps = [LINK_FIRST[0], {"op": "navigate", "url": "http://localhost:3003/lobby/"}, LINK_FIRST[1]]
    assert _draft(example_result, site_map, steps, ["/"]) == [ERROR]


def test_a_tool_with_no_available_on_is_judged_too(example_result, site_map):
    assert _draft(example_result, site_map, LINK_FIRST, None) == [ERROR]


def test_an_extract_recording_of_the_selector_does_not_hide_it(example_result, site_map):
    read = dict(LINK, id="s3", kind="extract", navigated_to=None)
    assert _draft(example_result, site_map, LINK_FIRST, ["/"], recorded=(read, LINK, FILTER)) == [ERROR]


def test_a_click_that_stays_on_its_route_is_clean(example_result, site_map):
    tab = dict(LINK, navigated_to="http://localhost:3003/?tab=2")
    assert _draft(example_result, site_map, LINK_FIRST, ["/"], recorded=(tab, FILTER)) == []


def test_a_click_recorded_on_another_route_only_is_clean(example_result, site_map):
    assert _draft(example_result, site_map, LINK_FIRST, ["/admin"]) == []


def test_a_click_that_sometimes_stays_is_clean(example_result, site_map):
    stay = dict(LINK, id="s3", navigated_to=None)
    assert _draft(example_result, site_map, LINK_FIRST, ["/"], recorded=(LINK, stay, FILTER)) == []


def test_a_click_to_an_item_page_then_another_click_is_flagged(example_result, site_map):
    item = dict(LINK, navigated_to="http://localhost:3003/reservation/3")
    errors = _draft(example_result, site_map, LINK_FIRST, ["/"], recorded=(item, FILTER))
    assert len(errors) == 1 and "goes to another page (/reservation/{id})" in errors[0], errors


def test_a_recording_that_stays_is_not_taken_for_a_departure_of_another(example_result, site_map):
    """Codex round 2: on / it goes to /lobby; on /lobby it only adds ?tab=2. Run on /lobby it stays."""
    on_lobby = dict(LINK, id="s3", page_id="p9", navigated_to="http://localhost:3003/lobby/?tab=2")
    assert _draft(example_result, site_map, LINK_FIRST, ["/lobby"], recorded=(LINK, on_lobby, FILTER)) == []
