"""#244: a tool that clicks into one item page and reads it works only for that item.

Homestore's read_furniture_product clicked the 96th product card on /collections/furniture and read
/products/2222905729: always the COPPER table. It must be a read on the item page instead
(available_on /products/{id}, extract steps only), which works for any product.
"""
import copy

from webmcp_forge_drafter.validate import validate_scan_result

STEPS = [
    {"id": "s1", "page_id": "p1", "kind": "click", "css_selector": "li:nth-of-type(3) > a.room", "label": "Suite",
     "value": "", "request_ids": [], "navigated_to": "http://localhost:3003/reservation/3"},
    {"id": "s2", "page_id": "p2", "kind": "extract", "css_selector": "h2.room-title", "label": "Suite",
     "value": "", "request_ids": [], "navigated_to": None},
]
FLOW = {"id": "fl1", "name": "Read one room", "why": "Opened a room and read it.", "task": "t1",
        "start_page": "p1", "steps": ["s1", "s2"], "request_ids": [], "outcome": "completed", "stopped_by": None,
        "tool": {"name": "read_room", "type": "dom_simulation", "consequential": False,
                 "description": "Read a room.", "inputs": {}, "fixed": ["s1", "s2"], "available_on": ["/"]}}
CLICK_IN = [{"op": "click", "selector": "li:nth-of-type(3) > a.room"}, {"op": "extract", "selector": "h2.room-title"}]
ERROR = ("read_room: step li:nth-of-type(3) > a.room opens one item page (/reservation/{id}) and the tool reads it, "
         "so it always reads that one item; make it a read on that page instead: available_on "
         "[\"/reservation/{id}\"] and only the extract steps, or add a review note naming the tool and /reservation/{id}")


def _draft(example_result, site_map, steps, available_on, notes=(), recorded=STEPS):
    site_map["steps"], site_map["flows"] = copy.deepcopy(list(recorded)), [copy.deepcopy(FLOW)]
    example_result["manifest"]["tools"].append({
        "name": "read_room", "description": "Read the title of a room.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": steps}, "available_on": available_on})
    example_result["evidence"]["read_room"] = {"page_ids": ["p1"], "form_ids": [], "action_ids": [], "request_ids": [],
                                               "flow_ids": ["fl1"], "step_ids": ["s1", "s2"],
                                               "tier_reason": "The explorer read one room.", "confidence": 0.8}
    example_result["review_notes"] += list(notes)
    return validate_scan_result(example_result, site_map)


def test_a_click_into_one_item_page_then_a_read_is_flagged(example_result, site_map):
    assert ERROR in _draft(example_result, site_map, CLICK_IN, ["/"])


def test_the_same_read_on_the_item_page_is_clean(example_result, site_map):
    assert _draft(example_result, site_map, CLICK_IN[1:], ["/reservation/{id}"]) == []


def test_a_review_note_naming_the_tool_and_route_lets_it_stay(example_result, site_map):
    note = "read_room: always reads the suite on /reservation/{id}, on purpose"
    assert _draft(example_result, site_map, CLICK_IN, ["/"], [note]) == []


def test_a_click_into_an_item_page_with_no_read_after_it_is_not_flagged(example_result, site_map):
    assert _draft(example_result, site_map, CLICK_IN[:1], ["/"]) == []


# -- review round 1 ---------------------------------------------------------------------------------

def test_a_note_naming_a_longer_route_does_not_count(example_result, site_map):
    note = "read_room: reads /reservation/{id}.json on purpose"
    assert ERROR in _draft(example_result, site_map, CLICK_IN, ["/"], [note])


def test_a_recording_on_another_route_does_not_count(example_result, site_map):
    """The same selector opened a room from /, but this tool runs on /admin (the positional-selector rule
    has its own error for that)."""
    assert not [e for e in _draft(example_result, site_map, CLICK_IN, ["/admin"]) if "item page" in e]


def test_a_tab_on_the_item_page_itself_opens_no_other_item(example_result, site_map):
    tab = [dict(STEPS[0], page_id="p2", navigated_to="http://localhost:3003/reservation/3?tab=details"), STEPS[1]]
    assert _draft(example_result, site_map, CLICK_IN, ["/reservation/{id}"], recorded=tab) == []


def test_a_note_for_one_destination_does_not_hide_another(example_result, site_map):
    site_map["pages"].append(dict(site_map["pages"][1], id="p9", url="http://localhost:3003/rooms/7",
                                  route_template="/rooms/{id}"))
    two = [STEPS[0], dict(STEPS[0], id="s3", navigated_to="http://localhost:3003/rooms/7"), STEPS[1]]
    note = "read_room: always reads the suite on /reservation/{id}, on purpose"
    errors = _draft(example_result, site_map, CLICK_IN, ["/"], [note], recorded=two)
    assert [e for e in errors if "item page" in e] == [ERROR.replace("/reservation/{id}", "/rooms/{id}")]


def test_a_note_ending_its_sentence_after_the_route_counts(example_result, site_map):
    """Review round 2: a full stop ends the sentence, it is not part of the route."""
    note = "read_room: intentionally reads /reservation/{id}."
    assert _draft(example_result, site_map, CLICK_IN, ["/"], [note]) == []


def test_a_followed_link_does_not_free_a_family_route_after_a_click(example_result, site_map):
    """#307 (Codex review): on /jobs/{slug}/ a tab click stays on job pages a and b, and the next click
    opened a room from job page c. A followed link to /jobs/123/ must not make /jobs/{slug}/ the scan's
    own template: the family stays after the tab click, so c's room click counts."""
    for pid, path in (("p30", "/jobs/a/"), ("p31", "/jobs/b/"), ("p32", "/jobs/c/")):
        site_map["pages"].append(dict(site_map["pages"][0], id=pid, url=f"http://localhost:3003{path}",
                                      route_template=path, request_ids=[], links=[]))
    link = copy.deepcopy(site_map["actions"][0])
    link.update(id="a90", result={**(link.get("result") or {}), "navigated_to": "http://localhost:3003/jobs/123/"})
    site_map["actions"].append(link)
    tab = dict(STEPS[0], css_selector="button#tab", label="Details")
    recorded = [dict(tab, page_id="p30", navigated_to="http://localhost:3003/jobs/a/?tab=details"),
                dict(tab, id="s4", page_id="p31", navigated_to="http://localhost:3003/jobs/b/?tab=details"),
                dict(STEPS[0], id="s3", page_id="p32", css_selector="a.room"), STEPS[1]]
    steps = [{"op": "click", "selector": "button#tab"}, {"op": "click", "selector": "a.room"},
             {"op": "extract", "selector": "h2.room-title"}]
    errors = _draft(example_result, site_map, steps, ["/jobs/{slug}/"], recorded=recorded)
    assert any(e.startswith("read_room: step a.room opens one item page (/reservation/{id})") for e in errors), errors
