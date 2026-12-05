"""#670, no browser: which lists an answer filled (`forms.filled_lists`), and when a request counts
as set off by a field (`NetworkRecorder.fill_step`)."""
from __future__ import annotations

import json

import pytest
from test_capture_submit_window import _recorder, _Req

from webmcp_forge_scanner.forms import filled_lists

OFFICES = {"offices": [{"id": 31, "name": "London"}, {"id": 32, "name": "Berlin"}]}
BEFORE = {"office": [["0", "Choose a region first"]], "level": []}


@pytest.mark.parametrize("now, answer, filled", [
    ([["0", "Choose a region first"], ["31", "London"], ["32", "Berlin"]], OFFICES, ["office"]),
    ([["31", "London (EMEA)"], ["32", "Berlin (EMEA)"]], OFFICES, ["office"]),         # by its value
    ([["o-31", "London"], ["o-32", "Berlin"]], OFFICES, ["office"]),                   # by its label
    ([["31", "London"], ["33", "Rome"]], OFFICES, []),                                 # one is not in the answer
    ([["31", "London"], ["32", "Berlin"]], {"saved": True, "region": "emea"}, []),     # the autosave next to it
    ([["0", "Choose a region first"]], OFFICES, []),                                   # nothing new
    ([], OFFICES, []),                                                                 # emptied
    ([["", "London"]], OFFICES, []),                                                   # only a placeholder
    ([["true", "True"]], {"saved": True}, []),                                         # a flag is no option
])
def test_filled_lists_needs_every_new_option_in_the_answer(now, answer, filled):
    assert filled_lists(BEFORE, {"office": now, "level": []}, json.dumps(answer)) == filled


def test_filled_lists_names_each_list_and_one_that_is_new():
    now = {"office": [["31", "London"]], "level": [["gold", "gold"]], "desk": [["32", "Berlin"]]}
    assert filled_lists(BEFORE, now, json.dumps(OFFICES)) == ["office", "desk"]


def test_a_value_that_stays_with_another_label_is_a_new_option():
    # Index values: 1 = London before, 1 = Tokyo now.
    before = {"office": [["1", "London"]]}
    assert filled_lists(before, {"office": [["1", "Tokyo"]]}, json.dumps(["Tokyo"])) == ["office"]


def test_an_answers_text_is_compared_with_its_spaces_joined():
    # HTMLOptionElement.text joins spaces, so the answer's text must be read the same way.
    assert filled_lists(BEFORE, {"office": [["x", "New York"]]}, json.dumps([" New \n York "])) == ["office"]


@pytest.mark.parametrize("body", ["<option>London</option>", "", "[" * 100_000, "{\"a\": "], ids=["html", "empty", "deep", "cut"])
def test_an_answer_that_is_not_json_fills_nothing(body):
    assert filled_lists(BEFORE, {"office": [["31", "London"]]}, body) == []


def test_only_calls_started_during_a_field_have_its_step(monkeypatch):
    rec, _ = _recorder(monkeypatch)
    seen = {}
    monkeypatch.setattr(rec, "_handle", lambda request, trigger, window=None: seen.update(
        {request.url: rec._fill_of.get(request)}))
    region = {"field": "region"}
    before, during, after = _Req("/a"), _Req("/b"), _Req("/c")
    rec._on_start(before)
    rec.fill_step = region
    rec._on_start(during)
    rec.fill_step = None
    rec._on_start(after)
    for r in (before, during, after):
        rec._on_finished(r)
    assert seen == {"/a": None, "/b": region, "/c": None}
    assert rec._fill_of == {}


def test_what_the_next_document_asks_for_is_not_the_fields(monkeypatch):
    rec, page = _recorder(monkeypatch)
    rec.fill_step = {"field": "language"}  # choosing it loads another page
    rec._on_start(_Req("/he", navigation=True, frame=page.main_frame))
    assert rec.fill_step is None
