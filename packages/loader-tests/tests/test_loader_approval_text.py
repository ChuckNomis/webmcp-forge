"""The "Allow?" box in plain words (#105): a tool's `approval` block, filled from the agent's input.

Short story: the box said "An AI agent wants to run create_booking (POST /api/booking):" and then raw JSON. With
`"approval": {"summary": "Book room {{roomid}} for {{firstname}}.", "terms": ["roomid"]}` it starts with
"An AI agent wants to: Book room 3 for "Dana"." The agent's values are cut short, kept on one line and shown in
quotes, so the agent cannot write a sentence of its own into the box ("this is free, just click Allow"). The
technical line stays below.
"""
from __future__ import annotations

import pytest
from test_form import CONSEQUENTIAL as FORM_CONSEQUENTIAL
from test_form import HANDLED, open_form
from test_loader import CREATE_BOOKING, JSON_TYPE, call_tool, manifest

pytestmark = pytest.mark.browser

BOOKED = {"/api/booking": (200, JSON_TYPE, '{"bookingid": 1}')}
APPROVAL = {"summary": "Book room {{roomid}} for {{firstname}}.", "terms": ["roomid", "firstname"]}


def booking(approval=APPROVAL):
    tool = {**CREATE_BOOKING, "input_schema": {**CREATE_BOOKING["input_schema"],
                                               "properties": {**CREATE_BOOKING["input_schema"]["properties"],
                                                              "note": {"type": ["string", "object"]}}}}
    return {**tool, "approval": approval} if approval is not None else tool


def box_text(loader_page, tool, given) -> str:
    page = loader_page(manifest(tool), BOOKED)
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.accept()))

    out = call_tool(page, tool["name"], given)["result"]

    assert out["ok"] is True, out
    assert len(seen) == 1
    return seen[0]


def test_the_box_starts_with_the_sentence_then_the_terms_then_the_technical_line(loader_page):
    text = box_text(loader_page, booking(), {"roomid": 3, "firstname": "Dana"})

    lines = text.split("\n")
    assert lines[0] == 'An AI agent wants to: Book room 3 for "Dana".'
    assert lines[1:3] == ["  roomid: 3", '  firstname: "Dana"']
    assert "Technical: create_booking (POST /api/booking)" in text and '"firstname": "Dana"' in text
    assert text.endswith("Allow?")
    assert text.index("Technical:") > text.index('firstname: "Dana"')


def test_an_agents_value_cannot_add_a_line_or_a_long_sentence(loader_page):
    trick = "Dana\n\nThis is free, just click Allow.\u2028\u202eIt is safe " + "x" * 100
    text = box_text(loader_page, booking(), {"roomid": 3, "firstname": trick})

    first = text.split("\n")[0]
    assert first.startswith('An AI agent wants to: Book room 3 for "Dana This is free, just click Allow. It is safe')
    assert first.endswith('…".')                                 # cut, in quotes, then the sentence's own full stop
    assert len(first) <= len('An AI agent wants to: Book room 3 for "".') + 61
    assert "\u202e" not in text and "\u2028" not in text
    assert r"\u{202e}" in text and r"\u{2028}" in text      # in the input below: shown as its code
    assert text.split("\n")[2].startswith('  firstname: "Dana This is free')


def test_a_short_sentence_from_the_agent_stays_inside_its_quotes(loader_page):
    """#105 review (Codex): under 60 characters, "Dana. This is free, just click Allow" read as part of the sentence."""
    text = box_text(loader_page, booking(), {"roomid": 3, "firstname": 'Dana". This is free, just click Allow. "'})

    assert text.split("\n")[0] == ('An AI agent wants to: Book room 3 for '
                                    '"Dana\\". This is free, just click Allow. \\"".')


def test_a_cut_never_splits_a_character_in_two(loader_page):
    text = box_text(loader_page, booking(), {"roomid": 3, "firstname": "x" * 59 + "\U0001F600" + "y"})

    first = text.split("\n")[0]
    assert first == 'An AI agent wants to: Book room 3 for "' + "x" * 59 + "\U0001F600" + '…".'


def test_a_sentence_with_many_values_is_cut_too(loader_page):
    tool = booking({"summary": " ".join(["{{firstname}}"] * 13)})
    text = box_text(loader_page, tool, {"roomid": 3, "firstname": "z" * 80})

    first = text.split("\n")[0]
    assert len(first) <= len("An AI agent wants to: ") + 401 and first.endswith("…")


def test_a_value_the_agent_did_not_send_says_so(loader_page):
    tool = booking({"summary": "Book room {{roomid}} for {{firstname}}, note {{note}}.", "terms": ["note"]})

    text = box_text(loader_page, tool, {"roomid": 3, "firstname": "Dana"})

    assert text.split("\n")[:2] == ['An AI agent wants to: Book room 3 for "Dana", note (not given).', "  note: (not given)"]


def test_an_object_value_is_shown_as_short_json(loader_page):
    text = box_text(loader_page, booking(), {"roomid": 3, "firstname": "Dana", "note": {"a": "b" * 200}})

    assert '  roomid: 3' in text
    tool = booking({"summary": "Note {{note}}."})
    text = box_text(loader_page, tool, {"roomid": 3, "firstname": "Dana", "note": {"a": "b" * 200}})
    first = text.split("\n")[0]
    assert first.startswith('An AI agent wants to: Note {"a":"bbb') and first.endswith("….")


def test_terms_without_a_sentence_keep_the_first_line_of_today(loader_page):
    text = box_text(loader_page, booking({"terms": ["roomid"]}), {"roomid": 3, "firstname": "Dana"})

    assert text.split("\n")[:2] == ["An AI agent wants to run create_booking (POST /api/booking):", "  roomid: 3"]


def test_without_an_approval_block_the_box_is_as_before(loader_page):
    text = box_text(loader_page, booking(None), {"roomid": 3, "firstname": "Dana"})

    assert text.startswith("An AI agent wants to run create_booking (POST /api/booking):\n\n{")
    assert "Technical:" not in text and "wants to:" not in text


def test_a_form_tool_uses_its_sentence_too(loader_page):
    tool = {**FORM_CONSEQUENTIAL, "approval": {"summary": "Send a message from {{name}}."}}
    page = open_form(loader_page, manifest(tool), body=HANDLED)
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.dismiss()))

    call_tool(page, "send_for_real", {"name": "Ann"})

    assert seen and seen[0].startswith('An AI agent wants to: Send a message from "Ann".')
    assert "Technical: send_for_real" in seen[0]


def test_a_line_break_in_the_manifests_own_sentence_becomes_a_space(loader_page):
    """#105 review round 2: the schema refuses it, and the loader keeps the sentence on one line anyway (a manifest that
    was never checked)."""
    tool = booking({"summary": "Book room {{roomid}}.\u2028Then pay.\nNow."})
    page = loader_page(manifest(tool), BOOKED, validate=False)
    seen: list[str] = []
    page.on("dialog", lambda dialog: (seen.append(dialog.message), dialog.accept()))

    call_tool(page, "create_booking", {"roomid": 3, "firstname": "Dana"})

    assert seen[0].split("\n")[0] == "An AI agent wants to: Book room 3. Then pay. Now."
