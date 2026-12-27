import copy
import json

import pytest
from pydantic import ValidationError

from webmcp_forge_drafter.models import DraftResult, ScanResult
from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


@pytest.mark.parametrize("name", ["scan-result.restful-booker.json", "scan-result.tiers.json"])
def test_round_trip_is_lossless_and_valid(name):
    doc = load(name)
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


def test_round_trip_with_navigate_to():
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["navigate_to"] = "/reservation/{{roomid}}"
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


def test_round_trip_with_available_on():
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = ["/", "/reservation/{id}"]
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


def test_rejects_empty_available_on():
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = []
    with pytest.raises(ValidationError, match="check_availability_ui: available_on must not be empty"):
        ScanResult.model_validate(doc)


@pytest.mark.parametrize("value", [["//evil"], ["cart"], ["/\\evil"], ["/a b"], [""], ["/cart", "/cart"]])
def test_rejects_bad_available_on(value):
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["available_on"] = value
    with pytest.raises(ValidationError, match="available_on"):
        ScanResult.model_validate(doc)


CSRF = {"from": "meta", "name": "csrf-token", "send_as": "header", "key": "X-CSRF-Token"}


@pytest.mark.parametrize("extra", [{"encoding": "form", "csrf": CSRF}, {"encoding": "json"}, {"csrf": CSRF}])
def test_round_trip_with_encoding_and_csrf(extra):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][4]["action"]["request"].update(copy.deepcopy(extra))  # send_contact_message
    model = ScanResult.model_validate(doc)
    out = model.to_json()
    assert out == doc  # `from` (a Python keyword) comes back as `from`, not `from_`
    assert validate_doc("scan-result", out) == []
    draft_doc = {k: v for k, v in doc.items() if k != "scan"}
    assert DraftResult.model_validate(draft_doc).model_dump(mode="json", exclude_none=True) == draft_doc


def test_csrf_from_is_readable_in_python():
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][4]["action"]["request"]["csrf"] = dict(CSRF)
    csrf = ScanResult.model_validate(doc).manifest.tools[4].action.request.csrf
    assert (csrf.from_, csrf.name, csrf.send_as, csrf.key) == ("meta", "csrf-token", "header", "X-CSRF-Token")


@pytest.mark.parametrize("extra", [
    {"encoding": "xml"},
    {"csrf": {k: v for k, v in CSRF.items() if k != "key"}},
    {"csrf": {**CSRF, "from": "header"}},
    {"csrf": {**CSRF, "send_as": "query"}},
    {"csrf_field_dropped": "_token"},  # base_tool's hint must not reach a draft
])
def test_rejects_bad_encoding_and_csrf(extra):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][4]["action"]["request"].update(extra)
    with pytest.raises(ValidationError):
        ScanResult.model_validate(doc)


def test_rejects_unknown_action_type():
    doc = copy.deepcopy(load("scan-result.restful-booker.json"))
    doc["manifest"]["tools"][0]["action"]["type"] = "magic"
    with pytest.raises(ValidationError):
        ScanResult.model_validate(doc)


def test_draft_result_is_a_scan_result_without_scan():
    doc = load("scan-result.restful-booker.json")
    del doc["scan"]
    draft = DraftResult.model_validate(doc)
    assert draft.model_dump(mode="json", exclude_none=True) == doc


def test_draft_result_rejects_scan():
    with pytest.raises(ValidationError):
        DraftResult.model_validate(load("scan-result.restful-booker.json"))


def test_draft_result_has_every_scan_result_field_but_scan():
    # validation_errors is written by code after validation, never by the model; so is the
    # rescan hash (#56), which the CLI takes from the site-map file, and webmcp-forge-replay's checks (#374) with their hash (#485).
    assert set(ScanResult.model_fields) - set(DraftResult.model_fields) == {
        "scan", "validation_errors", "rescan_site_map_sha256", "checks", "checks_manifest_sha256"}
    assert set(DraftResult.model_fields) <= set(ScanResult.model_fields)


def test_round_trip_with_validation_errors():
    doc = load("scan-result.restful-booker.json")
    doc["validation_errors"] = ["create_booking: path /api/bookings not observed"]
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


@pytest.mark.parametrize("step", [{"op": "click"}, {"op": "fill", "selector": "#checkin"}, {"op": "navigate"}])
def test_rejects_dom_step_without_the_fields_of_its_op(step):
    """Same rule as manifest.schema.json (B10)."""
    doc = load("scan-result.tiers.json")
    doc["manifest"]["tools"][1]["action"]["steps"].append(step)
    with pytest.raises(ValidationError):
        ScanResult.model_validate(doc)


@pytest.mark.parametrize("value", ["//evil.example", "/\\evil.example", "https://x/", "a", ""])
def test_rejects_unsafe_navigate_to(value):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["navigate_to"] = value
    with pytest.raises(ValidationError):
        ScanResult.model_validate(doc)


def test_round_trip_with_an_approval_block():
    """#105: the plain words of the Allow? box go through the model unchanged."""
    doc = load("scan-result.restful-booker.json")
    [booking] = [t for t in doc["manifest"]["tools"] if t["name"] == "create_booking"]
    booking["approval"] = {"summary": "Book room {{roomid}} from {{checkin}}.", "terms": ["checkin", "checkout"]}
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


@pytest.mark.parametrize("approval", [{}, {"summary": ""}, {"summary": "x" * 201}, {"terms": []},
                                      {"terms": ["a"] * 2}, {"terms": list("abcdefg")}, {"terms": ["a b"]}, {"ask": "person"},
                                      {"summary": "Add it.\nThen pay."}, {"summary": "   "}, {"summary": "Add it.\n"},
                                      {"summary": "Add\u2028Pay"}, {"terms": ["caf\u00e9"]},
                                      {"terms": ["a" * 65]}],
                         ids=["empty", "empty summary", "long summary", "no terms", "a term twice", "seven terms",
                              "not a name", "unknown key", "two lines", "blank", "a line break at the end", "u2028", "not ascii",
                              "a long term"])
def test_rejects_a_bad_approval_block(approval):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][3]["approval"] = approval
    with pytest.raises(ValidationError):
        ScanResult.model_validate(doc)


def test_a_multipart_request_is_a_form_call_with_its_fields_as_inputs():
    """admin-ajax.php is sent as FormData: the tool gets encoding form and the fields, also from an older map
    whose scan inferred no schema for the multipart body (only its name=value sample)."""
    from webmcp_forge_drafter.schema_gen import base_tool
    request = {"method": "POST", "url": "https://shop.example/wp-admin/admin-ajax.php", "path_template": "/wp-admin/admin-ajax.php",
               "query": {}, "content_type": "multipart/form-data; boundary=----X", "request_body_sample": "action=shop_compare&ids=4455",
               "inferred_schema": {"request": None, "response": None}}
    schema, template = base_tool(request)
    assert template["encoding"] == "form" and template["body"] == {"action": "{{action}}", "ids": "{{ids}}"}
    assert set(schema["properties"]) == {"action", "ids"}


def test_a_body_sample_gives_no_file_part_and_no_half_name():
    """Codex review: a file part (<file>) is never an input; a sample cut at its limit drops its last pair."""
    from webmcp_forge_drafter.schema_gen import request_body_schema
    base = {"content_type": "multipart/form-data; boundary=X", "inferred_schema": {"request": None}}
    assert request_body_schema({**base, "request_body_sample": "attachment=%3Cfile%3E"}) is None
    cut = "ids=" + "1," * 994 + "&reg"
    assert len(cut) >= 1990 and set(request_body_schema({**base, "request_body_sample": cut})["properties"]) == {"ids"}


def _with_output(output):
    doc = load("scan-result.restful-booker.json")
    doc["manifest"]["tools"][1]["action"]["output"] = output
    return doc


@pytest.mark.parametrize("output", [
    {"from": "data.shows", "fields": {"show_id": "id", "date": "schedule.date"}}, {"fields": {"name": "title"}}])
def test_round_trip_with_output_fields(output):
    doc = _with_output(output)
    out = ScanResult.model_validate(doc).to_json()
    assert out == doc
    assert validate_doc("scan-result", out) == []


@pytest.mark.parametrize("output", [
    {}, {"fields": {}}, {"fields": {"Bad Name": "id"}}, {"fields": {"a" * 65: "id"}}, {"fields": {"id": "a..b"}},
    {"fields": {"id": 3}}, {"fields": {f"f{i}": "id" for i in range(41)}}, {"from": "", "fields": {"id": "id"}},
    {"fields": {"id": "id"}, "extra": 1}])
def test_rejects_bad_output_fields(output):
    with pytest.raises(ValidationError):
        ScanResult.model_validate(_with_output(output))
