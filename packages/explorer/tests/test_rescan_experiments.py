"""#375: `webmcp-forge-explore --rescan`: the agent's experiments are the only tasks, and each is logged."""
import dataclasses
import json

from webmcp_forge_schema import validate_doc

from scripted_model import call, run_async, say
from webmcp_forge_explorer.nodes import _task_url, check, finish, pick, plan
from test_nodes import _deps, _merge, _pick_and_explore, _state, _writes_recorder

SHA = "a" * 64
EXPERIMENTS = (
    {"id": "r2", "goal": "Apply the date filter and read the events left.", "url": "http://shop.test/events?date=2026-11-20",
     "list_sha256": SHA},
    {"id": "r5", "goal": "Search the phonebook for a name.", "url": "http://shop.test/phonebook", "list_sha256": SHA},
)


def _rescan_deps(tmp_path, responses=(), **kw):
    return dataclasses.replace(_deps(tmp_path, responses, **kw), experiments=EXPERIMENTS)


def test_the_experiments_are_the_tasks_with_no_plan_call(tmp_path):
    log = []
    deps = _rescan_deps(tmp_path, log=log)
    out = run_async(plan(_state(), deps))
    assert [(t["id"], t["goal"], t["source"], t["rescan_id"]) for t in out["tasks"]] == [
        ("t1", EXPERIMENTS[0]["goal"], "rescan", "r2"), ("t2", EXPERIMENTS[1]["goal"], "rescan", "r5")]
    assert deps.llm.calls == [] and log == []   # no model call, no home page
    assert out["started_at"] == "1970-01-01T00:16:40Z"
    # the state keeps the redacted URL; the task opens the exact one
    assert out["tasks"][0]["start_url"] == "http://shop.test/events?date=REDACTED"
    assert _task_url(_merge(_state(), out), out["tasks"][0], deps) == EXPERIMENTS[0]["url"]


def test_an_experiment_adds_no_task_and_check_adds_none(tmp_path):
    deps = _rescan_deps(tmp_path, [call("add_task", {"goal": "read the blog", "start_url": "http://shop.test/blog"}),
                                   say("done")], recorder=_writes_recorder())
    state = _merge(_state(), run_async(plan(_state(), deps)))
    state = _pick_and_explore(state, deps)
    assert any("Refused: this run does only the experiments it was given" in str(m.content)
               for m in deps.llm.calls[1])
    state = _merge(state, check(state, deps))   # the recorder holds 2 unexplained writes
    assert [t["goal"] for t in state["tasks"]] == [e["goal"] for e in EXPERIMENTS]


def test_finish_logs_each_experiment_in_rescans(tmp_path):
    deps = _rescan_deps(tmp_path, [say("done", tokens=5)], limits={"max_steps_per_task": 15, "max_tokens": 100})
    state = _merge(_state(), run_async(plan(_state(), deps)))
    state = _pick_and_explore(state, deps)
    state = _merge(state, check(state, deps))
    state["budget"]["tokens"] = 500
    state = _merge(state, pick(state, deps))   # the token budget is spent: r5 never runs
    finish(state, deps)
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert [(r["rescan_id"], r["kind"], r["target"], r["status"], r["detail"], r["list_sha256"]) for r in doc["rescans"]] == [
        ("r2", "explore", "/events", "done", "0 flow(s)", SHA),
        ("r5", "explore", "/phonebook", "skipped", "open: token budget spent", SHA)]


def test_a_normal_run_writes_no_rescans(tmp_path):
    deps = _deps(tmp_path)
    finish(_state(), deps)
    assert "rescans" not in json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))


def test_two_experiments_with_the_same_goal_and_redacted_url_stay_two(tmp_path):
    """Codex: /events?day=one and /events?day=two are the same redacted URL; each request still runs."""
    same = tuple({**e, "goal": "Read the events.", "url": f"http://shop.test/events?day={d}", "id": f"r{i}"}
                 for i, (e, d) in enumerate(zip(EXPERIMENTS, ("one", "two")), 1))
    deps = dataclasses.replace(_deps(tmp_path), experiments=same, target_url="http://shop.test/events?day=operator")
    state = _state()
    state["target_url"] = "http://shop.test/events?day=REDACTED"   # the command-line URL collides too
    out = run_async(plan(state, deps))
    assert [(t["id"], t["rescan_id"]) for t in out["tasks"]] == [("t1", "r1"), ("t2", "r2")]
    assert [_task_url(state, t, deps) for t in out["tasks"]] == [e["url"] for e in same]


def test_the_log_keeps_a_token_out(tmp_path):
    """Codex rounds 1 and 2: the log has the redacted path (no token in the output); the review page
    joins by id, kind and list (publish/tests/test_review.py)."""
    token = "/events/a8Fk2LmQ9xZ7pW3nB6vR1tY"
    exp = ({**EXPERIMENTS[0], "url": "http://shop.test" + token},)
    deps = dataclasses.replace(_deps(tmp_path), experiments=exp)
    state = _merge(_state(), run_async(plan(_state(), deps)))
    finish(state, deps)
    text = (tmp_path / "site-map.json").read_text(encoding="utf-8")
    assert "a8Fk2LmQ9xZ7pW3nB6vR1tY" not in text
    assert [(r["rescan_id"], r["list_sha256"]) for r in json.loads(text)["rescans"]] == [("r2", SHA)]
