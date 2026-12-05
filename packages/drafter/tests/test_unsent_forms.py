"""A form the scan never sent gets a review note about its required fields (unsent_forms.py)."""

import copy

from webmcp_forge_drafter.models import DraftResult
from webmcp_forge_drafter.unsent_forms import fix_answer_unsent_forms, unsent_form_notes


def _notes(example_result, site_map, submitted):
    site_map["forms"][0]["submitted"] = True
    site_map["forms"][1]["submitted"] = submitted
    tools = example_result["manifest"]["tools"]
    return unsent_form_notes(tools, example_result["evidence"], site_map)


def test_a_never_sent_form_with_required_fields_gets_a_note(example_result, site_map):
    notes = _notes(example_result, site_map, False)
    assert len(notes) == 1
    assert notes[0].startswith("code: create_booking: form f2 was never sent")
    assert "check which fields the server really requires" in notes[0]


def test_a_sent_form_gets_no_note(example_result, site_map):
    assert _notes(example_result, site_map, True) == []


def test_the_note_lands_in_review_notes_once(example_result, site_map):
    site_map["forms"][0]["submitted"] = True
    site_map["forms"][1]["submitted"] = False
    doc = copy.deepcopy(example_result)
    doc.pop("scan"), doc.pop("validation_errors", None)
    answer = DraftResult.model_validate(doc)
    once = fix_answer_unsent_forms(answer, site_map)
    assert sum("was never sent" in n for n in once.review_notes) == 1
    assert fix_answer_unsent_forms(once, site_map) is once


def test_a_repeated_form_id_gives_one_note(example_result, site_map):
    site_map["forms"][0]["submitted"] = True
    site_map["forms"][1]["submitted"] = False
    example_result["evidence"]["create_booking"]["form_ids"] = ["f2", "f2"]
    assert len(unsent_form_notes(example_result["manifest"]["tools"], example_result["evidence"], site_map)) == 1
