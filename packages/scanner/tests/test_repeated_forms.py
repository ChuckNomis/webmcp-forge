"""#246: a form repeated on every product card is recorded once, with a count and examples."""
import copy

from webmcp_forge_scanner.repeats import collapse_repeated_forms


def card(fid, page, nth, **extra):
    return {"id": fid, "page_id": page, "selector": f'form:has-text("Add") >> nth={nth}', "css_selector": None,
            "native": True, "method": "post", "action": "https://shop.example/cart/add", "own_method": "POST",
            "own_action": "https://shop.example/cart/add", "fields": [], "submit_selector": f'[name="add"] >> nth={nth}',
            "submit_css_selector": None, "kind_hint": "unknown", "risk": "mutating", "submitted": False, **extra}


def search(fid, page):
    return {**card(fid, page, 0), "selector": "#search", "submit_selector": None, "method": "get",
            "action": "https://shop.example/search", "kind_hint": "search", "risk": "safe"}


def doc(forms, requests=()):
    pages = {}
    for f in forms:
        pages.setdefault(f["page_id"], {"id": f["page_id"], "form_ids": []})["form_ids"].append(f["id"])
    return {"pages": list(pages.values()), "forms": forms, "requests": list(requests),
            "not_explored": [{"target": f["id"], "reason": "mutation_not_allowed"} for f in forms]}


def test_card_forms_become_one_form_with_a_count_on_each_page():
    forms = [card(f"f{i}", "p1", i) for i in range(3)] + [card(f"f{3 + i}", "p2", i) for i in range(5)] + [search("f9", "p1")]
    d = doc(forms)

    assert collapse_repeated_forms(d) == 6

    assert [f["id"] for f in d["forms"]] == ["f0", "f3", "f9"]   # each page keeps its own copy
    assert d["forms"][0]["repeated"] == {"count": 3, "examples": ['form:has-text("Add") >> nth=1',
                                                                  'form:has-text("Add") >> nth=2']}
    assert d["forms"][1]["repeated"] == {"count": 5, "examples": [f'form:has-text("Add") >> nth={i}' for i in (1, 2, 3)]}
    assert d["pages"] == [{"id": "p1", "form_ids": ["f0", "f9"]}, {"id": "p2", "form_ids": ["f3"]}]
    assert [n["target"] for n in d["not_explored"]] == ["f0", "f3", "f9"]


def test_a_form_once_per_page_is_left_alone():
    # a header search box on every page is not a card: never three copies on one page
    d = doc([search(f"f{i}", f"p{i}") for i in range(5)] + [card("f8", "p1", 0), card("f9", "p1", 1), card("f7", "p2", 2)])
    before = copy.deepcopy(d)

    assert collapse_repeated_forms(d) == 0
    assert d == before


def test_copies_that_differ_or_carry_evidence_are_kept():
    forms = [card(f"f{i}", "p1", i) for i in range(4)]
    forms[1]["fields"] = [{"name": "qty", "type": "number"}]       # not the same form
    forms[2] = card("f2", "p1", 2, submitted=True)                 # submitted: its requests point at it
    forms.append(card("f4", "p1", 4))
    forms.append(card("f5", "p1", 5))
    d = doc(forms, requests=[{"id": "r1", "triggered_by": "form:f5"}])

    assert collapse_repeated_forms(d) == 2                          # f0, f3, f4 are the same; f3 and f4 go
    assert [f["id"] for f in d["forms"]] == ["f0", "f1", "f2", "f5"]
    assert d["forms"][0]["repeated"]["count"] == 3


def test_the_cli_line_names_the_merged_forms():
    from webmcp_forge_scanner.repeats import repeat_summary

    d = doc([card(f"f{i}", "p1", i) for i in range(4)])
    assert repeat_summary(d["forms"]) is None
    collapse_repeated_forms(d)
    assert repeat_summary(d["forms"]) == "merged 3 copies of repeated forms on 1 page (top: POST https://shop.example/cart/add x3)"


def test_a_page_rescan_of_a_merged_page_rejoins_its_form():
    # the merged f0 stays; the rescan adds the other copies again with new ids: one form, counted afresh
    d = doc([card(f"f{i}", "p1", i) for i in range(4)])
    collapse_repeated_forms(d)
    d["forms"] += [card(f"f{10 + i}", "p1", i + 1) for i in range(4)]   # the page now has 5 cards
    d["pages"][0]["form_ids"] += [f"f{10 + i}" for i in range(4)]

    assert collapse_repeated_forms(d) == 4
    assert [f["id"] for f in d["forms"]] == ["f0"] and d["forms"][0]["repeated"]["count"] == 5
    assert d["pages"][0]["form_ids"] == ["f0"]


def test_a_form_a_rescan_names_is_never_merged_away():
    # an older map, never merged: a form rescan refreshed f2, so f2 must stay
    d = doc([card(f"f{i}", "p1", i) for i in range(4)])
    d["rescans"] = [{"rescan_id": "r1", "kind": "form", "target": "f2", "status": "done"}]

    assert collapse_repeated_forms(d) == 3
    assert [f["id"] for f in d["forms"]] == ["f2"] and d["forms"][0]["repeated"]["count"] == 4
    assert d["pages"][0]["form_ids"] == ["f2"]


def test_a_rescanned_merged_form_still_takes_in_a_later_page_rescan():
    # round 2 (#246): form-rescan of the merged f0, then a page rescan of the same 4 cards: still 4, not 4 + 3
    d = doc([card(f"f{i}", "p1", i) for i in range(4)])
    collapse_repeated_forms(d)
    d["rescans"] = [{"rescan_id": "r1", "kind": "form", "target": "f0", "status": "done"}]
    d["forms"] += [card(f"f{10 + i}", "p1", i + 1) for i in range(3)]
    d["pages"][0]["form_ids"] += [f"f{10 + i}" for i in range(3)]

    assert collapse_repeated_forms(d) == 3
    assert [f["id"] for f in d["forms"]] == ["f0"] and d["forms"][0]["repeated"]["count"] == 4
