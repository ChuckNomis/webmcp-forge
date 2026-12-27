"""#497: code (never the model) copies the site map's fallback_css_selectors into a read tool's fallback_selectors,
and the validator refuses any fallback the site map does not give for that selector."""
import copy
import json

from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_drafter.fallbacks import fill_fallback_selectors
from webmcp_forge_drafter.models import DraftResult, ScanResult
from webmcp_forge_drafter.validate import validate_scan_result

BUTTON = '[data-testid="check-availability"]'


def _draft():
    return json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text("utf-8"))


def _tool(doc, name):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == name)


def _with_fallbacks(site_map):
    actions = {a["id"]: a for a in site_map["actions"]}
    actions["a1"]["fallback_css_selectors"] = ["#check", '[aria-label="Check"]']
    actions["a2"]["fallback_css_selectors"] = ['[name="checkin"]']
    site_map["forms"][0]["fallback_css_selectors"] = ["form:has(#email)"]
    return site_map


def _new_errors(doc, site_map, before):
    return [e for e in validate_scan_result(doc, site_map) if e not in before]


def test_code_fills_a_read_tool_with_the_fallbacks_of_its_selectors(site_map):
    site_map = _with_fallbacks(site_map)
    doc = _draft()
    fill_fallback_selectors(doc, site_map)
    dom = _tool(doc, "check_availability_ui")["action"]
    assert dom["fallback_selectors"] == {"#checkin": ['[name="checkin"]'], BUTTON: ["#check", '[aria-label="Check"]']}
    # submit_contact_form is consequential: the loader would never use a fallback there, so none is written
    assert "fallback_selectors" not in _tool(doc, "submit_contact_form")["action"]


def test_a_filled_draft_passes_the_validator_and_survives_the_model_round_trip(site_map):
    site_map = _with_fallbacks(site_map)
    doc = _draft()
    before = validate_scan_result(doc, site_map)
    fill_fallback_selectors(doc, site_map)
    assert _new_errors(doc, site_map, before) == []
    assert ScanResult.model_validate(doc).to_json() == doc


def test_the_model_is_never_shown_the_field():
    assert "fallback_selectors" not in json.dumps(DraftResult.model_json_schema())


def test_a_selector_two_records_share_keeps_only_the_fallbacks_both_give(site_map):
    site_map = _with_fallbacks(site_map)
    twin = copy.deepcopy(next(a for a in site_map["actions"] if a["id"] == "a1"))
    twin.update(id="a90", page_id="p2", fallback_css_selectors=['[aria-label="Check"]'])
    site_map["actions"].append(twin)
    doc = _draft()
    fill_fallback_selectors(doc, site_map)
    assert _tool(doc, "check_availability_ui")["action"]["fallback_selectors"][BUTTON] == ['[aria-label="Check"]']


def test_the_validator_refuses_a_fallback_the_site_map_does_not_give(site_map):
    site_map = _with_fallbacks(site_map)
    doc = _draft()
    before = validate_scan_result(doc, site_map)
    dom = _tool(doc, "check_availability_ui")["action"]
    dom["fallback_selectors"] = {"#checkin": ["#evil"]}
    assert _new_errors(doc, site_map, before) == [
        "check_availability_ui: fallback_selectors gives '#evil' for '#checkin', which the site map does not "
        "list for it (code writes fallback_selectors from the site map; do not write it)"]
    dom["fallback_selectors"] = {"#nowhere": ["#check"]}
    assert _new_errors(doc, site_map, before) == [
        "check_availability_ui: fallback_selectors names '#nowhere', a selector the tool does not use"]


def test_the_validator_refuses_fallbacks_on_a_tool_that_needs_approval(site_map):
    site_map = _with_fallbacks(site_map)
    doc = _draft()
    before = validate_scan_result(doc, site_map)
    _tool(doc, "submit_contact_form")["action"]["fallback_selectors"] = {"#contact-form": ["form:has(#email)"]}
    assert _new_errors(doc, site_map, before) == [
        "submit_contact_form: fallback_selectors are only for a tool that needs no approval "
        "(the loader never uses a fallback on a write)"]


def test_a_position_path_in_the_site_map_is_never_copied(site_map):
    site_map = _with_fallbacks(site_map)
    next(a for a in site_map["actions"] if a["id"] == "a2")["fallback_css_selectors"] = ["html > body > input:nth-child(1)"]
    doc = _draft()
    fill_fallback_selectors(doc, site_map)
    assert "#checkin" not in _tool(doc, "check_availability_ui")["action"]["fallback_selectors"]
