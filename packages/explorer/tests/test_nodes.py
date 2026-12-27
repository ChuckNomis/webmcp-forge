"""The graph's nodes, one by one, with a scripted model, fake browser tools and a fake recorder."""
import json

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import StructuredTool
from webmcp_forge_schema import validate_doc

from scripted_model import (FakeRecorder, ScriptedChatModel, call, fake_browser_tools, request,
                            run_async, say, step)
from webmcp_forge_explorer.mcp import ALLOWED_TOOLS
from webmcp_forge_explorer.nodes import Deps, check, explore, finish, pick, plan, route
from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.state import add_task, new_state

OUR_TOOLS = {"start_flow", "end_flow", "read_text", "choose", "propose_tool", "same_as", "add_task", "give_up",
             "clear_site_data", "note"}
SITE = "http://shop.test/"


def _deps(tmp_path, responses=(), recorder=None, limits=None, browser_tools=None, log=None,
          base=None):
    return Deps(llm=ScriptedChatModel(responses=list(responses)),
                browser_tools=fake_browser_tools(log=log) if browser_tools is None else browser_tools,
                recorder=recorder or FakeRecorder(), guard=None, clock=lambda: 1000.0,
                limits=limits if limits is not None else {"max_steps_per_task": 40},
                base_site_map=base, clear_site_data=lambda: None, out_dir=tmp_path)


def _state(*goals):
    s = new_state("shop", SITE, {"full_name": "Sample Name", "email": "scan+t1@example.com"})
    for g in goals:
        add_task(s, g, SITE + g.replace(" ", "-"), "plan")
    return s


def _merge(state, update):
    return {**state, **update}


def _pick_and_explore(state, deps):
    state = _merge(state, pick(state, deps))
    return _merge(state, run_async(explore(state, deps)))


def _run_task(state, deps):
    """pick, explore and check: the task has its final status."""
    state = _pick_and_explore(state, deps)
    return _merge(state, check(state, deps))


# -- plan ------------------------------------------------------------------------------------

def test_plan_creates_tasks_from_the_scripted_answer(tmp_path):
    answer = ('Here is the plan:\n```json\n{"tasks": ['
              '{"goal": "order a ticket", "start_url": "http://shop.test/show/5"},'
              '{"goal": "read the blog", "start_url": "/blog"},'
              '{"goal": "pay elsewhere", "start_url": "http://evil.test/pay"}]}\n```')
    log = []
    deps = _deps(tmp_path, [say(answer, tokens=120)], log=log,
                 base={"pages": [{"url": "http://shop.test/a"}], "forms": [{}, {}]})
    out = run_async(plan(_state(), deps))
    assert [(t["goal"], t["start_url"], t["source"]) for t in out["tasks"]] == [
        ("order a ticket", "http://shop.test/show/5", "plan"),
        ("read the blog", "http://shop.test/blog", "plan")]   # the off-site task is dropped
    assert [name for name, _ in log if name != "list_pages"] == ["navigate_page", "take_snapshot"]
    assert deps.llm.bind_count == 0                           # no tools for the plan call
    sent = deps.llm.calls[0]
    assert isinstance(sent[0], SystemMessage) and isinstance(sent[1], HumanMessage)
    assert "Home page. Links: Shop, Contact." in sent[1].content
    assert "http://shop.test/a" in sent[1].content and "2 forms" in sent[1].content
    assert out["budget"]["tokens"] == 120 and out["budget"]["started_at"] == 1000.0
    assert out["segments"] == [{"pages": [], "steps": [], "requests": [], "flows": []}]


def test_plan_without_a_usable_answer_adds_one_default_task(tmp_path):
    deps = _deps(tmp_path, [say("I am not sure.")], browser_tools=[])
    out = run_async(plan(_state(), deps))
    assert [(t["goal"], t["start_url"]) for t in out["tasks"]] == [
        ("explore the site and find the main things a visitor can do", SITE)]


# -- pick ------------------------------------------------------------------------------------

def test_pick_goes_to_finish_when_no_task_is_open(tmp_path):
    state = _state()
    out = pick(state, _deps(tmp_path))
    assert out["current"] is None and out["stop_reason"] == "all tasks done"
    assert route(_merge(state, out)) == "finish"


def test_pick_takes_the_next_open_task(tmp_path):
    state = _state("order a ticket")
    out = pick(state, _deps(tmp_path))
    assert out["current"] == "t1" and out["tasks"][0]["status"] == "running"
    assert route(_merge(state, out)) == "explore"


def test_pick_stops_on_the_token_budget_and_saves_the_reason(tmp_path):
    state = _state("order a ticket")
    state["budget"] = {"tokens": 500, "started_at": 1000.0}
    out = pick(state, _deps(tmp_path, limits={"max_tokens": 400}))
    assert out["current"] is None and out["stop_reason"] == "token budget spent"
    assert route(_merge(state, out)) == "finish"


def test_pick_ends_the_run_on_a_card_field(tmp_path):
    rec = FakeRecorder(stop="card field on http://shop.test/pay")
    out = pick(_state("order a ticket"), _deps(tmp_path, recorder=rec))
    assert out["current"] is None and out["stop_reason"] == "card field on http://shop.test/pay"


def test_pick_goes_on_after_a_payment_stop(tmp_path):
    rec = FakeRecorder(stop="blocked pay.example")
    out = pick(_state("order a ticket"), _deps(tmp_path, recorder=rec))
    assert out["current"] == "t1"


# -- explore ---------------------------------------------------------------------------------

def test_explore_uses_a_fresh_chat_per_task(tmp_path):
    deps = _deps(tmp_path, [call("note", {"text": "the shop has a cart"}, tokens=10),
                            say("done with t1", tokens=5), say("done with t2", tokens=7)])
    state = _pick_and_explore(_state("order a ticket", "sign up"), deps)
    state = _merge(state, check(state, deps))
    state = _pick_and_explore(state, deps)

    first, second = deps.llm.calls[0], deps.llm.calls[2]
    assert "Task t1: order a ticket" in first[1].content
    assert "Task t2: sign up" in second[1].content
    assert len(second) == 2   # the system prompt and the briefing: nothing of task t1
    assert not any("done with t1" in str(m.content) for m in second)
    assert "the shop has a cart" in second[1].content   # the note carries over, in the briefing
    assert [t["status"] for t in state["tasks"]] == ["done", "running"]   # check not run yet
    assert state["tasks"][1]["outcome"] == "done"
    state = _merge(state, check(state, deps))
    assert [t["status"] for t in state["tasks"]] == ["done", "done"]
    assert "outcome" not in state["tasks"][1]
    assert state["budget"]["tokens"] == 22
    assert [t["task"] for t in state["transcripts"]] == ["t1", "t2"]
    assert all(set(m) == {"role", "content"} for t in state["transcripts"] for m in t["messages"])
    json.dumps(state["transcripts"])


def test_explore_offers_exactly_the_allowlist_plus_our_tools(tmp_path):
    async def evil(text: str = "") -> str:
        return "ran"
    extra = StructuredTool.from_function(coroutine=evil, name="evaluate_script", description="x")
    deps = _deps(tmp_path, [say("nothing to do")],
                 browser_tools=fake_browser_tools() + [extra])
    _pick_and_explore(_state("order a ticket"), deps)
    names = {t.name for t in deps.llm.bound_tools}
    assert names == set(ALLOWED_TOOLS) | OUR_TOOLS


def test_explore_opens_the_start_page_first(tmp_path):
    log = []
    deps = _deps(tmp_path, [say("ok")], log=log)
    _pick_and_explore(_state("order a ticket"), deps)
    log = [e for e in log if e[0] != "list_pages"]   # pageId lookups
    assert log[0] == ("navigate_page", {"type": "url", "url": SITE + "order-a-ticket"})


def _flow_deps(tmp_path, *answers, outcome="completed"):
    steps = [step("s1", "click", sel="button.go")]
    rec = FakeRecorder(steps=steps, recs=[FlowRecording(name="order", steps=steps, requests=[])])
    return _deps(tmp_path, [call("start_flow", {"name": "order"}), call("end_flow", {"why": "w", "outcome": outcome}),
                            *answers], recorder=rec)


def _propose(**over):
    return call("propose_tool", {"name": "order", "type": "dom_simulation", "consequential": False, "description": "d",
                                 "inputs": {}, "fixed": ["s1"], **over})


def test_an_agent_that_forgets_the_design_is_reminded_once(tmp_path):
    deps = _flow_deps(tmp_path, say("done"), _propose(), say("done"), outcome="stopped_at_payment")
    state = _run_task(_state("order a ticket"), deps)
    assert state["flows"][0]["tool"]["name"] == "order" and state["tasks"][0]["status"] == "done"
    assert "The flow 'order' has no tool design" in deps.llm.calls[3][-1].content


def test_a_good_flow_is_not_hidden_by_a_failed_second_try_or_a_give_up(tmp_path):
    steps = [step("s1", "click", sel="button.go")]
    again = [step("s2", "click", sel="button.go")]
    rec = FakeRecorder(steps=steps + again, recs=[FlowRecording(name="order", steps=steps, requests=[]),
                                                  FlowRecording(name="order", steps=again, requests=[])])
    end = lambda outcome: call("end_flow", {"why": "w", "outcome": outcome})
    deps = _deps(tmp_path, [call("start_flow", {"name": "order"}), end("stopped_at_payment"),
                            call("start_flow", {"name": "order"}), end("failed"), call("give_up", {"reason": "payment"}),
                            say("done"), _propose(), say("done")], recorder=rec)
    state = _run_task(_state("order a ticket"), deps)
    assert [bool(f["tool"]) for f in state["flows"]] == [True, False] and state["tasks"][0]["status"] == "gave_up"
    assert "s1 click button.go" in deps.llm.calls[6][-1].content


def test_a_reminder_that_a_budget_ends_leaves_its_reason_in_the_result(tmp_path):
    deps = _flow_deps(tmp_path, say("done"), say("no answer in time", tokens=1000), say("done"))
    deps.limits["max_tokens"] = 900
    task = _run_task(_state("order a ticket"), deps)["tasks"][0]
    assert task["status"] == "done" and task["result"].startswith("no tool design for 'order': token budget spent")


def test_a_flow_with_a_design_or_that_failed_gets_no_reminder(tmp_path):
    for answers, outcome in (((_propose(), say("done")), "completed"), ((say("done"),), "failed")):
        deps = _flow_deps(tmp_path, *answers, outcome=outcome)
        assert _run_task(_state("order a ticket"), deps)["tasks"][0]["status"] == "done"
        assert deps.llm.cursor == len(deps.llm.responses)


def test_a_click_that_is_no_choice_is_told_to_be_fixed(tmp_path):
    deps = _flow_deps(tmp_path, _propose(inputs={"show": "s1"}, fixed=[]), _propose(), say("done"))
    assert _run_task(_state("order a ticket"), deps)["flows"][0]["tool"]["fixed"] == ["s1"]
    assert "put s1 in fixed" in deps.llm.calls[3][-1].content


def test_step_limit_marks_the_task_failed(tmp_path):
    deps = _deps(tmp_path, [call("note", {"text": f"n{i}"}) for i in range(20)],
                 limits={"max_steps_per_task": 1})   # recursion_limit 1 * 2 + 5 = 7
    state = _run_task(_state("order a ticket"), deps)
    assert state["tasks"][0]["status"] == "failed"
    assert "step limit" in state["tasks"][0]["result"]
    assert deps.llm.cursor < 20
    assert state["transcripts"][0]["messages"]   # the chat up to the limit is kept



# -- budgets inside a task: the run stops after the call that spent it, not after the task ----
def test_the_token_budget_ends_the_task_after_the_call_that_spent_it(tmp_path):
    deps = _deps(tmp_path, [call("note", {"text": f"n{i}"}, tokens=60) for i in range(5)]
                 + [say("done")], limits={"max_steps_per_task": 40, "max_tokens": 100})
    state = _run_task(_state("order a ticket", "sign up"), deps)
    assert deps.llm.cursor == 2                          # 60, then 120 >= 100: no third call
    assert state["budget"]["tokens"] == 120
    assert state["tasks"][0]["status"] == "failed"
    assert "token budget spent" in state["tasks"][0]["result"]
    assert state["transcripts"][0]["messages"]
    after = pick(state, deps)
    assert after["current"] is None and after["stop_reason"] == "token budget spent"
    assert state["tasks"][1]["status"] == "open"         # never started: a resume can run it


def test_the_time_budget_ends_the_task_after_the_step_that_spent_it(tmp_path):
    now = [1000.0]

    def clock():   # every look at the clock is 25 s later
        now[0] += 25
        return now[0]
    deps = _deps(tmp_path, [call("note", {"text": f"n{i}"}) for i in range(10)] + [say("done")],
                 limits={"max_steps_per_task": 40, "max_minutes": 1})
    deps.clock = clock
    state = _run_task(_state("order a ticket"), deps)
    assert deps.llm.cursor < 10
    assert state["tasks"][0]["status"] == "failed"
    assert "time budget spent during this task" in state["tasks"][0]["result"]


def test_a_timeout_inside_a_tool_is_not_called_a_budget(tmp_path):
    async def times_out(**kwargs) -> str:
        raise TimeoutError("the page never showed it")
    tools = [t for t in fake_browser_tools() if t.name != "wait_for"]
    tools.append(StructuredTool.from_function(
        coroutine=times_out, name="wait_for", description="Wait.", infer_schema=False,
        args_schema={"type": "object", "properties": {"text": {}}}))
    deps = _deps(tmp_path, [call("wait_for", {"text": "Ready"}), say("done")], browser_tools=tools)
    state = _run_task(_state("order a ticket"), deps)
    assert "budget" not in str(state["tasks"][0].get("result"))


def test_give_up_marks_the_task_gave_up(tmp_path):
    deps = _deps(tmp_path, [call("give_up", {"reason": "needs a login"}), say("bye")])
    state = _pick_and_explore(_state("order a ticket"), deps)
    assert state["tasks"][0]["status"] == "running" and state["tasks"][0]["outcome"] == "gave_up"
    state = _merge(state, check(state, deps))
    assert state["tasks"][0]["status"] == "gave_up"
    assert state["tasks"][0]["result"] == "needs a login"


def test_an_agent_error_marks_the_task_failed(tmp_path):
    deps = _deps(tmp_path, [])   # the scripted model has no answer at all
    state = _run_task(_state("order a ticket", "sign up"), deps)
    assert [t["status"] for t in state["tasks"]] == ["failed", "open"]


def test_explore_keeps_a_flow_left_open_for_check(tmp_path):
    deps = _deps(tmp_path, [call("start_flow", {"name": "order"}), say("stopping here")])
    state = _pick_and_explore(_state("order a ticket"), deps)
    assert state["open_flow"] == "order"


# -- check -----------------------------------------------------------------------------------

def _writes_recorder():
    pages = [{"id": "p1", "url": "http://shop.test/"}, {"id": "p2", "url": "http://shop.test/news"}]
    steps = [step("s1", "click", page="p2", request_ids=["r1"]),
             step("s2", "click", page="p1", request_ids=["r2"])]
    requests = [request("r1", "POST", "/api/newsletter", "step:s1"),
                request("r2", "POST", "/api/order", "step:s2"),
                request("r3", "GET", "/api/price", "step:s2", role="read"),
                request("r4", "POST", "/api/track", "page_load:p1")]
    return FakeRecorder(pages=pages, steps=steps, requests=requests)


def _explained_state():
    state = _state("order a ticket")
    state["current"] = "t1"
    state["tasks"][0]["status"] = "done"
    state["flows"] = [{"id": "fl1", "name": "order", "why": "w", "task": "t1", "start_page": "p1",
                       "steps": ["s2"], "request_ids": ["r2", "r3"], "outcome": "completed",
                       "stopped_by": None, "tool": None, "footprint": [], "segment": 0}]
    return state


def test_check_adds_a_task_for_an_unexplained_write(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    out = check(_explained_state(), deps)
    new = [(t["goal"], t["start_url"], t["source"]) for t in out["tasks"][1:]]
    assert new == [("find out what sent POST /api/newsletter", "http://shop.test/news", "check"),
                   ("find out what sent POST /api/track", "http://shop.test/", "check")]
    seg = out["segments"][-1]
    assert seg["steps"] == deps.recorder.steps() and seg["requests"] == deps.recorder.requests()
    assert seg["pages"] == deps.recorder.pages()
    assert [f["id"] for f in seg["flows"]] == ["fl1"]


def test_check_does_not_repeat_the_same_task(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _merge(_explained_state(), check(_explained_state(), deps))
    for t in state["tasks"]:
        t["status"] = "done"
    again = check(state, deps)
    goals = [t["goal"] for t in again["tasks"]]
    assert goals.count("find out what sent POST /api/newsletter") == 1
    assert len(again["segments"]) == 1   # replaced, not appended


def test_check_adds_at_most_ten_tasks(tmp_path):
    requests = [request(f"r{i}", "POST", f"/api/thing{i}", "page_load:p1") for i in range(1, 15)]
    deps = _deps(tmp_path, recorder=FakeRecorder(requests=requests))
    out = check(_explained_state(), deps)
    assert sum(t["source"] == "check" for t in out["tasks"]) == 10


def test_check_closes_an_unfinished_flow(tmp_path):
    rec = FakeRecorder(recs=[FlowRecording(name="order", steps=[step("s1")], requests=[])],
                       steps=[step("s1")])
    deps = _deps(tmp_path, recorder=rec)
    state = _state("order a ticket")
    state.update(current="t1", open_flow="order")
    out = check(state, deps)
    assert out["open_flow"] is None
    flow = out["flows"][-1]
    assert flow["name"] == "order" and flow["outcome"] == "unfinished" and flow["task"] == "t1"
    assert flow["steps"] == ["s1"] and flow["segment"] == 0


# -- finish ----------------------------------------------------------------------------------

def test_finish_writes_a_valid_site_map(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _explained_state()
    state["flows"][0]["tool"] = {"name": "order", "type": "dom_simulation", "consequential": True,
                                 "description": "Orders.", "inputs": {}, "fixed": ["s2"],
                                 "available_on": ["/"], "differs_because": "other button"}
    state["flows"][0]["same_as"] = "x"
    state["transcripts"] = [{"task": "t1", "messages": [{"role": "user", "content": "hi"}]}]
    state["stop_reason"] = "token budget spent"
    finish(state, deps)

    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert [s["id"] for s in doc["steps"]] == ["s1", "s2"]
    assert doc["flows"][0]["request_ids"] == ["r2", "r3"]
    assert "footprint" not in doc["flows"][0]
    explorer = dict(doc["scan"]["explorer"])
    assert set(explorer.pop("code")) == {"commit", "dirty"}       # which checkout explored (#341)
    assert explorer == {"model": "ScriptedChatModel",
                        "limits": {"max_steps_per_task": 40}, "permission": None,
                        "stop_reason": "token budget spent"}
    transcript = json.loads((tmp_path / "explorer-transcript.json").read_text(encoding="utf-8"))
    assert transcript == state["transcripts"]
    assert "footprint" in state["flows"][0]   # the state itself is not changed


def test_finish_leaves_out_an_empty_tool(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _explained_state()   # its flow has "tool": None (no tool designed)
    finish(state, deps)
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert "tool" not in doc["flows"][0]


def test_plan_survives_any_answer_text(tmp_path):
    from webmcp_forge_explorer.nodes import _parse_plan
    assert _parse_plan("Use {curly braces") == []
    deps = _deps(tmp_path, [say("Use {curly braces")], browser_tools=[])
    out = run_async(plan(_state(), deps))
    assert [t["goal"] for t in out["tasks"]] == [
        "explore the site and find the main things a visitor can do"]


def test_saved_chats_hold_no_secrets(tmp_path):
    from langchain_core.messages import AIMessage
    card, cookie = "4111111111111111", "sid=topsecret42"

    async def get_network_request(reqid: int = 0) -> str:
        return f"Set-Cookie: {cookie}\n{{\"pan\": \"{card}\"}}"

    async def fill(uid: str, value: str) -> str:
        return "filled"

    tools = [t for t in fake_browser_tools() if t.name not in ("fill", "get_network_request")]
    tools += [StructuredTool.from_function(coroutine=get_network_request,
                                           name="get_network_request", description="x"),
              StructuredTool.from_function(coroutine=fill, name="fill", description="x")]
    deps = _deps(tmp_path, [
        AIMessage(content="", tool_calls=[
            {"name": "fill", "args": {"uid": "1", "value": "Pa55word!x"}, "id": "a"},
            {"name": "fill", "args": {"uid": "2", "value": "scan+t1@example.com"}, "id": "b"}]),
        call("get_network_request", {"reqid": 3}),
        say(f"I saw {card} and Cookie: {cookie}"),
    ], browser_tools=tools, recorder=_writes_recorder())
    state = _pick_and_explore(_state("sign up"), deps)
    finish(state, deps)
    saved = json.dumps(state["transcripts"])
    written = (tmp_path / "explorer-transcript.json").read_text(encoding="utf-8")
    for text in (saved, written):
        assert "Pa55word!x" not in text and card not in text and "topsecret42" not in text
        assert "scan+t1@example.com" in text


def test_tool_calls_of_one_message_run_one_at_a_time_in_order(tmp_path):
    import asyncio
    from langchain_core.messages import AIMessage
    events = []

    class Rec(FakeRecorder):
        def mark_flow_start(self, name):
            events.append("flow start")
            super().mark_flow_start(name)

    async def click(uid: str) -> str:
        events.append(f"enter {uid}")
        await asyncio.sleep(0.05)
        events.append(f"exit {uid}")
        return "clicked"

    tools = [t for t in fake_browser_tools() if t.name != "click"]
    tools.append(StructuredTool.from_function(coroutine=click, name="click", description="x"))
    deps = _deps(tmp_path, [
        AIMessage(content="", tool_calls=[
            {"name": "start_flow", "args": {"name": "order"}, "id": "a"},
            {"name": "click", "args": {"uid": "1"}, "id": "b"},
            {"name": "click", "args": {"uid": "2"}, "id": "c"}]),
        say("done"),
    ], browser_tools=tools, recorder=Rec())
    state = _run_task(_state("order a ticket"), deps)
    assert events == ["flow start", "enter 1", "exit 1", "enter 2", "exit 2"]
    assert state["tasks"][0]["status"] == "done"
    assert {t.name for t in deps.llm.bound_tools} >= {"click", "start_flow"}


def test_plan_skips_a_malformed_start_url(tmp_path):
    answer = json.dumps({"tasks": [{"goal": "bad", "start_url": "http://[bad"},
                                   {"goal": "good", "start_url": "http://shop.test/good"}]})
    deps = _deps(tmp_path, [say(answer)], browser_tools=[])
    out = run_async(plan(_state(), deps))
    assert [(t["goal"], t["start_url"]) for t in out["tasks"]] == [("good", "http://shop.test/good")]


def test_an_agent_error_result_is_redacted_and_capped(tmp_path):
    from langchain_core.messages import AIMessage

    async def fill(uid: str, value: str) -> str:
        raise RuntimeError(f"cannot type {value} at https://u:pw@shop.test/x card 4111111111111111 "
                           + "z" * 500)

    tools = [t for t in fake_browser_tools() if t.name != "fill"]
    tools.append(StructuredTool.from_function(coroutine=fill, name="fill", description="x"))
    deps = _deps(tmp_path, [AIMessage(content="", tool_calls=[
        {"name": "fill", "args": {"uid": "1", "value": "Pa55word!x"}, "id": "a"}])],
        browser_tools=tools)
    state = _run_task(_state("sign up"), deps)
    task = state["tasks"][0]
    assert task["status"] == "failed"
    result = task["result"]
    assert len(result) <= 300
    assert "Pa55word!x" not in result and "4111111111111111" not in result and "u:pw@" not in result
    assert "<redacted>" in result


def test_explore_gates_browser_tool_arguments(tmp_path):
    from langchain_core.messages import AIMessage
    log = []
    deps = _deps(tmp_path, [
        call("navigate_page", {"url": "file:///etc/passwd"}),
        call("navigate_page", {"url": "http://evil.test/"}),
        call("fill", {"uid": "1", "value": "4111 1111 1111 1111"}),
        call("add_task", {"goal": "pay", "start_url": "http://evil.test/pay"}),
        call("navigate_page", {"url": SITE + "ok"}),
        say("done"),
    ], log=log)
    state = _run_task(_state("browse"), deps)
    assert [a["url"] for n, a in log if n == "navigate_page"] == [SITE + "browse", SITE + "ok"]
    assert not [n for n, _ in log if n == "fill"]
    answers = [m.content for m in deps.llm.calls[-1] if m.type == "tool"]
    assert sum(a.startswith("Refused") for a in answers) == 4
    assert [t["goal"] for t in state["tasks"]] == ["browse"]


def test_after_a_card_field_the_agent_cannot_use_the_browser_any_more(tmp_path):
    log = []

    class CardAfterFirstClick(FakeRecorder):
        @property
        def card_field_seen(self):
            return any(n == "click" for n, _ in log)

        @card_field_seen.setter
        def card_field_seen(self, value):
            pass

    deps = _deps(tmp_path, [call("click", {"uid": "1"}), call("click", {"uid": "2"}),
                            call("fill", {"uid": "3", "value": "x"}), call("click", {"uid": "4"}),
                            call("give_up", {"reason": "card field"}), say("done")],
                 log=log, recorder=CardAfterFirstClick())
    state = _run_task(_state("pay"), deps)
    assert [n for n, _ in log if n not in ("navigate_page", "list_pages")] == ["click"]
    answers = [m.content for m in deps.llm.calls[-1] if m.type == "tool"]
    assert answers[1:4] == ["stopped: a card field was found, this run is ending"] * 3
    assert answers[4] == "Task given up."   # our own tools still work
    assert state["tasks"][0]["status"] == "gave_up"


def test_check_saves_a_card_stop_that_happened_outside_a_flow(tmp_path):
    # No flow holds it (the agent never called start_flow), so only the recorder knows. check
    # saves it in the state before the checkpoint, so a resume keeps it.
    rec = FakeRecorder()
    deps = _deps(tmp_path, [say("done")], recorder=rec)
    state = _pick_and_explore(_state("browse"), deps)
    rec.stop, rec.card_field_seen = "card field on http://shop.test/pay", True   # during the task
    out = check(state, deps)
    assert out["stop_reason"] == "card field on http://shop.test/pay"


def test_check_saves_a_card_stop_after_an_earlier_payment_stop(tmp_path):
    rec = FakeRecorder()
    deps = _deps(tmp_path, [say("done")], recorder=rec)
    state = _pick_and_explore(_state("browse"), deps)
    rec.stop, rec.card_field_seen = "blocked pay.test", True
    assert check(state, deps)["stop_reason"].startswith("card field")


def test_check_without_a_card_field_sets_no_stop(tmp_path):
    deps = _deps(tmp_path, [say("done")])
    state = _pick_and_explore(_state("browse"), deps)
    assert "stop_reason" not in check(state, deps)


def test_finish_drops_a_bad_flow_and_still_writes_the_site_map(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _explained_state()
    good = state["flows"][0]
    bad = {**good, "id": "fl2", "name": ""}             # flow.name needs minLength 1
    state["flows"] = [good, bad]
    out = finish(state, deps)
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert [f["name"] for f in doc["flows"]] == [good["name"]]
    assert "dropped 1 flow" in out["stop_reason"]


def test_a_flow_ended_by_code_without_a_name_gets_one(tmp_path):
    from webmcp_forge_explorer.tools import ToolContext, close_open_flow
    state = _explained_state()
    ctx = ToolContext(state=state, recorder=FakeRecorder(), clear_site_data=lambda: None,
                      task_id="t1", open_name="  ")
    close_open_flow(ctx)
    assert state["flows"][-1]["name"] == "flow"


def test_the_site_map_has_the_real_start_time(tmp_path):
    deps = _deps(tmp_path, [say("{}")], browser_tools=[])   # clock: 1000.0 s after 1970
    state = _merge(_state(), run_async(plan(_state(), deps)))
    assert state["started_at"] == "1970-01-01T00:16:40Z"
    finish(state, deps)
    scan = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))["scan"]
    assert scan["started_at"] == "1970-01-01T00:16:40Z" != scan["finished_at"]
    # a resumed run keeps the first start
    deps.llm.responses.append(say("{}"))
    assert "started_at" not in run_async(plan(state, deps))


def test_the_plan_snapshot_is_scrubbed_of_the_login_secrets():
    from types import SimpleNamespace

    from langchain_core.tools import StructuredTool

    from webmcp_forge_explorer.nodes import _snapshot

    async def snap(**kwargs):
        return "Welcome back, ada@silver.test"

    tool = StructuredTool.from_function(coroutine=snap, name="take_snapshot", description="s",
                                        args_schema={"type": "object", "properties": {}},
                                        infer_schema=False)
    rec = SimpleNamespace(scrub_login_text=lambda t: t.replace("ada@silver.test", "<typed>"))
    deps = SimpleNamespace(browser_tools=[tool], recorder=rec)
    assert run_async(_snapshot(deps)) == "Welcome back, <typed>"


def test_finish_writes_one_flow_per_same_as_copy_and_leaves_out_replaced_tries(tmp_path):
    # #245: a read tool, a try whose same_as was refused, then the accepted copy -> two flows, the copy
    # pointing at the tool's flow by id.
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _explained_state()
    base = state["flows"][0]
    state["flows"][0]["tool"] = {"name": "order", "type": "dom_simulation", "consequential": True,
                                 "description": "Orders.", "inputs": {}, "fixed": ["s2"], "available_on": ["/"]}
    state["flows"] += [{**base, "id": "fl2", "tool": None, "steps": ["s1"], "refused_same_as": "order",
                        "replaced_by": "fl3"},
                       {**base, "id": "fl3", "tool": None, "steps": ["s1"], "same_as": "order"},
                       {**base, "id": "fl4", "tool": None, "steps": ["s1"], "same_as": "gone"}]
    finish(state, deps)

    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert [f["id"] for f in doc["flows"]] == ["fl1", "fl2", "fl3"]
    assert doc["flows"][1]["same_as"] == "fl1"
    assert "same_as" not in doc["flows"][2]   # its tool is not in the site map
    assert not any("replaced_by" in f or "refused_same_as" in f for f in doc["flows"])


def test_finish_drops_a_saved_tool_with_no_name_instead_of_failing(tmp_path):
    deps = _deps(tmp_path, recorder=_writes_recorder())
    state = _explained_state()
    state["flows"][0]["tool"] = {"type": "dom_simulation"}   # an old or broken state
    out = finish(state, deps)
    assert "dropped 1 flow(s)" in out["stop_reason"]
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []


# -- #333: no repeated tries, the plan's main jobs, tasks that never ran ----------------------

def test_plan_shows_the_owners_main_jobs_to_the_model(tmp_path):
    deps = _deps(tmp_path, [say('{"tasks": []}')])
    deps.permission = {"main_jobs": ["pay tax", "find pickup days"]}
    run_async(plan(_state(), deps))
    text = deps.llm.calls[0][1].content
    assert "main jobs" in text and "- find pickup days" in text
    assert "usual jobs" not in text


def test_plan_without_main_jobs_shows_the_checklist_of_the_owners_site_kinds(tmp_path):
    # #428: the default job checklist; every kind's jobs when the owner names no site_kinds.
    deps = _deps(tmp_path, [say('{"tasks": []}'), say('{"tasks": []}')])
    deps.permission = {"site_kinds": ["booking"]}
    run_async(plan(_state(), deps))
    text = deps.llm.calls[0][1].content
    assert "named no main jobs" in text and "- read the free times" in text and "- search the site" in text
    assert "- read the cart" not in text
    deps.permission = None
    run_async(plan(_state(), deps))
    assert "- read the cart" in deps.llm.calls[1][1].content


def test_a_rule_against_buying_keeps_the_purchase_task_up_to_payment(tmp_path):
    """#609: ticketshop's rule "never buy a ticket" made the plan drop the ticket order; it stops before payment."""
    deps = _deps(tmp_path, [say('{"tasks": []}')])
    deps.rules = ["Never buy a ticket, never place an order and never enter payment details."]
    run_async(plan(_state(), deps))
    system, text = deps.llm.calls[0][0].content, deps.llm.calls[0][1].content
    assert "does not break a rule against buying, unless the rule forbids starting an order" in text
    assert "only fills a form and stops before Send does not break a rule against sending it" in text
    assert "a rule that forbids starting an order or opening the checkout does" in system
    assert "never a step that creates an order or a booking, logs in or pays" in system
    assert "not sold out" in system
    assert "- choose what to book or buy and how many, and go on up to the payment page" in text


def test_a_task_stops_after_three_refused_same_as_tries_and_keeps_only_the_last(tmp_path):
    state = _state("read an event")
    base = {"task": "t1", "name": "Read event details", "tool": None, "refused_same_as": "read_event"}
    state["flows"] = [{**base, "id": f"fl{i}"} for i in (1, 2, 3)]
    deps = _deps(tmp_path, [call("note", {"text": "a"}), call("note", {"text": "b"})])
    state = _run_task(state, deps)
    assert state["tasks"][0]["status"] == "failed" and "refused 3 times" in state["tasks"][0]["result"]
    assert deps.llm.cursor == 0   # stopped before any model call
    assert [f.get("replaced_by") for f in state["flows"]] == ["fl3", "fl3", None]


def test_finish_writes_the_tasks_that_never_ran_into_not_explored(tmp_path):
    state = _state("read an event", "open a place")
    state["tasks"][0]["status"] = "done"
    state["stop_reason"] = "token budget spent"
    finish(state, _deps(tmp_path))
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert doc["not_explored"] == [{"target": SITE + "open-a-place", "reason": "task_not_run",
                                    "detail": "open a place (token budget spent)"}]


def test_serialized_tools_refuse_the_rest_of_a_batch_once_blocked():
    from webmcp_forge_explorer.nodes import serialize_tools
    ran = []

    async def go(**kw):
        ran.append(1)
        return "ran"

    tool = StructuredTool.from_function(coroutine=go, name="t", description="d",
                                        args_schema={"type": "object", "properties": {}},
                                        infer_schema=False)
    blocked = []
    (wrapped,) = serialize_tools([tool], lambda: "Refused: over" if blocked else None)
    assert run_async(wrapped.ainvoke({})) == "ran"
    blocked.append(1)
    assert run_async(wrapped.ainvoke({})) == "Refused: over" and ran == [1]


# -- #249: read scope plans no write tasks ----------------------------------------------------

READ_SCOPE_ANSWER = ('{"tasks": [{"goal": "search the catalog", "start_url": "/search"}],'
                     ' "skipped": [{"goal": "add a lamp to the cart", "start_url": "/p/lamp"},'
                     ' {"goal": "pay elsewhere", "start_url": "http://evil.test/pay"}]}')


def test_with_read_scope_the_plan_skips_write_tasks(tmp_path):
    deps = _deps(tmp_path, [say(READ_SCOPE_ANSWER)], limits={"max_steps_per_task": 40, "max_writes": 0})
    out = run_async(plan(_state(), deps))
    assert "read scope" in deps.llm.calls[0][1].content
    assert [(t["goal"], t["status"], t["result"]) for t in out["tasks"]] == [
        ("search the catalog", "open", None),
        ("add a lamp to the cart", "skipped", "needs write scope")]   # the off-site one is dropped
    finish({**_state(), **out}, deps)
    doc = json.loads((tmp_path / "site-map.json").read_text(encoding="utf-8"))
    assert validate_doc("site-map", doc) == []
    assert {"target": SITE + "p/lamp", "reason": "scope",
            "detail": "needs write scope: add a lamp to the cart"} in doc["not_explored"]
    assert [e["reason"] for e in doc["not_explored"]] == ["task_not_run", "scope"]


def test_with_write_scope_the_plan_ignores_a_skipped_list(tmp_path):
    deps = _deps(tmp_path, [say(READ_SCOPE_ANSWER)], limits={"max_steps_per_task": 40, "max_writes": 30})
    out = run_async(plan(_state(), deps))
    assert "read scope" not in deps.llm.calls[0][1].content
    assert [t["goal"] for t in out["tasks"]] == ["search the catalog"]


def test_pick_never_takes_a_skipped_task(tmp_path):
    state = _state("add a lamp to the cart")
    state["tasks"][0]["status"] = "skipped"
    assert pick(state, _deps(tmp_path)).get("current") is None


def test_with_read_scope_each_briefing_has_the_read_scope_rule(tmp_path):
    deps = _deps(tmp_path, [say("done")], limits={"max_steps_per_task": 40, "max_writes": 0})
    _pick_and_explore(_state("search the catalog"), deps)
    assert "read scope" in deps.llm.calls[0][1].content
