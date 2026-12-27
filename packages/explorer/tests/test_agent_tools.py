import pytest

from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.state import add_task, new_state
from webmcp_forge_explorer.tools import ToolContext, close_open_flow, make_tools


def _step(sid, kind, sel="form input", label="", value="x", page="p1"):
    return {"id": sid, "kind": kind, "css_selector": sel, "label": label, "value": value,
            "request_ids": [], "navigated_to": None, "page_id": page}


def _write(rid="r1", path="/api/order"):
    return {"id": rid, "method": "POST", "path_template": path, "role": "write",
            "content_type": "application/json",
            "inferred_schema": {"request": {"type": "object", "properties": {"email": {}}},
                                "response": None}}


def _rec(name="order", path="/api/order", stopped_by=None):
    steps = [_step("s1", "fill", "input#email"), _step("s2", "click", "button.go", label="Order")]
    steps[1]["request_ids"] = ["r1"]
    return FlowRecording(name=name, steps=steps, requests=[_write(path=path)], stopped_by=stopped_by)


class FakeRecorder:
    def __init__(self, recs=None, stop=None):
        self.recs = list(recs or [_rec()])
        self.stop = stop
        self.started = []

    def mark_flow_start(self, name):
        self.started.append(name)

    def mark_flow_end(self):
        return self.recs.pop(0)

    def stop_reason(self):
        return self.stop

    def pages(self):
        return [{"id": "p1", "url": "http://shop.test/products/12"}]


def _ctx(recs=None, stop=None):
    state = new_state("shop", "http://shop.test", {})
    tid = add_task(state, "order", "http://shop.test/", "seed")
    cleared = []
    ctx = ToolContext(state=state, recorder=FakeRecorder(recs, stop),
                      clear_site_data=lambda: cleared.append(1), task_id=tid)
    ctx.cleared = cleared
    tools = {t.name: t for t in make_tools(ctx)}
    return ctx, tools


def _design(**kw):
    d = {"name": "order_item", "type": "api_call", "consequential": True,
         "description": "Order an item.", "inputs": {"email": "s1"}, "fixed": ["s2"]}
    d.update(kw)
    return d


def _flow(tools, name="order", outcome="completed"):
    tools["start_flow"].invoke({"name": name})
    return tools["end_flow"].invoke({"why": "w", "outcome": outcome})


def test_tool_names_are_exactly_the_ten():
    _, tools = _ctx()
    assert set(tools) == {"start_flow", "end_flow", "read_text", "choose", "propose_tool", "same_as", "add_task",
                          "give_up", "clear_site_data", "note"}


def test_start_flow_twice_refused():
    ctx, tools = _ctx()
    tools["start_flow"].invoke({"name": "a"})
    out = tools["start_flow"].invoke({"name": "b"})
    assert "already" in out
    assert ctx.recorder.started == ["a"]


def test_end_flow_without_start_refused():
    ctx, tools = _ctx()
    out = tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert "no flow" in out.lower()
    assert ctx.state["flows"] == []


def test_end_flow_answers_with_the_summary():
    ctx, tools = _ctx()
    out = _flow(tools)
    assert out == _rec().summary_text()
    f = ctx.state["flows"][0]
    assert (f["id"], f["task"], f["start_page"], f["steps"], f["request_ids"]) == \
        ("fl1", "t1", "p1", ["s1", "s2"], ["r1"])
    assert f["outcome"] == "completed" and f["tool"] is None


def test_end_flow_bad_outcome_keeps_flow_open():
    ctx, tools = _ctx()
    tools["start_flow"].invoke({"name": "a"})
    out = tools["end_flow"].invoke({"why": "w", "outcome": "great"})
    assert "outcome" in out and ctx.state["flows"] == []
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert len(ctx.state["flows"]) == 1


def test_end_flow_payment_stop_overrides_the_model_outcome():
    ctx, tools = _ctx(recs=[_rec(stopped_by="blocked pay.example")], stop="blocked pay.example")
    _flow(tools, outcome="completed")
    f = ctx.state["flows"][0]
    assert f["outcome"] == "stopped_at_payment" and f["stopped_by"] == "blocked pay.example"


def test_end_flow_card_field_stop_is_failed():
    ctx, tools = _ctx(recs=[_rec(stopped_by="card field on http://x/")])
    _flow(tools, outcome="completed")
    assert ctx.state["flows"][0]["outcome"] == "failed"


def test_stop_in_one_flow_does_not_taint_the_next():
    # recorder.stop_reason() stays set for the whole run; only the flow's own stopped_by counts.
    ctx, tools = _ctx(recs=[_rec(stopped_by="blocked pay.example"), _rec()], stop="blocked pay.example")
    _flow(tools, outcome="completed")
    _flow(tools, name="b", outcome="completed")
    f = ctx.state["flows"]
    assert f[0]["outcome"] == "stopped_at_payment"
    assert f[1]["outcome"] == "completed" and f[1]["stopped_by"] is None


def test_stop_override_on_flow_closed_by_code():
    ctx, tools = _ctx(recs=[_rec(stopped_by="blocked pay.example")])
    tools["start_flow"].invoke({"name": "a"})
    close_open_flow(ctx)
    f = ctx.state["flows"][0]
    assert f["outcome"] == "stopped_at_payment" and f["stopped_by"] == "blocked pay.example"


def test_propose_tool_on_flow_without_steps_refused():
    ctx, tools = _ctx(recs=[FlowRecording(name="empty")])
    _flow(tools)
    assert "no steps" in tools["propose_tool"].invoke(_design())
    assert ctx.state["flows"][0]["tool"] is None


def test_differs_because_overrides_a_duplicate():
    ctx, tools = _ctx(recs=[_rec(), _rec(), _rec()])
    _flow(tools)
    tools["propose_tool"].invoke(_design())
    _flow(tools, name="again")
    out = tools["propose_tool"].invoke(_design(name="order_again"))
    assert "differs_because" in out
    out = tools["propose_tool"].invoke(_design(name="order_again", differs_because="  "))
    assert "order_item" in out and ctx.state["flows"][1]["tool"] is None
    out = tools["propose_tool"].invoke(_design(name="order_again", differs_because="gift orders"))
    assert out == "accepted"
    assert ctx.state["flows"][1]["tool"]["differs_because"] == "gift orders"


def test_differs_because_still_runs_the_other_checks():
    _, tools = _ctx()
    _flow(tools)
    out = tools["propose_tool"].invoke(_design(name="Bad", differs_because="x"))
    assert "snake_case" in out


def test_same_as_refused_when_flow_has_its_own_tool():
    ctx, tools = _ctx(recs=[_rec(), _rec()])
    _flow(tools)
    tools["propose_tool"].invoke(_design())
    _flow(tools, name="b")
    tools["propose_tool"].invoke(_design(name="other_tool", differs_because="why"))
    out = tools["same_as"].invoke({"name": "order_item"})
    assert "already has" in out
    assert ctx.state["flows"][1]["tool"]["available_on"] == ["/products/{id}"]


def test_reproposing_replaces_the_tool_on_the_same_flow():
    ctx, tools = _ctx()
    _flow(tools)
    tools["propose_tool"].invoke(_design())
    assert tools["propose_tool"].invoke(_design(name="buy_item")) == "accepted"
    assert ctx.state["flows"][0]["tool"]["name"] == "buy_item"


def test_add_task_refusals():
    ctx, tools = _ctx()
    assert "Refused" in tools["add_task"].invoke({"goal": " ", "start_url": "http://shop.test/"})
    assert "Refused" in tools["add_task"].invoke({"goal": "g", "start_url": "/cart"})
    assert len(ctx.state["tasks"]) == 1


def test_propose_and_same_as_refused_while_a_flow_is_open():
    ctx, tools = _ctx()
    tools["start_flow"].invoke({"name": "a"})
    assert "End the open flow" in tools["propose_tool"].invoke(_design())
    assert "End the open flow" in tools["same_as"].invoke({"name": "x"})


def test_unfinished_flow_closed_by_code():
    ctx, tools = _ctx()
    tools["start_flow"].invoke({"name": "a"})
    close_open_flow(ctx)
    f = ctx.state["flows"][0]
    assert f["outcome"] == "unfinished" and f["why"] == "task ended with the flow open"
    close_open_flow(ctx)   # nothing open: no change
    assert len(ctx.state["flows"]) == 1


def test_propose_tool_refusal_lists_the_problems():
    ctx, tools = _ctx()
    _flow(tools)
    out = tools["propose_tool"].invoke(_design(name="Bad Name", fixed=[]))
    assert "snake_case" in out and "s2" in out and "\n" in out
    assert ctx.state["flows"][0]["tool"] is None


def test_propose_tool_accepted_sets_the_tool():
    ctx, tools = _ctx()
    _flow(tools)
    assert tools["propose_tool"].invoke(_design()) == "accepted"
    f = ctx.state["flows"][0]
    assert f["tool"]["name"] == "order_item" and f["tool"]["available_on"] == ["/products/{id}"]
    assert f["footprint"] == [["POST", "/api/order"]]


def test_propose_tool_before_any_flow_refused():
    _, tools = _ctx()
    assert "no" in tools["propose_tool"].invoke(_design()).lower()


def test_propose_tool_duplicate_points_to_the_existing_tool():
    ctx, tools = _ctx(recs=[_rec(), _rec()])
    _flow(tools)
    tools["propose_tool"].invoke(_design())
    _flow(tools, name="again")
    out = tools["propose_tool"].invoke(_design(name="order_again"))
    assert "order_item" in out and "same_as" in out
    assert ctx.state["flows"][1]["tool"] is None


def test_same_as_adds_available_on():
    ctx, tools = _ctx(recs=[_rec(), _rec()])
    _flow(tools)
    tools["propose_tool"].invoke(_design())
    ctx.recorder.pages = lambda: [{"id": "p1", "url": "http://shop.test/deals"}]
    _flow(tools, name="again")
    out = tools["same_as"].invoke({"name": "order_item"})
    assert "order_item" in out
    assert ctx.state["flows"][0]["tool"]["available_on"] == ["/products/{id}", "/deals"]
    tools["same_as"].invoke({"name": "order_item"})
    assert len(ctx.state["flows"][0]["tool"]["available_on"]) == 2
    assert "no tool" in tools["same_as"].invoke({"name": "nope"}).lower()


def test_add_task_and_give_up_and_clear_and_note():
    ctx, tools = _ctx()
    out = tools["add_task"].invoke({"goal": "look at cart", "start_url": "http://shop.test/cart"})
    assert "t2" in out and ctx.state["tasks"][1]["source"] == "agent"
    tools["give_up"].invoke({"reason": "login wall"})
    assert ctx.state["tasks"][0]["outcome"] == "gave_up"   # check turns it into the status
    assert ctx.state["tasks"][0]["status"] != "gave_up"
    assert ctx.state["tasks"][0]["result"] == "login wall"
    assert tools["clear_site_data"].invoke({}) == "cleared" and ctx.cleared == [1]


def test_note_is_capped():
    ctx, tools = _ctx()
    tools["note"].invoke({"text": "x" * 500})
    assert ctx.state["notes"] == ["x" * 300]


def test_add_task_only_takes_http_pages_of_the_site():
    ctx, tools = _ctx()
    ctx.same_site = lambda url: url.startswith("http://shop.test/")
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "http://evil.test/x", "http://[bad",
                "data:text/html,x"):
        assert "Refused" in tools["add_task"].invoke({"goal": "g", "start_url": bad}), bad
    assert tools["add_task"].invoke({"goal": "g", "start_url": "http://shop.test/cart"}) == "t2"
    assert len(ctx.state["tasks"]) == 2


@pytest.mark.parametrize("name", ["", "   "])
def test_start_flow_refuses_a_blank_name(name):
    ctx, tools = _ctx()
    assert "Refused" in tools["start_flow"].invoke({"name": name})
    assert ctx.open_name is None and ctx.recorder.started == []


def test_the_agent_may_add_at_most_30_tasks():
    from webmcp_forge_explorer.tools import MAX_AGENT_TASKS
    assert MAX_AGENT_TASKS == 30
    ctx, tools = _ctx()
    for n in range(30):
        assert not tools["add_task"].invoke({"goal": f"g{n}",
                                             "start_url": "http://shop.test/"}).startswith("Refused")
    answer = tools["add_task"].invoke({"goal": "one more", "start_url": "http://shop.test/"})
    assert answer.startswith("Refused") and len(ctx.state["tasks"]) == 31


# -- stopped_before_send: a form the visitor sends themselves ------------------------------------

def _filled(stopped_by=None, write=False, kinds=("click", "fill"), sent=()):
    steps = [_step(f"s{i + 1}", k, f"input#f{i}") for i, k in enumerate(kinds)]
    reqs = [_write(path="/x")] if write else []
    return FlowRecording(name="apply", steps=steps, requests=reqs, stopped_by=stopped_by, sent_writes=list(sent))


class _PeekRecorder(FakeRecorder):
    def end_flow_unless(self, refuse):
        why = refuse(self.recs[0])
        return (self.recs[0], why) if why else (self.recs.pop(0), None)


def _peek_ctx(rec):
    ctx, _ = _ctx([rec])
    ctx.recorder = _PeekRecorder([rec])
    return ctx, {t.name: t for t in make_tools(ctx)}


def test_end_flow_accepts_before_send_after_fills():
    ctx, tools = _peek_ctx(_filled())
    tools["start_flow"].invoke({"name": "apply"})
    tools["end_flow"].invoke({"why": "filled, Send left to the person", "outcome": "stopped_before_send"})
    assert ctx.state["flows"][-1]["outcome"] == "stopped_before_send"
    assert ctx.open_name is None


def test_end_flow_refuses_before_send_after_a_write():
    ctx, tools = _peek_ctx(_filled(write=True))
    tools["start_flow"].invoke({"name": "apply"})
    out = tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    assert out.startswith("Refused: ") and "POST /x" in out
    assert ctx.open_name == "apply" and not ctx.state.get("flows")


def test_end_flow_refuses_before_send_without_a_field():
    ctx, tools = _peek_ctx(_filled(kinds=("click",)))
    tools["start_flow"].invoke({"name": "apply"})
    out = tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    assert out.startswith("Refused: ") and "filled nothing" in out
    assert ctx.open_name == "apply" and not ctx.state.get("flows")


def test_a_payment_stop_wins_over_before_send():
    ctx, tools = _peek_ctx(_filled(stopped_by="blocked pay.test", write=True))
    tools["start_flow"].invoke({"name": "apply"})
    tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    assert ctx.state["flows"][-1]["outcome"] == "stopped_at_payment"


def test_a_before_send_flow_needs_a_consequential_design():
    ctx, tools = _peek_ctx(_filled())
    tools["start_flow"].invoke({"name": "apply"})
    tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    out = tools["propose_tool"].invoke({"name": "prepare_application", "type": "dom_simulation",
                                        "consequential": False, "description": "Fill the form.",
                                        "inputs": {"name": "s2"}, "fixed": ["s1"]})
    assert "consequential must be true" in out


def test_the_prompts_name_stop_before_send():
    from webmcp_forge_explorer.prompts import EXPLORE_PROMPT, PLAN_PROMPT
    assert "stopped_before_send" in EXPLORE_PROMPT
    assert "sends themselves" in PLAN_PROMPT and "two of them" in PLAN_PROMPT


def test_end_flow_refuses_before_send_after_a_native_post():
    sent = [{"method": "POST", "url": "http://shop.test/jobs/a/", "navigation": True}]
    ctx, tools = _peek_ctx(_filled(sent=sent))
    tools["start_flow"].invoke({"name": "apply"})
    out = tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    assert out.startswith("Refused: ") and "POST /jobs/a/" in out
    assert ctx.open_name == "apply" and not ctx.state.get("flows")


def test_same_as_refuses_a_before_send_flow_for_a_tool_that_does_not_ask():
    first = _filled()
    ctx, tools = _peek_ctx(first)
    ctx.recorder.recs.append(_filled())
    tools["start_flow"].invoke({"name": "fill"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["propose_tool"].invoke({"name": "fill_form", "type": "dom_simulation", "consequential": False,
                                         "description": "Fill.", "inputs": {"name": "s2"},
                                         "fixed": ["s1"]}) == "accepted"
    tools["start_flow"].invoke({"name": "apply"})
    tools["end_flow"].invoke({"why": "w", "outcome": "stopped_before_send"})
    out = tools["same_as"].invoke({"name": "fill_form"})
    assert out.startswith("Refused: ") and "consequential" in out
    assert "same_as" not in ctx.state["flows"][-1]


def test_the_prompt_says_another_item_of_the_same_kind_is_the_same_tool():
    # Live run 2026-10-31: the explorer filled the application on two jobs and overrode the duplicate
    # check with differs_because ("another job"), so each job got its own one-page tool.
    from webmcp_forge_explorer.prompts import EXPLORE_PROMPT
    assert "another item of the same kind" in EXPLORE_PROMPT
    assert "name the tool for the kind" in EXPLORE_PROMPT
    _, tools = _ctx()
    assert "another item of the same kind" in tools["propose_tool"].description
