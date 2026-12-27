"""#459: what a --dry-auth scan pressed. It gives no log-in or sign-up tool (test_login_form_skips.py)."""
from __future__ import annotations

import copy

from webmcp_forge_drafter.prompts import system_prompt, unit_prompt
from webmcp_forge_drafter.site_index import SiteIndex


def _dry_auth(site_map):
    sm = copy.deepcopy(site_map)
    sm["scan"]["options"] = {**(sm["scan"].get("options") or {}), "dry_auth": True}
    return sm


def test_a_dry_auth_scan_gets_the_same_rules(site_map):
    for make in (system_prompt, unit_prompt):
        assert make(_dry_auth(site_map)) == make(site_map)
        assert "Never a tool that logs in or signs up" in make(site_map)


def test_list_actions_shows_a_dry_auth_press(site_map):
    sm = _dry_auth(site_map)
    action = sm["actions"][0]
    action.update(risk="auth", clicked=True,
                  result={"navigated_to": None, "request_ids": [], "dom_changed": False, "dry_auth": True})
    rows = SiteIndex(sm).list_actions(include_quiet=True)
    assert any(r.get("dry_auth") is True and r["id"] == action["id"] for r in rows)
    assert not any("dry_auth" in r for r in SiteIndex(site_map).list_actions(include_quiet=True))


def test_a_tool_on_a_dry_auth_step_must_ask_the_visitor_even_for_a_get(site_map, example_result):
    """Codex review: 'always consequential' was only a prompt rule; a GET can send the SMS too."""
    from webmcp_forge_drafter.validate import validate_scan_result
    rule = "get_room: its form or button was pressed by the --dry-auth scan"
    assert not any(e.startswith(rule) for e in validate_scan_result(copy.deepcopy(example_result), site_map))
    sm = _dry_auth(site_map)
    a1 = next(a for a in sm["actions"] if a["id"] == "a1")
    a1["result"] = {**(a1.get("result") or {"navigated_to": None, "request_ids": [], "dom_changed": False}),
                    "dry_auth": True}
    r3 = next(r for r in sm["requests"] if r["id"] == "r3")
    r3.update(not_sent=True, triggered_by="action:a1")
    cited = copy.deepcopy(example_result)
    assert any(e.startswith(rule) for e in validate_scan_result(cited, sm))
    uncited = copy.deepcopy(example_result)
    uncited["evidence"]["get_room"]["request_ids"] = []  # the same GET, not cited: still caught
    assert any(e.startswith(rule) for e in validate_scan_result(uncited, sm))
    r3["path_template"] = "/api/room/{id}-{slug}"  # Codex round 2: a compound segment is the same endpoint
    assert any(e.startswith(rule) for e in validate_scan_result(copy.deepcopy(uncited), sm))
    asks = copy.deepcopy(example_result)
    t = next(t for t in asks["manifest"]["tools"] if t["name"] == "get_room")
    t.update(consequential=True, requires_end_user_approval=True)
    t["annotations"]["readOnlyHint"] = False
    assert not any(e.startswith(rule) for e in validate_scan_result(asks, sm))
