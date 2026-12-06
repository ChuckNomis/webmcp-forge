"""The second check: what a draft must pass before its manifest may be published."""
import copy
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_publish.check import check_draft, check_manifest, summarize


def load(name):
    return json.loads((EXAMPLES_DIR / name).read_text("utf-8"))


@pytest.fixture
def draft():
    return copy.deepcopy(load("scan-result.restful-booker.json"))


@pytest.fixture
def site_map():
    return copy.deepcopy(load("site-map.restful-booker.json"))


def test_a_good_draft_with_its_site_map_has_no_errors(draft, site_map):
    report = check_draft(draft, site_map)

    assert report.errors == []
    assert report.manifest["site_id"] == "restful-booker-local"


def test_the_site_map_is_needed_unless_you_say_otherwise(draft):
    report = check_draft(draft, None)

    assert any("site-map" in e and "--allow-no-site-map" in e for e in report.errors)


def test_without_a_site_map_but_allowed_the_skipped_check_is_a_note(draft):
    report = check_draft(draft, None, allow_no_site_map=True)

    assert report.errors == []
    assert any("skipped" in n and "validator" in n for n in report.notes)


def test_a_draft_that_still_has_validation_errors_is_refused(draft, site_map):
    draft["validation_errors"] = ["create_booking: path /api/bookings not observed"]

    report = check_draft(draft, site_map)

    assert any("validation errors" in e for e in report.errors)
    assert any("/api/bookings" in e for e in report.errors)        # the agent's own errors are listed under it


def test_an_empty_validation_errors_list_is_fine(draft, site_map):
    draft["validation_errors"] = []

    assert check_draft(draft, site_map).errors == []


def test_something_that_is_not_a_scan_result_is_refused(site_map):
    assert check_draft([1, 2], site_map).errors == ["the file is not a JSON object"]
    assert check_draft({"kind": "nope"}, site_map).errors      # schema errors, with their paths


@pytest.mark.parametrize("site_id", ["../evil", "UPPER", "a/b", "", "-x", "x" * 70, "ok\n"])
def test_an_unsafe_site_id_is_refused(draft, site_map, site_id):
    draft["manifest"]["site_id"] = site_id
    draft["scan"]["site_id"] = site_id

    report = check_draft(draft, site_map, allow_no_site_map=True)

    assert any("site id" in e for e in report.errors)


def test_the_manifest_and_the_scan_must_name_the_same_site(draft, site_map):
    draft["scan"]["site_id"] = "another-site"

    report = check_draft(draft, site_map, allow_no_site_map=True)

    assert any("another-site" in e and "restful-booker-local" in e for e in report.errors)


def test_a_draft_without_tools_is_refused(draft, site_map):
    draft["manifest"]["tools"] = []
    draft["evidence"] = {}

    report = check_draft(draft, site_map, allow_no_site_map=True)

    assert any("no tools" in e for e in report.errors)


def test_a_draft_that_breaks_a_validator_rule_is_refused(draft, site_map):
    next(t for t in draft["manifest"]["tools"] if t["name"] == "create_booking")["action"]["request"]["path"] = "/api/bookings"

    report = check_draft(draft, site_map)

    assert any("create_booking" in e and "not observed" in e for e in report.errors)


def test_a_hand_edit_that_the_schema_rejects_is_refused_even_without_a_site_map(draft):
    draft["manifest"]["tools"][0]["action"]["type"] = "teleport"

    report = check_draft(draft, None, allow_no_site_map=True)

    assert report.errors


def test_the_summary_lists_every_tool_marks_the_consequential_ones_and_prints_the_notes(draft, site_map):
    report = check_draft(draft, site_map)

    text = summarize(draft)

    assert "restful-booker-local" in text and "http://localhost:3003" in text
    for tool in draft["manifest"]["tools"]:
        assert tool["name"] in text
    assert "CONSEQUENTIAL" in text and "create_booking" in text
    assert draft["review_notes"][0] in text
    assert report.errors == []


def test_the_summary_says_so_when_the_manifest_has_an_auth_block(draft):
    draft["manifest"]["auth"] = {"token": {"from": "cookie", "name": "t"}, "send": {"header": "Authorization", "prefix": "Bearer "}}

    assert "login pass" in summarize(draft)


def test_the_summary_names_the_sites_that_may_frame_the_site(draft, site_map):
    assert "frame" not in summarize(draft)

    draft["manifest"]["allow_in_frames_from"] = ["https://partner.example"]

    assert "in a frame" in summarize(draft) and "https://partner.example" in summarize(draft)
    assert check_draft(draft, site_map).errors == []   # a listed partner is allowed by the schema and the validator


# check_manifest: the checks that need the manifest alone (for a manifest file outside a draft)

def test_the_manifest_of_a_good_draft_has_no_errors(draft):
    assert check_manifest(draft["manifest"], expected_site_id="restful-booker-local") == []


def test_an_approval_sentence_must_name_inputs_of_its_tool(draft):
    """#105: `check_manifest` checks a hand-edited manifest too: a placeholder that is not an input would always show "(not given)"."""
    [booking] = [t for t in draft["manifest"]["tools"] if t["name"] == "create_booking"]
    booking["approval"] = {"summary": "Book room {{roomid}} from {{checkin}}.", "terms": ["checkin", "checkout"]}
    assert check_manifest(draft["manifest"]) == []

    booking["approval"]["summary"] = "Book room {{room}}."

    assert check_manifest(draft["manifest"]) == ["create_booking: approval.summary placeholder {{room}} is not an input"]


def test_an_extract_may_not_read_an_attribute_that_may_hold_a_secret(draft):
    """#735: a hand-edited manifest is checked too, so a secret-like name is refused here as well as in the loader."""
    step = {"op": "extract", "selector": "a.card", "attributes": ["data-id", "data-title"]}
    draft["manifest"]["tools"].append({"name": "list_models", "description": "Each model's name and id.",
                                       "input_schema": {"type": "object", "properties": {}, "required": []},
                                       "annotations": {"readOnlyHint": True}, "consequential": False,
                                       "action": {"type": "dom_simulation", "steps": [step]}})
    assert check_manifest(draft["manifest"]) == []

    step["attributes"].append("data-csrf-token")

    assert check_manifest(draft["manifest"]) == ["list_models: step 1 reads the attribute data-csrf-token, whose name "
                                                 "says it may hold a secret; read another attribute or remove it"]


def test_a_manifest_that_is_not_an_object_is_refused():
    assert check_manifest([1, 2]) == ["the file is not a JSON object"]


def test_a_manifest_the_schema_rejects_is_refused_with_its_path(draft):
    draft["manifest"]["tools"][0]["action"]["type"] = "teleport"

    assert any(e.startswith("manifest $.tools[0]") for e in check_manifest(draft["manifest"]))


def test_a_manifest_with_many_schema_errors_shows_ten_and_counts_the_rest(draft):
    draft["manifest"]["tools"] = [{"name": "x"}] * 12

    errors = check_manifest(draft["manifest"])

    assert any("more schema errors" in e for e in errors)
    assert len(errors) <= 12


@pytest.mark.parametrize("site_id", ["../evil", "UPPER", "a/b", "", "-x", "x" * 70, "ok\n"])
def test_a_manifest_with_an_unsafe_site_id_is_refused(draft, site_id):
    draft["manifest"]["site_id"] = site_id

    assert any("site id" in e for e in check_manifest(draft["manifest"]))


def test_a_manifest_without_tools_is_refused(draft):
    draft["manifest"]["tools"] = []

    assert any("no tools" in e for e in check_manifest(draft["manifest"]))


def test_a_missing_site_id_is_said_once_not_also_as_the_wrong_site(draft):
    draft["manifest"]["site_id"] = None

    errors = check_manifest(draft["manifest"], expected_site_id="restful-booker-local")

    assert any("site id" in e and "not safe" in e for e in errors)
    assert not any("the one asked for" in e for e in errors)


def test_the_site_id_must_be_the_one_that_was_asked_for(draft):
    errors = check_manifest(draft["manifest"], expected_site_id="another-site")

    assert any("another-site" in e and "restful-booker-local" in e for e in errors)


def test_a_manifest_without_tools_passes_when_the_off_switch_asks_for_it(draft):
    """A manifest turned off on purpose may have no tools; `publish` and `export` never write one (the test above)."""
    draft["manifest"]["tools"] = []

    assert check_manifest(draft["manifest"], expected_site_id="restful-booker-local", allow_no_tools=True) == []


def test_allowing_no_tools_does_not_weaken_the_other_checks(draft):
    draft["manifest"]["tools"] = []
    draft["manifest"]["site_id"] = "../evil"

    assert any("site id" in e for e in check_manifest(draft["manifest"], allow_no_tools=True))
    assert check_manifest([1], allow_no_tools=True) == ["the file is not a JSON object"]


# --- #234: approval from the request, also without a site-map -----------------------------------

def unapproved(manifest, name="send_contact_message"):
    tool = next(t for t in manifest["tools"] if t["name"] == name)
    tool.update(consequential=False, requires_end_user_approval=False)
    return tool


def test_a_manifest_tool_that_writes_without_asking_is_refused(draft):
    unapproved(draft["manifest"])
    assert check_manifest(draft["manifest"]) == [
        "send_contact_message: it is a POST request, so it needs consequential and requires_end_user_approval"]


def test_a_read_needs_no_approval_and_consequential_alone_is_not_enough(draft):
    tool = unapproved(draft["manifest"])
    tool["action"]["request"]["method"] = "GET"
    assert check_manifest(draft["manifest"]) == []
    tool["action"]["request"]["method"] = "DELETE"
    tool["consequential"] = True
    assert check_manifest(draft["manifest"]) == [
        "send_contact_message: it is a DELETE request, so it needs consequential and requires_end_user_approval"]


def test_without_a_site_map_the_approval_check_still_runs(draft):
    unapproved(draft["manifest"])
    report = check_draft(draft, None, allow_no_site_map=True)
    assert "send_contact_message: it is a POST request, so it needs consequential and requires_end_user_approval" in report.errors
    assert report.manifest is None


def test_an_allowlist_origin_must_be_a_host_of_the_site(draft):
    """#329: the loader calls any origin listed there, so only another host of the site may be."""
    manifest = draft["manifest"]
    manifest["origins"] = ["https://www.shop.example"]
    manifest["endpoint_allowlist"] = ["https://api-m.shop.example"]
    assert check_manifest(manifest) == []
    manifest["endpoint_allowlist"] = ["https://api-m.shop.example", "https://evil.example"]
    errors = check_manifest(manifest)
    assert errors == ["endpoint_allowlist: https://evil.example is not a host of the site https://www.shop.example"]
    assert errors == check_draft(draft, allow_no_site_map=True).errors


def _with_pattern(manifest, pattern):
    """The first input of the first tool is checked against `pattern`; returns (tool name, input name)."""
    tool = manifest["tools"][0]
    key, prop = next(iter(tool["input_schema"]["properties"].items()))
    prop["pattern"] = pattern
    return tool["name"], key


def test_a_pattern_that_can_freeze_the_page_is_refused(draft, site_map):
    """#229: the loader runs the pattern in the visitor's page, and (a+)+ can take it billions of steps."""
    name, key = _with_pattern(draft["manifest"], "^(a+)+$")

    expected = (f"{name}: input {key} has a pattern the loader will not run (it repeats a part whose count can vary, "
                "like (a+)+, so it can freeze the page): '^(a+)+$'; rewrite it or remove it")
    assert expected in check_manifest(draft["manifest"])
    assert expected in check_draft(draft, site_map).errors
    assert expected in check_draft(draft, None, allow_no_site_map=True).errors
    assert check_draft(draft, site_map).manifest is None


def test_a_safe_pattern_passes(draft, site_map):
    _with_pattern(draft["manifest"], r"^[\w.-]+@([\w-]+\.)+[\w-]{2,4}$")

    assert check_manifest(draft["manifest"]) == []
    assert check_draft(draft, site_map).errors == []
