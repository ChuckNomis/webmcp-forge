"""risky_pattern: an input pattern whose shape can freeze the visitor's page is found before it is published (#229)."""
import json
import re
from pathlib import Path

import pytest

from webmcp_forge_schema.patterns import REASONS, risky_pattern, risky_patterns

CASES = json.loads((Path(__file__).parents[2] / "loader-tests" / "fixtures" / "pattern-cases.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["pattern"] for c in CASES])
def test_the_shared_cases(case):
    """The loader's riskyPattern runs the same file (loader-tests/tests/test_input_check.py)."""
    assert risky_pattern(case["pattern"]) == case["risky"], case["note"]


@pytest.mark.parametrize("case", [c for c in CASES if c["risky"] is None], ids=lambda c: c["pattern"])
def test_each_safe_case_matches_its_value(case):
    """So the loader test can call a tool with it and expect ok (Python's re reads these few the same way)."""
    pattern = case["pattern"].replace(r"\p{Lu}", "[A-Z]").replace(r"\u{41}", "A").replace("(?<word>", "(?P<word>")
    assert re.search(pattern, case["value"])


def test_every_reason_has_words():
    assert set(REASONS) == {"nested", "choice", "deep", "unreadable"} and all(REASONS.values())


@pytest.mark.parametrize("pattern, risky", [
    ("(a+){" + "9" * 5000 + "}$", "nested"),      # a count too long for int() is no limit (as Number() makes it Infinity)
    ("(a{" + "9" * 5000 + "})+$", None),          # a fixed count inside, however long
])
def test_a_count_of_thousands_of_digits_is_read_not_a_crash(pattern, risky):
    assert risky_pattern(pattern) == risky


@pytest.mark.parametrize("levels", [400, 6000])
def test_a_pattern_nested_thousands_deep_is_risky_not_a_crash(levels):
    """Review of #229: a reader that follows every level runs out of stack; such a pattern must never look safe
    (Chrome still compiles 6,000 levels, and the loader would then run it)."""
    assert risky_pattern("(" * levels + "a+" + ")" * levels + "+$") == "deep"


@pytest.mark.parametrize("pattern", [
    "(unclosed", "closed)", "[abc", "a{2", r"\p{L", "",
])
def test_a_pattern_this_check_cannot_read_is_never_called_safe(pattern):
    """Review of #229: the loader runs only what this check can read, so publish refuses the rest too."""
    assert risky_pattern(pattern) == ("unreadable" if pattern else None)


def test_the_places_the_loader_checks_are_walked():
    schema = {"type": "object", "properties": {
        "code": {"type": "string", "pattern": "^(a+)+$"},
        "phone": {"type": "string", "pattern": r"^\d{10}$"},
        "address": {"type": "object", "properties": {"street": {"type": "string", "pattern": "^(a|ab)+$"}}},
        "tags": {"type": "array", "items": {"type": "string", "pattern": "(x*)*"}},
        "pattern": {"type": "string"},                       # a field named "pattern" is not a pattern
    }}

    assert risky_patterns(schema) == [
        ("code", "^(a+)+$", "nested"),
        ("address.street", "^(a|ab)+$", "choice"),
        ("tags[]", "(x*)*", "nested"),
    ]


def test_a_pattern_at_the_root_and_a_schema_that_is_not_an_object():
    assert risky_patterns({"type": "string", "pattern": "(a+)+"}) == [("input", "(a+)+", "nested")]
    assert risky_patterns(None) == [] and risky_patterns({"properties": "x", "items": 3}) == []


def test_a_pattern_deeper_than_the_loader_looks_is_not_listed():
    """The loader checks 8 levels below the input; a pattern below that is never run."""
    schema: dict = {"type": "string", "pattern": "(a+)+"}
    for _ in range(9):
        schema = {"type": "object", "properties": {"x": schema}}
    assert risky_patterns(schema) == []
    assert risky_patterns(schema["properties"]["x"]) == [("x." * 7 + "x", "(a+)+", "nested")]
