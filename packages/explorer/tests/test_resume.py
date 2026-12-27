"""Resume after a crash: the run file, the refusal rule and resume_state (fakes only, no browser)."""
import json

import pytest

from scripted_model import (FakeRecorder, ScriptedChatModel, call, fake_browser_tools, request,
                            run_async, say, step)
import webmcp_forge_explorer.graph as graph_module
from webmcp_forge_explorer.graph import build_graph
from webmcp_forge_explorer.nodes import Deps
from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.runner import (ResumeMismatch, check_resume, make_checkpointer,
                                    resume_state, run_explorer, write_run_meta)
import webmcp_forge_explorer.nodes as nodes_module
from webmcp_forge_explorer.state import new_state
from webmcp_forge_schema import validate_doc

SITE = "http://shop.test/"
THREAD = "shop"


def start():
    return new_state("shop", SITE, {"email": "scan+t1@example.com"})


def make_deps(tmp_path, responses, sel, flow_name):
    """A deps whose recorder numbers from s1/r1 (a fresh recorder does, on every run)."""
    steps = [step("s1", "click", sel=sel, request_ids=["r1"])]
    requests = [request("r1", "POST", "/api/" + flow_name, "step:s1")]
    recorder = FakeRecorder(steps=steps, requests=requests,
                            recs=[FlowRecording(name=flow_name, steps=steps, requests=requests)])
    model = ScriptedChatModel(responses=responses, calls=[])
    deps = Deps(llm=model, browser_tools=fake_browser_tools(), recorder=recorder, guard=None,
                clock=lambda: 1000.0, limits={"max_steps_per_task": 40, "max_tokens": 10_000},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)
    return deps, model


def first_run_deps(tmp_path):
    plan = json.dumps({"tasks": [{"goal": "order", "start_url": SITE + "show/5"},
                                 {"goal": "sign up", "start_url": SITE + "join"},
                                 {"goal": "contact", "start_url": SITE + "contact"}]})
    return make_deps(tmp_path, [
        say(plan, tokens=5),
        call("start_flow", {"name": "order"}),
        call("end_flow", {"why": "orders", "outcome": "completed"}),
        say("t1 done", tokens=5), say("no visitor needs this flow as a tool"),   # the answer to DESIGN_REMINDER
    ], "button.order", "order")


def second_run_deps(tmp_path):
    return make_deps(tmp_path, [
        call("start_flow", {"name": "signup"}),
        call("end_flow", {"why": "joins", "outcome": "completed"}),
        say("t2 done", tokens=5), say("no visitor needs this flow as a tool"),   # the answer to DESIGN_REMINDER
        call("give_up", {"reason": "no"}), say("bye", tokens=5),
    ], "button.join", "signup")


def crash_in_task_2(tmp_path, monkeypatch, db):
    """Run one: task 1 finishes, task 2 blows up inside explore."""
    deps, _ = first_run_deps(tmp_path)
    real = graph_module.explore
    n = {"n": 0}

    async def flaky(state, d):
        n["n"] += 1
        if n["n"] == 2:
            raise RuntimeError("boom on task 2")
        return await real(state, d)
    monkeypatch.setattr(graph_module, "explore", flaky)

    async def go():
        async with make_checkpointer(db) as saver:
            with pytest.raises(RuntimeError, match="boom"):
                await run_explorer(deps, start(), checkpointer=saver, thread_id=THREAD)
    run_async(go())
    monkeypatch.setattr(graph_module, "explore", real)


def test_resume_refused_for_another_site_id(tmp_path):
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1")
    with pytest.raises(ResumeMismatch, match="site_id.*shop.*other"):
        check_resume(tmp_path, site_id="other", target_url=SITE, model="m1")


def test_resume_refused_for_another_url(tmp_path):
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1")
    with pytest.raises(ResumeMismatch, match="target_url.*shop.test.*elsewhere"):
        check_resume(tmp_path, site_id="shop", target_url="http://elsewhere.test/", model="m1")


def test_resume_refused_for_another_model(tmp_path):
    folder = tmp_path / "new" / "dir"
    write_run_meta(folder, site_id="shop", target_url=SITE, model="m1")
    check_resume(folder, site_id="shop", target_url=SITE, model="m1")   # same values: fine
    with pytest.raises(ResumeMismatch, match="model.*m1.*m2"):
        check_resume(folder, site_id="shop", target_url=SITE, model="m2")


def test_resume_needs_the_same_never_send_paths_and_rules(tmp_path):
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1",
                   never_send=("/contact", "/account"), rules=("r1",))
    # Same paths in another order or spelling, same rules: fine
    check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1",
                 never_send=("/Account/", "//contact"), rules=("r1",))
    with pytest.raises(ResumeMismatch, match="--never-send.*/account, /contact.*now: none"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1", rules=("r1",))
    with pytest.raises(ResumeMismatch, match="--rule"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1",
                     never_send=("/contact", "/account"), rules=("r2",))


def test_resume_needs_the_same_seed(tmp_path):
    seed = {"forms": [{"method": "post", "action": "/reserve", "risk": "irreversible"}]}
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1", seed=seed)
    check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1",
                 seed={"forms": [{"risk": "irreversible", "action": "/reserve", "method": "post"}]})
    with pytest.raises(ResumeMismatch, match="add the same --seed"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1")
    with pytest.raises(ResumeMismatch, match="not the seed of the saved run"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1", seed={"forms": []})
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1")
    with pytest.raises(ResumeMismatch, match="drop --seed"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1", seed=seed)


def test_the_same_encoded_never_send_path_resumes(tmp_path):
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1", never_send=("/%252fcontact",))
    check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1", never_send=("/%252fcontact",))


def test_a_run_saved_before_never_send_existed_resumes_without_it(tmp_path):
    write_run_meta(tmp_path, site_id="shop", target_url=SITE, model="m1")
    meta = tmp_path / "explorer-run.json"
    import json
    old = json.loads(meta.read_text(encoding="utf-8"))
    del old["never_send"], old["rules"]
    meta.write_text(json.dumps(old), encoding="utf-8")
    check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1")
    with pytest.raises(ResumeMismatch, match="--never-send"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1", never_send=("/contact",))


def test_running_task_goes_back_to_open(tmp_path, monkeypatch):
    db = tmp_path / "s.sqlite"
    crash_in_task_2(tmp_path, monkeypatch, db)
    deps, _ = second_run_deps(tmp_path)

    async def go():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            patched = await resume_state(graph, THREAD)
            snap = await graph.aget_state({"configurable": {"thread_id": THREAD}})
            return patched, snap
    patched, snap = run_async(go())
    status = {t["id"]: t["status"] for t in patched["tasks"]}
    assert status == {"t1": "done", "t2": "open", "t3": "open"}
    assert patched["current"] is None
    assert len(patched["segments"]) == 2
    assert patched["segments"][1] == {"pages": [], "steps": [], "requests": [], "flows": []}
    assert patched["segments"][0]["steps"]            # the first run's data stays
    assert snap.next == ("pick",)
    assert snap.values["tasks"] == patched["tasks"]


def test_resume_runs_only_the_open_tasks(tmp_path, monkeypatch):
    db = tmp_path / "s.sqlite"
    crash_in_task_2(tmp_path, monkeypatch, db)
    deps, model = second_run_deps(tmp_path)

    async def go():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            assert await resume_state(graph, THREAD) is not None
            return await run_explorer(deps, None, checkpointer=saver, thread_id=THREAD)
    final = run_async(go())
    assert [t["status"] for t in final["tasks"]] == ["done", "done", "gave_up"]
    assert model.cursor == len(model.responses)          # tasks 2 and 3 ran, nothing else
    first_chat = " ".join(str(m.content) for m in model.calls[0])
    assert "Task t2: sign up" in model.calls[0][1].content   # the re-run task's briefing
    assert "Task t1" not in first_chat and "Task t3" not in first_chat   # done task not run again
    assert final["stop_reason"] == "all tasks done"


def test_resume_without_saved_state_is_an_error(tmp_path):
    deps, _ = second_run_deps(tmp_path)

    async def go():
        async with make_checkpointer(tmp_path / "s.sqlite") as saver:
            return await resume_state(build_graph(deps, checkpointer=saver), "nobody")
    assert run_async(go()) is None
    with pytest.raises(ResumeMismatch, match="no saved run in"):
        check_resume(tmp_path, site_id="shop", target_url=SITE, model="m1")


def test_final_site_map_has_every_step_once(tmp_path, monkeypatch):
    db = tmp_path / "s.sqlite"
    crash_in_task_2(tmp_path, monkeypatch, db)
    deps, _ = second_run_deps(tmp_path)

    async def go():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            await resume_state(graph, THREAD)
            return await run_explorer(deps, None, checkpointer=saver, thread_id=THREAD)
    run_async(go())
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    step_ids = [s["id"] for s in doc["steps"]]
    assert len(step_ids) == len(set(step_ids)) == 2
    assert sorted(s["css_selector"] for s in doc["steps"]) == ["button.join", "button.order"]
    req_ids = [r["id"] for r in doc["requests"]]
    assert len(req_ids) == len(set(req_ids)) == 2
    by_name = {f["name"]: f for f in doc["flows"]}
    sel = {s["id"]: s["css_selector"] for s in doc["steps"]}
    assert [sel[i] for i in by_name["order"]["steps"]] == ["button.order"]
    assert [sel[i] for i in by_name["signup"]["steps"]] == ["button.join"]
    paths = {r["id"]: r["path_template"] for r in doc["requests"]}
    assert [paths[i] for i in by_name["signup"]["request_ids"]] == ["/api/signup"]


def crash_at_check(tmp_path, monkeypatch, db):
    """Run one: task 1 done; task 2 explores fully (a flow is recorded) and check blows up."""
    plan = json.dumps({"tasks": [{"goal": "order", "start_url": SITE + "show/5"},
                                 {"goal": "sign up", "start_url": SITE + "join"}]})
    deps, _ = make_deps(tmp_path, [
        say(plan, tokens=5),
        call("start_flow", {"name": "order"}),
        call("end_flow", {"why": "orders", "outcome": "completed"}), say("t1 done", tokens=5), say("no tool"),
        call("start_flow", {"name": "signup"}),
        call("end_flow", {"why": "joins", "outcome": "completed"}), say("t2 done", tokens=5), say("no tool"),
    ], "button.order", "order")
    deps.recorder.recs.append(FlowRecording(name="signup", steps=deps.recorder.steps(),
                                            requests=deps.recorder.requests()))
    n = {"n": 0}

    def flaky_check(state, d):
        n["n"] += 1
        if n["n"] == 2:
            raise RuntimeError("boom in check")
        return nodes_module.check(state, d)
    monkeypatch.setattr(graph_module, "check", flaky_check)

    async def go():
        async with make_checkpointer(db) as saver:
            with pytest.raises(RuntimeError, match="boom in check"):
                await run_explorer(deps, start(), checkpointer=saver, thread_id=THREAD)
    run_async(go())
    monkeypatch.setattr(graph_module, "check", nodes_module.check)


def test_crash_after_explore_before_check_runs_the_task_again(tmp_path, monkeypatch):
    db = tmp_path / "s.sqlite"
    crash_at_check(tmp_path, monkeypatch, db)
    deps, model = make_deps(tmp_path, [
        call("start_flow", {"name": "signup"}),
        call("end_flow", {"why": "joins", "outcome": "completed"}), say("t2 again", tokens=5), say("no tool"),
    ], "button.join", "signup")

    async def go():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            before = (await graph.aget_state({"configurable": {"thread_id": THREAD}})).values
            patched = await resume_state(graph, THREAD)
            final = await run_explorer(deps, None, checkpointer=saver, thread_id=THREAD)
            return before, patched, final
    before, patched, final = run_async(go())
    t2 = {t["id"]: t for t in before["tasks"]}["t2"]
    assert t2["status"] == "running" and t2["outcome"] == "done"   # explore did not finish it
    assert [f["name"] for f in before["flows"]] == ["order", "signup"]
    assert [f["name"] for f in patched["flows"]] == ["order"]     # the lost recording's flow is gone
    assert "outcome" not in patched["tasks"][1]
    assert [t["status"] for t in final["tasks"]] == ["done", "done"]
    assert model.cursor == len(model.responses)                   # task 2 ran again
    assert [f["name"] for f in final["flows"]] == ["order", "signup"]
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert sorted(s["css_selector"] for s in doc["steps"]) == ["button.join", "button.order"]
    assert sorted(f["name"] for f in doc["flows"]) == ["order", "signup"]


def finished_run(tmp_path, db, *, recorder_stop=None, max_tokens=10_000):
    """A run that ends after task 1 (card field stop, or the token budget)."""
    deps, _ = first_run_deps(tmp_path)
    deps.recorder.stop = recorder_stop
    deps.limits["max_tokens"] = max_tokens

    async def go():
        async with make_checkpointer(db) as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id=THREAD)
    return run_async(go())


def resume_with(tmp_path, db, deps):
    async def go():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            patched = await resume_state(graph, THREAD)
            final = await run_explorer(deps, None, checkpointer=saver, thread_id=THREAD)
            return patched, final
    return run_async(go())


def test_resume_of_a_card_field_stop_goes_straight_to_finish(tmp_path):
    db = tmp_path / "s.sqlite"
    done = finished_run(tmp_path, db, recorder_stop="card field on http://shop.test/pay")
    assert done["stop_reason"].startswith("card field")
    deps, model = second_run_deps(tmp_path)   # a fresh recorder that has seen nothing
    patched, final = resume_with(tmp_path, db, deps)
    assert patched["stop_reason"] == done["stop_reason"]
    assert final["stop_reason"] == done["stop_reason"]
    assert model.calls == []                                   # no task ran
    assert [t["status"] for t in final["tasks"]] == ["open", "open", "open"]


def test_resume_of_a_token_stop_continues_only_with_a_higher_limit(tmp_path):
    db = tmp_path / "s.sqlite"
    done = finished_run(tmp_path, db, max_tokens=10)
    assert done["stop_reason"] == "token budget spent"

    same, model_same = second_run_deps(tmp_path)
    same.limits["max_tokens"] = 10
    patched, final = resume_with(tmp_path, db, same)
    assert patched["stop_reason"] is None                      # a saved budget text does not stick
    assert final["stop_reason"] == "token budget spent"        # but the same limit stops again
    assert model_same.calls == []

    more, model_more = second_run_deps(tmp_path)
    more.limits["max_tokens"] = 10_000
    _, final = resume_with(tmp_path, db, more)
    assert final["stop_reason"] == "all tasks done"
    # Task 1 spent the 10 tokens in its first answer and was cut there (budgets are checked
    # after every step), so it is failed and not run again; the resume runs the other two.
    assert [t["status"] for t in final["tasks"]] == ["failed", "done", "gave_up"]
    assert "token budget spent during this task" in final["tasks"][0]["result"]
    assert final["budget"]["tokens"] > 10                      # the used tokens stayed counted


def test_time_budget_starts_again_after_a_resume(tmp_path, monkeypatch):
    db = tmp_path / "s.sqlite"
    crash_in_task_2(tmp_path, monkeypatch, db)                 # run one's clock was 1000.0
    deps, model = second_run_deps(tmp_path)
    deps.limits["max_minutes"] = 1
    deps.clock = lambda: 5000.0                                # an hour later
    patched, final = resume_with(tmp_path, db, deps)
    assert patched["budget"]["started_at"] is None
    assert final["budget"]["started_at"] == 5000.0             # set again by the first pick
    assert final["stop_reason"] == "all tasks done"            # not "time budget spent"
    assert model.cursor == len(model.responses)


def test_card_field_flow_stops_the_resume_after_a_crash_before_pick(tmp_path, monkeypatch):
    """check saved a flow stopped by a card field, then the run crashed before the next pick
    (which would have set stop_reason). The resume must still stop: no task may run again."""
    db = tmp_path / "s.sqlite"
    deps, _ = first_run_deps(tmp_path)
    card = "card field on http://shop.test/pay"
    deps.recorder.recs[0].stopped_by = card
    n = {"n": 0}

    def flaky_pick(state, d):
        n["n"] += 1
        if n["n"] == 2:
            raise RuntimeError("boom in pick")
        return nodes_module.pick(state, d)
    monkeypatch.setattr(graph_module, "pick", flaky_pick)

    async def go():
        async with make_checkpointer(db) as saver:
            with pytest.raises(RuntimeError, match="boom in pick"):
                await run_explorer(deps, start(), checkpointer=saver, thread_id=THREAD)
    run_async(go())
    monkeypatch.setattr(graph_module, "pick", nodes_module.pick)

    deps2, model = second_run_deps(tmp_path)   # a fresh recorder that has seen nothing
    patched, final = resume_with(tmp_path, db, deps2)
    assert patched["stop_reason"] == card
    assert final["stop_reason"] == card
    assert model.calls == []


def test_resume_after_a_crash_in_plan_is_nothing_saved(tmp_path, monkeypatch):
    """LangGraph saved the input (tasks: []) before plan crashed. Plan always adds a task, so no
    tasks means planning never finished: resume_state answers None (start again)."""
    db = tmp_path / "s.sqlite"
    deps, _ = first_run_deps(tmp_path)

    async def broken_plan(state, d):
        raise RuntimeError("boom in plan")
    monkeypatch.setattr(graph_module, "plan", broken_plan)

    async def go():
        async with make_checkpointer(db) as saver:
            with pytest.raises(RuntimeError, match="boom in plan"):
                await run_explorer(deps, start(), checkpointer=saver, thread_id=THREAD)
    run_async(go())
    monkeypatch.setattr(graph_module, "plan", nodes_module.plan)

    async def resume():
        async with make_checkpointer(db) as saver:
            graph = build_graph(deps, checkpointer=saver)
            saved = (await graph.aget_state({"configurable": {"thread_id": THREAD}})).values
            return saved, await resume_state(graph, THREAD)
    saved, patched = run_async(resume())
    assert saved and saved["tasks"] == []      # the input checkpoint is there
    assert patched is None
