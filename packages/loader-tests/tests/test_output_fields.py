"""#4: a read tool with `output` returns only the picked fields, with new names and no HTML."""
from __future__ import annotations

import json

import pytest
from test_loader import JSON_TYPE, api_tool, call_tool, manifest

pytestmark = pytest.mark.browser

CHANGED = "the answer of the site does not have the fields of this tool: the site may have changed"
OUTPUT = {"from": "data.shows", "fields": {"show_id": "id", "name": "title", "date": "schedule.date"}}
SHOW = {"id": 5001, "title": "<p>Sample band</p>", "img": "a.jpg", "schedule": {"date": "2027-01-04"}}


def shows(*items) -> dict:
    return {"data": {"shows": list(items)}}


@pytest.fixture
def answer(loader_page):
    """answer(the site's answer, output): the result of a tool with that `output` (None: without one)."""
    def run(body, output=OUTPUT, status=200, content_type=JSON_TYPE) -> dict:
        tool = api_tool("list_shows", "GET", "/api/shows")
        if output is not None:
            tool["action"]["output"] = output
        text = body if isinstance(body, str) else json.dumps(body)
        page = loader_page(manifest(tool), {"/api/shows": (status, content_type, text)})
        return call_tool(page, "list_shows", {})["result"]
    return run


def test_only_the_picked_fields_come_back(answer):
    assert answer(shows(SHOW)) == {
        "ok": True, "status": 200, "source": "site", "untrusted": True,
        "data": [{"show_id": 5001, "name": "Sample band", "date": "2027-01-04"}]}


def test_no_from_and_one_object(answer):
    assert answer({"phone": "1", "x": 2}, {"fields": {"phone": "phone"}})["data"] == {"phone": "1"}


def test_a_field_that_some_items_lack_is_only_left_out(answer):
    out = answer(shows(SHOW, {"id": 2, "schedule": {"date": "2027-01-05"}}))
    assert out["data"][0]["name"] == "Sample band"
    assert out["data"][1] == {"show_id": 2, "date": "2027-01-05"}
    assert "missing_fields" not in out


def test_a_field_that_no_item_has_is_reported(answer):
    out = answer(shows({"id": 1, "heading": "A", "schedule": {"date": "2027-01-04"}}))
    assert out["missing_fields"] == ["name"]
    assert out["data"] == [{"show_id": 1, "date": "2027-01-04"}]


def test_null_is_not_missing(answer):
    out = answer(shows({"id": 1, "title": None, "schedule": None}))
    assert out["data"] == [{"show_id": 1, "name": None, "date": None}] and "missing_fields" not in out


@pytest.mark.parametrize("body, data", [(shows(), []), ({"data": {"shows": None}}, None), ({"data": None}, None)])
def test_an_empty_or_null_list_is_not_reported(answer, body, data):
    out = answer(body)
    assert out["data"] == data and "missing_fields" not in out


@pytest.mark.parametrize("body", [{"other": 1}, {"data": {"shows": "x"}}])
def test_from_finds_no_list_or_object(answer, body):
    out = answer(body)
    assert out == {"ok": False, "status": 200, "error": CHANGED, "missing_fields": ["show_id", "name", "date"]}


def test_no_picked_field_at_all_is_a_failure(answer):
    """[{}, {}] with ok: true reads as "two shows without details", not as a site that changed."""
    out = answer(shows({"nr": 1, "heading": "A"}, {"nr": 2, "heading": "B"}))
    assert out == {"ok": False, "status": 200, "error": CHANGED, "missing_fields": ["show_id", "name", "date"]}


def test_a_post_never_becomes_a_failure(loader_page):
    """A write that was done must not look like one that the agent sends again."""
    tool = api_tool("save_show", "POST", "/api/shows")
    tool["action"]["output"] = OUTPUT
    page = loader_page(manifest(tool), {"/api/shows": (200, JSON_TYPE, '{"saved": true}')})
    out = call_tool(page, "save_show", {})["result"]
    assert out["ok"] is True and out["missing_fields"] == ["show_id", "name", "date"]


@pytest.mark.parametrize("value, text", [
    ("<p>Rock &amp; roll</p><!-- x -->", "Rock & roll"),
    ("a < b", "a < b"),
    ("a < b and c > d", "a < b and c > d"),
    (["<b>x</b>", {"y": "<i>z</i>"}], ["x", {"y": "z"}]),
    ("<p>3 < 5 is true</p>", "3 < 5 is true"),
    ("<p>open <b", "open <b"),
    ("<header>Sold out</header><footer>Doors at 20:00</footer>", "Sold out Doors at 20:00"),   # a field is no page
    ('<a title="a > b" href="/x">Tickets</a>', "Tickets"),
    ("<style>p {}</style><p>Hi</p>", "Hi"),
    ('<?xml version="1.0"?><!doctype html><html><body>Hello</body></html>', "Hello"),
    ("<\u200bp>Hi</p>", "Hi"),                                          # a tag split by a hidden character
    ("<p>Bearer&nbsp;abc12345678</p>", "Bearer [secret]"),               # a secret that the markup hid
])
def test_html_becomes_text(answer, value, text):
    assert answer({"t": value}, {"fields": {"text": "t"}})["data"] == {"text": text}


def test_a_masked_value_stays_masked_under_a_new_name(answer):
    assert answer({"db_password": "hunter22"}, {"fields": {"code": "db_password"}})["data"] == {"code": "[secret]"}


def test_items_that_are_not_objects_give_an_empty_object(answer):
    assert answer(shows(None, "x", {"id": 1}), {"from": "data.shows", "fields": {"show_id": "id"}})["data"] == [
        {}, {}, {"show_id": 1}]


def test_built_in_names_are_not_fields(answer):
    out = answer({"id": 1}, {"fields": {"show_id": "id", "a": "constructor", "b": "__proto__"}})
    assert out["data"] == {"show_id": 1} and out["missing_fields"] == ["a", "b"]


@pytest.mark.parametrize("body, status, content_type", [
    ({"data": {"error": "no"}}, 404, JSON_TYPE),
    ("<!doctype html><html><body>Log in</body></html>", 200, "text/html"),
    (shows(*[SHOW] * 1500), 200, JSON_TYPE),                             # over 100,000 characters: cut, so not picked
])
def test_an_error_a_web_page_and_a_cut_answer_stay_as_they_are(answer, body, status, content_type):
    assert answer(body, OUTPUT, status, content_type) == answer(body, None, status, content_type)


def test_the_answer_is_less_than_half(answer):
    item = {**SHOW, "internal_code": "x" * 30, "note": "<p></p>" * 15}
    body = shows(*[{**item, "id": i} for i in range(100)])
    assert len(json.dumps(answer(body))) < len(json.dumps(answer(body, None))) / 2


@pytest.mark.parametrize("output", [
    {"fields": {"name": "pass\u200bword"}},
    {"from": "pass\u200bword", "fields": {"name": "x"}},
    {"fields": {"name": "in.pass\u200bword"}},
])
def test_a_hidden_character_in_a_secret_key_does_not_get_past_the_mask(answer, output):
    """Codex review: the first scrub does not know the split key, and the pick then drops it."""
    out = answer({"pass\u200bword": {"x": "hunter22"} if "from" in output else "hunter22",
                  "in": {"pass\u200bword": "hunter22"}}, output)
    assert "hunter22" not in json.dumps(out)
