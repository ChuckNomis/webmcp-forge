"""#374: the optional `checks` of a scan-result (written by webmcp-forge-replay)."""
import copy
import json

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def _draft(checks):
    doc = copy.deepcopy(json.loads((EXAMPLES_DIR / "scan-result.restful-booker.json").read_text("utf-8")))
    doc["checks"] = checks
    return doc


def test_each_status_with_its_reason_is_valid():
    assert validate_doc("scan-result", _draft({"get_room": {"status": "passed", "reason": "two page loads"},
                                               "search_rooms": {"status": "not checked", "reason": ""},
                                               "create_booking": {"status": "failed", "reason": "answered 404"}})) == []


def test_another_status_a_missing_reason_or_another_key_is_refused():
    for bad in ({"status": "ok", "reason": ""}, {"status": "passed"}, {"status": "passed", "reason": "", "when": "now"}):
        assert validate_doc("scan-result", _draft({"get_room": bad})) != []
