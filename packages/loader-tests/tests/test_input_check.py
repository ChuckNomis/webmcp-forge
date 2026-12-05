"""Ticket #32: the agent's input is checked against the tool's input_schema before anyone is asked or anything is sent.

Short story. An agent calls `book` with `checkin: "next friday"` and no `nights`. Before this check the person
was asked "Allow?" and the site then answered with its own error (or the call went out half empty). Now the
loader says "input is not valid: checkin must be a date like 2026-10-31" at once, asks nobody, sends nothing.

The check is careful not to refuse anything it does not understand: only the keywords below are read, every
other keyword is ignored, nothing is converted or defaulted (the text "2" is not turned into 2), and keys the
schema does not list are tolerated, as the executors already ignore or report them.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from test_loader import JSON_TYPE, api_fetches, api_tool, call_tool, manifest

pytestmark = pytest.mark.browser

SCHEMA_PROPS = {
    "checkin": {"type": "string", "format": "date"},
    "nights": {"type": "integer", "minimum": 1, "maximum": 30},
    "email": {"type": "string", "format": "email"},
    "kind": {"enum": ["single", "double"]},
    "name": {"type": "string", "minLength": 2, "maxLength": 10},
    "price": {"type": "number", "exclusiveMinimum": 0},
    "guests": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1, "maxItems": 3},
    "address": {"type": "object", "properties": {"street": {"type": "string"}}, "required": ["street"]},
    "vip": {"type": "boolean"},
    "tag": {"const": "web"},
}
GOOD = {"checkin": "2026-10-31", "nights": 2}

BOOK = api_tool("book", "POST", "/api/booking", consequential=True, properties=SCHEMA_PROPS, required=["checkin", "nights"],
                body={"checkin": "{{checkin}}", "nights": "{{nights}}"})
BOOKED = (201, JSON_TYPE, json.dumps({"bookingid": 7}))


def open_booking(loader_page, route=BOOKED, tool=BOOK):
    page = loader_page(manifest(tool), {"/api/booking": route})
    page.dialogs = []
    page.on("dialog", lambda d: (page.dialogs.append(d.message), d.accept()))
    return page


def refused(page, args):
    out = call_tool(page, "book", args)["result"]
    assert out["ok"] is False and out["error"].startswith("input is not valid: "), out
    return out


# ---- a valid call is untouched ---------------------------------------------------------------------------------------


def test_a_valid_input_goes_through_after_the_question(loader_page):
    page = open_booking(loader_page)

    out = call_tool(page, "book", {**GOOD, "email": "a@b.co", "kind": "double", "guests": [1, 2]})["result"]

    assert out == {"ok": True, "status": 201, "source": "site", "untrusted": True, "data": {"bookingid": 7}}
    assert len(page.dialogs) == 1


def test_a_real_server_422_still_passes_through_to_the_agent(loader_page):
    """The check only refuses what the schema can see. The site's own rules are the site's to answer."""
    page = open_booking(loader_page, (422, JSON_TYPE, json.dumps({"error": "that room is not free on those nights"})))

    out = call_tool(page, "book", GOOD)["result"]

    assert out == {"ok": False, "status": 422, "source": "site", "untrusted": True, "data": {"error": "that room is not free on those nights"}}


# ---- an invalid call is refused before anyone is asked --------------------------------------------------------------------


@pytest.mark.parametrize("args, message", [
    ({"nights": 2}, "checkin is required"),
    ({"checkin": "2026-10-31"}, "nights is required"),
    ({"checkin": None, "nights": 2}, "checkin is required"),                       # null is not a value for a required input
    ({"checkin": "next friday", "nights": 2}, "checkin must be a date like 2026-10-31 (YYYY-MM-DD)"),
    ({"checkin": "2026-02-30", "nights": 2}, "checkin must be a date like 2026-10-31"),   # not a real day
    ({"checkin": "2026-10-5", "nights": 2}, "checkin must be a date like 2026-10-31"),
    ({"checkin": "2026-10-31", "nights": "2"}, 'nights must be a whole number (got the text "2")'),   # no conversion
    ({"checkin": "2026-10-31", "nights": 2.5}, "nights must be a whole number (got the number 2.5)"),
    ({"checkin": 20261031, "nights": 2}, "checkin must be a string (got the number 20261031)"),
    ({"checkin": "2026-10-31", "nights": 0}, "nights must be at least 1"),
    ({"checkin": "2026-10-31", "nights": 31}, "nights must be at most 30"),
    ({**GOOD, "email": "not-an-email"}, "email must be an email address"),
    ({**GOOD, "kind": "triple"}, 'kind must be one of: "single", "double"'),
    ({**GOOD, "name": "x"}, "name must have at least 2 characters"),
    ({**GOOD, "name": "x" * 11}, "name must have at most 10 characters"),
    ({**GOOD, "price": 0}, "price must be more than 0"),
    ({**GOOD, "guests": []}, "guests must have at least 1 items"),
    ({**GOOD, "guests": [1, 2, 3, 4]}, "guests must have at most 3 items"),
    ({**GOOD, "guests": [1, 0]}, "guests[1] must be at least 1"),
    ({**GOOD, "guests": "two"}, 'guests must be a list (got the text "two")'),
    ({**GOOD, "address": {}}, "address.street is required"),
    ({**GOOD, "address": {"street": 5}}, "address.street must be a string (got the number 5)"),
    ({**GOOD, "address": []}, "address must be an object (got a list)"),
    ({**GOOD, "vip": "yes"}, 'vip must be true or false (got the text "yes")'),
    ({**GOOD, "tag": "app"}, 'tag must be "web"'),
])
def test_an_invalid_input_is_refused_with_a_plain_message_before_anything_happens(loader_page, args, message):
    page = open_booking(loader_page)

    out = refused(page, args)

    assert message in out["error"], out
    assert any(message in problem["message"] for problem in out["invalid"]), out
    assert page.dialogs == []                 # nobody was asked
    assert api_fetches(page) == []            # nothing was sent


@pytest.mark.parametrize("value", [[], "text", 5])         # null is "no input": see test_a_null_input_is_no_input_for_a_tool_that_takes_none
def test_input_that_is_not_an_object_is_refused(loader_page, value):
    page = open_booking(loader_page)

    out = refused(page, value)

    assert "input must be an object" in out["error"]
    assert api_fetches(page) == []


def test_every_problem_is_listed_up_to_ten_with_its_input_name(loader_page):
    page = open_booking(loader_page)

    out = refused(page, {"checkin": "x", "nights": "y", "email": "z", "kind": "k", "name": "n", "guests": [0], "address": {}})

    names = [problem["name"] for problem in out["invalid"]]
    assert names[:3] == ["checkin", "nights", "email"] and "address.street" in names
    assert out["error"] == f"input is not valid: {out['invalid'][0]['message']}"       # the first one, as a sentence


def test_a_long_text_is_cut_in_the_message_and_never_echoed_whole(loader_page):
    page = open_booking(loader_page)

    out = refused(page, {"checkin": "2026-10-31", "nights": "n" * 5000})

    assert len(out["error"]) < 200 and "n" * 31 not in out["error"]


def test_a_huge_list_of_bad_items_ends_fast_with_at_most_ten_problems(loader_page):
    page = open_booking(loader_page)
    started = time.time()

    out = refused(page, {**GOOD, "guests": [0] * 20000})

    assert len(out["invalid"]) <= 10 and time.time() - started < 5


# ---- what the check leaves alone --------------------------------------------------------------------------------------------


def test_a_null_optional_input_counts_as_not_given(loader_page):
    page = open_booking(loader_page)

    out = call_tool(page, "book", {**GOOD, "email": None, "kind": None, "guests": None})["result"]

    assert out["ok"] is True


def test_keys_the_schema_does_not_list_are_tolerated(loader_page):
    tool = {**BOOK, "input_schema": {**BOOK["input_schema"], "additionalProperties": False}}
    page = open_booking(loader_page, tool=tool)

    out = call_tool(page, "book", {**GOOD, "nickname": "Bob"})["result"]

    assert out["ok"] is True


def test_a_whole_number_written_with_a_decimal_point_is_a_whole_number(loader_page):
    page = open_booking(loader_page)

    assert call_tool(page, "book", {"checkin": "2026-10-31", "nights": 3.0})["result"]["ok"] is True


def test_keywords_the_loader_does_not_read_never_refuse_a_call(loader_page):
    odd = {"type": "object", "required": ["a"],
           "properties": {"a": {"type": "string", "format": "hostname", "uniqueItems": True},
                          "b": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                          "c": {"$ref": "#/$defs/nope"},
                          "d": {"type": "somethingnew"}}}
    tool = {**BOOK, "input_schema": odd}
    page = open_booking(loader_page, tool=tool)

    out = call_tool(page, "book", {"a": "anything", "b": 1.5, "c": [1], "d": {"x": 1}})["result"]

    assert out["ok"] is True


def test_a_type_list_allows_each_of_its_types(loader_page):
    tool = {**BOOK, "input_schema": {"type": "object", "properties": {"x": {"type": ["string", "null"]}}, "required": []}}
    page = open_booking(loader_page, tool=tool)

    assert call_tool(page, "book", {"x": "a"})["result"]["ok"] is True
    out = call_tool(page, "book", {"x": 3})["result"]
    assert out["ok"] is False and "x must be string or null" in out["error"]


def test_a_tool_whose_schema_has_no_properties_accepts_any_object(loader_page):
    tool = {**BOOK, "input_schema": {"type": "object"}}
    page = open_booking(loader_page, tool=tool)

    assert call_tool(page, "book", {"anything": [1, {"a": 2}]})["result"]["ok"] is True


# ---- how it fits with the rest of the loader -------------------------------------------------------------------------------


def test_a_call_that_was_already_cancelled_says_cancelled_not_invalid(loader_page):
    page = open_booking(loader_page)

    out = page.evaluate("""async () => {
      const ctl = new AbortController(); ctl.abort();
      const res = await window.__tools.book.execute({}, { signal: ctl.signal });
      return JSON.parse(res.content[0].text);
    }""")

    assert out == {"ok": False, "error": "cancelled"}


def test_the_check_is_the_same_for_a_bridge_tool(loader_page):
    from test_bridge import BRIDGE, bridge_tool

    tool = bridge_tool("pay", "pay", {"amount": "{{amount}}"}, consequential=True,
                       properties={"amount": {"type": "integer", "minimum": 1}}, required=["amount"])
    page = loader_page(manifest(tool))
    page.evaluate(BRIDGE)

    out = call_tool(page, "pay", {"amount": 0})["result"]

    assert out["ok"] is False and "amount must be at least 1" in out["error"]
    assert page.evaluate("window.__bridgeCalls") == []                 # the page's function was never called


# ---- review fixes ------------------------------------------------------------------------------------------------------------


def run_with_raw(page, name, raw):
    return page.evaluate("""async ([name, raw]) => JSON.parse((await window.__tools[name].execute(raw, {})).content[0].text)""", [name, raw])


def test_a_null_input_is_no_input_for_a_tool_that_takes_none(loader_page):
    tool = {**BOOK, "input_schema": {"type": "object"}}
    page = open_booking(loader_page, tool=tool)

    assert run_with_raw(page, "book", None)["ok"] is True


def test_a_null_input_is_refused_when_the_tool_needs_inputs(loader_page):
    page = open_booking(loader_page)

    out = run_with_raw(page, "book", None)

    assert out["ok"] is False and "checkin is required" in out["error"]


def test_a_required_input_may_be_null_when_its_type_allows_null(loader_page):
    schema = {"type": "object", "properties": {"x": {"type": ["string", "null"]}, "y": {"type": "string"}}, "required": ["x", "y"]}
    page = open_booking(loader_page, tool={**BOOK, "input_schema": schema})

    assert call_tool(page, "book", {"x": None, "y": "a"})["result"]["ok"] is True
    out = call_tool(page, "book", {"x": "a", "y": None})["result"]
    assert out["ok"] is False and "y is required" in out["error"]            # null is missing when the type does not allow it
    assert "x is required" in call_tool(page, "book", {"y": "a"})["result"]["error"]   # absent is always missing


@pytest.mark.parametrize("day, ok", [("0099-12-31", True), ("0001-01-01", True), ("0100-02-29", False), ("0400-02-29", True), ("2026-13-01", False)])
def test_dates_in_the_first_centuries_are_real_dates(loader_page, day, ok):
    page = open_booking(loader_page)

    out = call_tool(page, "book", {"checkin": day, "nights": 1})["result"]

    assert (out["ok"] is True) == ok, out


def test_an_object_const_is_shown_as_json_not_as_object_object(loader_page):
    schema = {"type": "object", "properties": {"mode": {"const": {"a": 1}}}}
    page = open_booking(loader_page, tool={**BOOK, "input_schema": schema})

    out = call_tool(page, "book", {"mode": {"a": 2}})["result"]

    assert out["ok"] is False and '{"a":1}' in out["error"] and "[object Object]" not in out["error"]


def test_length_limits_count_characters_not_utf16_units(loader_page):
    schema = {"type": "object", "properties": {"s": {"type": "string", "minLength": 2, "maxLength": 3}}}
    page = open_booking(loader_page, tool={**BOOK, "input_schema": schema})

    assert call_tool(page, "book", {"s": "\U0001F600\U0001F600\U0001F600"})["result"]["ok"] is True      # 3 emoji = 3 characters
    assert "at most 3" in call_tool(page, "book", {"s": "\U0001F600" * 4})["result"]["error"]
    assert "at least 2" in call_tool(page, "book", {"s": "\U0001F600"})["result"]["error"]


FORM_PAGE = '<form id="f" method="get" action="/"><input id="n" name="name"></form>'
NAME_SCHEMA = {"type": "object", "properties": {"name": {"type": "string", "minLength": 2}}, "required": ["name"]}


def test_a_form_tool_is_checked_before_anything_is_typed(loader_page):
    tool = {"name": "fill_form", "description": "Fill the form.", "input_schema": NAME_SCHEMA, "annotations": {}, "consequential": False,
            "action": {"type": "declarative_form", "form_selector": "#f", "fields": {"name": "#n"}}}
    page = loader_page(manifest(tool), body=FORM_PAGE)

    out = call_tool(page, "fill_form", {"name": "x"})["result"]

    assert out["ok"] is False and "name must have at least 2 characters" in out["error"]
    assert page.input_value("#n") == ""


def test_a_dom_tool_is_checked_before_any_step_runs(loader_page):
    tool = {"name": "type_name", "description": "Type a name.", "input_schema": NAME_SCHEMA, "annotations": {}, "consequential": False,
            "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#n", "value": "{{name}}"}]}}
    page = loader_page(manifest(tool), body=FORM_PAGE)

    out = call_tool(page, "type_name", {})["result"]

    assert out["ok"] is False and "name is required" in out["error"]
    assert page.input_value("#n") == ""


def test_a_pattern_is_enforced_as_a_unicode_regex(loader_page):
    tool = {**BOOK, "input_schema": {"type": "object", "required": ["code"],
                                     "properties": {"code": {"type": "string", "pattern": r"^\p{Lu}{2}-\d+$"}}}}
    page = open_booking(loader_page, tool=tool)

    assert call_tool(page, "book", {"code": "AB-12"})["result"]["ok"] is True
    out = call_tool(page, "book", {"code": "ab-12"})["result"]
    assert out["ok"] is False and "code must match the pattern" in out["error"]


def test_a_pattern_the_loader_cannot_read_refuses_the_call(loader_page):
    tool = {**BOOK, "input_schema": {"type": "object", "required": ["code"],
                                     "properties": {"code": {"type": "string", "pattern": "(unclosed"}}}}
    page = open_booking(loader_page, tool=tool)

    out = call_tool(page, "book", {"code": "anything"})["result"]

    assert out["ok"] is False and "code has a pattern the loader cannot read" in out["error"]


# ---- #229: a pattern whose shape can freeze the page is never run -----------------------------------------------------

PATTERN_CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "pattern-cases.json").read_text("utf-8"))
WILL_NOT_RUN = {"nested": "repeats a part whose count can vary, like (a+)+, so it can freeze the page",
                "choice": "repeats a choice, like (a|ab)+, so it can freeze the page",
                "deep": "nests groups more than 50 deep, too deep to check"}


def _pattern_tool(name, pattern):
    return api_tool(name, "GET", "/api/x", properties={"code": {"type": "string", "pattern": pattern}}, required=["code"])


def test_the_shared_pattern_cases_are_refused_or_run_as_the_publisher_says(loader_page):
    """The same file as webmcp_forge_schema.patterns (schema/tests/test_patterns.py), so publish and the loader agree.
    A new page for every 10 cases: the loader allows 30 calls of all tools in 10 s (#125)."""
    for start in range(0, len(PATTERN_CASES), 10):
        chunk = PATTERN_CASES[start:start + 10]
        tools = [_pattern_tool(f"case_{i}", case["pattern"]) for i, case in enumerate(chunk)]
        page = loader_page(manifest(*tools), {"/api/x": (200, JSON_TYPE, "{}")})
        for i, case in enumerate(chunk):
            out = call_tool(page, f"case_{i}", {"code": case["value"]})["result"]
            if case["risky"]:
                assert out["ok"] is False and out["error"] == (f"input is not valid: code has a pattern the loader will not "
                                                               f"run: it {WILL_NOT_RUN[case['risky']]}"), case
            else:
                assert out["ok"] is True, case
        assert len([f for f in api_fetches(page) if f["url"].endswith("/api/x")]) == sum(1 for c in chunk if not c["risky"])


def test_a_pattern_that_could_freeze_the_page_is_never_run(loader_page):
    """^(a+)+$ against 34 a's and a "!" takes the page's regex engine about 2^34 steps (about a minute; each more a
    doubles it): the call is refused at once, the page never runs the pattern and stays free. The 5 s bound leaves
    room for a slow machine and is still far below what running the pattern would take."""
    page = loader_page(manifest(_pattern_tool("slow", "^(a+)+$")), {"/api/x": (200, JSON_TYPE, "{}")})

    started = time.monotonic()
    out = call_tool(page, "slow", {"code": "a" * 34 + "!"})["result"]

    assert time.monotonic() - started < 5.0
    assert out["ok"] is False and "code has a pattern the loader will not run" in out["error"]
    assert page.evaluate("1 + 1") == 2


def test_a_required_input_may_be_null_when_an_any_of_branch_allows_null(loader_page):
    """#580 review: the way Pydantic and OpenAPI write an optional value; required means present, and null is a value here."""
    schema = {"type": "object", "properties": {"x": {"anyOf": [{"type": "string"}, {"type": "null"}]}}, "required": ["x"]}
    page = open_booking(loader_page, tool={**BOOK, "input_schema": schema})

    assert call_tool(page, "book", {"x": None})["result"]["ok"] is True
