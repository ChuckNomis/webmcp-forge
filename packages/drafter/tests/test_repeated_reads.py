"""#617: code joins repeated extract steps: one extract returns every match of its selector."""
from webmcp_forge_drafter.repeated_reads import join_repeated_reads


def _doc(steps, kind="dom_simulation"):
    action = {"type": kind, "steps": steps} if kind == "dom_simulation" else {"type": kind}
    return {"manifest": {"tools": [{"name": "get_policies", "action": action}]}, "review_notes": ["kept"]}


def _x(sel):
    return {"op": "extract", "selector": sel}


def test_repeated_extract_steps_become_one_in_page_order():
    # ticketshop run1: 14 extracts of div.rules-body strong around one of div.rules-body
    steps = [_x("p.ql-direction-rtl"), _x("div.rules-body strong"), _x("div.rules-body")]
    steps += [_x("div.rules-body strong")] * 12
    doc = _doc(steps)
    join_repeated_reads(doc)
    assert doc["manifest"]["tools"][0]["action"]["steps"] == steps[:3]
    assert doc["review_notes"] == ["kept", "code: get_policies: 12 repeated extract steps joined: one extract "
                                           "returns every match of its selector (#617)"]


def test_other_steps_stay_and_a_read_after_a_click_is_not_a_repeat():
    # the click loads more cards, so the second read of div.card can find more text
    more = {"op": "click", "selector": "button.more"}
    steps = [more, _x("div.card"), more, _x("div.card"), _x("div.card h2")]
    for doc in (_doc(steps), _doc([], kind="api_call")):
        before = repr(doc)
        join_repeated_reads(doc)
        assert repr(doc) == before


def test_a_read_of_other_attributes_is_not_a_repeat():
    # #735: the same cards read again with their ids give the ids, which the first read did not
    with_ids = {"op": "extract", "selector": "a.card", "attributes": ["data-id"]}
    steps = [_x("a.card"), with_ids, with_ids]
    doc = _doc(steps)
    join_repeated_reads(doc)
    assert doc["manifest"]["tools"][0]["action"]["steps"] == steps[:2]


def _dom_tool(name, extracts):
    from webmcp_forge_schema import EXAMPLES_DIR
    import json
    tiers = json.loads((EXAMPLES_DIR / "scan-result.tiers.json").read_text(encoding="utf-8"))
    tool = next(t for t in tiers["manifest"]["tools"] if t["action"]["type"] == "dom_simulation")
    tool = {**tool, "name": name, "action": {**tool["action"], "steps": [_x(s) for s in extracts]}}
    tool.pop("available_on", None)
    return tool


def test_the_join_is_made_before_the_validator_sees_the_draft(example_result, site_map):
    # the validator must check the steps that are saved: two tools can be the same only after the join
    from webmcp_forge_drafter.agent import _with_scan
    from webmcp_forge_drafter.models import DraftResult, TokenUsage
    example_result["manifest"]["tools"].append(_dom_tool("read_terms", ["div.a", "div.b", "div.a"]))
    draft = DraftResult.model_validate({k: v for k, v in example_result.items() if k != "scan"})
    doc = _with_scan(draft, site_map, "m", TokenUsage(input_tokens=0, output_tokens=0))
    [tool] = [t for t in doc["manifest"]["tools"] if t["name"] == "read_terms"]
    assert [s["selector"] for s in tool["action"]["steps"]] == ["div.a", "div.b"]
    assert "code: read_terms: 1 repeated extract step joined" in doc["review_notes"][-1]


def test_a_repair_joins_only_the_repaired_tools(example_result):
    from webmcp_forge_drafter.repair import RepairAnswer, _merge
    example_result["manifest"]["tools"] += [_dom_tool("old_read", ["div.a", "div.a"]), _dom_tool("fixed_read", ["div.c"])]
    answer = RepairAnswer.model_validate({"tools": [_dom_tool("fixed_read", ["div.c", "div.c"])], "evidence": {},
                                          "removed": [], "skipped": []})
    out = _merge(example_result, answer)
    steps = {t["name"]: len(t["action"]["steps"]) for t in out["manifest"]["tools"] if t["name"].endswith("_read")}
    assert steps == {"old_read": 2, "fixed_read": 1}
