"""A field the scanner saw off screen (`shown: false`, a closed popup) needs a click before the tool fills it:
the loader refuses a field a person cannot see (a chain-store site's contact popup failed every call)."""
import pytest

from webmcp_forge_drafter.validate import validate_scan_result


def _popup(site_map, shown=False):
    field = {"name": "fullname", "label": "Name", "type": "text", "required": True,
             "constraints": {"minlength": None, "maxlength": None, "min": None, "max": None, "pattern": None, "step": None},
             "options": [], "placeholder": "", "selector": '[name="fullname"]', "css_selector": '#popup [name="fullname"]',
             **({"shown": False} if not shown else {})}
    site_map["forms"].append({"id": "f91", "page_id": "p1", "selector": "#popup", "css_selector": "#popup",
                              "native": True, "method": "POST", "action": "http://localhost:3003/contact",
                              "fields": [field], "submit_selector": "#popup button", "submit_css_selector": "#popup button",
                              "kind_hint": "contact", "risk": "mutating", "submitted": False})


def _errors(example_result, site_map, steps, shown=False):
    _popup(site_map, shown)
    example_result["manifest"]["tools"].append({
        "name": "fill_contact", "description": "Fill the contact popup.",
        "input_schema": {"type": "object", "properties": {"fullname": {"type": "string"}}, "required": ["fullname"]},
        "annotations": {"readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
        "approval": {"summary": "Fill the contact form for {{fullname}}.", "terms": ["fullname"]},
        "available_on": ["/"], "action": {"type": "dom_simulation", "steps": steps}})
    example_result["evidence"]["fill_contact"] = {"page_ids": ["p1"], "form_ids": ["f91"], "action_ids": [],
                                                  "request_ids": [], "tier_reason": "x", "confidence": 0.9}
    return [e for e in validate_scan_result(example_result, site_map) if "is not shown when the page loads" in e]


FILL = {"op": "fill", "selector": '#popup [name="fullname"]', "value": "{{fullname}}"}


def test_a_fill_into_a_closed_popup_with_no_click_before_is_refused(example_result, site_map):
    assert _errors(example_result, site_map, [FILL])


@pytest.mark.parametrize("before,shown", [([{"op": "click", "selector": "#open-contact"}], False), ([], True)])
def test_a_click_before_it_or_a_shown_field_is_fine(before, shown, example_result, site_map):
    assert _errors(example_result, site_map, before + [FILL], shown) == []


def test_a_list_chosen_first_may_show_the_field(example_result, site_map):
    """Codex review: a select that shows the next field (loaded_by_page) is an opener too."""
    assert _errors(example_result, site_map, [{"op": "select", "selector": "#mode", "value": "a"}, FILL]) == []
