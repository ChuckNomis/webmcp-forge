import copy
import json

import pytest
from webmcp_forge_schema import EXAMPLES_DIR

from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_drafter.validate import validate_scan_result


def clone(item, **changes):
    return {**copy.deepcopy(item), **changes}


@pytest.fixture
def repeated(site_map):
    """The home page's 'Check Availability' action and contact form, repeated on pages p2 and p3."""
    a1, f1 = site_map["actions"][0], site_map["forms"][0]
    site_map["actions"] += [clone(a1, id="a21", page_id="p2"), clone(a1, id="a22", page_id="p3")]
    site_map["forms"] += [clone(f1, id="f21", page_id="p2"), clone(f1, id="f22", page_id="p3")]
    return site_map


def test_same_action_on_many_pages_is_one_row(repeated):
    rows = SiteIndex(repeated).list_actions()
    row = next(r for r in rows if r["text"] == "Check Availability")
    assert row["count"] == 3
    assert row["ids"] == ["a1", "a21", "a22"]
    assert row["page_ids"] == ["p1", "p2", "p3"]
    assert row["id"] == "a1"
    assert len([r for r in rows if r["text"] == "Check Availability"]) == 1


def test_different_risk_or_destination_is_not_merged(repeated):
    repeated["actions"].append(clone(repeated["actions"][0], id="a30", risk="irreversible", clicked=False))
    moved = clone(repeated["actions"][0], id="a31")
    moved["result"] = {**moved["result"], "navigated_to": "http://localhost:3003/reservation/1"}
    repeated["actions"].append(moved)
    rows = [r for r in SiteIndex(repeated).list_actions() if r["text"] == "Check Availability"]
    assert len(rows) == 3
    assert sorted(r["count"] for r in rows) == [1, 1, 3]


def test_numbered_or_per_item_copies_of_a_control_are_one_row(site_map):
    """/lab/big-table has Details 1 ... Details 300; a menu has one Add button per dish."""
    a1 = site_map["actions"][0]
    site_map["actions"] += [clone(a1, id=f"a{100 + i}", text=f"Details {i}", selector=f"#d{i}",
                                  css_selector=f"#d{i}") for i in range(1, 31)]
    rows = [r for r in SiteIndex(site_map).list_actions() if r["text"].startswith("Details")]
    assert len(rows) == 1 and rows[0]["count"] == 30 and rows[0]["css_selector"] == "#d1"


def test_a_folded_row_lists_every_usable_selector(site_map):
    """Edit for shipping and Edit for billing fold into one row; both selectors stay visible."""
    a1 = site_map["actions"][0]
    site_map["actions"] += [clone(a1, id="a90", text="Edit", css_selector=None),
                            clone(a1, id="a91", text="Edit", css_selector="#edit-shipping"),
                            clone(a1, id="a92", text="Edit", css_selector="#edit-billing")]
    [row] = [r for r in SiteIndex(site_map).list_actions() if r["text"] == "Edit"]
    assert row["css_selector"] == "#edit-shipping"  # the first usable one, not the null
    assert row["css_selectors"] == ["#edit-shipping", "#edit-billing"]


def test_page_filter_only_counts_that_page(repeated):
    rows = SiteIndex(repeated).list_actions(page_id="p2")
    assert [(r["ids"], r["count"]) for r in rows] == [(["a21"], 1)]


def test_ids_are_capped_but_count_is_exact(site_map):
    a1 = site_map["actions"][0]
    site_map["actions"] += [clone(a1, id=f"a{100 + i}", page_id="p2") for i in range(59)]
    row = SiteIndex(site_map).list_actions()[0]
    assert row["count"] == 60 and len(row["ids"]) == 5 and row["more_ids"] == 55


def test_forms_with_the_same_shape_collapse(repeated):
    rows = SiteIndex(repeated).list_forms()
    contact = [r for r in rows if r["kind_hint"] == "contact"]
    assert len(contact) == 1 and contact[0]["count"] == 3
    assert contact[0]["ids"] == ["f1", "f21", "f22"]


def test_a_card_form_row_shows_its_copies_on_page(repeated):
    """#277: a form the scanner wrote once for every product card (`repeated`, #246) shows how many
    copies a page has (the most on one page); `count` stays the number of rows grouped."""
    forms = {f["id"]: f for f in repeated["forms"]}
    forms["f1"]["repeated"] = {"count": 96, "examples": []}
    forms["f21"]["repeated"] = {"count": 12, "examples": []}
    contact = next(r for r in SiteIndex(repeated).list_forms() if r["kind_hint"] == "contact")
    assert contact["count"] == 3 and contact["copies_on_page"] == 96
    del forms["f1"]["repeated"], forms["f21"]["repeated"]
    assert "copies_on_page" not in next(r for r in SiteIndex(repeated).list_forms() if r["kind_hint"] == "contact")


def test_forms_with_different_fields_are_not_merged(repeated):
    other = clone(repeated["forms"][0], id="f40")
    other["fields"] = other["fields"][:2]
    repeated["forms"].append(other)
    contact = [r for r in SiteIndex(repeated).list_forms() if r["kind_hint"] == "contact"]
    assert sorted(r["count"] for r in contact) == [1, 3]


def test_repeated_requests_collapse(site_map):
    r1 = site_map["requests"][0]
    site_map["requests"] += [clone(r1, id="r50"), clone(r1, id="r51")]
    rows = SiteIndex(site_map).list_requests()
    row = next(r for r in rows if r["id"] == r1["id"])
    assert row["count"] == 3 and row["ids"] == [r1["id"], "r50", "r51"]
    # same path but a different query shape (r2 sends checkin/checkout) stays a separate row
    assert any(r["id"] == "r2" for r in rows)


def test_a_request_row_names_the_call_whose_answer_filled_a_list(site_map):
    # #693: the first record of the row (a page load) has no fill_source; a later one filled the office list.
    r1 = site_map["requests"][0]
    filled = {"triggered_by": "form:f10", "fill_source": {"field": "region", "filled": ["office"]}}
    site_map["requests"] += [clone(r1, id="r50", **filled), clone(r1, id="r51", **filled),
                             clone(r1, id="r52", triggered_by="form:f11",
                                   fill_source={"field": "area", "filled": ["office"]}),
                             clone(r1, id="r53", triggered_by="form:f10", fill_source={"field": "name"})]
    rows = {r["id"]: r for r in SiteIndex(site_map).list_requests()}
    assert rows[r1["id"]]["fill_source"] == [
        {"id": "r50", "triggered_by": "form:f10", "field": "region", "filled": ["office"]},
        {"id": "r52", "triggered_by": "form:f11", "field": "area", "filled": ["office"]}]
    assert "fill_source" not in rows["r2"]


def test_a_request_row_shows_the_first_five_list_loads(site_map):
    r1 = site_map["requests"][0]
    site_map["requests"] += [clone(r1, id=f"r{50 + i}", triggered_by=f"form:f{50 + i}",
                                   fill_source={"field": "region", "filled": ["office"]}) for i in range(12)]
    row = next(r for r in SiteIndex(site_map).list_requests() if r["id"] == r1["id"])
    assert [f["id"] for f in row["fill_source"]] == ["r50", "r51", "r52", "r53", "r54"]
    assert row["more_fill_sources"] == 7


def test_a_form_field_names_the_reads_that_filled_it(site_map):
    # #693: the form's call reads get_form first, so the field itself names the read that fills it.
    r1, form = site_map["requests"][0], site_map["forms"][0]
    name, other = form["fields"][0]["name"], form["fields"][1]["name"]
    filled = {"triggered_by": f"form:{form['id']}", "fill_source": {"field": other, "filled": [name]}}
    site_map["requests"] += [clone(r1, id="r50", **filled), clone(r1, id="r51", **filled),
                             clone(r1, id="r52", triggered_by="form:f99", fill_source=filled["fill_source"]),
                             clone(r1, id="r53", triggered_by=filled["triggered_by"], fill_source={"field": other})]
    before = copy.deepcopy(site_map)
    fields = {f["name"]: f for f in SiteIndex(site_map).get_form(form["id"])["fields"]}
    assert fields[name]["filled_by"] == [
        {"id": "r50", "request": f"{r1['method']} {r1['path_template']}", "field": other}]
    assert [n for n, f in fields.items() if "filled_by" in f] == [name]
    assert site_map == before


def test_filled_by_keeps_each_request_row_apart_and_shows_the_first_five(site_map):
    # the same rows as list_requests: two GraphQL queries to one path, or two hosts, are two reads
    r1, form = site_map["requests"][0], site_map["forms"][0]
    name = form["fields"][0]["name"]
    filled = {"triggered_by": f"form:{form['id']}", "fill_source": {"field": "city", "filled": [name]}}
    site_map["requests"] += [clone(r1, id=f"r{50 + i}", **filled,
                                   graphql=[{"operation_name": f"Q{i}", "operation_type": "query"}]) for i in range(4)]
    site_map["requests"] += [clone(r1, id=f"r{54 + i}", **filled, url=f"https://api{i}.example.com/x") for i in range(3)]
    field = SiteIndex(site_map).get_form(form["id"])["fields"][0]
    assert [f["id"] for f in field["filled_by"]] == ["r50", "r51", "r52", "r53", "r54"]
    assert field["more_filled_by"] == 2


def test_graphql_calls_to_one_path_are_one_row_per_operation(site_map):
    # #496: every call is POST /graphql; the operation tells a search from an add-to-cart
    r1 = site_map["requests"][0]
    search = [{"operation_name": "Search", "operation_type": "query"}]
    add = [{"operation_name": "cartLinesAdd", "operation_type": "mutation"}]
    site_map["requests"] += [clone(r1, id="r50", graphql=search), clone(r1, id="r51", graphql=search),
                             clone(r1, id="r52", graphql=add)]
    rows = {r["id"]: r for r in SiteIndex(site_map).list_requests()}
    assert rows["r50"]["graphql"] == search and rows["r50"]["ids"] == ["r50", "r51"]
    assert rows["r52"]["graphql"] == add and rows["r52"]["count"] == 1
    assert "graphql" not in rows[r1["id"]]

def test_site_map_is_not_modified(repeated):
    before = copy.deepcopy(repeated)
    index = SiteIndex(repeated)
    index.list_actions(), index.list_forms(), index.list_requests(), index.overview()
    assert repeated == before


def test_overview_reports_unique_counts(repeated):
    counts = SiteIndex(repeated).overview()["unique_counts"]
    assert counts["actions"] == len(SiteIndex(repeated).list_actions())
    assert counts["forms"] == len(SiteIndex(repeated).list_forms())


def test_tool_output_carries_count_and_ids(repeated):
    tool = next(t for t in make_tools(SiteIndex(repeated)) if t.name == "list_actions")
    rows = json.loads(tool.invoke({}))
    assert {"count", "ids", "page_ids"} <= set(rows[0])


def test_evidence_may_cite_any_grouped_id(repeated, example_result):
    example_result["evidence"]["search_rooms"]["action_ids"] = ["a21", "a22"]
    assert validate_scan_result(example_result, repeated) == []


# ---- duplicate tools in the output ------------------------------------------------

def _tool(result, name):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


def test_two_tools_with_the_same_api_call_are_flagged(example_result, site_map):
    dup = copy.deepcopy(_tool(example_result, "get_room"))
    dup["name"] = "fetch_room"
    example_result["manifest"]["tools"].append(dup)
    example_result["evidence"]["fetch_room"] = copy.deepcopy(example_result["evidence"]["get_room"])
    errors = validate_scan_result(example_result, site_map)
    assert "fetch_room: duplicate of get_room (same action); keep one tool and give it the routes of both in available_on" in errors


def test_placeholder_names_do_not_hide_a_duplicate(example_result, site_map):
    dup = copy.deepcopy(_tool(example_result, "get_room"))
    dup["name"] = "fetch_room"
    dup["input_schema"]["properties"] = {"id": {"type": "integer"}}
    dup["input_schema"]["required"] = ["id"]
    dup["action"]["request"]["path"] = "/api/room/{{id}}"
    example_result["manifest"]["tools"].append(dup)
    example_result["evidence"]["fetch_room"] = copy.deepcopy(example_result["evidence"]["get_room"])
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("fetch_room: duplicate of get_room") for e in errors)


def test_different_pinned_constant_is_not_a_duplicate(example_result, site_map):
    dup = copy.deepcopy(_tool(example_result, "create_booking"))
    dup["name"] = "create_deposit_booking"
    dup["action"]["request"]["body"]["depositpaid"] = True
    example_result["manifest"]["tools"].append(dup)
    example_result["evidence"]["create_deposit_booking"] = copy.deepcopy(
        example_result["evidence"]["create_booking"])
    errors = validate_scan_result(example_result, site_map)
    assert not any("duplicate of" in e for e in errors)


def test_two_declarative_form_tools_on_one_form_are_flagged(site_map):
    # Read the example directly: `from conftest import ...` can pick up
    # another package's conftest.py, depending on test order.
    result = json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text("utf-8"))
    site_map["forms"][0]["native"] = True
    dup = copy.deepcopy(_tool(result, "submit_contact_form"))
    dup["name"] = "send_message_form"
    result["manifest"]["tools"].append(dup)
    result["evidence"]["send_message_form"] = copy.deepcopy(result["evidence"]["submit_contact_form"])
    errors = validate_scan_result(result, site_map)
    assert "send_message_form: duplicate of submit_contact_form (same action); keep one tool and give it the routes of both in available_on" in errors
