"""The whole graph (plan, pick, explore, check, finish) with a scripted model and fakes."""
import json

from webmcp_forge_schema import validate_doc

from scripted_model import (FakeRecorder, ScriptedChatModel, call, fake_browser_tools, request,
                            run_async, say, step)
from webmcp_forge_explorer.graph import build_graph
from webmcp_forge_explorer.nodes import Deps
from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.state import new_state

SITE = "http://shop.test/"


def test_graph_has_the_five_nodes():
    deps = Deps(llm=ScriptedChatModel(responses=[]), browser_tools=[], recorder=FakeRecorder(),
                guard=None, clock=lambda: 0.0, limits={}, base_site_map=None,
                clear_site_data=lambda: None, out_dir=None)
    graph = build_graph(deps)
    assert {"plan", "pick", "explore", "check", "finish"} <= set(graph.get_graph().nodes)


def test_graph_runs_two_tasks_end_to_end(tmp_path):
    steps = [{**step("s1", "fill", sel="input#email"), "value": "scan+t1@example.com"},
             step("s2", "click", sel="button.go", request_ids=["r1"])]
    requests = [request("r1", "POST", "/api/order", "step:s2")]
    recorder = FakeRecorder(steps=steps, requests=requests,
                            recs=[FlowRecording(name="order", steps=steps, requests=requests)])
    plan_answer = json.dumps({"tasks": [{"goal": "order a ticket", "start_url": SITE + "show/5"},
                                        {"goal": "sign up", "start_url": SITE + "join"}]})
    model = ScriptedChatModel(responses=[
        say(plan_answer, tokens=50),
        # task t1: record a flow and design its tool
        call("start_flow", {"name": "order"}, tokens=10),
        call("end_flow", {"why": "orders a ticket", "outcome": "completed"}, tokens=10),
        call("propose_tool", {"name": "order_ticket", "type": "dom_simulation",
                              "consequential": True, "description": "Orders a ticket.",
                              "inputs": {"email": "s1"}, "fixed": ["s2"]}, tokens=10),
        say("t1 done", tokens=10),
        # task t2: gives up
        call("give_up", {"reason": "needs a real phone"}, tokens=10),
        say("bye", tokens=10),
    ])
    log = []
    deps = Deps(llm=model, browser_tools=fake_browser_tools(log=log), recorder=recorder, guard=None,
                clock=lambda: 1000.0, limits={"max_steps_per_task": 40, "max_tokens": 10_000},
                base_site_map=None, clear_site_data=lambda: None, out_dir=tmp_path)

    final = run_async(build_graph(deps).ainvoke(
        new_state("shop", SITE, {"email": "scan+t1@example.com"})))

    assert [(t["id"], t["status"]) for t in final["tasks"]] == [("t1", "done"), ("t2", "gave_up")]
    assert final["stop_reason"] == "all tasks done"
    assert final["budget"]["tokens"] == 110
    assert model.cursor == len(model.responses)
    assert [f["tool"]["name"] for f in final["flows"] if f.get("tool")] == ["order_ticket"]
    assert [t["task"] for t in final["transcripts"]] == ["plan", "t1", "t2"]

    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert doc["flows"][0]["tool"]["inputs"] == {"email": "s1"}
    assert doc["scan"]["explorer"]["stop_reason"] == "all tasks done"
    assert (tmp_path / "explorer-transcript.json").exists()
    assert [a["url"] for n, a in log if n == "navigate_page"] == [
        SITE, SITE + "show/5", SITE + "join"]
