"""Code puts every write task a read-scope explorer run left out in `skipped` (scope_skips.py, #249).

The explorer writes each one to not_explored as reason scope, detail "needs write scope: <goal>".
No unit asks for it, so code adds the skip after the model's answer, in both flows.
"""

import copy

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.scope_skips import scope_task_skips
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import CODE_NOTE, _api_version_errors
from test_unit_flow import script, unit_answers

CART = "http://localhost:3003/p/drill"


def with_scope_tasks(site_map):
    site_map = copy.deepcopy(site_map)
    site_map["not_explored"] += [
        {"target": CART, "reason": "scope", "detail": "needs write scope: add a drill to the cart"},
        {"target": CART, "reason": "scope", "detail": "needs write scope: add a drill to the cart"},
        {"target": "http://localhost:3003/rooms", "reason": "scope", "detail": "rescan r1: a write request"},
    ]
    return site_map


def _scope_skips(skipped):
    return [s for s in skipped if "needs write scope" in s["reason"]]


def test_one_code_skip_per_left_out_write_task(site_map):
    added = scope_task_skips([], with_scope_tasks(site_map))
    assert added == [{"target": CART, "reason": added[0]["reason"]}]   # the rescan scope entry is not one
    assert added[0]["reason"].startswith(CODE_NOTE) and "add a drill to the cart" in added[0]["reason"]
    assert scope_task_skips(added, with_scope_tasks(site_map)) == []   # a second run adds nothing


def _scope(target, goal):
    return {"target": target, "reason": "scope", "detail": f"needs write scope: {goal}"}


def test_every_distinct_task_gets_its_own_skip(site_map):
    site_map = copy.deepcopy(site_map)
    home = "http://localhost:3003/"
    site_map["not_explored"] += [_scope(CART + "-kit", "add a kit"), _scope(CART, "add a drill"),
                                 _scope(home, "join the newsletter"), _scope(home, "send a message")]
    assert [s["target"] for s in scope_task_skips([], site_map)] == [CART + "-kit", CART, home, home]


def test_a_code_skip_never_contradicts_a_read_tool_on_the_same_path():
    tool = {"name": "search_rooms", "action": {"type": "api_call",
                                               "request": {"method": "GET", "path": "/api/v1/room"}}}
    result = {"manifest": {"tools": [tool]},
              "skipped": [{"target": "http://localhost:3003/api/v1/room",
                           "reason": CODE_NOTE + "needs write scope: create a room"}]}
    assert _api_version_errors(result) == []
    result["skipped"][0]["reason"] = "the model decided this"   # a decision still counts
    assert len(_api_version_errors(result)) == 1


def test_single_flow_adds_the_skip(site_map, example_result):
    run = run_agent(with_scope_tasks(site_map), ScriptedChatModel(responses=[final(example_result)]),
                    model_name="m")
    assert [s["target"] for s in _scope_skips(run.result.to_json()["skipped"])] == [CART]
    assert run.errors == []


def test_unit_flow_adds_the_skip_once(site_map, example_result):
    site_map = with_scope_tasks(site_map)
    answers = unit_answers(site_map, example_result)
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    assert [s["target"] for s in _scope_skips(run.result.to_json()["skipped"])] == [CART]
    assert run.errors == []
