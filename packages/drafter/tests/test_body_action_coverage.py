"""On one form path every body `action` is a unit of its own (WordPress /wp-admin/admin-ajax.php: a
public compare read and an answer with a secret), and the coverage check reads the action: an api_call
with body action=compare covers the compare, and a skip that names only the path skips neither."""

import copy

from webmcp_forge_drafter.validate import coverage_errors
from webmcp_forge_schema.units import body_action, build_units


def _ajax(site_map):
    site_map = copy.deepcopy(site_map)
    base = site_map["requests"][0]
    for rid, body in (("r50", "action=compare&ids=1"), ("r51", "action=branch_cords&id=2"), ("r52", "action=compare&ids=3")):
        site_map["requests"].append({**copy.deepcopy(base), "id": rid, "method": "POST", "query": {},
                                     "url": "http://localhost:3003/wp-admin/admin-ajax.php",
                                     "path_template": "/wp-admin/admin-ajax.php",
                                     "content_type": "application/x-www-form-urlencoded", "request_body_sample": body})
    units = [u for u in build_units(site_map) if "admin-ajax" in u.label]
    assert [(u.label, u.request_ids) for u in units] == [
        ("POST /wp-admin/admin-ajax.php (action=compare)", ["r50", "r52"]),
        ("POST /wp-admin/admin-ajax.php (action=branch_cords)", ["r51"])]
    return site_map, units


def _uncovered(site_map, units, tools=(), skipped=()):
    draft = {"manifest": {"tools": list(tools)}, "evidence": {}, "skipped": list(skipped)}
    errors = coverage_errors(draft, site_map, units)
    return [u.label for u in units if any(f"({u.id}, request)" in e for e in errors)]


def _tool(action):
    return {"name": "compare", "action": {"type": "api_call", "request": {
        "method": "POST", "path": "/wp-admin/admin-ajax.php", "body": {"action": action, "ids": "{{ids}}"}, "encoding": "form"}}}


def test_body_action_reads_one_action_of_a_form_body():
    form = {"content_type": "multipart/form-data; boundary=x", "request_body_sample": "action=shop_compare&ids=4455"}
    assert body_action(form) == "shop_compare"
    assert body_action({**form, "request_body_sample": "action=a&action=b"}) is None
    assert body_action({**form, "content_type": "application/json"}) is None
    assert body_action({**form, "request_body_sample": "ids=1"}) is None


def test_an_api_call_covers_only_the_action_it_sends(site_map):
    site_map, units = _ajax(site_map)
    assert _uncovered(site_map, units, [_tool("compare")]) == ["POST /wp-admin/admin-ajax.php (action=branch_cords)"]
    assert len(_uncovered(site_map, units, [_tool("{{action}}")])) == 2   # picked at call time: neither one


def test_a_skip_must_name_the_action_not_the_path(site_map):
    # chain-store site b24: "/wp-admin/admin-ajax.php (POST; requests r1-r5 ...)" skipped the compare with the secret answer
    site_map, units = _ajax(site_map)
    assert len(_uncovered(site_map, units, skipped=[{"target": "POST /wp-admin/admin-ajax.php", "reason": "secret"}])) == 2
    skip = {"target": "POST /wp-admin/admin-ajax.php (action=branch_cords)", "reason": "a secret in the answer"}
    assert _uncovered(site_map, units, skipped=[skip]) == ["POST /wp-admin/admin-ajax.php (action=compare)"]
    assert _uncovered(site_map, units, skipped=[{"target": "r51", "reason": "x"}]) == ["POST /wp-admin/admin-ajax.php (action=compare)"]


def test_body_action_refuses_a_cut_or_redacted_sample():
    # the scanner cuts a sample at 2000 characters: "pad=...&action=branch_cords" ends "action=branch_"
    form = {"content_type": "application/x-www-form-urlencoded"}
    assert body_action({**form, "request_body_sample": ("pad=" + "x" * 1981 + "&action=branch_cords")[:2000]}) is None
    assert body_action({**form, "request_body_sample": "action=REDACTED"}) is None
    assert body_action({**form, "request_body_sample": "ACTION=compare"}) is None   # PHP keys are case-sensitive
    assert body_action({"content_type": "application/not-a-form", "request_body_sample": "action=compare"}) is None


def test_a_skip_of_a_dotted_action_does_not_skip_its_shorter_sibling(site_map):
    site_map, units = _ajax(site_map)
    site_map["requests"][-2]["request_body_sample"] = "action=compare.secret&id=2"
    units = [u for u in build_units(site_map) if "admin-ajax" in u.label]
    skip = {"target": "POST /wp-admin/admin-ajax.php (action=compare.secret)", "reason": "a secret."}
    assert _uncovered(site_map, units, skipped=[skip]) == ["POST /wp-admin/admin-ajax.php (action=compare)"]
    assert _uncovered(site_map, units, skipped=[{"target": "the compare action.", "reason": "x"}]) == [
        "POST /wp-admin/admin-ajax.php (action=compare.secret)"]


def test_a_unit_id_in_a_path_names_no_unit(site_map):
    site_map, units = _ajax(site_map)
    uid = units[0].id
    assert _uncovered(site_map, units, skipped=[{"target": f"GET /profile/{uid} (tool account_lookup)", "reason": "x"}]) \
        == [u.label for u in units]
    assert _uncovered(site_map, units, skipped=[{"target": f"({uid}, request)", "reason": "x"}]) == [units[1].label]


def test_a_citing_api_call_covers_only_the_action_it_sends(site_map):
    site_map, units = _ajax(site_map)
    for action, left in (("compare", ["POST /wp-admin/admin-ajax.php (action=branch_cords)"]), ("{{action}}", [u.label for u in units])):
        draft = {"manifest": {"tools": [_tool(action)]}, "evidence": {"compare": {"request_ids": ["r50", "r51"]}}, "skipped": []}
        errors = coverage_errors(draft, site_map, units)
        assert [u.label for u in units if any(f"({u.id}, request)" in e for e in errors)] == left


def test_a_pinned_action_reads_only_its_own_recorded_requests(site_map):
    # the secret in branch_cords' answer must not refuse the public compare read
    from webmcp_forge_drafter.validate.api import recorded_requests
    site_map, _ = _ajax(site_map)
    req = _tool("compare")["action"]["request"]
    assert [r["id"] for r in recorded_requests(req, site_map)] == ["r50", "r52"]
    assert [r["id"] for r in recorded_requests({**req, "body": {"action": "{{action}}"}}, site_map)] == ["r50", "r51", "r52"]
    site_map["requests"][-1]["request_body_sample"] = "action=REDACTED"   # not known: it stays
    assert [r["id"] for r in recorded_requests(req, site_map)] == ["r50", "r52"]


def test_list_requests_gives_each_action_its_own_row(site_map):
    from webmcp_forge_drafter.site_index import SiteIndex
    site_map, _ = _ajax(site_map)
    rows = [r for r in SiteIndex(site_map).list_requests() if "admin-ajax" in r["path_template"]]
    assert [(r["id"], r.get("body_action")) for r in rows] == [("r50", "compare"), ("r51", "branch_cords")]
