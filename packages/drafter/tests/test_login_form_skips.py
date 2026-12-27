"""#607: no tool logs in or signs up; a tool may take the person to that page instead.

tickets.example.com run 1 had `login` and `submit_login` (fill email and password) and `open_login_page`, an
api_call GET /login that only returns the page HTML. The example site map has a login form f3 on /admin.
"""
import copy

import pytest

from webmcp_forge_drafter.account_skips import fix_answer_account_skips, refusal
from webmcp_forge_drafter.login_pages import go_to_login_tools
from webmcp_forge_drafter.models import DraftResult
from webmcp_forge_drafter.prompts import SYSTEM_PROMPT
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


@pytest.mark.parametrize("tool, form_ids", [(LOGIN, ["f3"]), (FILL_PASSWORD, [])])
def test_a_dry_auth_scan_gets_no_login_tool_either(site_map, tool, form_ids):
    """The owner's rule (2026-12-26): no log-in tools, only go_to_login. Before, --dry-auth was an exception (#459)."""
    site_map["scan"]["options"] = {"dry_auth": True}
    assert refusal(tool, {"page_ids": ["p3"], "form_ids": form_ids}, site_map).startswith("form f3 is a log-in or sign-up form")


def _sign_in_page(site_map, route, dry_auth=True):
    """A "send me a code" page that --dry-auth pressed: its form is no `login` form for the scanner."""
    site_map["scan"]["options"] = {"dry_auth": dry_auth}
    next(p for p in site_map["pages"] if p["id"] == "p3").update(url=f"http://localhost:3003{route}", route_template=route)
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3.update(kind_hint="checkout", dry_auth=True, fields=[f for f in f3["fields"] if f["type"] != "password"])


@pytest.mark.parametrize("route, refused", [("/sign-in", True), ("/account/register", True), ("/show/{id}", False),
                                            ("/event/register-interest", False), ("/events/{id}/register", False)])
def test_a_form_that_a_dry_auth_scan_pressed_on_a_login_page_is_a_login_form(site_map, route, refused):
    """The waitlist form of a show page is pressed by --dry-auth too: it keeps its tool."""
    _sign_in_page(site_map, route)
    fill = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    assert bool(refusal(fill, {"page_ids": ["p3"], "form_ids": ["f3"]}, site_map)) is refused
    assert bool(go_to_login_tools([], site_map)) is refused  # and code adds the tool that takes the person there


@pytest.mark.parametrize("other", ["contact", "footer"])
def test_a_form_with_another_job_on_the_login_page_keeps_its_tool(site_map, other):
    """--dry-auth presses every form of /sign-in: a contact form, or a newsletter that is in the footer of each page."""
    _sign_in_page(site_map, "/sign-in")
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3.update(css_selector="#news", submit_css_selector="#news button")
    fill = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    ev = {"page_ids": ["p3"], "form_ids": ["f3"]}
    assert refusal(fill, ev, site_map)
    if other == "contact":
        f3["kind_hint"] = "contact"
    else:
        site_map["forms"].append({**f3, "id": "f9", "page_id": "p1", "kind_hint": "unknown", "dry_auth": None})
        for change in ({"fields": []}, {"action": "/news"}):  # only the selectors are the same: another form (Codex)
            site_map["forms"][-1] = {**site_map["forms"][-1], **change}
            assert refusal(fill, ev, site_map)
            site_map["forms"][-1].update(fields=f3["fields"], action=f3["action"])
    assert refusal(fill, ev, site_map) is None


def test_a_call_to_the_login_request_is_refused_from_any_page(site_map):
    """Codex: the evidence named another page, and the call passed."""
    next(f for f in site_map["forms"] if f["id"] == "f3")["action"] = "/api/access"
    call = _tool({"type": "api_call", "request": {"method": "POST", "path": "/api/access"}})
    assert refusal(call, {"page_ids": ["p1"], "form_ids": []}, site_map).startswith("form f3 is a log-in or sign-up form")


def test_go_to_login_may_cite_the_form_that_a_dry_auth_scan_pressed(site_map, example_result):
    site_map["scan"]["options"] = {"dry_auth": True}
    next(f for f in site_map["forms"] if f["id"] == "f3")["dry_auth"] = True
    assert validate_scan_result(_with(example_result, GO_TO_LOGIN, ["f3"]), site_map) == []


@pytest.mark.parametrize("pressed", [True, False])
@pytest.mark.parametrize("route, refused", [("/sign-in", True), ("/show/{id}", False)])
def test_a_button_that_asks_for_a_log_in_code_gets_no_tool(site_map, route, refused, pressed):
    """Also in a scan without --dry-auth, which never presses the button (Codex)."""
    _sign_in_page(site_map, route, dry_auth=pressed)
    site_map["forms"] = [f for f in site_map["forms"] if f["id"] != "f3"]  # the page has only the button
    site_map["actions"].append({**site_map["actions"][0], "id": "a90", "page_id": "p3", "css_selector": "#send-code", "risk": "auth",
                                "result": {"navigated_to": None, "request_ids": [], "dom_changed": False, "dry_auth": True} if pressed else None})
    site_map["requests"].append({**site_map["requests"][0], "id": "r90", "method": "POST", "path_template": "/api/users/code",
                                 "not_sent": True, "triggered_by": "action:a90"})
    ev = {"page_ids": ["p3"], "form_ids": []}
    call = _tool({"type": "api_call", "request": {"method": "POST", "path": "/api/users/code"}})
    click = _tool({"type": "dom_simulation", "steps": [{"op": "click", "selector": "#send-code"}]})
    assert [bool(refusal(t, ev, site_map)) for t in (call, click)] == [refused, refused]
    for tool in (call, click):  # a wrong page cannot hide it
        assert bool(refusal(tool, {"page_ids": ["p1"], "form_ids": []}, site_map)) is refused
    assert bool(go_to_login_tools([], site_map)) is refused
    site_map["actions"].append({**site_map["actions"][0], "id": "a91", "page_id": "p1", "css_selector": "#send-code", "risk": "safe"})
    assert refusal(click, {"page_ids": ["p1"], "form_ids": []}, site_map) is None  # that page has its own #send-code


def _button(site_map, **changes):
    site_map["actions"].append({**site_map["actions"][0], "id": "a90", "page_id": "p3", "css_selector": "#go", "risk": "auth", **changes})
    return refusal(_tool({"type": "dom_simulation", "steps": [{"op": "click", "selector": "#go"}]}), {"page_ids": ["p3"], "form_ids": []}, site_map)


@pytest.mark.parametrize("text, refused", [("Send code", True), ("קבלת קוד אימות", True), ("Register", False)])
def test_a_code_button_is_refused_on_any_page(site_map, text, refused):
    """Codex: /verify does not say log in."""
    _sign_in_page(site_map, "/verify")
    assert bool(_button(site_map, text=text)) is refused


def test_a_code_form_is_refused_on_any_page(site_map):
    _sign_in_page(site_map, "/verify")
    fill = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    ev = {"page_ids": ["p3"], "form_ids": ["f3"]}
    assert refusal(fill, ev, site_map) is None
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3["submit_selector"] = 'button:has-text("Send code")'
    assert refusal(fill, ev, site_map)
    f3["submit_selector"] = f3["submit_css_selector"] = "#go"  # only the button's own record has its text
    assert refusal(fill, ev, site_map) is None
    assert _button(site_map, text="Send code") and refusal(fill, ev, site_map)


def test_the_newsletter_button_of_the_login_page_keeps_its_tool(site_map):
    """Codex: its form is exempt, so its "Sign up" button is too."""
    _sign_in_page(site_map, "/sign-in")
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3.update(submit_css_selector="#go")
    assert _button(copy.deepcopy(site_map), text="Sign up")
    f3["kind_hint"] = "contact"
    assert _button(site_map, text="Sign up") is None


def test_a_form_with_a_choice_for_people_with_no_account_is_no_login_form(site_map):
    """#608: the scanner gives a form with a password the hint login, unless it has such a choice (Codex)."""
    _sign_in_page(site_map, "/account/register")
    f3 = next(f for f in site_map["forms"] if f["id"] == "f3")
    f3["fields"].append({"name": "pw", "type": "password", "required": False, "css_selector": "#pw", "selector": "#pw"})
    fill = _tool({"type": "dom_simulation", "steps": [{"op": "fill", "selector": "#username", "value": "{{u}}"}]})
    assert refusal(fill, {"page_ids": ["p3"], "form_ids": ["f3"]}, site_map) is None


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
    """#608: ticketshop's waitlist has a password field for a customer; a tool that leaves it empty is fine."""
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


@pytest.mark.parametrize("url", ["/logout", "/order/cancel", "/admin?delete=1", "/admin?action=logout", "/order/{{id}}/cancel",
                                 "/cancel"])   # the scan opened only /cancel?preview=1
def test_a_navigate_step_never_opens_a_page_that_may_log_out_or_delete(site_map, example_result, url):
    """The loader opens the page of a one-step navigate tool, so its address is judged like a GET's (B7)."""
    site_map["pages"].append({**site_map["pages"][0], "id": "p9", "route_template": "/cancel",
                              "url": "http://localhost:3003/cancel?preview=1"})
    tool = {**GO_TO_LOGIN, "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": url}]}}
    errors = validate_scan_result(_with(example_result, tool), site_map)
    assert any(e.startswith(f"go_to_login: navigate {url} has a log-out, delete or cancel word") for e in errors), errors


@pytest.mark.parametrize("url, values, refused", [
    ("/admin?action={{what}}", ["logout"], True), ("/admin?action=de{{what}}", ["lete"], True),
    ("/admin?action={{what}}", None, True), ("/admin?action={{what}}", ["list", "view"], False)])
def test_an_input_never_picks_what_a_navigate_does(site_map, example_result, url, values, refused):
    what = {"type": "string", "description": "What to show.", **({"enum": values} if values else {})}
    tool = {**GO_TO_LOGIN, "input_schema": {"type": "object", "properties": {"what": what}, "required": ["what"]},
            "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": url}]}}
    errors = validate_scan_result(_with(example_result, tool), site_map)
    assert any("query action picks the operation at call time" in e for e in errors) is refused, errors


@pytest.mark.parametrize("path, refused", [("/cancel-an-order", False), ("/logout", True)])
def test_a_page_the_scan_opened_may_name_a_cancel_word_but_never_a_log_out(site_map, example_result, path, refused):
    page = next(p for p in site_map["pages"] if p["id"] == "p3")
    page["url"], page["route_template"] = f"http://localhost:3003{path}", path
    tool = {**GO_TO_LOGIN, "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": path}]}}
    errors = validate_scan_result(_with(example_result, tool), site_map)
    assert any("has a log-out, delete or cancel word" in e for e in errors) is refused, errors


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
