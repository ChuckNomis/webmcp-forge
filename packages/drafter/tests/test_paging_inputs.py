"""#3: a page number and a page size are optional whole numbers. Code writes that, not the model."""
import copy

import pytest

from webmcp_forge_drafter.paging_inputs import fix_paging_inputs
from webmcp_forge_drafter.schema_gen import base_tool

URL = "https://tickets.example.com/api/v2/shows/history"


def request(rid="r1", **query):
    return {"id": rid, "method": "GET", "url": URL, "path_template": "/api/v2/shows/history", "status": 200,
            "query": {k: [v] for k, v in query.items()}, "response_sample": "{}"}


def draft(*names, path="/api/v2/shows/history"):
    text = {"type": "string", "description": "As the site counts them.", "pattern": "^[0-9]+$", "minLength": 1, "maxLength": 3}
    return {"manifest": {"tools": [{
        "name": "list_past_shows",
        "input_schema": {"type": "object", "properties": {n: dict(text) for n in names}, "required": list(names)},
        "action": {"type": "api_call", "request": {"method": "GET", "path": path, "query": {n: "{{" + n + "}}" for n in names}}}}]}}


def fixed(doc, *requests):
    fix_paging_inputs(doc, {"scan": {"target_url": URL}, "requests": list(requests)})
    return doc["manifest"]["tools"][0]["input_schema"]


def test_page_and_size_become_optional_numbers():
    number = {"type": "integer", "description": "As the site counts them.", "minimum": 1}
    assert fixed(draft("page", "limit"), request(page="1", limit="24")) == {
        "type": "object", "properties": {"page": number, "limit": number}}


@pytest.mark.parametrize("key, least", [("offset", 0), ("pageNumber", 1), ("per_page", 1), ("page_size", 1)])
def test_other_names_of_a_page_number(key, least):
    assert fixed(draft(key), request(**{key: "10"}))["properties"][key]["minimum"] == least


def test_a_page_that_starts_at_zero_can_be_zero():
    assert fixed(draft("page"), request(page="0"), request("r2", page="1"))["properties"]["page"]["minimum"] == 0


def test_a_required_filter_stays_required():
    assert fixed(draft("page", "year"), request(page="1", year="2020"))["required"] == ["year"]


def test_a_page_code_stays_text():
    doc = draft("page")
    before = copy.deepcopy(doc)
    fixed(doc, request(page="1"), request("r2", page="abc"))
    assert doc == before


def test_a_page_the_scan_never_sent_stays():
    doc = draft("page")
    before = copy.deepcopy(doc)
    fixed(doc)
    assert doc == before


def test_a_second_use_is_left_alone():
    doc = draft("page", path="/api/v2/shows/{{page}}")
    before = copy.deepcopy(doc)
    fixed(doc, request(page="1"), {**request("r2", page="1"), "path_template": "/api/v2/shows/{id}", "url": URL.replace("history", "7")})
    assert doc == before


def test_the_values_a_schema_names_become_numbers_too():
    doc = draft("limit")
    doc["manifest"]["tools"][0]["input_schema"]["properties"]["limit"].update(enum=["12", "24"], default="24", examples=["12"])
    prop = fixed(doc, request(limit="24"))["properties"]["limit"]
    assert (prop["type"], prop["enum"], prop["default"], prop["examples"]) == ("integer", [12, 24], 24, [12])


def test_a_choice_that_is_not_a_number_stays_text():
    doc = draft("limit")
    doc["manifest"]["tools"][0]["input_schema"]["properties"]["limit"]["enum"] = ["24", "all"]
    before = copy.deepcopy(doc)
    fixed(doc, request(limit="24"))
    assert doc == before


def test_code_offers_a_number_from_the_start():
    schema, _ = base_tool(request(page="1", limit="24", year="2020"))
    assert {k: v["type"] for k, v in schema["properties"].items()} == {"page": "integer", "limit": "integer", "year": "string"}
