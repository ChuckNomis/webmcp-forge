"""A dom_simulation with inputs sets each field once: the chain-store site's draft b28 replayed the explorer's tries
(license 62, then all, 63, 61, reading the list after each), so the answer held models of every license."""
from webmcp_forge_drafter.validate import validate_scan_result


def _tool(example_result, site_map, steps, props):
    form = next(f for f in site_map["forms"] if f["fields"])
    field = form["fields"][0]["css_selector"]
    example_result["manifest"]["tools"].append({
        "name": "find_rooms", "description": "Find rooms.", "available_on": ["/"],
        "input_schema": {"type": "object", "properties": props, "required": list(props)},
        "annotations": {"readOnlyHint": False}, "consequential": False,
        "action": {"type": "dom_simulation", "steps": [dict(st, selector=st.get("alias") and "input" + field or field)
                                                         for st in steps]}})
    example_result["evidence"]["find_rooms"] = {"page_ids": [form["page_id"]], "form_ids": [form["id"]],
                                                "action_ids": [], "request_ids": [], "tier_reason": "x",
                                                "confidence": 0.9}
    for st in example_result["manifest"]["tools"][-1]["action"]["steps"]:
        st.pop("alias", None)
    return [e for e in validate_scan_result(example_result, site_map) if "both set" in e]


def test_a_field_set_twice_is_an_error(example_result, site_map):
    steps = [{"op": "fill", "value": ""}, {"op": "fill", "value": "{{q}}"}]
    assert _tool(example_result, site_map, steps, {"q": {"type": "string"}})


def test_a_field_set_once_or_a_tool_with_no_inputs_is_fine(example_result, site_map):
    assert not _tool(example_result, site_map, [{"op": "fill", "value": "{{q}}"}], {"q": {"type": "string"}})
    assert not _tool(example_result, site_map, [{"op": "fill", "value": "a"}, {"op": "fill", "value": "b"}], {})


def test_a_read_between_two_inputs_or_an_alias_of_the_field_is_still_an_error(example_result, site_map):
    # Codex review: the same input spelled with its tag name, two inputs with a read between
    steps = [{"op": "fill", "value": "{{q}}"}, {"op": "extract"}, {"op": "fill", "value": "{{r}}", "alias": True}]
    props = {"q": {"type": "string"}, "r": {"type": "string"}}
    assert _tool(example_result, site_map, steps, props)


def test_a_box_that_takes_one_input_then_the_next_is_fine(example_result, site_map):
    # Codex review: a tag box takes first_tag, clears, then second_tag; no fixed try, no read between
    steps = [{"op": "fill", "value": "{{a}}"}, {"op": "fill", "value": "{{b}}"}, {"op": "extract"}]
    assert not _tool(example_result, site_map, steps, {"a": {"type": "string"}, "b": {"type": "string"}})
