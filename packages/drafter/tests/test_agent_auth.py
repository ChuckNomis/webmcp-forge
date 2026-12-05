"""Loader slice 5: the manifest's `auth` block in the agent's models and validator.

The agent drafts `auth` from the scanner's facts (auth_draft.py, tests at the end). The first tests make
sure that a draft that has it is read, kept and checked, and that it cannot be used to smuggle a bad header or a bad
origin in.
"""
import copy
import json

import pytest

from webmcp_forge_drafter.models import AuthEvidence, Manifest
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema import EXAMPLES_DIR


def tool(result, name):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


AUTH = {
    "token": {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "token"}},
    "send": {"header": "Authorization", "prefix": "Bearer "},
    "renew_on": [401],
    "extra_headers": [{"name": "X-Signature", "value": {"from": "request", "method": "GET", "path": "/api/sig",
                                                         "read": {"header": "X-Signature"}}, "on_methods": ["POST"]}],
}


FACTS = [
    {"header": "authorization", "role": "pass", "prefix": "Bearer ",
     "sources": [{"from": "request", "method": "POST", "path": "/api/session",
                  "read": {"json": "token"}, "request_id": "r1"}],
     "request_ids": ["r2"], "statuses": [200], "sent_to": ["http://localhost:3003"]},
    {"header": "x-signature", "role": "signature",
     "sources": [{"from": "request", "method": "GET", "path": "/api/sig",
                  "read": {"header": "x-signature"}, "request_id": "r2"}],
     "request_ids": ["r1"], "statuses": [200], "sent_to": ["http://localhost:3003"]},
]
EVIDENCE = [
    {"header": "authorization", "source_request_ids": ["r1"], "protected_request_ids": ["r2"], "confidence": 0.9},
    {"header": "x-signature", "source_request_ids": ["r2"], "protected_request_ids": ["r1"], "confidence": 0.8},
]


@pytest.fixture
def with_auth(example_result, site_map):
    example_result["manifest"]["auth"] = copy.deepcopy(AUTH)
    example_result["auth_evidence"] = copy.deepcopy(EVIDENCE)
    site_map["auth_facts"] = copy.deepcopy(FACTS)
    tool(example_result, "get_room")["action"]["request"]["auth"] = True
    return example_result


def test_a_draft_with_auth_is_clean(with_auth, site_map):
    assert validate_scan_result(with_auth, site_map) == []


def test_the_models_keep_auth_as_written():
    doc = json.loads((EXAMPLES_DIR / "manifest.auth.json").read_text("utf-8"))
    manifest = Manifest.model_validate(doc)
    assert manifest.auth is not None and manifest.tools[0].action.request.auth is True
    dumped = manifest.model_dump(mode="json", exclude_none=True, by_alias=True)
    assert dumped["auth"] == doc["auth"]  # `from` and `json` come back under their JSON names


CASES = [
    ("auth: send.header Cookie is not a usable header name",
     lambda r: r["manifest"]["auth"]["send"].update(header="Cookie")),
    ("auth: extra header Authorization is not a usable header name",
     lambda r: r["manifest"]["auth"]["extra_headers"][0].update(name="Authorization")),
    ("auth: extra header Content-Type is not a usable header name",
     lambda r: r["manifest"]["auth"]["extra_headers"][0].update(name="Content-Type")),
    ("auth.token: a pass request takes no input, so its body has no placeholder",
     lambda r: r["manifest"]["auth"]["token"].update(body={"who": "{{user}}"})),
    ("auth.token: csrf key Host is not a usable header name",
     lambda r: r["manifest"]["auth"]["token"].update(
         csrf={"from": "meta", "name": "csrf-token", "send_as": "header", "key": "Host"})),
    ("auth.token: csrf of a pass request must go in a header",
     lambda r: r["manifest"]["auth"]["token"].update(
         csrf={"from": "meta", "name": "csrf-token", "send_as": "field", "key": "csrf"})),
    ("auth.token: a form body must be flat",
     lambda r: r["manifest"]["auth"]["token"].update(encoding="form", body={"a": {"b": 1}})),
    ("auth.token: a form body must be flat",
     lambda r: r["manifest"]["auth"]["token"].update(encoding="form", body=None)),
    ("auth: header x-api-key is named twice",
     lambda r: (r["manifest"]["auth"]["send"].update(header="X-Api-Key"),
                r["manifest"]["auth"]["extra_headers"][0].update(name="x-api-key"))),
    ("auth: send_to https://api.example.com is not in origins or endpoint_allowlist",
     lambda r: r["manifest"]["auth"].update(send_to=["https://api.example.com"])),
    ("get_room: request.auth needs the manifest's auth block",
     lambda r: r["manifest"].pop("auth")),
    ("auth: no tool has request.auth, so the block does nothing",
     lambda r: tool(r, "get_room")["action"]["request"].pop("auth")),
]


EVIDENCE_CASES = [
    ("auth_evidence: no item for auth header x-signature", lambda r, m: r["auth_evidence"].pop()),
    ("auth_evidence: the manifest has no auth block", lambda r, m: (r["manifest"].pop("auth"), tool(r, "get_room")["action"]["request"].pop("auth"))),
    ("auth_evidence: header authorization is cited twice", lambda r, m: r["auth_evidence"].append(dict(EVIDENCE[0]))),
    ("auth_evidence: header x-other is not sent by the auth block",
     lambda r, m: r["auth_evidence"].append({**EVIDENCE[0], "header": "x-other"})),
    ("auth_evidence: header authorization is not in the site-map's auth_facts", lambda r, m: m["auth_facts"].pop(0)),
    ("auth_evidence: authorization: r99 in protected_request_ids is not a request",
     lambda r, m: r["auth_evidence"][0].update(protected_request_ids=["r99"])),
    ("auth_evidence: authorization: r1 did not send this header",
     lambda r, m: r["auth_evidence"][0].update(protected_request_ids=["r1"])),
    ("auth_evidence: authorization: r2 is not a source of the pass the auth block reads",
     lambda r, m: r["auth_evidence"][0].update(source_request_ids=["r2"])),
    ("auth_evidence: authorization: the auth block reads the pass from a place the scanner did not see",
     lambda r, m: r["manifest"]["auth"]["token"].update(path="/api/other")),
    ("auth_evidence: authorization: source_request_ids must cite r1",
     lambda r, m: r["auth_evidence"][0].update(source_request_ids=[])),
    ("auth_evidence: authorization: r2 is not a source of the pass the auth block reads",
     lambda r, m: (m["auth_facts"][0]["sources"].append({"from": "request", "method": "GET", "path": "/api/other",
                                                         "read": {"json": "x"}, "request_id": "r2"}),
                   r["auth_evidence"][0].update(source_request_ids=["r2"]))),
]


def test_an_empty_source_list_is_fine_when_the_scanner_dropped_the_request_id(with_auth, site_map):
    del site_map["auth_facts"][0]["sources"][0]["request_id"]
    with_auth["auth_evidence"][0]["source_request_ids"] = []
    assert validate_scan_result(with_auth, site_map) == []


@pytest.mark.parametrize("change", [{"protected_request_ids": ["Bearer SECRET-VALUE-0001"]},
                                    {"source_request_ids": ["Bearer SECRET-VALUE-0001"]}])
def test_the_model_refuses_a_value_in_a_request_id_list(change):
    with pytest.raises(ValueError):
        AuthEvidence.model_validate({**EVIDENCE[0], **change})


def test_the_model_needs_source_request_ids():
    with pytest.raises(ValueError):
        AuthEvidence.model_validate({k: v for k, v in EVIDENCE[0].items() if k != "source_request_ids"})


@pytest.mark.parametrize("expected, mutate", EVIDENCE_CASES)
def test_each_auth_evidence_check_fires(expected, mutate, with_auth, site_map):
    mutate(with_auth, site_map)
    assert any(expected in e for e in validate_scan_result(with_auth, site_map)), expected


@pytest.mark.parametrize("expected, mutate", CASES)
def test_each_auth_check_fires(expected, mutate, with_auth, site_map):
    mutate(with_auth)
    assert any(expected in e for e in validate_scan_result(with_auth, site_map)), expected


# ---- the agent drafts the block itself (auth_draft.py), the same in both flows -----------------------

from fakes import ScriptedChatModel, final  # noqa: E402
from webmcp_forge_drafter.agent import run_agent  # noqa: E402
from webmcp_forge_drafter.unit_flow import run_units_agent  # noqa: E402
from test_unit_flow import script, unit_answers  # noqa: E402


def _both_flows(site_map, example_result):
    """The draft the model wrote (no auth), run through the single flow and the unit flow."""
    single = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    units = run_units_agent(site_map, ScriptedChatModel(responses=script(unit_answers(site_map, example_result))),
                            model_name="m", parallel=1)
    return [single, units]


def test_golden_shaped_facts_give_the_auth_block_and_its_evidence_in_both_flows(site_map, example_result):
    site_map["auth_facts"] = copy.deepcopy(FACTS)
    for run in _both_flows(site_map, example_result):
        assert run.errors == []
        doc = run.result.to_json()
        assert doc["manifest"]["auth"]["token"] == AUTH["token"]
        assert doc["manifest"]["auth"]["send"] == {"header": "authorization", "prefix": "Bearer "}
        # the signature was only sent by a GET here, so it is sent on GET (an absent list would mean the writes)
        assert doc["manifest"]["auth"]["extra_headers"] == [
            {"name": "x-signature", "value": {"from": "request", "method": "GET", "path": "/api/sig", "read": {"header": "x-signature"}},
             "on_methods": ["GET"]}]
        assert doc["auth_evidence"] == [{**e, "confidence": 0.9} for e in EVIDENCE]  # a known source request
        assert tool(doc, "search_rooms")["action"]["request"]["auth"] is True  # GET /api/room sent the pass
        assert "auth" not in tool(doc, "create_booking")["action"]["request"]
        assert validate_scan_result(doc, site_map) == []


def test_no_auth_facts_no_auth_block(site_map, example_result):
    for run in _both_flows(site_map, example_result):
        assert run.result.manifest.auth is None and run.result.auth_evidence is None


def test_two_pass_headers_are_ambiguous_so_no_block_and_a_note(site_map, example_result):
    site_map["auth_facts"] = [FACTS[0], {**FACTS[0], "header": "x-api-token"}]
    for run in _both_flows(site_map, example_result):
        assert run.result.manifest.auth is None and run.errors == []
        assert any("several login-pass headers" in n for n in run.result.review_notes)


def _draft(site_map, example_result, facts):
    site_map["auth_facts"] = copy.deepcopy(facts)
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    return run.result.to_json(), run


def test_the_same_pass_in_a_request_and_in_storage_takes_the_request(site_map, example_result):
    storage = {"from": "session_storage", "name": "gf_order_session", "json": "token"}
    facts = copy.deepcopy(FACTS)
    facts[0]["sources"] = [storage, facts[0]["sources"][0]]
    doc, run = _draft(site_map, example_result, facts)
    assert run.errors == [] and doc["manifest"]["auth"]["token"] == AUTH["token"]
    facts[0]["sources"] = [storage]  # only storage: used, with no source request to cite
    doc, run = _draft(site_map, example_result, facts)
    assert run.errors == [] and doc["manifest"]["auth"]["token"] == storage
    assert doc["auth_evidence"][0]["source_request_ids"] == [] and doc["auth_evidence"][0]["confidence"] == 0.6


def test_two_request_sources_or_a_route_template_path_are_not_one_place(site_map, example_result):
    facts = copy.deepcopy(FACTS)
    facts[0]["sources"].append({**facts[0]["sources"][0], "path": "/api/other", "request_id": "r3"})
    doc, run = _draft(site_map, example_result, facts)
    assert "auth" not in doc["manifest"] and any("not one place" in n for n in doc["review_notes"])
    facts[0]["sources"] = [{**facts[0]["sources"][0], "path": "/api/sessions/{id}/token"}]
    doc, run = _draft(site_map, example_result, facts)
    assert "auth" not in doc["manifest"]


def test_the_model_cannot_write_auth(site_map, example_result):
    example_result["manifest"]["auth"] = copy.deepcopy(AUTH)
    example_result["auth_evidence"] = copy.deepcopy(EVIDENCE)
    tool(example_result, "get_room")["action"]["request"]["auth"] = True
    doc, run = _draft(site_map, example_result, [])  # no facts: all of it is dropped, and the draft is clean
    assert run.errors == [] and "auth" not in doc["manifest"] and "auth_evidence" not in doc
    assert "auth" not in tool(doc, "get_room")["action"]["request"]


def test_a_signature_with_no_clear_source_withholds_the_block_with_a_note(site_map, example_result):
    facts = copy.deepcopy(FACTS)
    facts[1]["sources"] = []
    doc, run = _draft(site_map, example_result, facts)
    assert "auth" not in doc["manifest"] and run.errors == []
    assert any("x-signature" in n for n in doc["review_notes"])


def test_no_tool_calls_a_request_that_sent_the_pass_no_block(site_map, example_result):
    facts = copy.deepcopy(FACTS)
    facts[0]["request_ids"] = ["r5"]  # POST /api/message: the draft's tool for it is send_contact_message
    example_result["manifest"]["tools"] = [t for t in example_result["manifest"]["tools"] if t["name"] != "send_contact_message"]
    example_result["evidence"].pop("send_contact_message")
    doc, _ = _draft(site_map, example_result, facts)
    assert "auth" not in doc["manifest"]


def test_a_prefix_with_a_request_source_asks_for_a_check_that_it_is_not_doubled(site_map, example_result):
    doc, run = _draft(site_map, example_result, FACTS)
    assert any("prefix is not doubled" in n for n in doc["review_notes"]) and run.errors == []
    facts = copy.deepcopy(FACTS)
    del facts[0]["prefix"]
    doc, _ = _draft(site_map, example_result, facts)
    assert not any("doubled" in n for n in doc["review_notes"])


CSRF_FACT = {"header": "x-csrf-token", "role": "csrf", "sources": [], "request_ids": ["r5"], "statuses": [200],
             "sent_to": ["http://localhost:3003"]}
CSRF_SOURCE = {"from": "cookie", "name": "gf_csrf", "page_ids": ["p1"]}


def test_a_write_tool_gets_csrf_from_one_recorded_header_and_one_cookie(site_map, example_result):
    site_map["csrf_sources"] = [CSRF_SOURCE]
    doc, run = _draft(site_map, example_result, [CSRF_FACT])
    assert run.errors == []
    assert tool(doc, "send_contact_message")["action"]["request"]["csrf"] == {
        "from": "cookie", "name": "gf_csrf", "send_as": "header", "key": "x-csrf-token"}
    assert "csrf" not in tool(doc, "search_rooms")["action"]["request"]  # a GET


def test_unclear_csrf_source_is_not_guessed(site_map, example_result):
    site_map["csrf_sources"] = [CSRF_SOURCE, {**CSRF_SOURCE, "from": "meta", "name": "csrf-token"}]
    doc, run = _draft(site_map, example_result, [CSRF_FACT])
    assert "csrf" not in tool(doc, "send_contact_message")["action"]["request"]
    assert any("CSRF header" in n and "send_contact_message" in n for n in doc["review_notes"])


def test_signature_seen_only_on_writes_is_sent_on_every_write_method(site_map, example_result):
    facts = copy.deepcopy(FACTS)
    facts[1]["request_ids"] = ["r5"]
    doc, run = _draft(site_map, example_result, facts)
    assert doc["manifest"]["auth"]["extra_headers"][0]["on_methods"] == ["POST", "PUT", "PATCH", "DELETE"]


def test_a_csrf_the_model_invented_is_replaced_by_the_derived_one(site_map, example_result):
    tool(example_result, "send_contact_message")["action"]["request"]["csrf"] = {
        "from": "cookie", "name": "gf_csrf", "send_as": "header", "key": "X-Invented"}
    site_map["csrf_sources"] = [CSRF_SOURCE]
    doc, _ = _draft(site_map, example_result, [CSRF_FACT])
    assert tool(doc, "send_contact_message")["action"]["request"]["csrf"]["key"] == "x-csrf-token"


def test_a_fact_whose_source_is_another_cookie_or_a_json_leaf_is_not_drafted(site_map, example_result):
    site_map["csrf_sources"] = [CSRF_SOURCE]
    for src in ({"from": "cookie", "name": "other"}, {"from": "cookie", "name": "gf_csrf", "json": "t"}):
        doc, _ = _draft(site_map, example_result, [{**CSRF_FACT, "sources": [src]}])
        assert "csrf" not in tool(doc, "send_contact_message")["action"]["request"]
        assert any("CSRF header" in n for n in doc["review_notes"])
    doc, _ = _draft(site_map, example_result, [{**CSRF_FACT, "sources": [{"from": "cookie", "name": "gf_csrf"}]}])
    assert tool(doc, "send_contact_message")["action"]["request"]["csrf"]["name"] == "gf_csrf"
