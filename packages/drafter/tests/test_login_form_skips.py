"""#607: no tool logs in or signs up; a tool may take the person to that page instead.

stagehall.co.il run 1 had `login` and `submit_login` (fill email and password) and `open_login_page`, an
api_call GET /login that only returns the page HTML. The example site map has a login form f3 on /admin.
"""
import copy

import pytest

from webmcp_forge_drafter.account_skips import fix_answer_account_skips, refusal
from webmcp_forge_drafter.models import DraftResult
from webmcp_forge_drafter.prompts import DRY_AUTH_SECTION, SYSTEM_PROMPT
from webmcp_forge_drafter.validate import validate_scan_result

LOGIN = {
    "name": "log_in", "description": "Log in with a user name and password.",
    "input_schema": {"type": "object", "properties": {"username": {"type": "string"}, "password": {"type": "string"}},
                     "required": ["username", "password"]},
    "annotations": {"title": "Log in"}, "consequential": True, "requires_end_user_approval": True,
    "action": {"type": "declarative_form", "form_selector": "#login-form",
               "fields": {"username": "#username", "password": "#password"}},
}
FILL_PASSWORD = {
    "name": "fill_login", "description": "Fill the log-in fields.",
    "input_schema": {"type": "object", "properties": {"password": {"type": "string"}}, "required": ["password"]},
    "annotations": {"title": "Fill log-in"}, "consequential": True, "requires_end_user_approval": True,
    "action": {"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#password", "value": "{{password}}"}]},
}
GO_TO_LOGIN = {
    "name": "go_to_login", "description": "Take the person to the log-in page, where they log in themselves.",
    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"title": "Go to the log-in page"}, "consequential": False,
    "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/admin"}]},
}
OPEN_LOGIN_PAGE = {
    "name": "open_login_page", "description": "Open the log-in page.",
    "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"title": "Open log-in page", "readOnlyHint": False}, "consequential": True, "requires_end_user_approval": True,
    "action": {"type": "api_call", "request": {"method": "GET", "path": "/admin"}, "navigate_to": "/admin"},
}


def _with(result, tool, form_ids=(), page="p3"):
    result = copy.deepcopy(result)
    result["manifest"]["tools"].append(copy.deepcopy(tool))
    result["evidence"][tool["name"]] = {"page_ids": [page], "form_ids": list(form_ids), "action_ids": [],
                                        "request_ids": [], "tier_reason": "test", "confidence": 0.9}
    return result


@pytest.mark.parametrize("tool, form_ids", [(LOGIN, ["f3"]), (LOGIN, []), (FILL_PASSWORD, [])])
def test_the_validator_refuses_a_tool_that_fills_a_login_form(site_map, example_result, tool, form_ids):
    errors = validate_scan_result(_with(example_result, tool, form_ids), site_map)
    assert any(e.startswith(f"{tool['name']}: form f3 is a log-in or sign-up form") for e in errors), errors


def test_a_field_selector_on_another_page_is_not_the_login_form(site_map):
    """golden: update_checkout fills [name="name"] on /order/checkout; the register form has it too."""
    name = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    assert refusal(name, {"page_ids": ["p1"], "form_ids": []}, site_map) is None
    assert refusal(name, {"page_ids": ["p3"], "form_ids": []}, site_map)


def test_code_moves_a_login_tool_to_skipped(site_map, example_result):
    draft = {k: v for k, v in _with(example_result, LOGIN, ["f3"]).items() if k != "scan"}
    fixed = fix_answer_account_skips(DraftResult.model_validate(draft), site_map)
    doc = fixed.model_dump(mode="json", exclude_none=True, by_alias=True)
    assert "log_in" not in [t["name"] for t in doc["manifest"]["tools"]]
    assert any("(tool log_in)" in s["target"] and "log-in or sign-up form" in s["reason"] for s in doc["skipped"])


def test_a_dry_auth_scan_keeps_its_login_tools(site_map, example_result):
    """#459 stays as it is: with --dry-auth the drafter makes consequential log-in tools."""
    site_map["scan"]["options"] = {"dry_auth": True}
    assert refusal(LOGIN, {"form_ids": ["f3"]}, site_map) is None


def test_a_tool_that_goes_to_the_login_page_is_accepted(site_map, example_result):
    assert validate_scan_result(_with(example_result, GO_TO_LOGIN), site_map) == []


@pytest.mark.parametrize("dry_auth", [False, True])
def test_an_api_call_that_reads_the_login_page_is_refused(site_map, example_result, dry_auth):
    if dry_auth:
        site_map["scan"]["options"] = {"dry_auth": True}
    site_map["requests"].append({**site_map["requests"][0], "id": "r99", "url": "http://localhost:3003/admin",
                                 "path_template": "/admin", "response_sample": "<html>", "inferred_schema": None,
                                 "triggered_by": "page_load:p3"})
    errors = validate_scan_result(_with(example_result, OPEN_LOGIN_PAGE), site_map)
    assert any(e.startswith("open_login_page: GET /admin is the page of log-in form f3") for e in errors), errors


def test_the_prompts_ask_for_a_tool_that_goes_to_the_page():
    assert "go_to_login" in SYSTEM_PROMPT and "navigate" in SYSTEM_PROMPT
    assert "go_to_login" in DRY_AUTH_SECTION


def _tool(action, available_on=None):
    tool = {"name": "t", "action": action}
    return {**tool, "available_on": available_on} if available_on else tool


def test_a_click_on_the_login_submit_is_refused(site_map):
    click = _tool({"type": "dom_simulation", "steps": [{"op": "click", "selector": "#doLogin"}]})
    assert refusal(click, {"page_ids": ["p3"]}, site_map).startswith("form f3 is a log-in or sign-up form")


@pytest.mark.parametrize("method, action, path", [
    ("GET", "/api/access", "/api/access"),                   # a log-in form that sends a GET
    ("POST", "/api/access/1", "/api/access/{{accessid}}"),  # a literal action, a templated tool path
    ("POST", "/api/access", "http://localhost:3003/api/access"),
])
def test_a_call_to_where_the_login_form_sends_is_refused(site_map, method, action, path):
    next(f for f in site_map["forms"] if f["id"] == "f3")["action"] = action
    call = _tool({"type": "api_call", "request": {"method": method, "path": path}})
    assert refusal(call, {"page_ids": []}, site_map).startswith("form f3 is a log-in or sign-up form")


def test_the_request_the_login_submit_sent_counts(site_map):
    site_map["requests"].append({**site_map["requests"][0], "id": "r98", "method": "POST",
                                 "path_template": "/api/auth/{id}", "triggered_by": "form:f3"})
    call = _tool({"type": "api_call", "request": {"method": "POST", "path": "/api/auth/{{x}}"}})
    assert refusal(call, {"page_ids": ["p3"]}, site_map)


def test_a_script_login_widget_does_not_send_to_its_page(site_map):
    """f3 has no action and is not a native form: a POST to its page (a contact form there) is not it."""
    call = _tool({"type": "api_call", "request": {"method": "POST", "path": "/admin"}})
    assert refusal(call, {"page_ids": ["p3"]}, site_map) is None


def test_available_on_counts_as_a_page_of_the_tool(site_map):
    fill = _tool(FILL_PASSWORD["action"], available_on=["/admin"])
    assert refusal(fill, {"page_ids": ["p1"]}, site_map)


def test_a_form_with_risk_auth_and_another_job_may_have_a_tool_without_the_password(site_map):
    """#608: stagehall's waitlist has a password field for a customer; a tool that leaves it empty is fine."""
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3["kind_hint"] = "unknown"  # risk stays auth
    name_only = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    assert refusal(name_only, {"page_ids": ["p3"]}, site_map) is None
    assert refusal(FILL_PASSWORD, {"page_ids": ["p3"]}, site_map).startswith("the tool types a password into form f3")


def test_the_skip_says_the_login_reason_only(site_map, example_result):
    draft = {k: v for k, v in _with(example_result, OPEN_LOGIN_PAGE).items() if k != "scan"}
    site_map["requests"].append({**site_map["requests"][0], "id": "r99", "url": "http://localhost:3003/admin",
                                 "path_template": "/admin", "triggered_by": "page_load:p3"})
    doc = fix_answer_account_skips(DraftResult.model_validate(draft), site_map).model_dump(mode="json", exclude_none=True)
    reason = next(s["reason"] for s in doc["skipped"] if "(tool open_login_page)" in s["target"])
    assert "reads only its HTML" in reason and "account or session" not in reason


@pytest.mark.parametrize("action", [
    {"type": "declarative_form", "form_selector": "#login-form", "fields": {"password": "#password"}},
    {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/admin"},
                                         {"op": "select", "selector": "#password", "value": "{{p}}"}]},
])
def test_a_wrong_evidence_page_cannot_hide_a_password(site_map, action):
    next(f for f in site_map["forms"] if f["id"] == "f3")["kind_hint"] = "unknown"
    assert refusal(_tool(action), {"page_ids": ["p1"]}, site_map).startswith("the tool types a password")


def test_a_navigate_step_adds_its_page(site_map):
    click = _tool({"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/admin"},
                                                       {"op": "click", "selector": "#doLogin"}]})
    assert refusal(click, {"page_ids": ["p1"]}, site_map).startswith("form f3 is a log-in or sign-up form")


def test_a_form_with_risk_auth_needs_approval(site_map, example_result):
    """#608: a tool on the waitlist (risk auth, not a log-in form) is allowed, but only consequential."""
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3.update(kind_hint="unknown", native=True)
    tool = {**LOGIN, "name": "join", "consequential": False, "action": {
        "type": "declarative_form", "form_selector": "#login-form", "fields": {"username": "#username"}},
        "input_schema": {"type": "object", "properties": {"username": {"type": "string"}}, "required": ["username"]}}
    tool.pop("requires_end_user_approval")
    errors = validate_scan_result(_with(example_result, tool, ["f3"]), site_map)
    assert "join: a form with risk auth (a password field) needs consequential and requires_end_user_approval" in errors
