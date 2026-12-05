"""An api_call tool that needs no page state is offered on every page (#325)."""

from webmcp_forge_drafter.api_routes import fix_api_routes
from webmcp_forge_drafter.validate import validate_scan_result


def _tool(doc, name="get_room"):
    return next(t for t in doc["manifest"]["tools"] if t["name"] == name)


def test_an_api_call_tied_to_one_page_is_offered_everywhere(example_result, site_map):
    _tool(example_result)["available_on"] = ["/reservation/{id}"]
    notes = fix_api_routes(example_result, site_map)
    assert "available_on" not in _tool(example_result)
    assert notes == [n for n in example_result["review_notes"] if n.startswith("code: get_room: ")]
    assert "/reservation/{id}" in notes[0]
    assert validate_scan_result(example_result, site_map) == []      # adds no error
    assert fix_api_routes(example_result, site_map) == []            # a second pass changes nothing


def test_an_api_call_with_a_page_token_or_the_login_pass_keeps_its_routes(example_result, site_map):
    booking = _tool(example_result, "create_booking")
    booking["available_on"] = ["/reservation/{id}"]
    booking["action"]["request"]["csrf"] = {"from": "cookie", "name": "XSRF-TOKEN", "send_as": "header",
                                            "key": "X-XSRF-TOKEN"}
    room = _tool(example_result)
    room["available_on"] = ["/reservation/{id}"]
    room["action"]["request"]["auth"] = True
    assert fix_api_routes(example_result, site_map) == []
    assert booking["available_on"] == room["available_on"] == ["/reservation/{id}"]


def test_a_page_token_or_login_pass_that_code_adds_later_keeps_the_routes(example_result, site_map):
    # Codex review: code writes csrf and auth after fix_draft (agent._with_scan), so api_routes derives them first
    from fakes import ScriptedChatModel, final
    from webmcp_forge_drafter.agent import run_agent
    from test_agent_auth import CSRF_FACT, CSRF_SOURCE, FACTS
    site_map["auth_facts"] = [CSRF_FACT, FACTS[0]]
    site_map["csrf_sources"] = [CSRF_SOURCE]
    _tool(example_result, "send_contact_message")["available_on"] = ["/"]    # gets a csrf (r5)
    _tool(example_result, "search_rooms")["available_on"] = ["/"]            # gets the login pass (r2)
    _tool(example_result)["available_on"] = ["/"]                            # neither: offered everywhere
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    doc = run.result.to_json()
    assert run.errors == []
    assert _tool(doc, "send_contact_message")["action"]["request"]["csrf"]["name"] == "gf_csrf"
    assert _tool(doc, "search_rooms")["action"]["request"]["auth"] is True
    assert _tool(doc, "send_contact_message")["available_on"] == _tool(doc, "search_rooms")["available_on"] == ["/"]
    assert "available_on" not in _tool(doc)
