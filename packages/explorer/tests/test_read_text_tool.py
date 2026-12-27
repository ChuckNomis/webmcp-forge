"""read_text: the explorer reads text off a page (spec 2026-11-01-read-one-item-design.md, part 2).
The recorder is a fake here; tests/test_recorder.py runs the real one on Chrome."""
from webmcp_forge_explorer.checks import check_tool_design
from webmcp_forge_explorer.recorder import FlowRecording
from webmcp_forge_explorer.redact import redact_sample
from webmcp_forge_explorer.state import add_task, new_state
from webmcp_forge_explorer.tools import ToolContext, make_tools


def _read_step(sid="s1", sel="h3.ad_title", label="job title", value="Gardener"):
    return {"id": sid, "page_id": "p1", "kind": "extract", "css_selector": sel, "label": label, "value": value,
            "request_ids": [], "navigated_to": None}


class ReadRecorder:
    def __init__(self, answer=None):
        self.answer = answer if answer is not None else _read_step()
        self.calls = []
        self.recs = [FlowRecording(name="read", steps=[_read_step()], requests=[])]

    def mark_flow_start(self, name):
        pass

    def mark_flow_end(self):
        return self.recs.pop(0)

    def read_text(self, label, starts_with, ends_with="", every=False):
        self.calls.append((label, starts_with, ends_with) + ((True,) if every else ()))
        return self.answer

    def pages(self):
        return [{"id": "p1", "url": "http://jobs.test/jobs/a/"}]


def _tools(answer=None):
    state = new_state("jobs", "http://jobs.test", {})
    tid = add_task(state, "read a job", "http://jobs.test/jobs/a/", "seed")
    ctx = ToolContext(state=state, recorder=ReadRecorder(answer), clear_site_data=lambda: None, task_id=tid)
    return ctx, {t.name: t for t in make_tools(ctx)}


def _args(label="job title", starts="Gardener", ends=""):
    return {"label": label, "starts_with": starts, "ends_with": ends}


def test_read_text_needs_an_open_flow():
    ctx, tools = _tools()
    out = tools["read_text"].invoke(_args())
    assert out.startswith("Refused: ") and "start_flow" in out
    assert ctx.recorder.calls == []


def test_read_text_needs_a_label_and_three_characters():
    _, tools = _tools()
    tools["start_flow"].invoke({"name": "read a job"})
    assert "label" in tools["read_text"].invoke(_args(label="  "))
    assert "3 characters" in tools["read_text"].invoke(_args(starts=" ab "))


def test_a_recorded_read_is_shown_with_its_step():
    ctx, tools = _tools()
    tools["start_flow"].invoke({"name": "read a job"})
    out = tools["read_text"].invoke(_args(ends="Haifa"))
    assert out == 'Recorded s1: extract h3.ad_title "Gardener"'
    assert ctx.recorder.calls == [("job title", "Gardener", "Haifa")]


def test_a_list_read_and_the_alike_note():
    ctx, tools = _tools({"id": "s1", "css_selector": "li.offer", "value": "Sale A | Sale B"})
    tools["start_flow"].invoke({"name": "read the offers"})
    out = tools["read_text"].invoke({**_args(label="offers", starts="Sale A"), "every": True})
    assert out == 'Recorded s1: extract li.offer "Sale A | Sale B"'
    assert ctx.recorder.calls == [("offers", "Sale A", "", True)]
    ctx.recorder.answer = {"id": "s2", "css_selector": "a.big", "value": "Sale A", "alike": 2}
    out = tools["read_text"].invoke(_args(label="offer", starts="Sale A"))
    assert out.startswith('Recorded s2: extract a.big "Sale A"') and "1 of 2 alike blocks" in out and "every=true" in out


def test_the_recorders_refusal_is_passed_on():
    _, tools = _tools(answer="Refused: no stable selector for that text; mark a larger block around it")
    tools["start_flow"].invoke({"name": "read a job"})
    assert tools["read_text"].invoke(_args()).startswith("Refused: no stable selector")


def _read_rec():
    return FlowRecording(name="read", steps=[_read_step(), _read_step("s2", "div.desc", "description", "Fix cars")],
                         requests=[])


def _design(**kw):
    d = {"name": "read_job", "type": "dom_simulation", "consequential": False,
         "description": "Read the job.", "inputs": {}, "fixed": ["s1", "s2"]}
    d.update(kw)
    return d


def test_a_read_only_design_is_accepted():
    assert check_tool_design(_design(), _read_rec(), []) == []


def test_a_read_only_design_must_not_be_consequential():
    msgs = check_tool_design(_design(consequential=True), _read_rec(), [])
    assert "the flow only reads, so consequential must be false." in msgs


def test_a_read_only_design_is_a_dom_simulation():
    msgs = check_tool_design(_design(type="api_call"), _read_rec(), [])
    assert any("only reads" in m and "dom_simulation" in m for m in msgs)


def test_a_read_step_is_never_an_input():
    msgs = check_tool_design(_design(inputs={"title": "s1"}, fixed=["s2"]), _read_rec(), [])
    assert any("not something typed or chosen" in m for m in msgs)


def test_the_summary_shows_a_read_with_its_name():
    assert 's1 extract h3.ad_title "job title: Gardener"' in _read_rec().summary_text()


def test_redact_sample_hides_personal_data_and_cuts():
    assert redact_sample("mail dana@example.org now") == "mail <email> now"
    assert redact_sample("call 050-1234567 today") == "call <phone> today"
    assert redact_sample("call +972 (50) 123 4567") == "call <phone>"
    assert "<card>" in redact_sample("card 4111 1111 1111 1111")
    assert redact_sample("job 536, 3 months, 08:00-16:00") == "job 536, 3 months, 08:00-16:00"
    assert len(redact_sample("x" * 200)) == 80


def test_the_prompts_name_read_text():
    from webmcp_forge_explorer.prompts import EXPLORE_PROMPT, PLAN_PROMPT
    assert "read_text" in EXPLORE_PROMPT and "ends_with" in EXPLORE_PROMPT
    assert "read its main facts" in PLAN_PROMPT


# -- fixes from the Codex review (2026-11-01) ------------------------------------------------------

def test_typed_text_with_two_spaces_is_scrubbed_as_the_page_shows_it():
    from webmcp_forge_explorer.redact import TypedValues
    typed = TypedValues()
    typed.add("secret  pass")
    assert typed.scrub("x secret pass y") == "x <typed> y"   # read_text tidies the page's spaces


def test_redact_sample_hides_a_phone_right_after_a_word():
    assert redact_sample("phone0501234567") == "phone<phone>"
    assert redact_sample("טלפון0501234567") == "טלפון<phone>"


def test_footprint_tells_a_read_from_a_click():
    from webmcp_forge_explorer.checks import footprint
    read = FlowRecording(name="r", steps=[_read_step()], requests=[])
    click = FlowRecording(name="c", steps=[{**_read_step(), "kind": "click"}], requests=[])
    assert footprint(read) != footprint(click)


def _with_tool(ctx, **tool):
    ctx.state.setdefault("flows", []).append(
        {"id": "fl9", "name": "other", "steps": [], "outcome": "completed", "start_page": "p1", "footprint": [],
         "tool": {"name": "order_item", "type": "api_call", "consequential": True, "available_on": ["/"], **tool}})


def test_same_as_refuses_a_read_flow_for_a_tool_that_does_more_than_read():
    ctx, tools = _tools()
    _with_tool(ctx)
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    out = tools["same_as"].invoke({"name": "order_item"})
    assert out.startswith("Refused: ") and "only reads" in out
    assert "same_as" not in ctx.state["flows"][-1]


def test_same_as_takes_a_read_flow_for_a_read_tool():
    ctx, tools = _tools()
    _with_tool(ctx, name="read_job", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["extract", "h3.ad_title"]]]]
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "read_job"}).startswith("Noted")


def test_the_transcript_knows_read_text_is_our_tool():
    from webmcp_forge_explorer.transcript import OWN_TOOLS
    assert "read_text" in OWN_TOOLS



def test_same_as_refuses_a_read_flow_for_a_dom_tool_that_fills_or_clicks():
    ctx, tools = _tools()
    _with_tool(ctx, name="search_jobs", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["select", "select#field"], ["click", "button.find"]]]]
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    out = tools["same_as"].invoke({"name": "search_jobs"})
    assert out.startswith("Refused: ") and "only reads" in out


def test_same_as_refuses_a_flow_that_types_nothing_for_a_tool_that_fills():
    # Lakeside run 4 (2026-11-10, #361): the tax flow read and opened two panels (clicks, no fill),
    # and same_as linked it to the search tool, whose own flow fills the search box.
    ctx, tools = _tools()
    _with_tool(ctx, name="search_info", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["click", "a.search"], ["fill", "input.q"],
                                                      ["click", "button.go"], ["extract", "main"]]]]
    click = {**_read_step("s2", "mat-panel-header"), "kind": "click"}
    ctx.recorder.recs = [FlowRecording(name="read", requests=[], steps=[
        _read_step(), click, _read_step("s3", "p.text"), {**click, "id": "s4"}, _read_step("s5", "ul.list")])]
    tools["start_flow"].invoke({"name": "read tax"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    out = tools["same_as"].invoke({"name": "search_info"})
    assert out.startswith("Refused: ") and "fill" in out and "propose a tool for this flow instead" in out
    assert "same_as" not in ctx.state["flows"][-1]
    assert ctx.state["flows"][0]["tool"]["available_on"] == ["/"]


def test_same_as_takes_a_flow_that_fills_in_like_the_tool():
    ctx, tools = _tools()
    _with_tool(ctx, name="search_info", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["fill", "input.q"], ["click", "button.go"]]]]
    ctx.recorder.recs = [FlowRecording(name="search", requests=[], steps=[
        {**_read_step("s1", "input.q"), "kind": "fill"}, {**_read_step("s2", "button.go"), "kind": "click"}])]
    tools["start_flow"].invoke({"name": "search again"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "search_info"}).startswith("Noted")


def test_same_as_for_a_read_needs_the_same_reads():
    # Live run 4 (2026-11-01): job 1 read the description as div.desc p, job 2 as div.desc, so the two
    # recordings differed and the read tool got no family route.
    ctx, tools = _tools()
    _with_tool(ctx, name="read_job", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["extract", "h3.ad_title"], ["extract", "div.desc p"]]]]
    ctx.recorder.recs = [_read_rec()]   # h3.ad_title, div.desc
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    out = tools["same_as"].invoke({"name": "read_job"})
    assert out.startswith("Refused: ") and "div.desc p" in out and "the same blocks" in out
    assert "same_as" not in ctx.state["flows"][-1]


def test_a_refused_same_as_try_is_replaced_by_the_accepted_one():
    # demostore 2026-11-04 (#245): same_as was refused 5 times for other reads before a try matched;
    # every refused try stayed in the site map as a flow of its own.
    ctx, tools = _tools()
    _with_tool(ctx, name="read_job", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["extract", "h3.ad_title"]]]]
    ctx.recorder.recs = [_read_rec(), FlowRecording(name="read", steps=[_read_step()], requests=[])]
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "read_job"}).startswith("Refused: ")
    refused = ctx.state["flows"][-1]
    assert "replaced_by" not in refused   # no accepted try yet: it stays as evidence
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "read_job"}).startswith("Noted")
    accepted = ctx.state["flows"][-1]
    assert refused["replaced_by"] == accepted["id"] and "replaced_by" not in accepted
    assert "replaced_by" not in ctx.state["flows"][0]   # the tool's own flow is never replaced


def test_a_flow_accepted_for_another_tool_is_never_replaced():
    # Codex review: refused for read_job, then accepted for read_job_2; a later accepted read_job
    # must not drop it (it is read_job_2's second-page recording).
    ctx, tools = _tools()
    _with_tool(ctx, name="read_job", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["extract", "h3.ad_title"], ["extract", "div.desc p"]]]]
    _with_tool(ctx, name="read_job_2", type="dom_simulation", consequential=False)
    ctx.state["flows"][-1]["footprint"] = [["steps", [["extract", "h3.ad_title"]]]]
    ctx.recorder.recs = [FlowRecording(name="read", steps=[_read_step()], requests=[]),
                         FlowRecording(name="read", steps=[_read_step(), _read_step("s2", "div.desc p")],
                                       requests=[])]
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "read_job"}).startswith("Refused: ")
    first = ctx.state["flows"][-1]
    assert tools["same_as"].invoke({"name": "read_job_2"}).startswith("Noted")
    assert "refused_same_as" not in first
    tools["start_flow"].invoke({"name": "read a job"})
    tools["end_flow"].invoke({"why": "w", "outcome": "completed"})
    assert tools["same_as"].invoke({"name": "read_job"}).startswith("Noted")
    assert "replaced_by" not in first


def test_a_read_on_a_page_with_a_filter_asks_to_choose_each_option():
    """A chain-store site run: the agent read the whole branch list and never clicked a region, so no tool could filter."""
    _, tools = _tools({**_read_step(), "choices": [["All", "North", "South"]]})
    tools["start_flow"].invoke({"name": "read a job"})
    out = tools["read_text"].invoke(_args())
    assert "filter with no Send button (All, North, South)" in out and "choose each option once" in out
