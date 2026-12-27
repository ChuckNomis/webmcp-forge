"""A templated POST path that fits one owner-listed read_posts path gets that path and no approval."""

import pytest

from webmcp_forge_drafter.read_post_paths import _as_read, _fixed_path, fix_read_post_paths

SITE = "https://laptops.example/"
LISTED = ({"path": "/wp-content/themes/other/api/", "body": {"action": "search"}},)


def _request(path="/wp-content/themes/{{theme}}/api/", action="search"):
    return {"method": "POST", "path": path, "encoding": "form", "body": {"action": action, "q": "{{q}}"}}


def test_the_listed_path_fits():
    assert _fixed_path(_request(), LISTED, SITE) == "/wp-content/themes/other/api/"


@pytest.mark.parametrize("request_, posts", [
    (_request(action="{{action}}"), LISTED),                        # an input could change the listed field
    (_request(action="order"), LISTED),                             # another body
    (_request("/wp-content/{{theme}}/api/"), LISTED),               # does not fit the path
    (_request() | {"method": "GET"}, LISTED),
    (_request(), LISTED + ({"path": "/wp-content/themes/laptop/api/", "body": {"action": "search"}},)),  # two fit
    (_request(), ()),
])
def test_no_fixed_path(request_, posts):
    assert _fixed_path(request_, posts, SITE) is None


def test_the_tool_becomes_a_read():
    tool = {"name": "search_site", "consequential": True, "requires_end_user_approval": True,
            "approval": {"summary": "x", "terms": []}, "action": {"type": "api_call", "request": _request()},
            "input_schema": {"type": "object", "properties": {"theme": {}, "q": {}}, "required": ["theme", "q"]}}
    assert _as_read(tool, "/wp-content/themes/other/api/") == ["theme"]
    assert tool["input_schema"] == {"type": "object", "properties": {"q": {}}, "required": ["q"]}
    assert tool["consequential"] is False and "approval" not in tool and "requires_end_user_approval" not in tool


def test_no_read_posts_changes_nothing(example_result, site_map):
    assert fix_read_post_paths(example_result, site_map) == []


def test_a_literal_path_still_finds_its_recorded_request():
    """Codex P1: after the fix the evidence checks (secret answer, host, method) still see the request."""
    from webmcp_forge_drafter.validate.api import _path_requests
    rec = {"id": "r1", "url": "https://laptops.example/wp-content/themes/other/api/",
           "path_template": "/wp-content/themes/{id}/api/"}
    assert _path_requests({"path": "/wp-content/themes/other/api/"}, {"requests": [rec]}, {}) == [rec]


def test_a_payment_stop_template_reaches_the_literal_path():
    """Codex P1: a flow stopped at payment on /themes/{id}/api/ still blocks the literal path."""
    from webmcp_forge_drafter.validate.common import _norm
    from webmcp_forge_drafter.validate.designs import _Footprint
    fp = _Footprint([], [], [("POST", _norm("/wp-content/themes/other/api/", False), "request")])
    assert fp.sent({("POST", _norm("/wp-content/themes/{id}/api/", False))}) is not None
