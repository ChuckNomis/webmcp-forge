"""#530: code writes a review note for each DOM step that finds its element only by its position."""
from webmcp_forge_drafter.position_paths import position_path_notes

PATH = "div > div:nth-of-type(2) > div > div > div > div:nth-of-type(1) > button"


def _step(sid, selector, label, page="p44"):
    return {"id": sid, "page_id": page, "kind": "click", "css_selector": selector, "label": label, "value": "",
            "request_ids": [], "navigated_to": None}


def _site_map(actions=()):
    return {"steps": [_step("s33", "button.sort", "מיין לפי"), _step("s35", PATH, "חדש - ישן")],
            "actions": list(actions)}


def _doc(*selectors, kind="dom_simulation"):
    action = ({"type": kind, "steps": [{"op": "click", "selector": s} for s in selectors]} if kind == "dom_simulation"
              else {"type": kind, "form_selector": "#f", "fields": {}})
    return {"manifest": {"tools": [{"name": "browse_city_articles", "action": action}]}, "review_notes": ["kept"]}


def test_a_position_path_step_gets_one_note():
    doc = _doc("button.sort", PATH)
    position_path_notes(doc, _site_map())
    assert doc["review_notes"][0] == "kept"
    [note] = doc["review_notes"][1:]
    assert note.startswith("code: browse_city_articles: step 2 ")
    assert PATH in note and "#530" in note


def test_the_note_names_a_stable_selector_of_the_same_label_on_the_same_page():
    actions = [{"id": "a1", "page_id": "p44", "text": " חדש - ישן ", "css_selector": 'button[aria-label="newest"]'},
               {"id": "a2", "page_id": "p9", "text": "חדש - ישן", "css_selector": "#other-page"},
               {"id": "a3", "page_id": "p44", "text": "חדש - ישן", "css_selector": None},
               {"id": "a4", "page_id": "p44", "text": "חדש - ישן", "css_selector": "ul > li:nth-of-type(2)"}]
    doc = _doc(PATH)
    position_path_notes(doc, _site_map(actions))
    note = doc["review_notes"][-1]
    assert 'button[aria-label="newest"]' in note
    assert "#other-page" not in note and "ul > li" not in note


def test_no_note_for_stable_selectors_or_form_tools():
    for doc in (_doc("button.sort", "button.load-more"), _doc(kind="declarative_form")):
        position_path_notes(doc, _site_map())
        assert doc["review_notes"] == ["kept"]


def test_a_second_run_writes_the_notes_again_without_old_ones():
    doc = _doc(PATH)
    position_path_notes(doc, _site_map())
    position_path_notes(doc, _site_map())
    assert len(doc["review_notes"]) == 2
    doc["manifest"]["tools"][0]["action"]["steps"] = [{"op": "click", "selector": "button.sort"}]  # a repair fixed it
    position_path_notes(doc, _site_map())
    assert doc["review_notes"] == ["kept"]


def _two_page_map():
    # the same path recorded on two pages with other labels; each page has a stable selector for its own label
    return {"pages": [{"id": "p1", "route_template": "/one"}, {"id": "p2", "route_template": "/two"}],
            "steps": [_step("s1", PATH, "One", "p1"), _step("s2", PATH, "Two", "p2"),
                      _step("s3", "#two-button", "Two", "p2"), _step("s4", PATH, "One", None)],
            "actions": [{"id": "a1", "page_id": None, "text": "One", "css_selector": "#no-page"}]}


def test_the_hint_comes_only_from_the_pages_where_the_step_runs():
    doc = _doc(PATH)
    doc["manifest"]["tools"][0]["available_on"] = ["/one"]
    position_path_notes(doc, _two_page_map())
    note = doc["review_notes"][-1]
    assert "#two-button" not in note and "#no-page" not in note
    assert "check it with webmcp-forge-replay" in note


def test_a_tool_with_no_available_on_may_get_a_hint_from_any_recorded_page():
    doc = _doc(PATH)
    position_path_notes(doc, _two_page_map())
    assert "#two-button" in doc["review_notes"][-1]


def test_a_note_that_only_quotes_the_words_is_kept():
    quoted = ("code: kept_tool (note about old_tool, merged into it): this step finds its element only by its "
              "position on the page; separately check the payment boundary")
    doc = _doc("button.sort")
    doc["review_notes"].append(quoted)
    position_path_notes(doc, _site_map())
    assert doc["review_notes"] == ["kept", quoted]


GIFT = "div.card-wrap > form > input:nth-of-type(1)"


def test_a_fill_or_select_step_by_position_in_a_form_gets_a_note():
    # #617: ticketshop's preview_gift_card fills the nth input of the form; a new field shifts every value
    doc = _doc("button.card-btn-light")
    steps = doc["manifest"]["tools"][0]["action"]["steps"]
    steps += [{"op": "fill", "selector": GIFT, "value": "{{first_name}}"},
              {"op": "select", "selector": "div.card-wrap > form > select:nth-of-type(2)", "value": "{{kind}}"},
              {"op": "click", "selector": "div.sort-menu > div:nth-of-type(2) > button"}]
    position_path_notes(doc, _site_map())
    notes = doc["review_notes"][1:]
    assert [n.split(": step ")[1][:1] for n in notes] == ["2", "3"]  # no note for the anchored click
    assert GIFT in notes[0] and "#617" in notes[0] and "another field" in notes[0]
    position_path_notes(doc, _site_map())  # a second run writes them again, once
    assert doc["review_notes"][1:] == notes
