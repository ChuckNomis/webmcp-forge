"""#608: the drafter names a form from its heading, not only from field ids (ticketshop's waitlist)."""
from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
from webmcp_forge_drafter.site_index import SiteIndex


def test_list_forms_shows_the_heading(site_map):
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3["heading"] = "רשימת המתנה לנורית בגלריה"
    rows = SiteIndex(site_map).list_forms("p3")
    assert [r.get("heading") for r in rows] == ["רשימת המתנה לנורית בגלריה"]


def test_a_form_with_no_heading_has_no_heading_key(site_map):
    assert all("heading" not in r for r in SiteIndex(site_map).list_forms())


def test_the_prompt_names_a_form_from_its_heading():
    assert "join_waitlist, not submit_login" in SYSTEM_PROMPT
    assert "A password field is never an\n  input" in SYSTEM_PROMPT


def _same_shape_copies(site_map, headings):
    """Copies of form f3 (same shape, so one row) on new pages, one per heading (None = no heading)."""
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    site_map["forms"] = [f for f in site_map["forms"] if f["id"] != "f3"]
    for i, h in enumerate(headings):
        copy = {**f3, "id": f"g{i}", "page_id": f"q{i}"}
        copy.pop("heading", None)
        if h:
            copy["heading"] = h
        site_map["forms"].append(copy)
    return [r for r in SiteIndex(site_map).list_forms() if r["id"] == "g0"]


def test_a_group_shows_every_heading(site_map):
    """#627: same-shape forms under two headings: the row shows both, not only the first."""
    [row] = _same_shape_copies(site_map, ["Join waitlist", "Contact support", "Join waitlist"])
    assert row["count"] == 3
    assert row["heading"] == "Join waitlist"
    assert row["headings"] == ["Join waitlist", "Contact support"]


def test_a_group_takes_the_heading_of_a_later_form(site_map):
    [row] = _same_shape_copies(site_map, [None, "Contact support"])
    assert row["heading"] == "Contact support"
    assert "headings" not in row


def test_a_group_shows_at_most_five_headings(site_map):
    [row] = _same_shape_copies(site_map, [f"Heading {i}" for i in range(7)])
    assert row["headings"] == [f"Heading {i}" for i in range(5)]
    assert row["more_headings"] == 2
