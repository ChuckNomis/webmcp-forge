"""#497: fallback selectors in the site map (what the scanner found) and in the manifest (what the loader may try)."""

import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def load(name):
    return copy.deepcopy(json.loads((EXAMPLES_DIR / name).read_text("utf-8")))


def _dom_tool(doc):
    return next(t for t in doc["manifest"]["tools"] if t["action"]["type"] == "dom_simulation")


def test_the_site_map_may_list_fallbacks_on_actions_forms_submits_and_fields():
    doc = load("site-map.restful-booker.json")
    doc["actions"][0]["fallback_css_selectors"] = ["#check", "[aria-label=\"Check\"]"]
    form = doc["forms"][0]
    form["fallback_css_selectors"] = ["form:has([name=\"email\"])"]
    form["submit_fallback_css_selectors"] = ["#send"]
    form["fields"][0]["fallback_css_selectors"] = ["#name"]
    assert validate_doc("site-map", doc) == []


@pytest.mark.parametrize("bad", [[], ["#a", "#a"], ["#a", "#b", "#c", "#d"], [""], "#a"])
def test_a_bad_site_map_fallback_list_is_refused(bad):
    doc = load("site-map.restful-booker.json")
    doc["actions"][0]["fallback_css_selectors"] = bad
    assert validate_doc("site-map", doc) != []


def test_a_dom_tool_and_a_form_tool_may_carry_fallback_selectors():
    doc = load("scan-result.tiers.json")
    _dom_tool(doc)["action"]["fallback_selectors"] = {"#checkin": ["[name=\"checkin\"]"]}
    form = next(t for t in doc["manifest"]["tools"] if t["action"]["type"] == "declarative_form")
    form["action"]["fallback_selectors"] = {"#contact-form": ["form:has(#email)"], "#name": ["[name=\"name\"]"]}
    assert validate_doc("scan-result", doc) == []


@pytest.mark.parametrize("bad", [{"#checkin": []}, {"#checkin": ["#a"] * 2}, {"#checkin": "#a"},
                                 {"#checkin": ["#a", "#b", "#c", "#d"]}, ["#a"]])
def test_a_bad_manifest_fallback_map_is_refused(bad):
    doc = load("scan-result.tiers.json")
    _dom_tool(doc)["action"]["fallback_selectors"] = bad
    assert validate_doc("scan-result", doc) != []


def test_an_api_call_has_no_fallback_selectors():
    doc = load("scan-result.restful-booker.json")
    tool = next(t for t in doc["manifest"]["tools"] if t["action"]["type"] == "api_call")
    tool["action"]["fallback_selectors"] = {"#a": ["#b"]}
    assert validate_doc("scan-result", doc) != []
