"""The explorer's optional fields: steps, flows, request role, step: triggers, scan.explorer."""
import copy
import json

import pytest

from webmcp_forge_schema import EXAMPLES_DIR, validate_doc


def load(name):
    return copy.deepcopy(json.loads((EXAMPLES_DIR / name).read_text("utf-8")))


@pytest.mark.parametrize("name", ["site-map.restful-booker.json", "site-map-explorer.json"])
def test_examples_validate(name):
    assert validate_doc("site-map", load(name)) == []


def test_explorer_example_uses_the_new_fields():
    doc = load("site-map-explorer.json")
    assert doc["steps"] and doc["flows"] and doc["scan"]["explorer"]
    assert any(r.get("role") for r in doc["requests"])
    assert any(r["triggered_by"].startswith("step:") for r in doc["requests"])


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda d: d["steps"][0].update(kind="teleport"), "teleport"),
        (lambda d: d["flows"][0].update(outcome="paid"), "paid"),
        (lambda d: d["flows"][0]["tool"].update(type="magic"), "magic"),
        (lambda d: d["requests"][0].update(role="loud"), "loud"),
        (lambda d: d["requests"][0].update(passive_ping=False), "passive_ping"),
        (lambda d: d["requests"][0].update(triggered_by="step:x"), "triggered_by"),
        (lambda d: d["scan"]["explorer"].update(extra=1), "extra"),
    ],
)
def test_bad_explorer_fields_are_rejected(mutate, fragment):
    doc = load("site-map-explorer.json")
    mutate(doc)
    errors = validate_doc("site-map", doc)
    assert errors and any(fragment in e for e in errors)


def test_a_flow_may_stop_before_send():
    # The explorer filled a form the visitor sends themselves (a job application with a CV box).
    doc = load("site-map-explorer.json")
    doc["flows"][0]["outcome"] = "stopped_before_send"
    assert validate_doc("site-map", doc) == []
    doc["flows"][0]["outcome"] = "stopped_before_sending"
    assert validate_doc("site-map", doc) != []


def test_a_step_may_be_a_read():
    # The explorer read text off the page (read_text): label is its name, value a short sample.
    doc = load("site-map-explorer.json")
    doc["steps"][0].update(kind="extract", label="job title", value="Mechanic", request_ids=[], navigated_to=None)
    assert validate_doc("site-map", doc) == []
    doc["steps"][0]["kind"] = "read"
    assert validate_doc("site-map", doc) != []


def test_a_write_may_be_marked_a_passive_ping():
    # #311: the recorder's verdict that the page sent it by itself (an analytics ping on every load).
    doc = load("site-map-explorer.json")
    doc["requests"][1]["passive_ping"] = True
    assert validate_doc("site-map", doc) == []
