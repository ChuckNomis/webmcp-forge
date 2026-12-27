"""Saving after every node: the SQLite checkpointer and run_explorer (fakes only, no browser)."""
import json
import warnings

import pytest

from scripted_model import (FakeRecorder, ScriptedChatModel, call, fake_browser_tools, request,
                            run_async, say, step)
import webmcp_forge_explorer.graph as graph_module
from webmcp_forge_explorer.graph import build_graph
from webmcp_forge_explorer.nodes import Deps
from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.runner import make_checkpointer, run_explorer
from webmcp_forge_explorer.state import new_state

SITE = "http://shop.test/"


def make_deps(tmp_path):
    steps = [step("s1", "click", sel="button.go", request_ids=["r1"])]
    requests = [request("r1", "POST", "/api/order", "step:s1")]
    recorder = FakeRecorder(steps=steps, requests=requests,
                            recs=[FlowRecording(name="order", steps=steps, requests=requests)])
    plan_answer = json.dumps({"tasks": [{"goal": "order", "start_url": SITE + "show/5"},
                                        {"goal": "sign up", "start_url": SITE + "join"}]})
    model = ScriptedChatModel(responses=[
        say(plan_answer, tokens=5),
        call("start_flow", {"name": "order"}), call("end_flow", {"why": "orders", "outcome": "completed"}),
        say("t1 done", tokens=5), say("no visitor needs this flow as a tool"),   # the answer to DESIGN_REMINDER
        call("give_up", {"reason": "no"}), say("bye", tokens=5),
    ])
    return Deps(llm=model, browser_tools=fake_browser_tools(), recorder=recorder, guard=None,
                clock=lambda: 1000.0, limits={"max_steps_per_task": 40, "max_tokens": 10_000},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)


def start():
    return new_state("shop", SITE, {"email": "scan+t1@example.com"})


def test_checkpointer_creates_parent_folder(tmp_path):
    path = tmp_path / "out" / "shop" / "explorer-state.sqlite"

    async def go():
        async with make_checkpointer(path):
            pass
    run_async(go())
    assert path.exists()


def test_completed_run_has_stop_reason_and_all_tasks_done(tmp_path):
    deps = make_deps(tmp_path)

    async def go():
        async with make_checkpointer(tmp_path / "s.sqlite") as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id="a")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        final = run_async(go())
    assert final["stop_reason"] == "all tasks done"
    assert [t["status"] for t in final["tasks"]] == ["done", "gave_up"]
    json.dumps(final)   # plain data


def test_state_saved_after_each_node(tmp_path, monkeypatch):
    deps = make_deps(tmp_path)
    real_explore = graph_module.explore
    calls = {"n": 0}

    async def flaky(state, d):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom on task 2")
        return await real_explore(state, d)
    monkeypatch.setattr(graph_module, "explore", flaky)
    db = tmp_path / "s.sqlite"

    async def crash():
        async with make_checkpointer(db) as saver:
            with pytest.raises(RuntimeError, match="boom"):
                await run_explorer(deps, start(), checkpointer=saver, thread_id="a")

    async def reopen():
        async with make_checkpointer(db) as saver:
            snap = await build_graph(deps, checkpointer=saver).aget_state(
                {"configurable": {"thread_id": "a"}})
            return snap
    run_async(crash())
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        snap = run_async(reopen())
    saved = snap.values
    assert snap.next   # stopped mid-run: a resume has something to continue
    by_id = {t["id"]: t for t in saved["tasks"]}
    assert by_id["t1"]["status"] == "done"
    assert by_id["t2"]["status"] == "running"
    assert len(saved["segments"]) == 1 and saved["segments"][0]["requests"]
    assert saved["flows"] and saved["flows"][0]["segment"] == 0


def test_different_thread_ids_do_not_mix(tmp_path):
    deps_a, deps_b = make_deps(tmp_path), make_deps(tmp_path)

    async def go():
        async with make_checkpointer(tmp_path / "s.sqlite") as saver:
            await run_explorer(deps_a, start(), checkpointer=saver, thread_id="a")
            snap = await build_graph(deps_b, checkpointer=saver).aget_state(
                {"configurable": {"thread_id": "b"}})
            empty_b = snap.values
            snap_a = await build_graph(deps_a, checkpointer=saver).aget_state(
                {"configurable": {"thread_id": "a"}})
            return empty_b, snap_a.values
    empty_b, a = run_async(go())
    assert not empty_b
    assert a["site_id"] == "shop"


def test_error_in_block_still_closes_the_file(tmp_path):
    db = tmp_path / "s.sqlite"

    async def go():
        try:
            async with make_checkpointer(db):
                raise RuntimeError("escapes the block")
        except RuntimeError:
            pass
        async with make_checkpointer(db):
            pass
    run_async(go())
    db.unlink()   # an unclosed connection would block this on Windows
    assert not db.exists()


def test_inner_agent_steps_are_not_saved_in_the_sqlite_file(tmp_path):
    # The ReAct agent inside `explore` must not borrow the graph's checkpointer: its steps hold
    # raw fill values, snapshots and network bodies.
    secret = "PLAINTEXT-HUNTER2-PASSWORD"
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "log in", "start_url": SITE}]})),
        call("fill", {"text": secret}), say("done"),
    ])
    deps = Deps(llm=model, browser_tools=fake_browser_tools(), recorder=FakeRecorder(),
                guard=None, clock=lambda: 1000.0, limits={"max_steps_per_task": 40},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)
    db = tmp_path / "s.sqlite"

    async def go():
        async with make_checkpointer(db) as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id="a")
    final = run_async(go())
    assert final["stop_reason"] == "all tasks done"
    import sqlite3
    conn = sqlite3.connect(db)
    try:
        namespaces = {row[0] for row in conn.execute("SELECT DISTINCT checkpoint_ns FROM checkpoints")}
        assert namespaces == {""}
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in conn.execute(f"SELECT * FROM {table}"):
                for cell in row:
                    raw = cell if isinstance(cell, bytes) else str(cell).encode()
                    assert secret.encode() not in raw, table
    finally:
        conn.close()


def test_model_written_text_does_not_keep_a_typed_secret(tmp_path):
    secret = "Hunter2!secret"
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "log in", "start_url": SITE},
                                  {"goal": "browse", "start_url": SITE + "b"}]})),
        call("fill", {"uid": "1", "value": secret}),
        call("note", {"text": f"password={secret} works"}),
        call("start_flow", {"name": f"login {secret}"}),
        call("end_flow", {"why": f"typed {secret}", "outcome": "completed"}),
        call("add_task", {"goal": f"try {secret} again", "start_url": SITE + "c"}),
        call("give_up", {"reason": f"{secret} was refused"}),
        say("bye"),
        say("t2 done"),
        say("t3 done"),
    ])
    deps = Deps(llm=model, browser_tools=fake_browser_tools(), recorder=FakeRecorder(),
                guard=None, clock=lambda: 1000.0, limits={"max_steps_per_task": 40},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)
    db = tmp_path / "s.sqlite"

    async def go():
        async with make_checkpointer(db) as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id="a")
    final = run_async(go())
    assert final["stop_reason"] == "all tasks done"
    assert secret not in json.dumps(final)
    assert final["notes"] == ["password=<redacted> works"]
    assert secret.encode() not in db.read_bytes()
    briefing_t2 = model.calls[-2][1].content   # the first message of task t2's chat
    assert "Notes" in briefing_t2 and secret not in briefing_t2
    for name in ("site-map.json", "explorer-transcript.json"):
        assert secret not in (tmp_path / name).read_text(encoding="utf-8")


def test_a_long_run_does_not_hit_the_graph_step_limit(tmp_path):
    tasks = [{"goal": f"task {n}", "start_url": SITE + f"p{n}"} for n in range(100)]
    model = ScriptedChatModel(responses=[say(json.dumps({"tasks": tasks}))]
                              + [say("done") for _ in tasks])
    deps = Deps(llm=model, browser_tools=[], recorder=FakeRecorder(), guard=None,
                clock=lambda: 1000.0, limits={"max_steps_per_task": 5}, base_site_map=None,
                clear_site_data=lambda: None, out_dir=tmp_path)

    async def go():
        async with make_checkpointer(tmp_path / "s.sqlite") as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id="a")
    final = run_async(go(), timeout=300)
    assert final["stop_reason"] == "all tasks done"
    assert sum(t["status"] == "done" for t in final["tasks"]) == 100


def test_a_flow_left_open_does_not_keep_a_typed_secret_in_its_name(tmp_path):
    secret = "Hunter2!x"
    model = ScriptedChatModel(responses=[
        say(json.dumps({"tasks": [{"goal": "log in", "start_url": SITE},
                                  {"goal": "browse", "start_url": SITE + "b"}]})),
        call("fill", {"uid": "1", "value": secret}),
        call("start_flow", {"name": f"login {secret}"}),
        call("give_up", {"reason": "stuck"}),        # the task ends without end_flow
        say("bye"),
        say("t2 done"),
    ])
    deps = Deps(llm=model, browser_tools=fake_browser_tools(), recorder=FakeRecorder(),
                guard=None, clock=lambda: 1000.0, limits={"max_steps_per_task": 40},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)
    db = tmp_path / "s.sqlite"

    async def go():
        async with make_checkpointer(db) as saver:
            return await run_explorer(deps, start(), checkpointer=saver, thread_id="a")
    final = run_async(go())
    assert final["flows"][0]["name"] == "login redacted"
    assert secret not in json.dumps(final)
    assert secret.encode() not in db.read_bytes()
    assert secret not in model.calls[-1][1].content          # task t2's briefing
    assert secret not in (tmp_path / "site-map.json").read_text(encoding="utf-8")
