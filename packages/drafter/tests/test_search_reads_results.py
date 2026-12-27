"""#616: a dom_simulation search tool reads the results after it types (ticketshop run1:
search_performance_by_name only filled the search box and returned nothing)."""

import json

import pytest

from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_drafter.validate.dom import _search_read_errors
from webmcp_forge_schema import EXAMPLES_DIR

NAME = "check_availability_ui"
SEARCH_ERROR = f"{NAME}: is a search but neither sends the search nor reads anything after it types"


@pytest.fixture
def tiers_pair(site_map):
    site_map["forms"][0]["native"] = True
    return json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text("utf-8")), site_map


def _tool(result, name=NAME):
    return next(t for t in result["manifest"]["tools"] if t["name"] == name)


def _rename(result, new):
    _tool(result)["name"] = new
    result["evidence"][new] = result["evidence"].pop(NAME)
    return _tool(result, new)


def _search_errors(result, sm):
    return [e for e in validate_scan_result(result, sm) if "is a search but neither sends" in e]


def test_a_search_that_only_fills_is_refused(tiers_pair):
    result, sm = tiers_pair
    t = _tool(result)
    t["description"] = "Search for rooms free on the given dates."
    t["action"]["steps"] = t["action"]["steps"][:3]   # navigate, fill, fill: nothing read
    [error] = _search_errors(result, sm)
    assert error.startswith(SEARCH_ERROR)
    assert "extract" in error and "skipped" in error


def test_a_search_named_so_that_only_types_is_refused(tiers_pair):
    result, sm = tiers_pair
    t = _rename(result, "find_rooms")
    t["action"]["steps"] = t["action"]["steps"][:3]
    [error] = _search_errors(result, sm)
    assert error.startswith("find_rooms: is a search but neither sends the search nor reads anything")


def test_a_search_that_clicks_is_accepted(tiers_pair):
    """Like the job board's search_jobs, whose click opens the results page, so no extract can follow it.
    The rule can not tell that click from one whose results stay on the page (this fixture's)."""
    result, sm = tiers_pair
    t = _rename(result, "find_rooms")
    t["action"]["steps"] = t["action"]["steps"][:4]   # ... fill, click
    assert _search_errors(result, sm) == []


def test_a_search_that_fills_presses_and_extracts_is_accepted(tiers_pair):
    result, sm = tiers_pair
    _rename(result, "search_rooms")["description"] = "Search rooms by dates and read the rooms shown."
    assert _search_errors(result, sm) == []


def test_a_read_before_the_last_fill_does_not_count(tiers_pair):
    result, sm = tiers_pair
    t = _rename(result, "search_rooms")
    nav, fill1, fill2, _click, _wait, extract = t["action"]["steps"]
    t["action"]["steps"] = [nav, extract, fill1, fill2]
    assert len(_search_errors(result, sm)) == 1


def test_a_fill_only_tool_that_is_not_a_search_is_accepted(tiers_pair):
    """Like ticketshop's prepare_ticket_package_details: a form a person sends, filled and left for them."""
    result, sm = tiers_pair
    t = _tool(result)
    t["description"] = "Enter the check-in and check-out dates on the home page; it does not send anything."
    t["action"]["steps"] = t["action"]["steps"][:3]
    assert _search_errors(result, sm) == []


_FILL = {"op": "fill", "selector": "#q", "value": "{{q}}"}


@pytest.mark.parametrize("name, description, steps, refused", [
    ("lookup_show", "", [{"op": "select", "selector": "#q", "value": "{{q}}"}], True),
    ("look_up_show", "", [_FILL], True),
    ("get_show", "  Look up a show by name.", [_FILL], True),
    ("get_show", "FIND a show by name.", [_FILL], True),
    ("search_show", "", [{"op": "click", "selector": "#go"}, _FILL], True),     # the click comes before the typing
    ("search_show", "", [_FILL, {"op": "open", "selector": "details"}], False),
    ("search_show", "", [_FILL, {"op": "extract", "selector": "#results"}], False),   # live results, no button
    ("search_show", "", [{"op": "click", "selector": "#go"}], False),           # types nothing
    ("researcher_profile", "Researchers list.", [_FILL], False),
    ("pick_region", "Choose a region in the search form.", [_FILL], False),
])
def test_which_tools_are_searches_that_return_nothing(name, description, steps, refused):
    tool = {"name": name, "description": description, "action": {"type": "dom_simulation", "steps": steps}}
    assert bool(_search_read_errors(name, tool)) is refused
