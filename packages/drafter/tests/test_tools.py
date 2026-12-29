import json

import pytest

from webmcp_forge_drafter.site_index import SiteIndex, summarize_schema
from webmcp_forge_drafter.tools import MAX_TOOL_OUTPUT, make_tools

EXPECTED = ["get_site_overview", "list_pages", "get_page", "list_forms", "get_form",
            "list_actions", "list_requests", "get_request", "list_not_explored", "search_site"]


def tools_by_name(site_map):
    return {t.name: t for t in make_tools(SiteIndex(site_map))}


def test_tool_names(site_map):
    assert list(tools_by_name(site_map)) == EXPECTED


def test_list_requests_has_no_samples(site_map):
    items = json.loads(tools_by_name(site_map)["list_requests"].invoke({}))
    assert items and all("response_sample" not in i and "request_body_sample" not in i for i in items)


def test_list_actions_has_navigated_to_and_risk_filter(site_map):
    t = tools_by_name(site_map)["list_actions"]
    assert all("navigated_to" in a for a in json.loads(t.invoke({})))
    site_map["actions"].append({**site_map["actions"][0], "id": "a9", "risk": "irreversible", "clicked": False,
                                "result": None})
    t = tools_by_name(site_map)["list_actions"]
    only = json.loads(t.invoke({"risk": "irreversible"}))
    assert [a["id"] for a in only] == ["a9"]


def test_navigated_to_is_route_template(site_map):
    site_map["actions"][0]["result"]["navigated_to"] = "http://localhost:3003/reservation/1?x=2"
    items = json.loads(tools_by_name(site_map)["list_actions"].invoke({}))
    assert items[0]["navigated_to"] == "/reservation/{id}"


def test_unknown_id(site_map):
    out = json.loads(tools_by_name(site_map)["get_request"].invoke({"id": "r99"}))
    assert out == {"error": "unknown id r99"}


def test_get_request_includes_base_schema(site_map):
    out = json.loads(tools_by_name(site_map)["get_request"].invoke({"id": "r3"}))
    assert out["request_template"]["path"] == "/api/room/{{room_id}}"
    assert "base_input_schema" in out


def test_get_request_names_the_full_record_of_a_short_repeat(site_map):
    """#369: the scanner keeps 3 full copies of a page-load read; a later one says where they are."""
    first = site_map["requests"][0]
    site_map["requests"].append({**first, "id": "r90", "response_sample": None, "sample_of": first["id"],
                                 "inferred_schema": {"request": None, "response": None}})
    out = json.loads(tools_by_name(site_map)["get_request"].invoke({"id": "r90"}))
    assert first["id"] in out["sample_note"]
    plain = json.loads(tools_by_name(site_map)["get_request"].invoke({"id": first["id"]}))
    assert "sample_note" not in plain


def test_search_finds_availability_action(site_map):
    hits = json.loads(tools_by_name(site_map)["search_site"].invoke({"text": "availability"}))
    assert any(h["id"] == "a1" for h in hits)


def test_output_is_capped(site_map):
    template = site_map["requests"][0]
    site_map["requests"] = [{**template, "id": f"r{i}", "path_template": f"/api/thing/{i}" + "x" * 40}
                            for i in range(500)]
    out = tools_by_name(site_map)["list_requests"].invoke({})
    assert len(out) <= MAX_TOOL_OUTPUT
    assert json.loads(out)["truncated"] is True


def test_overview_counts(site_map):
    ov = json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))
    assert ov["counts"]["pages"] == len(site_map["pages"])
    assert ov["forms_by_kind_hint"]["contact"] == 1


def test_overview_lists_the_app_routes_only_when_the_map_has_them(site_map):
    """#371: the route patterns of the app's script, as hints."""
    assert "bundle_routes" not in json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))
    site_map["bundle_routes"] = [{"pattern": "events/:slug", "source_url": "https://x.test/main.js"}]
    ov = json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))
    assert ov["bundle_routes"] == ["events/:slug"]


def test_overview_names_and_describes_the_site_s_own_tools(site_map):
    """#320: the names and what each one does, so a job one of them covers is skipped."""
    site_map["site_tools"] = [{"name": "get_cart", "description": "The cart. " + "x" * 300,
                               "input_schema": None, "page_id": "p1"}]
    ov = json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))
    assert ov["site_registered_tools"] == ["get_cart"]
    assert ov["site_tool_descriptions"]["get_cart"].startswith("The cart.")
    assert len(ov["site_tool_descriptions"]["get_cart"]) == 150


def test_csrf_sources_default_to_empty(site_map):
    """C3: an older site-map has no csrf_sources; the index and the overview say []."""
    site_map.pop("csrf_sources", None)
    assert SiteIndex(site_map).csrf_sources() == []
    assert json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))["csrf_sources"] == []


def test_overview_lists_csrf_sources(site_map):
    sources = [{"from": "meta", "name": "csrf-token", "page_ids": ["p1"]},
               {"from": "cookie", "name": "XSRF-TOKEN", "page_ids": ["p1", "p2"]}]
    site_map["csrf_sources"] = sources
    assert SiteIndex(site_map).csrf_sources() == sources
    ov = json.loads(tools_by_name(site_map)["get_site_overview"].invoke({}))
    assert ov["csrf_sources"] == sources
    assert "csrf" in tools_by_name(site_map)["get_site_overview"].description.lower()


def test_single_object_cap_is_valid_json(site_map):
    site_map["pages"][0]["headings"] = [f"heading {i} " + "h" * 80 for i in range(200)]
    out = tools_by_name(site_map)["get_page"].invoke({"id": "p1"})
    assert len(out) <= MAX_TOOL_OUTPUT
    doc = json.loads(out)
    assert doc["truncated"] is True and "partial_text" in doc


def _huge_object_schema(n=400):
    return {"type": "object", "properties": {
        f"k{i}": {"type": "string", "description": "d" * 50} for i in range(n)}}


def test_get_request_keeps_base_when_response_is_huge(site_map):
    site_map["requests"][0]["response_sample"] = "x" * 2000
    site_map["requests"][0]["inferred_schema"]["response"] = _huge_object_schema()
    out = tools_by_name(site_map)["get_request"].invoke({"id": "r1"})
    doc = json.loads(out)
    assert "truncated" not in doc
    assert "request_template" in doc and "base_input_schema" in doc
    assert doc["inferred_schema"]["response"]["summarized"] is True


def test_get_request_starts_with_base(site_map):
    doc = json.loads(tools_by_name(site_map)["get_request"].invoke({"id": "r3"}))
    assert list(doc)[:8] == ["id", "method", "url", "path_template", "status", "rejected_by_site",
                             "base_input_schema", "request_template"]


def test_summarize_schema_leaves_small_schemas_alone():
    small = {"type": "object", "properties": {"a": {"type": "integer"}}}
    assert summarize_schema(small) == small
    assert summarize_schema(None) is None


def test_summarize_schema_keeps_key_types_within_the_limit():
    out = summarize_schema(_huge_object_schema(), max_chars=2000)
    assert out["summarized"] is True and out["type"] == "object"
    assert out["properties"]["k0"] == {"type": "string"}
    assert len(json.dumps(out)) <= 2000
    assert out["more_properties"] == 400 - len(out["properties"])


def test_summarize_schema_applies_to_array_items():
    out = summarize_schema({"type": "array", "items": _huge_object_schema()}, max_chars=2000)
    assert out["type"] == "array" and out["summarized"] is True
    assert out["items"]["properties"]["k0"] == {"type": "string"}
    assert len(json.dumps(out)) <= 2000


def test_list_tools_page_with_offset(site_map):
    template = site_map["requests"][0]
    site_map["requests"] = [{**template, "id": f"r{i}", "path_template": f"/api/thing/{i}" + "x" * 40}
                            for i in range(500)]
    t = tools_by_name(site_map)["list_requests"]
    first = json.loads(t.invoke({}))
    assert first["truncated"] is True and first["next_offset"] == len(first["items"])
    second = json.loads(t.invoke({"offset": first["next_offset"]}))
    assert second["items"][0]["id"] == f"r{first['next_offset']}"
    seen = {i["id"] for i in first["items"]} | {i["id"] for i in second["items"]}
    assert len(seen) == len(first["items"]) + len(second["items"])


def test_list_forms_rows_have_css_selector(site_map):
    rows = tools_by_name(site_map)["list_forms"].invoke({})
    parsed = json.loads(rows)
    assert all("css_selector" in r and "submit_css_selector" in r for r in parsed)
    assert any(r["css_selector"] == "#contact-form" for r in parsed)


def test_list_forms_shows_the_css_opener_of_a_drawer(site_map):
    # #241: the agent must see the plain-CSS opener, not only a Playwright-only opener_selector
    site_map["forms"][0].update(opener_selector='summary:has-text("Filter")', opener_css_selector="details > summary")
    row = json.loads(tools_by_name(site_map)["list_forms"].invoke({}))[0]
    assert row["opener_css_selector"] == "details > summary"


def test_the_agent_sees_a_field_opener(site_map):
    # #231: a field in its own closed section: named in list_forms, in full in get_form, citable in a step
    form = site_map["forms"][0]
    name = form["fields"][0]["name"]
    form["fields"][0].update(opener_selector="summary.price", opener_css_selector="summary.price",
                             outer_opener_selectors=["summary.outer"])
    tools = tools_by_name(site_map)
    row = json.loads(tools["list_forms"].invoke({}))[0]
    assert row["fields_in_closed_sections"] == [name]
    got = json.loads(tools["get_form"].invoke({"id": form["id"]}))
    assert got["fields"][0]["opener_css_selector"] == "summary.price"
    css = SiteIndex(site_map).all_css_selectors()
    assert {"summary.price", "summary.outer"} <= css


def test_list_actions_rows_have_css_selector(site_map):
    parsed = json.loads(tools_by_name(site_map)["list_actions"].invoke({}))
    assert any(r["css_selector"] == '[data-testid="check-availability"]' for r in parsed)


def test_all_css_selectors(site_map):
    found = SiteIndex(site_map).all_css_selectors()
    assert {"#contact-form", "#name", '[data-testid="room-card"]'} <= found


def test_no_playwright_selector_set():
    # drafts may cite only CSS selectors; the old all_selectors() (Playwright syntax) is gone
    assert not hasattr(SiteIndex, "all_selectors")


@pytest.mark.parametrize("key", ["anyOf", "oneOf"])
def test_summarize_schema_keeps_a_big_top_level_anyof(key):
    """300 branches no longer collapse to an empty summary: the first ones are kept, and counted."""
    schema = {key: [{"type": "object", "properties": {f"k{i}": {"type": "string"}, "kind": {"const": f"v{i}"}}}
                    for i in range(300)]}
    out = summarize_schema(schema, max_chars=2000)
    text = json.dumps(out)
    assert len(text) <= 2000 and json.loads(text) == out
    assert out["summarized"] is True
    assert out[key][0] == schema[key][0]
    assert 0 < len(out[key]) < 300
    assert out["more_branches"] == 300 - len(out[key])


def test_list_forms_names_card_fields_and_probe_messages(site_map):
    form = next(f for f in site_map["forms"] if f.get("css_selector") == "#contact-form")
    form["fields"][0]["sensitive"] = True
    form["probe_messages"] = ["Name must be at least 3 characters"]
    rows = json.loads(tools_by_name(site_map)["list_forms"].invoke({}))
    row = next(r for r in rows if r["css_selector"] == "#contact-form")
    assert row["sensitive_fields"] == [form["fields"][0]["name"]] and row["has_probe_messages"] is True
    others = [r for r in rows if r["css_selector"] != "#contact-form"]
    assert all("sensitive_fields" not in r and "has_probe_messages" not in r for r in others)
