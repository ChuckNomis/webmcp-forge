"""#662: one rule for "the recorded requests of an api_call tool": the validator, same_data, id_sources and the
replay's scan_inputs read the same requests."""
import json

from webmcp_forge_schema.templating import path_template
from webmcp_forge_drafter.id_sources import _recorded
from webmcp_forge_drafter.same_data import _answers, _values
from webmcp_forge_drafter.validate.api import recorded_requests
from webmcp_forge_explorer.replay import scan_inputs

SITE = "https://www.tickets.example.com/"   # the scan's target has www., the requests went to tickets.example.com: the same site


def _req(rid, url, answer):
    return {"id": rid, "method": "GET", "url": url, "path_template": path_template(url), "status": 200,
            "response_sample": json.dumps(answer)}


SHOW = {"eventId": "4100", "name": "Nurit", "venue": "Ticketshop"}
SITE_MAP = {"scan": {"target_url": SITE}, "requests": [
    _req("r1", "https://tickets.example.com/api/events/4100", SHOW),
    _req("r2", "https://tickets.example.com/api/events/list", {"found": "a list of events"}),   # a word: another endpoint
    _req("r3", "https://tickets.example.com/api/events/4100.json", {"json": "another file ending"}),
    _req("r4", "https://other.example/api/events/4200", {"other": "another server"}),
    _req("r5", "https://tickets.example.com/api/list?active=true", {"active": "the active shows"}),
    _req("r6", "https://tickets.example.com/api/list?active=false", {"old": "the old shows"}),
    _req("r7", "https://tickets.example.com/p/12-nurit.html", {"html": "a page"}),
    _req("r8", "https://tickets.example.com/item/7.json", {"json": "another file ending only"}),
]}


def _tool(path, query=None):
    request = {"method": "GET", "path": path, **({"query": query} if query else {})}
    return {"name": "t", "description": "t.", "consequential": False, "action": {"type": "api_call", "request": request},
            "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "additionalProperties": False}}


def _ids(requests):
    return [r["id"] for r in requests]


def test_one_endpoint_one_host_one_file_ending_in_every_place():
    tool = _tool("/api/events/{{id}}")
    request = tool["action"]["request"]
    assert _ids(recorded_requests(request, SITE_MAP)) == ["r1"]
    assert _answers(tool, SITE_MAP, {}) == _values(SITE_MAP["requests"][0]["response_sample"])
    assert [(r["id"], values) for r, values in _recorded(request, SITE_MAP)] == [("r1", {"id": "4100"})]
    site = "https://tickets.example.com"   # the replay's own origin; "list" is not an id of this tool
    assert scan_inputs(tool, SITE_MAP, site) == [{"id": "4100"}]


def test_fixed_query_values_pick_the_call_but_the_validator_reads_every_one():
    tool = _tool("/api/list", {"active": True})
    request = tool["action"]["request"]
    assert _ids(recorded_requests(request, SITE_MAP, exact_call=True)) == ["r5"]
    assert _ids(recorded_requests(request, SITE_MAP)) == ["r5", "r6"]   # a model's value cannot hide a request
    assert _answers(tool, SITE_MAP, {}) == {"the active shows"}
    assert _ids(r for r, _ in _recorded(request, SITE_MAP)) == ["r5"]


def test_the_validator_keeps_every_ending_when_none_fits_but_the_call_does_not():
    request = _tool("/item/{{id}}")["action"]["request"]
    assert _ids(recorded_requests(request, SITE_MAP)) == ["r8"]   # refused by the ending check, other checks still see it
    assert recorded_requests(request, SITE_MAP, exact_call=True) == []
    slug = _tool("/p/{{id}}.json")["action"]["request"]   # a slug route with another ending is not this call (Codex)
    assert recorded_requests(slug, SITE_MAP, exact_call=True) == []
    assert _ids(recorded_requests(_tool("/p/{{slug}}")["action"]["request"], SITE_MAP, exact_call=True)) == ["r7"]
    html = _tool("/p/{{id}}.html")["action"]["request"]   # the same ending: this call (Codex round 2)
    assert _ids(recorded_requests(html, SITE_MAP, exact_call=True)) == _ids(recorded_requests(html, SITE_MAP)) == ["r7"]


def test_an_empty_fixed_value_picks_no_call_and_no_target_host_is_never_the_site():
    request = _tool("/api/list", {"active": ""})["action"]["request"]   # the loader leaves it out of the URL
    assert _ids(recorded_requests(request, SITE_MAP, exact_call=True)) == ["r5", "r6"]
    no_target = {**SITE_MAP, "scan": {"target_url": "/"}}   # the validator's old rule: a host is off the site
    assert recorded_requests(_tool("/api/events/{{id}}")["action"]["request"], no_target) == []
