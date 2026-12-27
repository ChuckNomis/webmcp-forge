"""Plain links with no recorded effect are hidden from list_actions unless asked for."""

import copy
import json

from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_drafter.validate import validate_scan_result


def link(site_map, action_id, text="Clothes", **changes):
    action = {
        "id": action_id, "page_id": "p1", "selector": f'a:has-text("{text}")', "role": "link", "text": text,
        "risk": "safe", "clicked": False, "result": None,
    }
    action.update(changes)
    site_map["actions"].append(action)
    return action


def texts(rows):
    return {r["text"] for r in rows}


def test_plain_link_is_hidden_by_default(site_map):
    link(site_map, "a50")
    assert "Clothes" not in texts(SiteIndex(site_map).list_actions())


def test_include_quiet_shows_it(site_map):
    link(site_map, "a50")
    assert "Clothes" in texts(SiteIndex(site_map).list_actions(include_quiet=True))


def test_link_with_an_empty_result_is_still_quiet(site_map):
    link(site_map, "a50", result={"navigated_to": None, "request_ids": [], "dom_changed": False})
    assert "Clothes" not in texts(SiteIndex(site_map).list_actions())


def test_link_that_fired_a_request_is_visible(site_map):
    link(site_map, "a50", result={"navigated_to": None, "request_ids": ["r2"], "dom_changed": False})
    assert "Clothes" in texts(SiteIndex(site_map).list_actions())


def test_link_that_navigated_is_visible(site_map):
    link(site_map, "a50", result={"navigated_to": "http://localhost:3003/cart", "request_ids": [],
                                   "dom_changed": False})
    assert "Clothes" in texts(SiteIndex(site_map).list_actions())


def test_link_that_changed_the_page_is_visible(site_map):
    link(site_map, "a50", result={"navigated_to": None, "request_ids": [], "dom_changed": True})
    assert "Clothes" in texts(SiteIndex(site_map).list_actions())


def test_only_links_are_quiet_not_buttons(site_map):
    link(site_map, "a50", text="Mystery", role="button")
    assert "Mystery" in texts(SiteIndex(site_map).list_actions())


def test_nothing_riskier_than_safe_is_ever_hidden(site_map):
    for i, risk in enumerate(["mutating", "auth", "irreversible"]):
        link(site_map, f"a6{i}", text=f"{risk} link", risk=risk)
    shown = texts(SiteIndex(site_map).list_actions())
    assert {"mutating link", "auth link", "irreversible link"} <= shown


def test_page_and_risk_filters_also_hide_quiet_links(site_map):
    link(site_map, "a50")
    index = SiteIndex(site_map)
    assert "Clothes" not in texts(index.list_actions(page_id="p1"))
    assert "Clothes" not in texts(index.list_actions(risk="safe"))
    assert "Clothes" in texts(index.list_actions(page_id="p1", risk="safe", include_quiet=True))


def test_overview_says_how_many_are_hidden(site_map):
    for i in range(3):
        link(site_map, f"a7{i}", page_id=f"p{i + 1}")  # same link on three pages
    link(site_map, "a80", text="Art")
    quiet = SiteIndex(site_map).overview()["quiet_links_hidden"]
    assert quiet == {"raw": 4, "unique": 2}


def test_overview_unique_counts_use_visible_rows(site_map):
    link(site_map, "a50")
    index = SiteIndex(site_map)
    assert index.overview()["unique_counts"]["actions"] == len(index.list_actions())


def test_site_map_is_not_changed(site_map):
    link(site_map, "a50")
    before = copy.deepcopy(site_map)
    SiteIndex(site_map).list_actions()
    assert site_map == before


def test_tool_accepts_include_quiet(site_map):
    link(site_map, "a50")
    tool = next(t for t in make_tools(SiteIndex(site_map)) if t.name == "list_actions")
    assert "Clothes" not in {r["text"] for r in json.loads(tool.invoke({}))}
    assert "Clothes" in {r["text"] for r in json.loads(tool.invoke({"include_quiet": True}))}


def test_overview_tool_description_mentions_hidden_links(site_map):
    tool = next(t for t in make_tools(SiteIndex(site_map)) if t.name == "list_actions")
    assert "include_quiet" in tool.description


def test_evidence_may_still_cite_a_hidden_link(site_map, example_result):
    link(site_map, "a50")
    example_result["evidence"]["search_rooms"]["action_ids"].append("a50")
    assert validate_scan_result(example_result, site_map) == []
