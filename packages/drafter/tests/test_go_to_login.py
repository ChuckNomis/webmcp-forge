"""#626: code adds go_to_login (or go_to_signup) when the model leaves it out."""

import copy

import pytest

from fakes import ScriptedChatModel, call, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.login_pages import go_to_login_tools
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import validate_scan_result
from test_unit_flow import script, unit_answers


def _move(site_map, page_id, path):
    page = next(p for p in site_map["pages"] if p["id"] == page_id)
    page["url"], page["route_template"] = f"http://localhost:3003{path}", path


@pytest.fixture
def login_map(site_map):
    """The example site with its log-in form f3 on /login (it is on /admin, a path that says nothing)."""
    _move(site_map, "p3", "/login")
    return site_map


def _added(result, site_map):
    return go_to_login_tools(result["manifest"]["tools"], site_map)


def test_the_agent_path_adds_go_to_login(login_map, example_result):
    llm = ScriptedChatModel(responses=[call("get_site_overview", {}), final(example_result)])
    run = run_agent(login_map, llm, model_name="m")
    doc = run.result.to_json()
    tool = next(t for t in doc["manifest"]["tools"] if t["name"] == "go_to_login")
    assert tool["action"] == {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/login"}]}
    assert tool["consequential"] is False and tool["input_schema"]["properties"] == {}
    assert "available_on" not in tool
    assert doc["evidence"]["go_to_login"]["page_ids"] == ["p3"]
    assert run.errors == [] and validate_scan_result(doc, login_map) == []


def test_the_unit_flow_adds_go_to_login(login_map, example_result):
    llm = ScriptedChatModel(responses=script(unit_answers(login_map, example_result)))
    run = run_units_agent(login_map, llm, model_name="m", parallel=1)
    doc = run.result.to_json()
    assert [t["name"] for t in doc["manifest"]["tools"]][-1] == "go_to_login"
    assert run.errors == [] and validate_scan_result(doc, login_map) == []


@pytest.mark.parametrize("url", ["/login", "/login/", "http://localhost:3003/login?next=/"])
def test_nothing_is_added_when_a_tool_already_goes_there(login_map, example_result, url):
    tool = copy.deepcopy(example_result["manifest"]["tools"][0])
    tool["action"] = {"type": "dom_simulation", "steps": [{"op": "navigate", "url": url}]}
    assert go_to_login_tools([tool], login_map) == []


def test_a_header_form_with_no_route_of_its_own_gets_no_tool(site_map, example_result):
    """The log-in form is in the header of / and /admin: those paths do not say log in."""
    copy_on_home = {**next(f for f in site_map["forms"] if f["id"] == "f3"), "id": "f9", "page_id": "p1"}
    site_map["forms"].append(copy_on_home)
    assert _added(example_result, site_map) == []


def test_a_logout_page_or_a_route_with_a_placeholder_gets_no_tool(site_map, example_result):
    _move(site_map, "p3", "/logout")
    assert _added(example_result, site_map) == []
    _move(site_map, "p3", "/login/{id}")
    assert _added(example_result, site_map) == []


def test_a_sign_up_page_gets_go_to_signup_and_names_stay_unique(login_map, example_result):
    signup = {**next(f for f in login_map["forms"] if f["id"] == "f3"), "id": "f9", "page_id": "p9"}
    login_map["pages"].append({**login_map["pages"][2], "id": "p9", "url": "http://localhost:3003/account/register",
                               "route_template": "/account/register"})
    login_map["pages"].append({**login_map["pages"][2], "id": "p10", "url": "http://localhost:3003/admin/sign-in",
                               "route_template": "/admin/sign-in"})
    login_map["forms"] += [signup, {**signup, "id": "f10", "page_id": "p10"}]
    tools = example_result["manifest"]["tools"] + [{**example_result["manifest"]["tools"][0], "name": "go_to_login"}]
    added = go_to_login_tools(tools, login_map)
    assert [(t["name"], t["action"]["steps"][0]["url"]) for t, _ in added] == [
        ("go_to_login_2", "/login"), ("go_to_signup", "/account/register"), ("go_to_login_3", "/admin/sign-in")]


@pytest.mark.parametrize("path", ["/login/logout", "/signup/sign-out", "/session/login"])
def test_a_logout_or_session_route_gets_no_tool(site_map, example_result, path):
    _move(site_map, "p3", path)
    assert _added(example_result, site_map) == []


def test_a_never_touch_route_gets_no_tool(login_map, example_result):
    login_map["scan"]["never_touch"] = ["/login"]
    assert _added(example_result, login_map) == []


@pytest.mark.parametrize("path", ["/signing", "/registry", "/blogin"])
def test_a_word_inside_another_word_is_not_a_login_page(site_map, example_result, path):
    _move(site_map, "p3", path)
    assert _added(example_result, site_map) == []


def test_a_name_the_site_registers_itself_is_taken(login_map, example_result):
    login_map["site_tools"] = [{"name": "go_to_login", "description": "The site's own.", "page_id": "p1"}]
    assert [t["name"] for t, _ in _added(example_result, login_map)] == ["go_to_login_2"]



def test_a_second_fix_adds_nothing_and_two_taken_names_are_skipped(login_map, example_result):
    from webmcp_forge_drafter.agent import fix_draft
    from webmcp_forge_drafter.models import DraftResult
    login_map["site_tools"] = [{"name": "go_to_login", "description": "The site's own.", "page_id": "p1"}]
    draft = copy.deepcopy(example_result)
    draft.pop("scan", None)
    draft["manifest"]["tools"].append({**draft["manifest"]["tools"][0], "name": "go_to_login_2"})
    draft["evidence"]["go_to_login_2"] = draft["evidence"][draft["manifest"]["tools"][0]["name"]]
    once = fix_draft(DraftResult.model_validate(draft), login_map)
    names = [t.name for t in once.manifest.tools]
    assert names.count("go_to_login_3") == 1 and "go_to_login" not in names
    assert fix_draft(once, login_map) == once
