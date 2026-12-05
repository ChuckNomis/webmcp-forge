"""#56: the shared check of a scan-result's rescan_requests (webmcp_forge_schema.rescan)."""

import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc
from webmcp_forge_schema.rescan import rescan_errors, site_map_sha256


def load(name):
    return copy.deepcopy(json.loads((EXAMPLES_DIR / name).read_text("utf-8")))


@pytest.fixture
def site_map():
    return load("site-map.restful-booker.json")


def _draft(site_map, *items):
    doc = load("scan-result.restful-booker.json")
    doc["rescan_requests"] = [{"id": f"r{i}", **item} for i, item in enumerate(items, 1)]
    doc["rescan_site_map_sha256"] = site_map_sha256(site_map)
    return doc


FORM = {"kind": "form", "target": {"form_id": "f1"}, "reason": "The topic select has no options.",
        "evidence": [{"form_id": "f1"}, {"not_explored": 0}]}
PAGE = {"kind": "page", "target": {"url": "/rooms"}, "reason": "The rooms page was never reached.",
        "evidence": [{"page": "/"}, {"request_id": "r1"}]}


@pytest.mark.parametrize("kind", ["form", "probe_limits", "retry_rejected"])
def test_each_form_kind_is_valid(site_map, kind):
    doc = _draft(site_map, {**FORM, "kind": kind})
    assert validate_doc("scan-result", doc) == []
    assert rescan_errors(doc, site_map) == []


def test_a_page_request_with_a_path_or_the_same_origin_is_valid(site_map):
    doc = _draft(site_map, PAGE, {**PAGE, "target": {"url": "http://localhost:3003/rooms?x=1"}})
    assert validate_doc("scan-result", doc) == []
    assert rescan_errors(doc, site_map) == []


def test_a_draft_without_the_key_is_unchanged(site_map):
    doc = load("scan-result.restful-booker.json")
    assert "rescan_requests" not in doc
    assert rescan_errors(doc, site_map) == []


@pytest.mark.parametrize("bad", [
    {**FORM, "kind": "login"},
    {**FORM, "command": "webmcp-forge-scan --allow-mutations"},
    {**FORM, "evidence": []},
    {**FORM, "target": {"form_id": "f1", "url": "/"}},
    {**FORM, "reason": " "},
])
def test_the_schema_refuses_a_bad_item(site_map, bad):
    assert validate_doc("scan-result", _draft(site_map, bad)) != []


def test_more_than_ten_is_refused(site_map):
    assert validate_doc("scan-result", _draft(site_map, *[FORM] * 11)) != []


@pytest.mark.parametrize("url", ["//evil.example/x", "/x\\..\\y", "http://user:pw@localhost:3003/x",
                                 "http://localhost:4000/x", "https://localhost:3003/x", "http://evil.example/x",
                                 "javascript:alert(1)", "rooms", "/x\ny", "http://[oops/x",
                                 "http://localhost:0/x"])
def test_a_url_on_another_origin_is_refused(site_map, url):
    errors = rescan_errors(_draft(site_map, {**PAGE, "target": {"url": url}}), site_map)
    assert errors and errors[0].startswith("scan-result: rescan r1: url "), errors


def test_ids_must_exist_in_the_site_map(site_map):
    doc = _draft(site_map, {**FORM, "target": {"form_id": "f9"}},
                 {**FORM, "evidence": [{"request_id": "r99"}, {"page": "/nope"}, {"not_explored": 7}]})
    assert rescan_errors(doc, site_map) == [
        "scan-result: rescan r1: form f9 is not in the site map",
        "scan-result: rescan r2: evidence request r99 is not in the site map",
        "scan-result: rescan r2: evidence page /nope is not in the site map",
        "scan-result: rescan r2: evidence not_explored 7 is not in the site map (it has 2)",
    ]


def test_kind_and_target_must_fit(site_map):
    doc = _draft(site_map, {**FORM, "target": {"url": "/"}}, {**PAGE, "target": {"form_id": "f1"}})
    assert rescan_errors(doc, site_map) == [
        "scan-result: rescan r1: kind form needs a target form_id",
        "scan-result: rescan r2: kind page needs a target url",
    ]


def test_ids_must_be_unique(site_map):
    doc = _draft(site_map, FORM, FORM)
    doc["rescan_requests"][1]["id"] = "r1"
    assert rescan_errors(doc, site_map) == ["scan-result: rescan r1: id used twice"]


def test_a_list_for_another_site_map_is_refused(site_map):
    doc = _draft(site_map, FORM)
    other = copy.deepcopy(site_map)
    other["forms"][0]["fields"] = []
    assert rescan_errors(doc, other) == [
        "scan-result: rescan_site_map_sha256 does not match this site map (the list was made for another scan)"]
    assert rescan_errors(doc, other, check_hash=False) == []
    del doc["rescan_site_map_sha256"]
    assert rescan_errors(doc, site_map) == ["scan-result: rescan_site_map_sha256 is missing"]


def test_the_hash_ignores_key_order(site_map):
    shuffled = json.loads(json.dumps(site_map, sort_keys=True))
    assert site_map_sha256(shuffled) == site_map_sha256(site_map)


def test_a_site_map_with_a_rescans_log_and_a_scope_skip_is_valid(site_map):
    site_map["rescans"] = [{"rescan_id": "r1", "kind": "retry_rejected", "target": "f1", "status": "skipped",
                            "detail": "needs --allow-mutations and write scope", "at": "2026-11-06T10:00:00Z"}]
    site_map["not_explored"].append({"target": "form:f1", "reason": "scope", "detail": "rescan r1"})
    assert validate_doc("site-map", site_map) == []
    site_map["rescans"][0]["status"] = "maybe"
    assert validate_doc("site-map", site_map) != []


def test_a_form_whose_page_is_on_another_host_is_refused(site_map):
    """Codex on #56: the scanner loads the form's page, so a hand-edited page URL must not lead elsewhere."""
    site_map["pages"][0]["url"] = "https://other.example/form"
    errors = rescan_errors(_draft(site_map, FORM), site_map)
    assert errors == ["scan-result: rescan r1: form f1 is not on a page of http://localhost:3003/"]


def test_a_form_page_url_that_cannot_be_parsed_is_refused_not_a_crash(site_map):
    site_map["pages"][0]["url"] = "http://[oops/form"
    assert rescan_errors(_draft(site_map, FORM), site_map) == [
        "scan-result: rescan r1: form f1 is not on a page of http://localhost:3003/"]


EXPLORE = {"kind": "explore", "target": {"url": "/rooms"}, "reason": "Apply the date filter and read the rooms left.",
           "evidence": [{"page": "/"}]}


def test_an_explore_request_is_checked_like_a_page_request(site_map):
    """#375: an experiment for webmcp-forge-explore --rescan: a page URL of the site, never a form id."""
    doc = _draft(site_map, EXPLORE)
    assert validate_doc("scan-result", doc) == [] and rescan_errors(doc, site_map) == []
    doc = _draft(site_map, {**EXPLORE, "target": {"form_id": "f1"}}, {**EXPLORE, "target": {"url": "http://evil.example/"}})
    assert rescan_errors(doc, site_map) == [
        "scan-result: rescan r1: kind explore needs a target url",
        "scan-result: rescan r2: url 'http://evil.example/' is not a path on http://localhost:3003/",
    ]
    log = {"rescan_id": "r1", "kind": "explore", "target": "/rooms", "status": "done", "detail": "1 flow", "at": "2026-11-15T00:00:00Z"}
    assert validate_doc("site-map", {**site_map, "rescans": [log]}) == []
