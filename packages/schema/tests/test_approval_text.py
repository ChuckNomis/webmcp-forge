"""A tool's optional `approval` block (#105): the plain sentence and the key values the "Allow?" box shows.

Short story: the box said "An AI agent wants to run add_to_cart (POST /api/cart)" and then raw JSON. With
`"approval": {"summary": "Add dish {{dish_id}} to your cart.", "terms": ["dish_id"]}` it starts with a sentence the
person can decide from. The schema checks the shape; `approval_text_errors` checks that each placeholder and term is a
real input of the tool (the drafter's validator and `webmcp-forge-publish` both run it).
"""
import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc
from webmcp_forge_schema.approval_text import approval_text_errors


def manifest(approval=None):
    doc = copy.deepcopy(json.loads((EXAMPLES_DIR / "manifest.auth.json").read_text("utf-8")))
    if approval is not None:
        doc["tools"][1]["approval"] = approval          # add_to_cart, input dish_id
    return doc


def tool(approval):
    return manifest(approval)["tools"][1]


@pytest.mark.parametrize("approval", [
    {"summary": "Add dish {{dish_id}} to your cart.", "terms": ["dish_id"]},
    {"summary": "Add a dish to your cart."},
    {"terms": ["dish_id"]},
    {"summary": "x" * 200, "terms": ["a", "b", "c", "d", "e", "f"]},
])
def test_an_approval_block_validates(approval):
    assert validate_doc("manifest", manifest(approval)) == []


def test_a_tool_without_one_still_validates():
    assert "approval" not in manifest()["tools"][1]
    assert validate_doc("manifest", manifest()) == []


@pytest.mark.parametrize("approval", [
    {},                                                 # says nothing
    {"summary": ""},
    {"summary": "x" * 201},                             # the box must stay short
    {"summary": 5},
    {"terms": []},
    {"terms": ["a", "b", "c", "d", "e", "f", "g"]},
    {"terms": ["dish_id", "dish_id"]},
    {"terms": ["dish id"]},                             # not an input name
    {"terms": "dish_id"},
    {"summary": "Add it.", "ask": "person"},            # an unknown key (#173 will add its own)
    "Add it.",
    {"summary": "Add it.\nThen pay."},                   # #105 review: one line
    {"summary": "   "},
    {"summary": "Add it.\n"},                              # round 2: a line break at the end too
    {"summary": "Add it.\r\nThen pay."},
    {"summary": "Add it.\u2028Then pay."},
    {"summary": "Add it.\u2029Then pay."},
    {"terms": ["caf\u00e9"]},                           # the loader's placeholders are ASCII
    {"terms": ["a" * 65]},
], ids=["empty", "empty summary", "long summary", "not text", "no terms", "seven terms", "a term twice",
        "a term with a space", "terms as text", "unknown key", "not an object", "two lines", "blank",
        "a line break at the end", "crlf", "u2028", "u2029", "not ascii", "a long term"])
def test_a_bad_approval_block_is_refused(approval):
    assert validate_doc("manifest", manifest(approval)) != []


def test_placeholders_and_terms_that_are_inputs_pass():
    assert approval_text_errors(tool({"summary": "Add dish {{dish_id}}.", "terms": ["dish_id"]})) == []
    assert approval_text_errors(tool(None)) == []


@pytest.mark.parametrize("approval, error", [
    ({"summary": "Add {{dish}} to your cart."}, "add_to_cart: approval.summary placeholder {{dish}} is not an input"),
    ({"terms": ["price"]}, "add_to_cart: approval.terms names price, which is not an input"),
    ({"summary": "Add {{ dish_id }}."}, "add_to_cart: malformed placeholder {{ dish_id }} in approval.summary"),
    ({"summary": "Add {{caf\u00e9}}."}, "add_to_cart: malformed placeholder {{caf\u00e9}} in approval.summary"),
    ({"summary": "Add {{dish_id."}, "add_to_cart: approval.summary has a {{ or }} that is not a placeholder"),
    ({"summary": "Add dish_id}} now."}, "add_to_cart: approval.summary has a {{ or }} that is not a placeholder"),
])
def test_a_placeholder_or_term_that_is_not_an_input_is_an_error(approval, error):
    assert approval_text_errors(tool(approval)) == [error]


def test_a_damaged_tool_gives_no_crash():
    assert approval_text_errors({"name": "x", "approval": "text", "input_schema": None}) == []
    assert approval_text_errors({"name": "x", "approval": {"summary": 5, "terms": [7]}, "input_schema": {}}) == []
