"""#486: the agent repairs only the tools webmcp-forge-replay failed (a scripted model; no LLM, no browser)."""

import copy

from fakes import ScriptedChatModel, call
from webmcp_forge_drafter.repair import repair_draft

REASON = "the call with roomid=1 answered 404"


def _tool(doc, name):
    return copy.deepcopy(next(t for t in doc["manifest"]["tools"] if t["name"] == name))


def _answer(tools=(), evidence=None, removed=(), skipped=()):
    return call("RepairAnswer", {"tools": list(tools), "evidence": evidence or {}, "removed": list(removed),
                                 "skipped": list(skipped)})


def test_a_fixed_tool_replaces_the_old_one_and_gets_a_note(site_map, example_result):
    fixed = _tool(example_result, "get_room")
    fixed["description"] = "Read one room: its type, price and what it has."
    llm = ScriptedChatModel(responses=[_answer([fixed], {"get_room": example_result["evidence"]["get_room"]})])
    out, usage, errors = repair_draft(example_result, site_map, {"get_room": REASON}, llm, round_no=1)
    assert errors == []
    assert _tool(out, "get_room")["description"] == fixed["description"]
    assert [t["name"] for t in out["manifest"]["tools"]] == [t["name"] for t in example_result["manifest"]["tools"]]
    assert f"code: get_room: repaired after replay round 1 (it failed: {REASON}); description changed" \
        in out["review_notes"]
    assert REASON in llm.calls[0][-1].content and "get_room" in llm.calls[0][-1].content
    assert example_result["manifest"]["tools"][1]["description"] != fixed["description"]   # the input is not changed


def test_a_weaker_fix_is_named_in_its_note(site_map, example_result):
    fixed = _tool(example_result, "search_rooms")
    del fixed["input_schema"]["properties"]["checkout"]
    fixed["input_schema"]["required"] = [r for r in fixed["input_schema"].get("required", []) if r != "checkout"]
    fixed["action"]["request"]["query"].pop("checkout", None)
    llm = ScriptedChatModel(responses=[_answer([fixed], {"search_rooms": example_result["evidence"]["search_rooms"]})])
    out, _, errors = repair_draft(example_result, site_map, {"search_rooms": REASON}, llm, round_no=2)
    assert errors == [], errors
    assert any(n.startswith("code: search_rooms: repaired after replay round 2") and "inputs removed: checkout" in n
               for n in out["review_notes"]), out["review_notes"]


def test_a_removed_tool_and_its_skip_are_kept_with_a_note(site_map, example_result):
    gone = {"name": "get_room_unavailable_dates", "reason": "the site has no such API any more"}
    skip = {"target": "r4", "reason": "its tool failed the replay and was removed"}
    llm = ScriptedChatModel(responses=[_answer(removed=[gone], skipped=[skip])])
    out, _, errors = repair_draft(example_result, site_map, {"get_room_unavailable_dates": REASON}, llm, round_no=1)
    assert errors == [], errors
    assert "get_room_unavailable_dates" not in {t["name"] for t in out["manifest"]["tools"]}
    assert "get_room_unavailable_dates" not in out["evidence"] and skip in out["skipped"]
    assert any(n.startswith("code: get_room_unavailable_dates: removed by the repair") for n in out["review_notes"])


def test_a_removal_that_leaves_a_request_uncovered_is_sent_back(site_map, example_result):
    gone = {"name": "get_room_unavailable_dates", "reason": "gone"}
    llm = ScriptedChatModel(responses=[_answer(removed=[gone]), _answer(removed=[gone])])
    out, _, errors = repair_draft(example_result, site_map, {"get_room_unavailable_dates": REASON}, llm, round_no=1)
    assert any("has no tool and no skipped entry" in e for e in errors), errors
    assert out["manifest"]["tools"] == example_result["manifest"]["tools"]   # nothing kept


def test_another_tool_is_sent_back_and_the_second_answer_kept(site_map, example_result):
    other = _tool(example_result, "search_rooms")
    fixed = _tool(example_result, "get_room")
    llm = ScriptedChatModel(responses=[
        _answer([other, fixed], {"search_rooms": example_result["evidence"]["search_rooms"],
                                 "get_room": example_result["evidence"]["get_room"]}),
        _answer([fixed], {"get_room": example_result["evidence"]["get_room"]})])
    out, _, errors = repair_draft(example_result, site_map, {"get_room": REASON}, llm, round_no=1)
    assert errors == [] and len(llm.calls) == 2
    assert "search_rooms: not a tool to repair" in llm.calls[1][-1].content
    assert "code: get_room: the repair after replay round 1 changed nothing" in out["review_notes"]
    # #678: code writes output_schema again after the repair, and that is not a change the repair made
    assert _tool(out, "get_room")["output_schema"] == {"type": ["object", "null"]}


def test_a_fix_with_a_new_validator_error_is_not_kept(site_map, example_result):
    bad = _tool(example_result, "get_room")
    bad["action"]["request"]["path"] = "/api/nowhere/{roomid}"
    ev = {"get_room": example_result["evidence"]["get_room"]}
    llm = ScriptedChatModel(responses=[_answer([bad], ev), _answer([bad], ev)])
    out, _, errors = repair_draft(example_result, site_map, {"get_room": REASON}, llm, round_no=1)
    assert errors and all(e.startswith(("get_room", "scan-result")) for e in errors), errors
    assert out["manifest"]["tools"] == example_result["manifest"]["tools"]
    assert any(n.startswith("code: the repair after replay round 1 was not kept") for n in out["review_notes"])


def test_a_kept_fix_replaces_the_old_validation_errors(site_map, example_result):
    example_result["validation_errors"] = ["get_room: an old error the fix removed"]
    fixed = _tool(example_result, "get_room")
    llm = ScriptedChatModel(responses=[_answer([fixed], {"get_room": example_result["evidence"]["get_room"]})])
    out, _, errors = repair_draft(example_result, site_map, {"get_room": REASON}, llm, round_no=1)
    assert errors == [] and "validation_errors" not in out


def test_a_removed_tool_leaves_its_main_job_a_skip(site_map, example_result):
    example_result["job_coverage"] = [{"job": "see when a room is free", "tool": "get_room_unavailable_dates"}]
    gone = {"name": "get_room_unavailable_dates", "reason": "the API is gone"}
    skip = {"target": "r4", "reason": "its tool failed the replay and was removed"}
    llm = ScriptedChatModel(responses=[_answer(removed=[gone], skipped=[skip])])
    out, _, errors = repair_draft(example_result, site_map, {"get_room_unavailable_dates": REASON}, llm, round_no=1)
    assert out["job_coverage"] == [{"job": "see when a room is free",
                                    "skip": "its tool was removed by the repair: the API is gone"}]


def test_a_changed_input_is_named_in_the_note(site_map, example_result):
    fixed = _tool(example_result, "get_room")
    fixed["input_schema"]["properties"]["roomid"]["minimum"] = 0
    llm = ScriptedChatModel(responses=[_answer([fixed], {"get_room": example_result["evidence"]["get_room"]})])
    out, _, errors = repair_draft(example_result, site_map, {"get_room": REASON}, llm, round_no=1)
    assert errors == [], errors
    assert any("input roomid changed:" in n and '"minimum": 0' in n for n in out["review_notes"]), out["review_notes"]
