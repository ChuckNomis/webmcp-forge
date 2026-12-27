"""#613: a GET tool whose answer has status or count fields names them in its description (ticketshop run1:
list_events returned seatsSold and seatsSoldLimit but never said a show is sold out when they are equal)."""
import pytest

from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
from webmcp_forge_drafter.validate import validate_scan_result

TICKETSHOP = ('{"result": {"show": [{"eventId": "4100", "seatsSold": 80, "seatsSoldLimit": "80", '
         '"eventName": "a show"}, {"eventId": "4200", "seatsSold": 35, "showSo')   # cut off, does not parse


def _errors(site_map, example_result, sample, description=None):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "search_rooms")
    if description:
        tool["description"] = description
    req = tool["action"]["request"]
    for r in site_map["requests"]:
        if r["path_template"] == req["path"] and r["method"] == req["method"]:
            r["response_sample"] = sample
    return [e for e in validate_scan_result(example_result, site_map) if "status or count fields" in e]


@pytest.mark.parametrize("sample", [
    TICKETSHOP,
    '{"rooms": [{"id": 1, "isSoldOut": false}]}',
    '{"items": [{"id": 1, "in_stock": 3}]}',
    '{"slots": [{"time": "18:00", "isAvailable": true}]}',
    '{"seats": {"remaining": 4, "capacity": 40}}',
])
def test_a_status_field_the_description_does_not_name_is_refused(example_result, site_map, sample):
    [error] = _errors(site_map, example_result, sample)
    assert error.startswith("search_rooms: its answer has status or count fields")


def test_a_longer_word_does_not_name_the_key(example_result, site_map):
    sample = '{"slots": [{"available": true}]}'
    assert _errors(site_map, example_result, sample, "List the slots, also the unavailable ones.")
    assert not _errors(site_map, example_result, sample, "List the slots; available is false when full.")


def test_the_error_names_the_fields(example_result, site_map):
    [error] = _errors(site_map, example_result, TICKETSHOP)
    assert "seatsSold, seatsSoldLimit" in error


@pytest.mark.parametrize("description", [
    "List the coming shows. A show is sold out when seatsSold >= seatsSoldLimit.",
    "List the coming shows with SEATSSOLD, the tickets sold so far.",   # the case does not matter
])
def test_a_description_that_names_a_field_passes(example_result, site_map, description):
    assert _errors(site_map, example_result, TICKETSHOP, description) == []


@pytest.mark.parametrize("sample", [
    '{"rooms": [{"roomid": 1, "roomName": "101", "roomPrice": 100}]}',
    '{"text": "sold out"}',                       # the word is inside a value, not a key
    '{"soldier": 1, "stocking": 2}',               # other words that start the same
    "not json",
])
def test_other_answers_are_not_refused(example_result, site_map, sample):
    assert _errors(site_map, example_result, sample) == []


def test_a_write_is_not_checked(example_result, site_map):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "create_booking")
    req = tool["action"]["request"]
    for r in site_map["requests"]:
        if r["path_template"] == req["path"] and r["method"] == req["method"]:
            r["response_sample"] = '{"booking": {"available": false}}'
    assert not [e for e in validate_scan_result(example_result, site_map) if "status or count fields" in e]


def test_the_prompt_asks_for_it():
    assert "seatsSold >= seatsSoldLimit" in SYSTEM_PROMPT
    assert "not items of the list" in SYSTEM_PROMPT
