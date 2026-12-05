import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def load_example():
    return copy.deepcopy(
        json.loads((EXAMPLES_DIR / "site-map.restful-booker.json").read_text("utf-8"))
    )


def test_example_is_valid():
    assert validate_doc("site-map", load_example()) == []


def test_a_field_may_carry_its_own_opener_keys():
    # #231: a field in a closed <details> section inside its form
    doc = load_example()
    field = doc["forms"][0]["fields"][0]
    field.update(opener_selector="summary.price", opener_css_selector=None, outer_opener_selectors=["summary.more"])
    assert validate_doc("site-map", doc) == []


def test_field_opener_css_and_outer_need_opener_selector_and_outer_is_not_empty():
    doc = load_example()
    field = doc["forms"][0]["fields"][0]
    field.update(outer_opener_selectors=["summary.more"])
    assert validate_doc("site-map", doc) != []
    field.pop("outer_opener_selectors")
    field.update(opener_selector="summary.price", outer_opener_selectors=[])
    assert validate_doc("site-map", doc) != []


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda d: d["actions"][0].update(risk="unknown"), "risk"),
        (lambda d: d["actions"][0].pop("clicked"), "clicked"),
        (lambda d: d["requests"][0]["request_headers"].update({"Cookie": "s=1"}), "request_headers"),
        (lambda d: d["requests"][0]["request_headers"].update({"authorization": "Bearer x"}), "request_headers"),
        (lambda d: d["requests"][0]["request_headers"].update({"X-CSRFToken": "a"}), "request_headers"),
        (lambda d: d["requests"][0]["request_headers"].update({"X-Session-Id": "f"}), "request_headers"),
        (lambda d: d["requests"][0].update(triggered_by="somewhere"), "triggered_by"),
        (lambda d: d["pages"][0].update(text_excerpt="x" * 2001), "text_excerpt"),
        (lambda d: d["not_explored"].append({"target": "/x", "reason": "because"}), "reason"),
    ],
)
def test_invalid_site_maps_are_rejected(mutate, fragment):
    doc = load_example()
    mutate(doc)
    errors = validate_doc("site-map", doc)
    assert errors and any(fragment in e for e in errors)


def test_page_load_mutation_reason_is_valid():
    doc = load_example()
    doc["not_explored"].append({
        "target": "POST /api/prefs-sync",
        "reason": "page_load_mutation",
        "detail": "allowed page-load POST to /api/prefs-sync from https://example.com/prefs; may write server state",
    })
    assert validate_doc("site-map", doc) == []


def test_not_visible_reason_is_valid():
    doc = load_example()
    doc["not_explored"].append({
        "target": "a1",
        "reason": "not_visible",
        "detail": "visually hidden (1x1 px or outside the page); cannot be clicked",
    })
    assert validate_doc("site-map", doc) == []


def test_csrf_sources_is_optional():
    doc = load_example()
    doc.pop("csrf_sources", None)
    assert validate_doc("site-map", doc) == []
    doc["csrf_sources"] = []
    assert validate_doc("site-map", doc) == []
    doc["csrf_sources"] = [
        {"from": "cookie", "name": "XSRF-TOKEN", "page_ids": ["p1", "p2"]},
        {"from": "meta", "name": "csrf-token", "page_ids": ["p1"]},
        {"from": "input", "name": "_token", "page_ids": []},
    ]
    assert validate_doc("site-map", doc) == []


@pytest.mark.parametrize("bad", [
    {"from": "header", "name": "x-csrf", "page_ids": ["p1"]},          # unknown source
    {"from": "meta", "name": "csrf-token", "page_ids": ["f1"]},        # not a page id
    {"from": "meta", "name": "csrf-token"},                            # page_ids required
    {"from": "meta", "page_ids": ["p1"]},                              # name required
    {"from": "meta", "name": "csrf-token", "page_ids": ["p1"], "value": "s3cret"},  # no value
])
def test_invalid_csrf_sources_are_rejected(bad):
    doc = load_example()
    doc["csrf_sources"] = [bad]
    errors = validate_doc("site-map", doc)
    assert errors and any("csrf_sources" in e for e in errors)


def test_css_selector_fields_accept_null_and_string():
    doc = load_example()
    doc["actions"][0]["css_selector"] = None
    form = doc["forms"][0]
    form["css_selector"] = "#contact"
    form["submit_css_selector"] = None
    form["fields"][0]["css_selector"] = '[name="email"]'
    assert validate_doc("site-map", doc) == []
    form["submit_css_selector"] = 'button[type="submit"]'
    form["fields"][0]["css_selector"] = None
    assert validate_doc("site-map", doc) == []
    doc["actions"][0]["css_selector"] = '[name="go"]'
    assert validate_doc("site-map", doc) == []
    doc["actions"][0]["css_selector"] = 5
    assert validate_doc("site-map", doc) != []


def test_request_may_be_marked_not_sent():
    doc = load_example()
    doc["requests"][0].update(not_sent=True, status=0, response_sample=None)
    assert validate_doc("site-map", doc) == []
    doc["requests"][0]["not_sent"] = "yes"
    assert any("not_sent" in e for e in validate_doc("site-map", doc))


def test_request_may_say_which_field_set_it_off_and_what_it_filled():  # #670
    doc = load_example()
    request = doc["requests"][0]
    for good in ({"field": "region"}, {"field": "", "filled": ["office"]}):  # "": the field has no name
        request["fill_source"] = good
        assert validate_doc("site-map", doc) == []
    for bad in ({}, {"field": "region", "filled": []}, {"field": "region", "filled": True}, {"field": "r", "value": "x"}):
        request["fill_source"] = bad
        assert validate_doc("site-map", doc) != []


def test_field_may_carry_hidden_option_labels_and_loaded_by_page():
    doc = load_example()
    fld = doc["forms"][0]["fields"][0]
    fld.update(hidden=True, option_labels=["Tel Aviv"],
               loaded_by_page={"what": "options", "after": ["city"], "request_ids": ["r1"]})
    assert validate_doc("site-map", doc) == []
    fld["hidden"] = False  # only `true` is written; the key is left out otherwise
    assert any("hidden" in e for e in validate_doc("site-map", doc))
    fld["hidden"] = True
    fld["loaded_by_page"]["what"] = "guess"
    assert validate_doc("site-map", doc) != []
    fld["loaded_by_page"] = {"what": "field", "after": []}
    assert validate_doc("site-map", doc) != []


def test_loaded_by_page_may_list_the_options_for_other_choices():
    doc = load_example()
    fld = doc["forms"][0]["fields"][0]
    fld["loaded_by_page"] = {"what": "options", "after": ["city"], "request_ids": ["r1"],
                             "more": [{"when": {"city": "hfa"}, "options": ["carmel"], "request_ids": ["r1"]}]}
    assert validate_doc("site-map", doc) == []
    fld["loaded_by_page"]["more"][0]["when"] = {"city": 3}  # a list's value is a string
    assert validate_doc("site-map", doc) != []
    fld["loaded_by_page"]["more"][0] = {"when": {}, "options": []}  # request_ids is required
    assert validate_doc("site-map", doc) != []


def test_loaded_by_page_may_say_for_which_choice_a_field_appears():
    doc = load_example()
    fld = doc["forms"][0]["fields"][0]
    fld["loaded_by_page"] = {"what": "field", "after": ["mode"], "request_ids": [],
                             "when": {"mode": "delivery"}}
    assert validate_doc("site-map", doc) == []
    fld["loaded_by_page"]["when"] = {"mode": 1}  # a value is a string
    assert validate_doc("site-map", doc) != []
    del fld["loaded_by_page"]["when"]  # optional: old site-maps still validate
    assert validate_doc("site-map", doc) == []


def test_form_may_list_the_requests_its_submit_sent():
    doc = load_example()
    form = doc["forms"][0]
    form["submit_request_ids"] = [doc["requests"][0]["id"]]
    assert validate_doc("site-map", doc) == []
    form["submit_request_ids"] = []  # submitted, no request recorded (a native post: a page load)
    assert validate_doc("site-map", doc) == []
    del form["submit_request_ids"]  # optional: not known (an old map, or never submitted)
    assert validate_doc("site-map", doc) == []
    for bad in (["f1"], "r1", [1], ["r1", "r1"]):
        form["submit_request_ids"] = bad
        assert any("submit_request_ids" in e for e in validate_doc("site-map", doc)), bad


def test_field_may_be_sensitive_and_form_may_have_probe_messages():
    doc = load_example()
    form = doc["forms"][0]
    form["fields"][0]["sensitive"] = True
    form["probe_messages"] = ["Name must be at least 3 characters"]
    assert validate_doc("site-map", doc) == []
    form["fields"][0]["sensitive"] = False  # only `true` is written
    assert validate_doc("site-map", doc) != []
    form["fields"][0]["sensitive"] = True
    form["probe_messages"] = ["x" * 201]
    assert validate_doc("site-map", doc) != []


def test_scan_options_are_optional_and_boolean():
    doc = load_example()
    assert validate_doc("site-map", doc) == []
    doc["scan"]["options"] = {"probe_limits": True, "dry_run_irreversible": False, "fill_dependent": True}
    assert validate_doc("site-map", doc) == []
    doc["scan"]["options"]["probe_limits"] = "yes"
    assert validate_doc("site-map", doc) != []


GOOD_FACT = {
    "header": "authorization", "role": "pass", "prefix": "Bearer ",
    "sources": [
        {"from": "request", "method": "POST", "path": "/api/session", "read": {"json": "data.token"},
         "request_id": "r1"},
        {"from": "request", "method": "GET", "path": "/api/menu", "read": {"header": "x-sig"}},
        {"from": "cookie", "name": "gf_csrf"},
        {"from": "local_storage", "name": "auth", "json": "key"},
    ],
    "sources_truncated": True,
    "request_ids": ["r2"], "statuses": [0, 200, 401], "sent_to": ["http://localhost:8090"],
}


def test_auth_facts_and_request_auth_names_are_optional():
    doc = load_example()
    doc.pop("auth_facts", None)
    assert validate_doc("site-map", doc) == []
    doc["auth_facts"] = [GOOD_FACT, {**GOOD_FACT, "header": "x-csrf-token", "role": "csrf", "sources": []}]
    doc["requests"][0]["secret_headers"] = ["authorization", "x-csrf-token"]
    doc["requests"][0]["sent_cookies"] = ["gf_session"]
    assert validate_doc("site-map", doc) == []


@pytest.mark.parametrize("change", [
    {"role": "admin"},                                                         # unknown role
    {"value": "s3cret"},                                                       # never a value
    {"sources": [{"from": "cookie", "name": "c", "value": "s3cret"}]},         # never a value
    {"sources": [{"from": "request", "method": "GET", "path": "/a", "read": {"json": "t"},
                  "sample": "s3cret"}]},                                       # never a value
    {"sources": [{"from": "header", "name": "x"}]},                            # unknown source
    {"request_ids": ["p1"]},                                                   # not a request id
])
def test_invalid_auth_facts_are_rejected(change):
    doc = load_example()
    doc["auth_facts"] = [{**GOOD_FACT, **change}]
    errors = validate_doc("site-map", doc)
    assert errors and any("auth_facts" in e for e in errors)


def test_task_not_run_reason_is_valid():
    doc = load_example()
    doc["not_explored"].append({"target": "https://example.com/places/", "reason": "task_not_run",
                                "detail": "Browse the places list (token budget spent)"})
    assert validate_doc("site-map", doc) == []


def test_a_request_may_name_its_graphql_operations():
    # #496: the operation name and type, never the query text
    doc = load_example()
    doc["requests"][0]["graphql"] = [{"operation_name": "ProductSearch", "operation_type": "query"},
                                     {"operation_name": None, "operation_type": None}]
    assert validate_doc("site-map", doc) == []


@pytest.mark.parametrize("ops", [
    [],                                                                   # absent, never empty
    [{"operation_name": "A", "operation_type": "write"}],                 # unknown type
    [{"operation_name": "a b", "operation_type": "query"}],               # not a GraphQL name
    [{"operation_name": "A"}],                                            # type missing
    [{"operation_name": "A", "operation_type": "query", "query": "query A { a }"}],   # never the text
])
def test_a_bad_graphql_entry_is_refused(ops):
    doc = load_example()
    doc["requests"][0]["graphql"] = ops
    assert validate_doc("site-map", doc) != []
