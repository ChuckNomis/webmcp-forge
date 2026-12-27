import copy
import json
from pathlib import Path

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc

REPO = Path(__file__).resolve().parents[3]


def load(name):
    return copy.deepcopy(json.loads((EXAMPLES_DIR / name).read_text("utf-8")))


@pytest.mark.parametrize("name", ["scan-result.restful-booker.json", "scan-result.tiers.json"])
def test_examples_validate(name):
    assert validate_doc("scan-result", load(name)) == []


def test_validation_errors_are_optional_strings():
    doc = load("scan-result.restful-booker.json")
    assert "validation_errors" not in doc  # old files without the field stay valid
    doc["validation_errors"] = ["create_booking: path /api/bookings not observed"]
    assert validate_doc("scan-result", doc) == []
    doc["validation_errors"] = [42]
    assert any("validation_errors" in e for e in validate_doc("scan-result", doc))


def test_tiers_example_covers_every_tier():
    types = {t["action"]["type"] for t in load("scan-result.tiers.json")["manifest"]["tools"]}
    assert types == {"declarative_form", "dom_simulation", "bridge_call"}


def test_example_evidence_ids_exist_in_site_map():
    site_map = load("site-map.restful-booker.json")
    ids = {k: {x["id"] for x in site_map[c]} for k, c in
           [("page_ids", "pages"), ("form_ids", "forms"), ("action_ids", "actions"), ("request_ids", "requests")]}
    for name in ["scan-result.restful-booker.json", "scan-result.tiers.json"]:
        for ev in load(name)["evidence"].values():
            for key, valid in ids.items():
                assert set(ev[key]) <= valid


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda d: d["manifest"]["tools"][3].pop("requires_end_user_approval"), "requires_end_user_approval"),
        (lambda d: d["manifest"]["tools"][0]["action"].update(type="magic"), "action"),
        (lambda d: d["manifest"]["tools"][0].update(description="x" * 500), "description"),
        (lambda d: d["manifest"]["tools"][0].update(name="Search Rooms"), "name"),
        (lambda d: d["evidence"]["search_rooms"].update(confidence=1.5), "confidence"),
        (lambda d: d.update(status="published"), "status"),
    ],
)
def test_invalid_scan_results_are_rejected(mutate, fragment):
    doc = load("scan-result.restful-booker.json")
    mutate(doc)
    errors = validate_doc("scan-result", doc)
    assert errors and any(fragment in e for e in errors)


@pytest.mark.parametrize("value", ["/reservation/{{roomid}}", "/checkout", "/"])
def test_navigate_to_accepts_same_origin_paths(value):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["navigate_to"] = value  # get_room
    assert validate_doc("scan-result", doc) == []


@pytest.mark.parametrize("value", ["//evil.example/x", "/\\evil.example", "https://evil.example/", "checkout", "/a b", ""])
def test_navigate_to_rejects_unsafe_values(value):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["navigate_to"] = value
    assert validate_doc("scan-result", doc) != []


def test_navigate_to_only_on_api_call():
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][0]["action"]["navigate_to"] = "/x"
    assert validate_doc("scan-result", doc) != []


@pytest.mark.parametrize("value", [["/cart"], ["/", "/reservation/{id}"], ["/p/{id}-{slug}.html"]])
def test_available_on_accepts_route_templates(value):
    """C1: a tool may name the pages it belongs to; absent means every page."""
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = value  # check_availability_ui
    assert validate_doc("scan-result", doc) == []
    assert validate_doc("manifest", doc["manifest"] | {"schema_version": "2"}) == []


@pytest.mark.parametrize("value", [[], ["//evil"], ["cart"], ["/\\evil"], ["/a b"], [""], ["/cart", "/cart"], "/cart"])
def test_available_on_rejects_bad_values(value):
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = value
    errors = validate_doc("scan-result", doc)
    assert errors and any("available_on" in e for e in errors), errors


def test_output_schema_is_an_optional_object():
    """#678: the shape of a tool's answer data, which the loader sends to Chrome as part of outputSchema."""
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["output_schema"] = {"type": ["object", "null"], "properties": {"roomid": {}}}
    assert validate_doc("scan-result", doc) == []
    doc["manifest"]["tools"][1]["output_schema"] = "object"
    assert any("output_schema" in e for e in validate_doc("scan-result", doc))


def test_available_on_route_is_at_most_2048_characters():
    """The loader's limit (MAX_ROUTE_CHARS): a Hebrew page path, percent-encoded, is often past 256."""
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = ["/" + "a" * 2047]
    assert validate_doc("scan-result", doc) == []
    doc["manifest"]["tools"][1]["available_on"] = ["/" + "a" * 2048]
    errors = validate_doc("scan-result", doc)
    assert errors and any("available_on" in e for e in errors), errors


CSRF ={"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-CSRF-Token"}


@pytest.mark.parametrize("extra", [
    {"encoding": "form"},
    {"encoding": "json"},
    {"csrf": CSRF},
    {"encoding": "form", "csrf": {**CSRF, "from": "input", "name": "_token", "send_as": "field", "key": "_token"}},
    {"csrf": {**CSRF, "from": "cookie", "name": "XSRF-TOKEN"}},
])
def test_api_request_accepts_encoding_and_csrf(extra):
    """C3: optional `encoding` (absent = json) and `csrf` on api_call.request."""
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][4]["action"]["request"].update(extra)  # send_contact_message (POST)
    assert validate_doc("scan-result", doc) == []
    assert validate_doc("manifest", doc["manifest"]) == []


@pytest.mark.parametrize("extra", [
    {"encoding": "xml"},
    {"csrf": {k: v for k, v in CSRF.items() if k != "key"}},
    {"csrf": {k: v for k, v in CSRF.items() if k != "from"}},
    {"csrf": {**CSRF, "from": "header"}},
    {"csrf": {**CSRF, "send_as": "query"}},
    {"csrf": {**CSRF, "name": ""}},
    {"csrf": {**CSRF, "key": ""}},
    {"csrf": {**CSRF, "value": "secret"}},
    {"csrf_field_dropped": "_token"},
])
def test_api_request_rejects_bad_encoding_and_csrf(extra):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][4]["action"]["request"].update(extra)
    assert validate_doc("scan-result", doc) != []
    assert validate_doc("manifest", doc["manifest"]) != []


def _dom_step_errors(step):
    """Messages from the dom_simulation part alone (the action's oneOf hides which field is missing)."""
    from jsonschema import Draft202012Validator
    from webmcp_forge_schema import load_schema
    manifest = load_schema("manifest")
    schema = {**manifest["$defs"]["dom_simulation"], "$defs": manifest["$defs"]}
    return [e.message for e in Draft202012Validator(schema).iter_errors({"type": "dom_simulation", "steps": [step]})]


@pytest.mark.parametrize("step, missing", [
    ({"op": "click"}, "selector"),
    ({"op": "wait_for"}, "selector"),
    ({"op": "extract"}, "selector"),
    ({"op": "fill", "value": "{{checkin}}"}, "selector"),
    ({"op": "fill", "selector": "#checkin"}, "value"),
    ({"op": "select", "selector": "#room"}, "value"),
    ({"op": "navigate"}, "url"),
])
def test_dom_steps_need_the_fields_of_their_op(step, missing):
    """B10: a click with no selector or a fill with no value is rejected by the schema itself."""
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["action"]["steps"].append(step)  # check_availability_ui
    assert validate_doc("scan-result", doc) != []
    assert f"'{missing}' is a required property" in _dom_step_errors(step)


@pytest.mark.parametrize("step", [
    {"op": "navigate", "url": "/"},
    {"op": "click", "selector": "#go"},
    {"op": "fill", "selector": "#q", "value": "{{q}}"},
    {"op": "select", "selector": "#room", "value": "{{room}}"},
    {"op": "wait_for", "selector": ".done"},
    {"op": "extract", "selector": ".result"},
])
def test_dom_steps_with_their_fields_are_accepted(step):
    assert _dom_step_errors(step) == []


GOOD_AUTH_EVIDENCE = {"header": "authorization", "source_request_ids": ["r1"],
                      "protected_request_ids": ["r2"], "confidence": 0.9}


def test_auth_evidence_is_optional_and_names_only():
    doc = load("scan-result.restful-booker.json")
    doc["auth_evidence"] = [GOOD_AUTH_EVIDENCE, {**GOOD_AUTH_EVIDENCE, "header": "x-sig", "source_request_ids": []}]
    assert validate_doc("scan-result", doc) == []
    for bad in ({"value": "eyJ..."}, {"header": "Authorization"}, {"protected_request_ids": []},
                {"protected_request_ids": ["x"]}, {"confidence": 2}):
        doc["auth_evidence"] = [{**GOOD_AUTH_EVIDENCE, **bad}]
        assert validate_doc("scan-result", doc), bad


OUTPUT = {"from": "data.shows", "fields": {"show_id": "id", "date": "schedule.date"}}


def _output_errors(output):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["output"] = output
    return validate_doc("scan-result", doc)


@pytest.mark.parametrize("output", [OUTPUT, {"fields": {"name": "title"}}])
def test_output_fields_are_accepted(output):
    """#4: which fields of the answer an api_call returns, and the new name of each one."""
    assert _output_errors(output) == []


@pytest.mark.parametrize("output", [
    {}, {"fields": {}}, {"fields": {"Bad Name": "id"}}, {"fields": {"a" * 65: "id"}}, {"fields": {"id": "a..b"}},
    {"fields": {"id": 3}}, {"fields": {f"f{i}": "id" for i in range(41)}}, {"from": "", "fields": {"id": "id"}},
    {"fields": {"id": "id"}, "extra": 1}])
def test_bad_output_fields_are_rejected(output):
    assert _output_errors(output)
