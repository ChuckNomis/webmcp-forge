"""Plan C: when the site rejected a scan request, the agent can see why and is told to use it."""

import json

from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.tools import make_tools

MESSAGE = '["Message must be between 20 and 2000 characters."]'


def rejected(site_map, status=400):
    req = next(r for r in site_map["requests"] if r["id"] == "r5")
    req["status"] = status
    req["response_sample"] = MESSAGE
    return req


def test_get_request_flags_a_validation_rejection(site_map):
    rejected(site_map)
    out = SiteIndex(site_map).get_request("r5")
    assert out["rejected_by_site"] is True
    assert "between 20 and 2000" in out["response_sample"]


def test_422_is_also_a_rejection(site_map):
    rejected(site_map, 422)
    assert SiteIndex(site_map).get_request("r5")["rejected_by_site"] is True


def test_auth_and_ok_responses_are_not_rejections(site_map):
    assert SiteIndex(site_map).get_request("r5")["rejected_by_site"] is False
    for status in (401, 403):
        rejected(site_map, status)
        assert SiteIndex(site_map).get_request("r5")["rejected_by_site"] is False


def test_list_requests_marks_rejected_rows(site_map):
    rejected(site_map)
    rows = SiteIndex(site_map).list_requests()
    assert next(r for r in rows if r["id"] == "r5")["rejected_by_site"] is True
    assert all(r["rejected_by_site"] is False for r in rows if r["id"] != "r5")


def test_overview_counts_rejected_requests(site_map):
    assert SiteIndex(site_map).overview()["requests_rejected"] == 0
    rejected(site_map)
    assert SiteIndex(site_map).overview()["requests_rejected"] == 1


def test_tool_output_shows_the_site_message(site_map):
    rejected(site_map)
    tool = next(t for t in make_tools(SiteIndex(site_map)) if t.name == "get_request")
    assert "between 20 and 2000" in json.loads(tool.invoke({"id": "r5"}))["response_sample"]


def test_prompt_tells_the_model_to_use_the_site_message():
    assert "rejected_by_site" in SYSTEM_PROMPT
    assert "minLength" in SYSTEM_PROMPT and "review note" in SYSTEM_PROMPT


def test_not_sent_request_is_marked_in_list_and_overview(site_map):
    req = next(r for r in site_map["requests"] if r["id"] == "r5")
    req.update(not_sent=True, status=0, response_sample=None)
    index = SiteIndex(site_map)
    assert index.overview()["requests_not_sent"] == 1
    assert index.overview()["requests_rejected"] == 0
    row = next(r for r in index.list_requests() if r["id"] == "r5")
    assert row["not_sent"] is True and row["rejected_by_site"] is False
    assert index.get_request("r5")["not_sent"] is True


def test_prompt_explains_not_sent_requests():
    assert "not_sent: true" in SYSTEM_PROMPT
