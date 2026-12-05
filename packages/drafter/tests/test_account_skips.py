"""Account, session and never_touch tools go in `skipped` by code, and the validator refuses them (#352).

Springfield run 3: the agent made get_personal_area (GET /api/PersonalArea) and check_authentication_status
(GET /api/Users/authenticated) on the sister host api-m. Both read who is signed in.
"""

import copy
import json

import pytest

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.account_skips import fix_answer_account_skips, is_account_path, refusal
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.cli import main as cli_main
from webmcp_forge_drafter.models import DraftResult
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import CODE_NOTE, validate_scan_result
from test_unit_flow import script, unit_answers


@pytest.mark.parametrize("path", [
    "/api/PersonalArea", "https://api-m.springfield.muni.il/api/Users/authenticated", "/personal-area/forms",
    "/api/me", "/api/v1/me?x=1", "/profile.php", "/session", "/api/user/authenticated",
    "/api/users/x/../authenticated"])
def test_account_and_session_paths(path):
    assert is_account_path(path)


@pytest.mark.parametrize("path", ["/meetings", "/api/media", "/users/123", "/members", "/api/authenticated",
                                  "/sessions", "/api/room/{{roomid}}", "/api/room/{{me}}"])
def test_other_paths_are_not_account_paths(path):
    assert not is_account_path(path)


def _profile_map(site_map):
    """r3 (the room detail GET) now reads a profile: GET /api/profile/{id}."""
    site_map = copy.deepcopy(site_map)
    r3 = next(r for r in site_map["requests"] if r["id"] == "r3")
    r3["url"], r3["path_template"] = "http://localhost:3003/api/profile/1", "/api/profile/{id}"
    return site_map


def _profile_result(result):
    result = copy.deepcopy(result)
    tool = next(t for t in result["manifest"]["tools"] if t["name"] == "get_room")
    tool["action"]["request"]["path"] = "/api/profile/{{roomid}}"
    return result


def _names(run):
    return [t.name for t in run.result.manifest.tools]


def test_the_validator_refuses_an_account_tool(site_map, example_result):
    errors = validate_scan_result(_profile_result(example_result), _profile_map(site_map))
    assert any(e.startswith("get_room: GET /api/profile/{{roomid}} is an account or session endpoint")
               for e in errors)


def test_the_validator_refuses_a_never_touch_tool(site_map, example_result):
    site_map["scan"]["explorer"] = {"permission": {"never_touch": ["/API/report"]}}
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("get_room_unavailable_dates: GET /api/report/room/{{roomid}} is under never_touch "
                            "path /API/report") for e in errors)


def test_single_flow_moves_the_tool_to_skipped(site_map, example_result):
    example_result["job_coverage"] = [{"job": "see a room", "tool": "get_room"}]
    site_map = _profile_map(site_map)
    site_map["scan"]["main_jobs"] = ["see a room"]
    run = run_agent(site_map, ScriptedChatModel(responses=[final(_profile_result(example_result))]), model_name="m")
    doc = run.result.to_json()
    assert "get_room" not in _names(run) and "get_room" not in doc["evidence"]
    skip = next(s for s in doc["skipped"] if "get_room" in s["target"])
    assert skip["target"] == "GET /api/profile/{{roomid}} [r3] (tool get_room)"
    assert skip["reason"].startswith(CODE_NOTE)
    assert doc["job_coverage"] == [{"job": "see a room", "skip": skip["target"]}]
    assert run.errors == []


def test_unit_flow_moves_the_tool_and_its_skip_covers_the_unit(site_map, example_result):
    site_map = _profile_map(site_map)
    answers = unit_answers(site_map, _profile_result(example_result))
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    assert "get_room" not in _names(run)
    assert any(s.target == "GET /api/profile/{{roomid}} [r3] (tool get_room)" for s in run.result.skipped)
    assert run.errors == [] and run.repairs == 0   # the code skip covers r3's unit: no repair round


def test_navigate_steps_and_form_actions_count(site_map):
    dom = {"name": "open_me", "action": {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/me"}]}}
    assert refusal(dom, {}, site_map) == "navigate /me is an account or session endpoint (personal area, login " \
                                         "state, profile, session)"
    form = {"name": "send", "action": {"type": "declarative_form", "form_selector": "#x", "fields": {}}}
    site_map["forms"][0]["action"] = "/admin/send"
    site_map["scan"]["never_touch"] = ["/admin"]
    assert refusal(form, {"form_ids": [site_map["forms"][0]["id"]]}, site_map).startswith(
        f"form {site_map['forms'][0]['id']} action /admin/send is under never_touch path /admin")
    assert refusal(form, {}, site_map) is None


def test_the_cli_reads_never_touch_from_permission(tmp_path, site_map, example_result):
    sm = tmp_path / "site-map.json"
    sm.write_text(json.dumps(site_map), "utf-8")
    rec = tmp_path / "record.json"
    rec.write_text(json.dumps({"site": site_map["scan"]["target_url"], "approved_by": "Dana", "date": "2026-10-22",
                               "never_touch": ["/api/report"]}), "utf-8")
    code = cli_main([str(sm), "--model", "m", "--flow", "single", "--permission", str(rec), "--out", str(tmp_path / "o")],
                    llm_factory=lambda *a, **k: ScriptedChatModel(responses=[final(example_result)]))
    assert code == 0
    doc = json.loads((tmp_path / "o" / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert "get_room_unavailable_dates" not in [t["name"] for t in doc["manifest"]["tools"]]
    assert any("get_room_unavailable_dates" in s["target"] for s in doc["skipped"])


def test_a_template_that_may_reach_a_never_touch_path_is_refused(site_map, example_result):
    """Codex review: roomid=1 reaches /api/room/1, so /api/room/{{roomid}} may reach it."""
    site_map["scan"]["never_touch"] = ["/api/room/1"]
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("get_room: GET /api/room/{{roomid}} is under never_touch path /api/room/1") for e in errors)


def test_the_form_s_own_action_counts_also_when_not_cited(site_map):
    """Codex review: the loader's requestSubmit() sends the form's own action, not a button's formaction."""
    form = site_map["forms"][0]
    form.update(css_selector="#f", action="http://localhost:3003/api/message", own_action="http://localhost:3003/profile")
    tool = {"name": "send", "action": {"type": "declarative_form", "form_selector": "#f", "fields": {}}}
    assert refusal(tool, {}, site_map).startswith(f"form {form['id']} action http://localhost:3003/profile is ")


def test_the_skip_names_the_flows_and_notes_about_the_tool_go(site_map, example_result):
    site_map = _profile_map(site_map)
    result = _profile_result(example_result)
    result["evidence"]["get_room"]["flow_ids"] = ["fl9"]
    result["review_notes"] += ["get_room: reviewed by hand", "get_room and search_rooms share a room id"]
    answer = fix_answer_account_skips(DraftResult.model_validate({k: v for k, v in result.items() if k != "scan"}),
                                      site_map).model_dump(mode="json", exclude_none=True)
    assert "GET /api/profile/{{roomid}} [r3, fl9] (tool get_room)" in [s["target"] for s in answer["skipped"]]
    assert "get_room: reviewed by hand" not in answer["review_notes"]
    assert "get_room and search_rooms share a room id" in answer["review_notes"]


def test_a_form_with_no_action_sends_to_its_page(site_map):
    """Codex review round 2: a native form with no action submits to the page it is on."""
    form = site_map["forms"][0]
    page = next(p for p in site_map["pages"] if p["id"] == form["page_id"])
    page["url"] = "http://localhost:3003/profile"
    form.update(css_selector="#f", action=None, own_action=None)
    tool = {"name": "send", "action": {"type": "declarative_form", "form_selector": "#f", "fields": {}}}
    assert "is an account or session endpoint" in refusal(tool, {}, site_map)
    form.update(action="http://localhost:3003/api/message")
    form.pop("own_action")   # an older map: the form's own action is not known
    assert "is an account or session endpoint" in refusal(tool, {}, site_map)


def test_every_form_the_selector_may_mean_counts(site_map):
    """Codex review round 2: the same selector on another page may submit to a refused path."""
    safe, other = copy.deepcopy(site_map["forms"][0]), copy.deepcopy(site_map["forms"][0])
    safe.update(id="f90", css_selector="#contact", action="http://localhost:3003/api/message",
                own_action="http://localhost:3003/api/message")
    other.update(id="f91", css_selector="#contact", action="http://localhost:3003/api/message",
                 own_action="http://localhost:3003/profile")
    site_map["forms"] += [safe, other]
    tool = {"name": "send", "action": {"type": "declarative_form", "form_selector": "#contact", "fields": {}}}
    assert refusal(tool, {"form_ids": ["f90"]}, site_map).startswith("form f91 action http://localhost:3003/profile")


def _contact_tool(path, props=None, method="POST"):
    props = {"guestemail": {"type": "string"}} if props is None else props
    return {"name": "check_user", "input_schema": {"type": "object", "properties": props},
            "action": {"type": "api_call", "request": {"method": method, "path": path}}}


@pytest.mark.parametrize("path, props", [
    ("/api/giftcard/check-user-exist-giftcard", None),          # stagehall run1 (#611)
    ("/api/users/exists?email={{email}}", {"email": {"type": "string"}}),
    ("/api/isPhoneRegistered", {"phone": {"type": "string"}}),
    ("/api/isSMSRegistered", {"phone": {"type": "string"}}),          # Codex review: an acronym
    ("/api/user-exists", {"to": {"type": "string", "format": "email"}, "mobile": {"type": "string"}}),
])
def test_an_account_existence_check_is_refused(site_map, path, props):
    """#611: an email or phone in, and the path says if it has an account: anyone could list the site's users."""
    why = refusal(_contact_tool(path, props), {}, site_map)
    assert why and "is an account existence check" in why


def test_the_answer_can_tell_it_too(site_map):
    site_map["requests"][0]["response_sample"] = '{"data": {"userExists": false}}'
    tool = _contact_tool("/api/giftcard/check")
    assert refusal(tool, {}, site_map) is None
    assert "answers if an email or phone number has an account" in refusal(
        tool, {"request_ids": [site_map["requests"][0]["id"]]}, site_map)


@pytest.mark.parametrize("path, props", [
    ("/api/user-exists", {"email": {"type": "string"}, "password": {"type": "string"}}),  # not only a contact
    ("/api/newsletter", None),                                                            # no exist word
    ("/api/rooms/exists", {"roomid": {"type": "string"}}),
    ("/api/user-exists", {}),
    ("/api/newsletter/{{registered_email}}", None),    # Codex review: a placeholder, the query and
    ("/api/newsletter?email={{existingEmail}}", None),  # the host are not what the endpoint does
    ("https://registered.example.com/api/newsletter", None),
])
def test_other_contact_tools_are_not_refused(site_map, path, props):
    assert refusal(_contact_tool(path, props), {}, site_map) is None


def test_the_validator_refuses_an_existence_check_and_code_skips_it(site_map, example_result):
    tool = next(t for t in example_result["manifest"]["tools"] if t["name"] == "send_contact_message")
    tool["input_schema"]["properties"] = {"email": tool["input_schema"]["properties"]["email"]}
    tool["input_schema"]["required"] = ["email"]
    tool["action"]["request"].update(path="/api/message/exists", body={"email": "{{email}}"})
    errors = validate_scan_result(example_result, site_map)
    assert any(e.startswith("send_contact_message: POST /api/message/exists is an account existence check")
               for e in errors)
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    doc = run.result.to_json()
    skip = next(s for s in doc["skipped"] if "send_contact_message" in s["target"])
    assert "send_contact_message" not in _names(run)
    assert skip["reason"].startswith(CODE_NOTE + "POST /api/message/exists is an account existence check")
