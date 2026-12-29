"""#9: a main job names a tool of the final draft, also when the merge or the last repair changed the tools."""

import copy

import pytest
from langchain_core.messages import AIMessage

from fakes import ScriptedChatModel, call
from test_unit_flow import script, unit_answers
from webmcp_forge_drafter.models import MergeEdits
from webmcp_forge_drafter.unit_flow import _follow_jobs, _join_answers, _Joined, _take_jobs, _UnitRun, merge_job_errors, run_units_agent
from webmcp_forge_schema.units import build_units

JOB = "see a room"


def _with_a_second_room_tool(site_map, example_result):
    """u3 also answers fetch_room, the same call as get_room of u2: the final check sends that back to u3, whose
    new answer (the last item) has no fetch_room."""
    site_map["scan"]["main_jobs"] = [JOB]
    answers = unit_answers(site_map, example_result)
    fixed = copy.deepcopy(answers["u3"])
    second = {**copy.deepcopy(answers["u2"]["tools"][0]), "name": "fetch_room"}
    answers["u3"]["tools"].append(second)
    answers["u3"]["evidence"]["fetch_room"] = answers["u2"]["evidence"]["get_room"]
    return answers, call("UnitResult", fixed)


def _run(site_map, responses):
    run = run_units_agent(site_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    return run, [t.name for t in run.result.manifest.tools], [
        c.model_dump(exclude_none=True) for c in run.result.job_coverage]


def test_a_job_goes_to_the_copy_that_comes_back_when_the_repair_leaves_the_kept_tool_out(site_map, example_result):
    """A ticket site: the merge dropped prepare_waitlist_details into prepare_waitlist_registration, then the last
    repair left the second one out. The first came back, and the job still named the second."""
    answers, fixed = _with_a_second_room_tool(site_map, example_result)
    merge = call("MergeEdits", {"drop": [{"tool": "search_rooms", "kept": "fetch_room", "reason": "the same rooms"}],
                                "job_coverage": [{"job": JOB, "tool": "fetch_room"}]})
    run, names, jobs = _run(site_map, script(answers, fixed, merge=merge))
    assert "fetch_room" not in names and "search_rooms" in names
    assert jobs == [{"job": JOB, "tool": "search_rooms"}] and run.errors == []


def test_a_drop_the_same_answer_speaks_against_is_not_applied(site_map, example_result):
    """A ticket site: the merge dropped list_events ("It is not to be dropped"), dropped another tool into it and gave it
    a job, also in its repair round. The draft then had no list of the coming shows."""
    site_map["scan"]["main_jobs"] = [JOB]
    merge = call("MergeEdits", {"drop": [{"tool": "get_room", "reason": "It is not to be dropped."},
                                         {"tool": "search_rooms", "kept": "get_room", "reason": "the same rooms"}],
                                "job_coverage": [{"job": JOB, "tool": "get_room"}]})
    run, names, jobs = _run(site_map, script(unit_answers(site_map, example_result), merge=merge) + [merge])
    assert "get_room" in names and "search_rooms" not in names
    assert jobs == [{"job": JOB, "tool": "get_room"}] and run.errors == []
    asked = [m for m in run.sections["merge"] if m.type == "human"][-1].content
    assert "drop get_room: this answer also keeps it" in asked
    assert [n for n in run.result.review_notes if n.startswith("merge step: ")] == [
        "merge step: drop get_room: this answer also keeps it (a main job or another drop's `kept` names it); leave the "
        "drop out, or name the tool that stays in `kept` (edit not applied)"]


@pytest.mark.parametrize("answer, cover, errors", [
    ({"job": JOB, "tool": "get_room"}, {"job": JOB, "tool": "get_room"}, 0),
    ({"job": JOB, "skip": "no tool is left for it"}, {"job": JOB, "skip": "no tool is left for it"}, 0),
    ({"job": JOB, "tool": "nope"}, {"job": JOB, "tool": "fetch_room"}, 1),  # still wrong: the error stays, code never guesses
])
def test_the_model_is_asked_when_the_tool_of_a_job_is_gone(site_map, example_result, answer, cover, errors):
    answers, fixed = _with_a_second_room_tool(site_map, example_result)
    merge = call("MergeEdits", {"job_coverage": [{"job": JOB, "tool": "fetch_room"}]})
    # an edit in the answer to the question is not applied: only the job is taken
    again = call("MergeEdits", {"drop": [{"tool": "get_room", "reason": "x"}], "job_coverage": [answer]})
    run, names, jobs = _run(site_map, script(answers, fixed, again, merge=merge))
    assert "get_room" in names and "fetch_room" not in names
    assert jobs == [cover] and len(run.errors) == errors and run.repairs == 2
    asked = [m for m in run.sections["merge"] if m.type == "human"][-1].content
    assert f"main job '{JOB}' names tool fetch_room, which is not in the draft" in asked and "- tool get_room" in asked


def test_no_question_without_a_repair_round_and_a_failed_question_keeps_the_error(site_map, example_result):
    answers, fixed = _with_a_second_room_tool(site_map, example_result)
    merge, again = (call("MergeEdits", {"job_coverage": [{"job": JOB, "tool": "nope"}]}) for _ in range(2))
    plain = [AIMessage(content="done") for _ in range(12)]  # the merge step asks again up to its step limit
    run, names, jobs = _run(site_map, script(answers, again, fixed, *plain, merge=merge))
    assert jobs == [{"job": JOB, "tool": "nope"}] and len(run.errors) == 1 and "get_room" in names
    llm = ScriptedChatModel(responses=script(unit_answers(site_map, example_result), merge=merge))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1, max_repairs=0)
    assert len(run.errors) == 1 and run.repairs == 0 and llm.cursor == len(llm.responses)


def test_a_drop_that_was_refused_does_not_make_two_tools_the_same():
    """The merge asked to drop b into a, code refused it, and then the repair left a out: b may do another job."""
    def joined(*names):
        return _Joined(tools=[{"name": n, "action": {"type": "dom_simulation", "steps": [{"op": "click", "selector": n}]}}
                              for n in names], tool_unit=dict.fromkeys(names, "u1"), job_coverage=[{"job": JOB, "tool": "a"}])
    edits = MergeEdits.model_validate({"drop": [{"tool": "b", "kept": "a", "reason": "the same"}]})
    for before, tool in ((joined("a", "b"), "a"), (joined("a"), "b")):
        now = joined("b")
        _follow_jobs(now, before, edits)
        assert now.job_coverage == [{"job": JOB, "tool": tool}]


def test_only_a_single_new_entry_of_a_main_job_with_an_error_is_taken():
    old = [{"job": "good", "tool": "a"}, {"job": "gone", "tool": "x"}, {"job": "twice", "tool": "a"}, {"job": "twice", "skip": "s"}]
    joined = _Joined(tool_unit={"a": "u1"}, job_coverage=copy.deepcopy(old))
    jobs = ["good", "gone", "twice"]
    _take_jobs(joined, MergeEdits.model_validate({"job_coverage": [
        {"job": "good", "skip": "no"}, {"job": "gone", "tool": "a"}, {"job": "gone", "skip": "none"},
        {"job": "other", "tool": "a"}]}), {"a"}, jobs)
    assert joined.job_coverage == old  # two entries for one job say nothing, so its error stays
    _take_jobs(joined, MergeEdits.model_validate({"job_coverage": [
        {"job": "gone", "skip": "none"}, {"job": "twice", "tool": "a"}]}), {"a"}, jobs)
    assert joined.job_coverage == [old[0], {"job": "gone", "skip": "none"}, {"job": "twice", "tool": "a"}]


def test_a_job_follows_a_drop_and_a_rename_of_the_same_answer(site_map):
    units = {u.id: u for u in build_units(site_map)}

    def answer(name):
        return {"tools": [{"name": name, "consequential": False, "action": {"type": "dom_simulation", "steps": []}}],
                "skipped": [], "evidence": {name: {"tier_reason": "t"}}, "review_notes": []}

    runs = [_UnitRun(units[u], answer(n), []) for u, n in (("u1", "a"), ("u2", "b"), ("u3", "c"))]
    edits = MergeEdits.model_validate({
        "drop": [{"tool": "a", "kept": "b", "reason": "the same job"}], "rename": [{"tool": "b", "new_name": "find"}],
        "job_coverage": [{"job": "1", "tool": "a"}, {"job": "2", "tool": "b"}, {"job": "3", "tool": "c"},
                         {"job": "4", "tool": "nope"}, {"job": "5", "skip": "none"}]})
    joined = _join_answers(runs, edits, units)
    assert [c.get("tool") for c in joined.job_coverage] == ["find", "find", "c", "nope", None]
    # the check of the merge's answer sees the same names, so it asks for no needless repair
    before = _join_answers(runs, None, units)
    assert merge_job_errors(edits, before, {"scan": {"main_jobs": ["1", "2", "3", "4", "5"]}}) == [
        "scan-result: main job '4' names tool nope, which is not in the draft"]
    # a drop that only makes a name free is applied: the job names the tool that gets the name
    edits = MergeEdits.model_validate({"drop": [{"tool": "a", "reason": "a page control"}],
                                       "rename": [{"tool": "b", "new_name": "a"}], "job_coverage": [{"job": "1", "tool": "a"}]})
    joined = _join_answers(runs, edits, units)
    assert joined.tool_unit == {"a": "u2", "c": "u3"} and joined.job_coverage == [{"job": "1", "tool": "a"}]
