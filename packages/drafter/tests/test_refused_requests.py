"""#258: no tool from a request the site only ever refused (homestore 417 on GET /search/suggest)."""

import copy

from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
from webmcp_forge_drafter.validate import validate_scan_result


def _answers(site_map, status, **extra):
    """Every recorded GET /api/room/{id} (what the example tool get_room calls) answered `status`."""
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    same = [r for r in site_map["requests"] if r["path_template"] == r3["path_template"] and r["method"] == "GET"]
    for r in same:
        r.update(status=status, response_sample="Expectation failed: Unsupported buyer locale", **extra)
    return same


def _refused(example_result, site_map):
    return [e for e in validate_scan_result(example_result, site_map) if "was refused by the site" in e]


def test_a_tool_whose_only_recorded_answers_are_errors_is_refused(example_result, site_map):
    _answers(site_map, 417, triggered_by="page_load:p1")
    assert _refused(example_result, site_map) == [
        "get_room: every recorded GET /api/room/{id} was refused by the site "
        "(417 Expectation failed: Unsupported buyer locale); skip it with the reason instead of making a tool"]


def test_a_5xx_only_endpoint_is_refused_too(example_result, site_map):
    _answers(site_map, 500, triggered_by="page_load:p1")
    assert len(_refused(example_result, site_map)) == 1


def test_one_success_on_the_same_method_and_path_keeps_the_tool(example_result, site_map):
    same = _answers(site_map, 417, triggered_by="page_load:p1")
    site_map["requests"].append({**copy.deepcopy(same[0]), "id": "r11", "status": 200})
    assert _refused(example_result, site_map) == []


def test_a_refusal_on_another_method_does_not_count(example_result, site_map):
    """The rule looks only at the tool's own method and path."""
    _answers(site_map, 200)
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    site_map["requests"].append({**copy.deepcopy(r3), "id": "r11", "method": "POST", "status": 417})
    assert _refused(example_result, site_map) == []


def test_401_and_403_are_needs_login_when_the_site_has_a_login(example_result, site_map):
    _answers(site_map, 401, triggered_by="page_load:p1")
    assert len(_refused(example_result, site_map)) == 1  # no login in the scan: really refused
    site_map["scan"].setdefault("options", {})["login"] = True
    assert _refused(example_result, site_map) == []
    site_map["scan"]["options"]["login"] = False
    _answers(site_map, 403, triggered_by="page_load:p1")
    site_map["auth_facts"] = [{"header": "x-token"}]
    assert _refused(example_result, site_map) == []


def test_a_401_marked_auth_required_is_needs_login_even_without_a_login_scan(example_result, site_map):
    _answers(site_map, 401, triggered_by="page_load:p1", auth_required=False)
    assert len(_refused(example_result, site_map)) == 1
    _answers(site_map, 401, triggered_by="page_load:p1", auth_required=True)
    assert _refused(example_result, site_map) == []


def test_a_write_answered_404_or_409_is_not_refused_but_a_read_is(example_result, site_map):
    """A fake id (404) or a state (409) answered to a scanner write is about the value."""
    same = _answers(site_map, 404, triggered_by="page_load:p1")
    assert len(_refused(example_result, site_map)) == 1  # the GET tool: a plain read, 404 only
    for r in same:
        r["method"] = "POST"
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "get_room")
    tool["action"]["request"]["method"] = "POST"
    assert _refused(example_result, site_map) == []


def test_the_message_lists_every_status(example_result, site_map):
    same = _answers(site_map, 417, triggered_by="page_load:p1")
    site_map["requests"].append({**copy.deepcopy(same[0]), "id": "r11", "status": 500})
    assert "(417, 500 Expectation" in _refused(example_result, site_map)[0]


def test_a_null_triggered_by_does_not_crash(example_result, site_map):
    _answers(site_map, 422, triggered_by=None)
    assert len(_refused(example_result, site_map)) == 1


def test_a_422_from_a_form_with_fake_values_is_not_a_refusal(example_result, site_map):
    _answers(site_map, 422, triggered_by="form:f1")
    assert _refused(example_result, site_map) == []
    _answers(site_map, 422, triggered_by="page_load:p1")  # the same answer to a plain page load is
    assert len(_refused(example_result, site_map)) == 1


def test_a_retry_request_400_is_not_a_refusal(example_result, site_map):
    same = _answers(site_map, 400, triggered_by="action:a1")
    site_map["forms"][0]["retry"] = {"field": "phone", "value": "x", "status": 400, "accepted": False,
                                     "request_ids": [same[0]["id"]]}
    assert _refused(example_result, site_map) == []


def test_a_request_with_no_recorded_answer_is_not_refused(example_result, site_map):
    _answers(site_map, 0, triggered_by="page_load:p1", not_sent=True)
    assert _refused(example_result, site_map) == []
    _answers(site_map, 429, triggered_by="page_load:p1", not_sent=False)
    assert _refused(example_result, site_map) == []  # too many requests passes
    _answers(site_map, 500, triggered_by="page_load:p1", not_sent=False)
    assert len(_refused(example_result, site_map)) == 1


def test_the_prompt_tells_the_agent_to_skip_a_refused_request():
    assert "ONLY ever refused" in SYSTEM_PROMPT
    assert "the site refused\n  it when the scan saw it" in SYSTEM_PROMPT
