"""The unit flow (--flow units) with a scripted model: understand, one call per unit, merge, check."""

import copy
import json
import re

import pytest
from langchain_core.messages import AIMessage

from fakes import ScriptedChatModel, call
from webmcp_forge_drafter.agent import AgentError
from webmcp_forge_drafter.unit_flow import run_units_agent, unit_details
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.validate import validate_scan_result
from webmcp_forge_schema.units import build_units

SUMMARY = call("SiteSummary", {"summary": "A small hotel: visitors search rooms, book one, send a message."})
NO_EDITS = call("MergeEdits", {})


def _names(name, note):
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", note) is not None


def unit_answers(site_map, result):
    """Split the example draft into one UnitResult per unit, the way a model would answer."""
    units = build_units(site_map)
    owner = {}
    for tool in result["manifest"]["tools"]:
        ev = result["evidence"][tool["name"]]
        cited = set(ev["request_ids"] + ev["form_ids"] + ev["action_ids"])
        owner[tool["name"]] = next(u.id for u in units if cited & set(u.request_ids + u.form_ids + u.action_ids))
    answers = {}
    for unit in units:
        tools = [t for t in result["manifest"]["tools"] if owner[t["name"]] == unit.id]
        names = [t["name"] for t in tools]
        answers[unit.id] = {
            "tools": tools,
            "evidence": {n: result["evidence"][n] for n in names},
            "review_notes": [n for n in result["review_notes"] if any(_names(x, n) for x in names)],
            "skipped": [] if tools else [{"target": f"{unit.label} ({unit.id})", "reason": "covered elsewhere"}],
        }
    unowned = [n for n in result["review_notes"] if not any(_names(t, n) for t in owner)]
    answers["u1"]["review_notes"] += unowned
    answers["u6"]["skipped"] = [s for s in result["skipped"]]
    return answers


def script(answers, *extra_after_units, merge=NO_EDITS):
    return [SUMMARY, *[call("UnitResult", answers[u]) for u in sorted(answers, key=lambda u: int(u[1:]))],
            merge, *extra_after_units]


def test_happy_path(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    llm = ScriptedChatModel(responses=script(answers))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == [] and run.repairs == 0
    assert [t.name for t in run.result.manifest.tools] == [
        "search_rooms", "get_room", "get_room_unavailable_dates", "send_contact_message", "create_booking"]
    assert list(run.sections) == ["understand", "u1", "u2", "u3", "u4", "u5", "u6", "u7", "merge"]
    assert run.result.scan.model == "m"
    assert validate_scan_result(run.result.to_json(), site_map) == []


def test_every_unit_message_names_the_site_s_own_tools(site_map):
    """#320 (Codex review): a unit may answer without the overview, so its first message carries them."""
    from webmcp_forge_drafter.unit_flow import _unit_message
    unit = build_units(site_map)[0]
    plain = _unit_message(unit, SiteIndex(site_map), "s").content
    assert "registers itself" not in plain
    site_map["site_tools"] = [{"name": "get_cart", "description": "The cart", "input_schema": None, "page_id": "p1"}]
    content = _unit_message(unit, SiteIndex(site_map), "s").content
    assert '"get_cart": "The cart"' in content and "never reuse a name" in content
    # Codex review round 2: with many tools every name stays, only the descriptions are cut
    site_map["site_tools"] = [{"name": f"tool_{i}", "description": "d" * 150, "input_schema": None,
                               "page_id": "p1"} for i in range(40)]
    content = _unit_message(unit, SiteIndex(site_map), "s").content
    assert all(f'"tool_{i}"' in content.split("What they say")[0] for i in range(40))


def test_each_unit_call_starts_small_and_sees_only_its_unit(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    llm = ScriptedChatModel(responses=script(answers))
    run_units_agent(site_map, llm, model_name="m", parallel=1)
    u3_call = llm.calls[3]  # understand, u1, u2, then u3
    human = [m for m in u3_call if m.type == "human"]
    assert len(human) == 1 and "Your unit: u3 (request) GET /api/report/room/{id}" in human[0].content
    assert "A small hotel" in human[0].content  # the description from step 1
    assert "base_input_schema" in human[0].content  # the request in full
    system = next(m for m in u3_call if m.type == "system").content
    assert "## This run: one unit" in system and "A small hotel" not in system  # site text never in the system prompt


def test_a_unit_answer_is_validated_and_repaired_in_its_own_call(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    broken = copy.deepcopy(answers["u2"])
    broken["tools"][0]["action"]["request"]["path"] = "/api/rooms/{{roomid}}"
    responses = script(answers)
    responses.insert(2, call("UnitResult", broken))  # u2 answers wrong first, then right
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    repair = [m for m in run.sections["u2"] if m.type == "human"][-1].content
    assert "Validation failed" in repair and "get_room: path /api/rooms/{{roomid}} not observed" in repair
    # #252: the repair answer replaces the first one, so it must be whole.
    assert "whole answer again" in repair and "Fix only" not in repair


def test_a_unit_with_no_tool_and_no_skip_is_sent_back(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    responses = script(answers)
    responses.insert(3, call("UnitResult", {}))  # u3 says nothing at first
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    assert "GET /api/report/room/{id} (u3, request) has no tool" in str(run.sections["u3"][-3].content)


def test_a_form_no_tool_submits_goes_back_to_the_unit_of_its_submit_request(site_map, example_result):
    """u4 is POST /api/message (r5) with the contact form f1. Its first answer cites r5 and f1 with a
    tool that only opens the page: the request is cited, the form is not sent, so u4's own repair
    round gets the form error, and the second answer fixes it."""
    answers = unit_answers(site_map, example_result)
    broken = copy.deepcopy(answers["u4"])
    broken["tools"][0]["action"] = {"type": "dom_simulation", "steps": [{"op": "navigate", "url": "/"}]}
    responses = script(answers)
    responses.insert(4, call("UnitResult", broken))  # u4 answers wrong first, then right
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    repair = [m for m in run.sections["u4"] if m.type == "human"][-1].content
    assert ("scan-result: form f1 (name, email, phone, subject, description) of POST /api/message (u4, request) "
            "has no tool that submits it and no skipped entry (cited by send_contact_message, which does not "
            "submit it)") in repair
    assert not any("form f1" in str(m.content) for u, msgs in run.sections.items() if u != "u4"
                   for m in msgs if m.type == "human")


def test_merge_drops_a_duplicate_into_skipped(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    merge = call("MergeEdits", {"drop": [{"tool": "get_room_unavailable_dates", "reason": "not needed"}],
                                "rename": [{"tool": "search_rooms", "new_name": "find_rooms"}],
                                "review_notes": ["create_booking needs search_rooms first"]})
    llm = ScriptedChatModel(responses=script(answers, merge=merge))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.errors == []
    names = [t.name for t in run.result.manifest.tools]
    assert "get_room_unavailable_dates" not in names and "find_rooms" in names and "search_rooms" not in names
    assert "find_rooms" in run.result.evidence
    assert any(re.match(r"GET /api/report/room/\{id\} \[r4\] \(u\d+, tool get_room_unavailable_dates\)", s.target)
               for s in run.result.skipped)
    # the merge table names every tool and the unit it came from
    table = [m for m in run.sections["merge"] if m.type == "human"][0].content
    assert "- tool get_room_unavailable_dates (from u3): api_call: GET /api/report/room/{{roomid}}" in table


def test_a_merge_edit_naming_a_unit_id_is_sent_back(site_map, example_result):
    """Golden run 2: the merge wrote "tool": "u3" and the drop was silently lost."""
    answers = unit_answers(site_map, example_result)
    wrong = call("MergeEdits", {"drop": [{"tool": "u3", "reason": "not needed"}]})
    right = call("MergeEdits", {"drop": [{"tool": "get_room_unavailable_dates", "reason": "not needed"}]})
    llm = ScriptedChatModel(responses=script(answers, merge=wrong) + [right])
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert "get_room_unavailable_dates" not in [t.name for t in run.result.manifest.tools]
    repair = [m for m in run.sections["merge"] if m.type == "human"][-1].content
    assert "drop u3: no tool has this name; use the tool name after 'tool', not the unit id" in repair


def test_a_merge_edit_still_wrong_after_its_repair_is_reported(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    wrong = call("MergeEdits", {"drop": [{"tool": "u3", "reason": "not needed"}]})
    llm = ScriptedChatModel(responses=script(answers, merge=wrong) + [wrong])
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert len(run.result.manifest.tools) == 5
    assert any(n.startswith("merge step: drop u3: no tool has this name") for n in run.result.review_notes)


def test_the_same_tool_name_from_two_units_gets_a_number(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    answers["u3"]["tools"][0]["name"] = "get_room"
    answers["u3"]["evidence"] = {"get_room": answers["u3"]["evidence"]["get_room_unavailable_dates"]}
    llm = ScriptedChatModel(responses=script(answers))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert [t.name for t in run.result.manifest.tools][:3] == ["search_rooms", "get_room", "get_room_2"]
    assert run.errors == []


def test_final_check_errors_go_back_to_the_unit_that_made_the_tool(site_map, example_result):
    """Two units make the same api_call: only the joined draft can see the duplicate."""
    answers = unit_answers(site_map, example_result)
    dup = copy.deepcopy(answers["u2"]["tools"][0])
    dup["name"] = "fetch_room"
    answers["u3"]["tools"].append(dup)
    answers["u3"]["evidence"]["fetch_room"] = answers["u2"]["evidence"]["get_room"]
    fixed = unit_answers(site_map, example_result)["u3"]
    llm = ScriptedChatModel(responses=script(answers, call("UnitResult", fixed)))
    run = run_units_agent(site_map, llm, model_name="m", parallel=1)
    assert run.repairs == 1 and run.errors == []
    last = [m for m in run.sections["u3"] if m.type == "human"][-1].content
    assert "fetch_room: duplicate of get_room (same action)" in last
    assert "whole answer again" in last and "Fix only" not in last  # #252


def test_a_unit_that_never_answers_is_reported_not_fatal(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    responses = script(answers)
    responses[6:7] = [AIMessage(content="done"), AIMessage(content="still done")]  # u6: summary, u1..u5, u6
    llm = ScriptedChatModel(responses=responses)
    run = run_units_agent(site_map, llm, model_name="m", parallel=1, max_repairs=0)
    assert any(e.startswith("scan-result: unit u6 (form f3 (username, password)) failed: model did not return "
                            "a UnitResult") for e in run.errors)
    assert any("(u6, form) has no tool" in e for e in run.errors)
    assert run.result.validation_errors == run.errors


def test_a_provider_error_stops_the_run(site_map):
    from botocore.exceptions import EndpointConnectionError

    class Down(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.cursor >= 1:
                raise EndpointConnectionError(endpoint_url="https://bedrock")
            return super()._generate(messages, stop, run_manager, **kwargs)

    with pytest.raises(AgentError, match="bedrock error"):
        run_units_agent(site_map, Down(responses=[SUMMARY]), model_name="m", parallel=1)


def test_unit_details_show_one_request_per_status_and_cap_long_lists(site_map):
    unit = next(u for u in build_units(site_map) if u.label == "GET /api/room")
    details = unit_details(unit, SiteIndex(site_map))
    assert details["unit"]["request_ids"] == {"ids": ["r1", "r2"]}
    assert [r["id"] for r in details["requests"]] == ["r1"]  # r2 has the same status
    unit.request_ids = [f"r{i}" for i in range(30)]
    assert unit_details(unit, SiteIndex(site_map))["unit"]["request_ids"]["more"] == 20


def test_unit_details_show_each_form_shape_of_a_sister_unit(site_map):
    """#263: copies of one form on sister pages share a unit (#240). A copy with an extra field is
    another shape, and the model sees one form of each shape (at most 5, then `more_form_shapes`)."""
    from webmcp_forge_schema.units import Unit
    f1 = site_map["forms"][0]
    pages = {p["id"]: p["url"] for p in site_map["pages"]}
    f1["action"] = pages[f1["page_id"]]  # each copy posts to its own page, as a shop's filter form does
    same = {**copy.deepcopy(f1), "id": "f61", "page_id": "p2", "action": pages["p2"]}
    extra = {**copy.deepcopy(f1), "id": "f62", "page_id": "p3", "action": pages["p3"]}
    extra["fields"].append({**extra["fields"][0], "name": "brand"})
    site_map["forms"] += [same, extra]
    unit = Unit(id="u9", kind="form", label="sister", form_ids=[f1["id"], "f61", "f62"])
    details = unit_details(unit, SiteIndex(site_map))
    assert [f["id"] for f in details["forms"]] == [f1["id"], "f62"]
    assert "more_form_shapes" not in details["unit"]
    same["fields"][0]["hidden"] = True  # a spam trap on one copy is another shape too
    assert [f["id"] for f in unit_details(unit, SiteIndex(site_map))["forms"]] == [f1["id"], "f61", "f62"]
    same["fields"][0]["hidden"] = False
    for i in range(6):
        other = {**copy.deepcopy(f1), "id": f"f7{i}"}
        other["fields"].append({**other["fields"][0], "name": f"extra{i}"})
        site_map["forms"].append(other)
        unit.form_ids.append(other["id"])
    details = unit_details(unit, SiteIndex(site_map))
    assert len(details["forms"]) == 5 and details["unit"]["more_form_shapes"] == 3


def test_parallel_runs_give_the_same_draft(site_map, example_result):
    """Units run in threads; the draft keeps unit order whatever finishes first."""
    answers = unit_answers(site_map, example_result)

    class ByUnit(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            from langchain_core.outputs import ChatGeneration, ChatResult
            text = " ".join(str(m.content) for m in messages if m.type == "human")
            match = re.search(r"Your unit: (u\d+)", text)
            message = (call("UnitResult", answers[match.group(1)]) if match
                       else NO_EDITS if "Tools:" in text else SUMMARY)
            return ChatResult(generations=[ChatGeneration(message=message)])

    run = run_units_agent(site_map, ByUnit(responses=[]), model_name="m", parallel=4)
    assert run.errors == []
    assert [t.name for t in run.result.manifest.tools] == [
        "search_rooms", "get_room", "get_room_unavailable_dates", "send_contact_message", "create_booking"]
    assert json.dumps(run.result.to_json())  # serialisable


def test_a_renamed_tool_never_takes_a_name_the_same_answer_uses(site_map, example_result):
    """u1 has x; u2 answers x and x_2: u2's x becomes x_3, and x_2 keeps its own evidence."""
    from webmcp_forge_drafter.unit_flow import _join, _UnitRun
    units = {u.id: u for u in build_units(site_map)}

    def answer(*names):
        return {"tools": [{"name": n} for n in names], "skipped": [],
                "evidence": {n: {"tier_reason": f"{n} of this unit"} for n in names},
                "review_notes": [f"{n} note" for n in names]}

    runs = [_UnitRun(units["u1"], answer("x"), []), _UnitRun(units["u2"], answer("x", "x_2"), [])]
    joined = _join(runs, None, units)
    assert [t["name"] for t in joined.tools] == ["x", "x_3", "x_2"]
    assert joined.evidence["x_3"]["tier_reason"] == "x of this unit" and joined.tool_unit["x_3"] == "u2"
    assert joined.evidence["x_2"]["tier_reason"] == "x_2 of this unit"
    assert joined.review_notes == ["x note", "x_3 note", "x_2 note"]


def test_a_name_that_code_changed_comes_back_when_the_merge_drops_the_other_tool(site_map):
    from webmcp_forge_drafter.models import MergeEdits
    from webmcp_forge_drafter.unit_flow import _join_answers, _UnitRun
    units = {u.id: u for u in build_units(site_map)}

    def answer(name):
        return {"tools": [{"name": name, "consequential": False, "action": {"type": "dom_simulation", "steps": []}}],
                "skipped": [], "evidence": {name: {"tier_reason": "t"}}, "review_notes": [f"{name} note"]}

    runs = [_UnitRun(units[u], answer("x"), []) for u in ("u1", "u2")]
    drop = [{"tool": "x", "kept": "x_2", "reason": "the same job as x_2"}]
    cover = [{"job": "do x_2", "tool": "x_2"}]
    joined = _join_answers(runs, MergeEdits(drop=drop, job_coverage=cover), units)
    assert joined.tool_unit == {"x": "u2"} and list(joined.evidence) == ["x"]
    assert joined.skipped[0]["reason"] == "the same job as x" and joined.job_coverage == [{"job": "do x_2", "tool": "x"}]
    assert not any("x_2" in n for n in joined.review_notes)
    joined = _join_answers(runs, MergeEdits(drop=drop, rename=[{"tool": "x_2", "new_name": "y"}]), units)
    assert joined.tool_unit == {"y": "u2"}  # the model's own name wins
    drop = [{"tool": "x_2", "kept": "x", "reason": "the same job"}]
    joined = _join_answers(runs, MergeEdits(drop=drop, rename=[{"tool": "x", "new_name": "x_2"}]), units)
    assert joined.tool_unit == {"x_2": "u1"}  # also when it is a name that code gave
    assert set(_join_answers(runs, MergeEdits(), units).tool_unit) == {"x", "x_2"}


def test_a_numbered_name_stays_within_64_characters():
    from webmcp_forge_drafter.unit_flow import _free_name
    long = "a" * 64
    assert _free_name(long, {long}) == "a" * 62 + "_2"
    assert _free_name(long, {long, "a" * 62 + "_2"}) == "a" * 62 + "_3"


def test_a_rename_reaches_the_merge_notes_too(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    merge = call("MergeEdits", {"rename": [{"tool": "search_rooms", "new_name": "find_rooms"}],
                                "review_notes": ["create_booking needs search_rooms first"]})
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers, merge=merge)), model_name="m",
                          parallel=1)
    assert "create_booking needs find_rooms first" in run.result.review_notes


def test_a_provider_error_cancels_the_units_still_waiting(site_map, example_result):
    """parallel=2: u1 is slow, u2 fails at once; u3..u7 must never call the model."""
    import threading
    from botocore.exceptions import EndpointConnectionError
    from langchain_core.outputs import ChatGeneration, ChatResult

    answers = unit_answers(site_map, example_result)
    release = threading.Event()
    seen = []

    class Model(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            text = " ".join(str(m.content) for m in messages if m.type == "human")
            match = re.search(r"Your unit: (u\d+)", text)
            if not match:
                return ChatResult(generations=[ChatGeneration(message=SUMMARY)])
            unit = match.group(1)
            seen.append(unit)
            if unit == "u2":
                raise EndpointConnectionError(endpoint_url="https://bedrock")
            release.wait(1)  # u1 is slow: by the time it ends, u2 has failed
            return ChatResult(generations=[ChatGeneration(message=call("UnitResult", answers[unit]))])

    with pytest.raises(AgentError, match="bedrock error") as caught:
        run_units_agent(site_map, Model(responses=[]), model_name="m", parallel=2)
    assert sorted(seen) == ["u1", "u2"]
    # every paid conversation is kept for the transcript
    assert set(caught.value.sections) == {"understand", "u1", "u2"}


def test_repairs_count_every_round(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    broken = copy.deepcopy(answers["u2"])
    broken["tools"][0]["action"]["request"]["path"] = "/api/rooms/{{roomid}}"
    responses = script(answers)
    responses.insert(2, call("UnitResult", broken))
    run = run_units_agent(site_map, ScriptedChatModel(responses=responses), model_name="m", parallel=1)
    assert run.repairs == 1 and run.errors == []


def test_two_renames_to_one_name_are_sent_back_and_counted(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    clash = call("MergeEdits", {"rename": [{"tool": "get_room", "new_name": "fetch"},
                                           {"tool": "search_rooms", "new_name": "fetch"}]})
    fine = call("MergeEdits", {"rename": [{"tool": "get_room", "new_name": "fetch"}]})
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers, merge=clash) + [fine]),
                          model_name="m", parallel=1)
    names = [t.name for t in run.result.manifest.tools]
    assert "fetch" in names and "search_rooms" in names
    assert "rename search_rooms: fetch is also the new name of another tool" in \
        [m for m in run.sections["merge"] if m.type == "human"][-1].content
    assert run.repairs == 1  # the merge's repair round counts


def test_two_units_failing_together_keep_both_conversations(site_map, example_result):
    import threading
    from botocore.exceptions import EndpointConnectionError
    from langchain_core.outputs import ChatGeneration, ChatResult

    both = threading.Barrier(2)

    class Model(ScriptedChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            text = " ".join(str(m.content) for m in messages if m.type == "human")
            if "Your unit:" not in text:
                return ChatResult(generations=[ChatGeneration(message=SUMMARY)])
            both.wait(5)  # u1 and u2 fail at the same moment
            raise EndpointConnectionError(endpoint_url="https://bedrock")

    with pytest.raises(AgentError) as caught:
        run_units_agent(site_map, Model(responses=[]), model_name="m", parallel=2)
    assert {"understand", "u1", "u2"} <= set(caught.value.sections)


def test_a_duplicate_left_after_the_repairs_is_dropped_by_code(site_map, example_result):
    """#242: with no repair round left, the final check's duplicate is dropped, not reported."""
    answers = unit_answers(site_map, example_result)
    dup = copy.deepcopy(answers["u2"]["tools"][0])
    dup["name"] = "fetch_room"
    answers["u3"]["tools"].append(dup)
    answers["u3"]["evidence"]["fetch_room"] = answers["u2"]["evidence"]["get_room"]
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1,
                          max_repairs=0)
    assert run.errors == [] and "fetch_room" not in [t.name for t in run.result.manifest.tools]
    assert any(n.startswith("code: dropped fetch_room, a duplicate of get_room") for n in run.result.review_notes)
