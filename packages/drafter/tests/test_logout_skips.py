"""Code puts every login/logout link the scan did not follow in `skipped` (auth_skips.py).

Silver trap AG-03: the scan has GET /logout in not_explored (reason auth) and three Log out links;
the model forgot the skip in one run of two. Code now adds it after the model's answer.
"""

import copy

from fakes import ScriptedChatModel, call, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.auth_skips import auth_link_skips
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import CODE_NOTE, coverage_errors, validate_scan_result
from test_unit_flow import script, unit_answers


def _logout_link(action_id, page_id):
    return {"id": action_id, "page_id": page_id, "selector": 'a:has-text("Log out")', "css_selector": None,
            "role": "link", "text": "Log out", "risk": "auth", "clicked": False, "result": None}


def with_logout(site_map):
    """The example site map with a Log out link on two pages and GET /logout not followed."""
    site_map = copy.deepcopy(site_map)
    site_map["actions"] += [_logout_link("a90", "p1"), _logout_link("a91", "p2")]
    site_map["not_explored"] += [
        {"target": "a90", "reason": "auth", "detail": 'a:has-text("Log out") on http://localhost:3003/'},
        {"target": "http://localhost:3003/logout", "reason": "auth", "detail": "state-changing GET link not followed"},
        {"target": "http://localhost:3003/logout?next=/", "reason": "auth", "detail": "state-changing GET link not followed"},
    ]
    return site_map


def _logout_skips(skipped):
    return [s for s in skipped if "/logout" in s["target"]]


def test_one_skip_per_path_with_the_link_ids(site_map):
    added = auth_link_skips([], with_logout(site_map))
    assert added == [{"target": "/logout [a90, a91]", "reason": added[0]["reason"]}]
    assert added[0]["reason"].startswith(CODE_NOTE) and "logout" in added[0]["reason"]


def test_no_skip_when_one_already_names_the_path_or_a_link(site_map):
    site_map = with_logout(site_map)
    assert auth_link_skips([{"target": "GET /logout", "reason": "ends the session"}], site_map) == []
    assert auth_link_skips([{"target": "Log out link (a91)", "reason": "logout"}], site_map) == []
    # Idempotent: the code's own entry names the path too.
    assert auth_link_skips(auth_link_skips([], site_map), site_map) == []


def test_off_origin_login_form_pages_and_non_links_add_nothing(site_map):
    site_map = copy.deepcopy(site_map)
    site_map["not_explored"] += [
        {"target": "https://sso.example.com/logout", "reason": "auth", "detail": "off-site"},
        {"target": "http://localhost:3003/admin", "reason": "auth", "detail": "login page (form f3)"},
        {"target": "http://localhost:3003/cart?delete=1", "reason": "irreversible", "detail": "not auth"},
    ]
    # The example's own auth entry is a form (form:f3), not a link.
    assert auth_link_skips([], site_map) == []


def _auth_urls(site_map, *urls):
    site_map = copy.deepcopy(site_map)
    site_map["not_explored"] += [{"target": u, "reason": "auth", "detail": "state-changing GET link not followed"}
                                 for u in urls]
    return site_map


def _targets(added):
    return [a["target"] for a in added]


def test_a_logout_on_the_login_forms_own_path_keeps_its_query(site_map):
    # The login form posts to /session; /session?action=logout is another thing: it ends the session.
    site_map = _auth_urls(site_map, "http://localhost:3003/session?action=logout&next=/",
                          "http://localhost:3003/session")
    next(f for f in site_map["forms"] if f["id"] == "f3")["action"] = "/session"
    assert _targets(auth_link_skips([], site_map)) == ["/session?action=logout"]
    # A skip naming only the path does not name the logout on it.
    assert _targets(auth_link_skips([{"target": "POST /session", "reason": "login"}], site_map)) == [
        "/session?action=logout"]
    assert auth_link_skips([{"target": "GET /session?action=logout", "reason": "logout"}], site_map) == []


def test_an_off_site_login_form_does_not_hide_the_local_logout(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/logout")
    next(f for f in site_map["forms"] if f["id"] == "f3")["action"] = "https://sso.test/logout"
    assert _targets(auth_link_skips([], site_map)) == ["/logout"]


def test_a_logout_on_the_site_root_is_kept_with_its_query(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/?action=logout", "http://localhost:3003/")
    assert _targets(auth_link_skips([], site_map)) == ["/?action=logout"]
    assert auth_link_skips([{"target": "GET /?action=logout", "reason": "logout"}], site_map) == []


def test_link_ids_go_only_to_the_one_path_they_match(site_map):
    # Two logout paths: a "Log out" link could be either, so neither gets its id.
    site_map = _auth_urls(with_logout(site_map), "http://localhost:3003/admin/logout")
    assert _targets(auth_link_skips([], site_map)) == ["/logout", "/admin/logout"]
    # A skip for /admin/logout that names a link id does not stand for /logout.
    assert _targets(auth_link_skips([{"target": "/admin/logout [a90]", "reason": "logout"}], site_map)) == ["/logout"]


def test_a_final_slash_names_the_same_path_but_a_child_path_does_not(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/logout/")
    assert auth_link_skips([{"target": "GET /logout/", "reason": "logout"}], site_map) == []
    assert auth_link_skips([{"target": "GET /logout", "reason": "logout"}], site_map) == []
    assert _targets(auth_link_skips([{"target": "GET /logout/all", "reason": "x"}], site_map)) == ["/logout"]


def test_a_kept_query_is_written_url_encoded(site_map):
    # One parameter whose value holds `&` and `=` must stay one parameter.
    site_map = _auth_urls(site_map, "http://localhost:3003/?action=logout%26next%3Dprivate")
    added = auth_link_skips([], site_map)
    assert _targets(added) == ["/?action=logout%26next%3Dprivate"]
    assert auth_link_skips(added, site_map) == []


def test_a_skip_names_a_query_only_with_the_whole_pair(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/?logout=1")
    assert _targets(auth_link_skips([{"target": "GET /?logout=1.5", "reason": "x"}], site_map)) == ["/?logout=1"]
    assert _targets(auth_link_skips([{"target": "GET /?logout=10", "reason": "x"}], site_map)) == ["/?logout=1"]
    assert auth_link_skips([{"target": "GET /?logout=1&next=/", "reason": "logout"}], site_map) == []
    assert auth_link_skips([{"target": "GET /?logout=1.", "reason": "logout"}], site_map) == []  # a full stop


def test_a_skip_names_a_query_in_any_equal_encoding(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/?action=sign%20out")
    assert _targets(auth_link_skips([], site_map)) == ["/?action=sign%20out"]
    assert auth_link_skips([{"target": "GET /?action=sign%20out", "reason": "logout"}], site_map) == []
    assert auth_link_skips([{"target": "GET /?action=sign+out", "reason": "logout"}], site_map) == []


def test_a_value_ending_in_a_full_stop_names_itself(site_map):
    # The exact query first; a sentence-ending full stop is only a fallback.
    site_map = _auth_urls(site_map, "http://localhost:3003/?logout=1.")
    added = auth_link_skips([], site_map)
    assert _targets(added) == ["/?logout=1."]
    assert auth_link_skips(added, site_map) == []
    assert auth_link_skips([{"target": "GET /?logout=1.", "reason": "logout"}], site_map) == []


def test_a_fragment_is_not_part_of_the_query(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/?logout=1", "http://localhost:3003/?signout=")
    added = auth_link_skips([], site_map)
    assert _targets(added) == ["/?logout=1", "/?signout="]
    assert auth_link_skips(added, site_map) == []
    assert _targets(auth_link_skips([{"target": "GET /?logout=1#panel", "reason": "x"}], site_map)) == ["/?signout="]
    assert _targets(auth_link_skips([{"target": "GET /?signout=#panel", "reason": "x"}], site_map)) == ["/?logout=1"]
    # An encoded %23 inside a value stays in the value.
    assert _targets(auth_link_skips([{"target": "GET /?logout=1%23panel", "reason": "x"}], site_map)) == [
        "/?logout=1", "/?signout="]


def test_query_order_gives_one_entry(site_map):
    site_map = _auth_urls(site_map, "http://localhost:3003/?action=logout&mode=logout",
                          "http://localhost:3003/?mode=logout&action=logout")
    assert _targets(auth_link_skips([], site_map)) == ["/?action=logout&mode=logout"]
    assert auth_link_skips([{"target": "GET /?mode=logout&action=logout", "reason": "x"}], site_map) == []


def test_single_flow_adds_the_skip_the_model_forgot(site_map, example_result):
    site_map = with_logout(site_map)
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    skips = _logout_skips(run.result.to_json()["skipped"])
    assert len(skips) == 1 and skips[0]["target"] == "/logout [a90, a91]"
    assert skips[0]["reason"].startswith(CODE_NOTE)
    assert run.errors == []


def test_single_flow_keeps_the_models_own_skip_and_adds_no_duplicate(site_map, example_result):
    site_map = with_logout(site_map)
    example_result["skipped"].append({"target": "/logout (a90)", "reason": "logout ends the session"})
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    assert _logout_skips(run.result.to_json()["skipped"]) == [
        {"target": "/logout (a90)", "reason": "logout ends the session"}]


def test_single_flow_without_auth_links_adds_nothing(site_map, example_result):
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    assert run.result.to_json()["skipped"] == example_result["skipped"]


def test_unit_flow_adds_the_skip_once(site_map, example_result):
    site_map = with_logout(site_map)
    answers = unit_answers(site_map, example_result)
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    skips = _logout_skips(run.result.to_json()["skipped"])
    assert len(skips) == 1 and skips[0]["target"] == "/logout [a90, a91]"
    assert run.errors == []


def test_unit_flow_keeps_the_models_own_skip(site_map, example_result):
    site_map = with_logout(site_map)
    answers = unit_answers(site_map, example_result)
    answers["u2"]["skipped"].append({"target": "GET /logout", "reason": "logout link"})
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    assert _logout_skips(run.result.to_json()["skipped"]) == [{"target": "GET /logout", "reason": "logout link"}]


def test_unit_flow_without_auth_links_adds_nothing(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    assert not any(s["reason"].startswith(CODE_NOTE) for s in run.result.to_json()["skipped"])


def test_a_code_skip_never_covers_a_unit(site_map, example_result):
    """A skip code wrote is not a decision: it must not stand for the skip a unit needs, even when
    its words happen to name the unit (here the admin login form f3, which the model skipped)."""
    model_skip = next(s for s in example_result["skipped"] if "f3" in s["target"])
    assert coverage_errors(example_result, site_map) == []
    example_result["skipped"].remove(model_skip)
    errors = coverage_errors(example_result, site_map)
    assert errors
    example_result["skipped"].append({"target": model_skip["target"], "reason": CODE_NOTE + model_skip["reason"]})
    assert coverage_errors(example_result, site_map) == errors
    assert validate_scan_result(example_result, site_map)
