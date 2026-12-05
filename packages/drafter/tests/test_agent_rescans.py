"""#56: the agent's rescan requests: the validator, the prompt, and the code that numbers and hashes them."""

import json

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_drafter.prompts import system_prompt, unit_prompt
from webmcp_forge_drafter.site_index import SiteIndex
from webmcp_forge_drafter.tools import make_tools
from webmcp_forge_drafter.unit_flow import run_units_agent
from webmcp_forge_drafter.validate import validate_scan_result
from test_agent_cli import factory, main
from test_unit_flow import script, unit_answers
from webmcp_forge_schema.rescan import site_map_sha256

FORM = {"id": "r1", "kind": "form", "target": {"form_id": "f1"}, "reason": "The topic select has no options.",
        "evidence": [{"form_id": "f1"}]}


def _rescan(errors):
    return [e for e in errors if "rescan" in e]


def test_a_good_rescan_request_passes_the_validator(example_result, site_map):
    example_result["rescan_requests"] = [FORM]
    assert _rescan(validate_scan_result(example_result, site_map)) == []
    assert _rescan(validate_scan_result(example_result, site_map, whole_draft=False)) == []


def test_a_bad_rescan_request_is_an_error_the_repair_round_can_fix(example_result, site_map):
    example_result["rescan_requests"] = [{**FORM, "target": {"form_id": "f9"}},
                                         {**FORM, "id": "r2", "kind": "page", "target": {"url": "//evil.example/"}}]
    assert _rescan(validate_scan_result(example_result, site_map)) == [
        "scan-result: rescan r1: form f9 is not in the site map",
        "scan-result: rescan r2: url '//evil.example/' is not a path on http://localhost:3003/",
    ]



# -- the agent writes them --------------------------------------------------------------------

ASK = {k: v for k, v in FORM.items() if k != "id"}  # the model writes no id: code numbers them


def test_the_prompt_shows_the_five_kinds_and_the_cap(site_map):
    for prompt in (system_prompt(site_map), unit_prompt(site_map)):
        assert "page | form | probe_limits | retry_rejected | explore" in prompt and "at most 10" in prompt
        assert "- explore: an experiment the explorer does in a real browser" in prompt   # #375
        assert "list_not_explored" in prompt


def test_a_map_without_flows_asks_for_experiments_for_click_jobs(site_map):
    """#438: a scan-only map: the agent is told to ask for explore experiments; after an explore, not."""
    assert not site_map.get("flows") and not site_map.get("steps")
    for prompt in (system_prompt(site_map), unit_prompt(site_map)):
        assert "## Experiments for click jobs" in prompt and "At most 5 in the whole draft" in prompt
        assert "the one exception: the explore experiments" in prompt   # no clash with "only when a gap blocks"
    for explored in ({**site_map, "steps": [{"id": "s1"}]}, {**site_map, "flows": [{"id": "fl1"}]}):
        for prompt in (system_prompt(explored), unit_prompt(explored)):
            assert "## Experiments for click jobs" not in prompt


def test_the_model_can_read_the_not_explored_indexes(site_map):
    tool = next(t for t in make_tools(SiteIndex(site_map)) if t.name == "list_not_explored")
    rows = json.loads(tool.invoke({}))
    assert [r["index"] for r in rows] == [0, 1] and rows[0]["target"] == "form:f2"


def test_code_numbers_them_drops_duplicates_and_caps_at_ten(site_map, example_result):
    asks = [ASK, ASK] + [{**ASK, "kind": "page", "target": {"url": f"/p{i}"}} for i in range(11)]
    llm = ScriptedChatModel(responses=[final({**example_result, "rescan_requests": asks})])
    run = run_agent(site_map, llm, model_name="m")
    doc = run.result.to_json()
    assert [r["id"] for r in doc["rescan_requests"]] == [f"r{i}" for i in range(1, 11)]
    assert doc["rescan_requests"][0] == {"id": "r1", **ASK}
    assert "code: rescan requests: 2 more were dropped (at most 10, 5 of kind explore; the first ones are kept)" in doc["review_notes"]
    assert run.errors == []


def test_the_model_can_ask_for_an_experiment(site_map, example_result):
    """#375: kind explore goes to the draft like the others (webmcp-forge-explore --rescan runs it)."""
    ask = {"kind": "explore", "target": {"url": "/"}, "reason": "Open one room page and read its price.",
           "evidence": [{"page": "/"}]}
    run = run_agent(site_map, ScriptedChatModel(responses=[final({**example_result, "rescan_requests": [ask]})]), model_name="m")
    assert run.result.to_json()["rescan_requests"] == [{"id": "r1", **ask}] and run.errors == []


def test_code_keeps_at_most_five_experiments_in_the_whole_draft(site_map, example_result):
    """#438 (Codex): each unit may ask for 5; code keeps the first 5 explore requests of the draft."""
    asks = [{"kind": "explore", "target": {"url": f"/e{i}"}, "reason": "Open it.", "evidence": [{"page": "/"}]}
            for i in range(7)] + [ASK]
    run = run_agent(site_map, ScriptedChatModel(responses=[final({**example_result, "rescan_requests": asks})]), model_name="m")
    doc = run.result.to_json()
    assert [r["target"] for r in doc["rescan_requests"]] == [{"url": f"/e{i}"} for i in range(5)] + [ASK["target"]]
    assert "code: rescan requests: 2 more were dropped (at most 10, 5 of kind explore; the first ones are kept)" in doc["review_notes"]


def test_with_none_the_key_is_absent(site_map, example_result):
    run = run_agent(site_map, ScriptedChatModel(responses=[final(example_result)]), model_name="m")
    assert "rescan_requests" not in run.result.to_json()


def test_a_bad_request_goes_through_the_repair_round(site_map, example_result):
    bad = {**example_result, "rescan_requests": [{**ASK, "target": {"form_id": "f9"}}]}
    good = {**example_result, "rescan_requests": [ASK]}
    llm = ScriptedChatModel(responses=[final(bad), final(good)])
    run = run_agent(site_map, llm, model_name="m")
    assert run.repairs == 1 and run.errors == []
    repair = [m for m in llm.calls[1] if m.type == "human"][-1].content
    assert "scan-result: rescan r1: form f9 is not in the site map" in repair


def test_the_unit_flow_joins_every_units_requests(site_map, example_result):
    answers = unit_answers(site_map, example_result)
    answers["u2"]["rescan_requests"] = [ASK]
    answers["u5"]["rescan_requests"] = [{**ASK, "kind": "page", "target": {"url": "/rooms"},
                                         "evidence": [{"page": "/"}]}]
    run = run_units_agent(site_map, ScriptedChatModel(responses=script(answers)), model_name="m", parallel=1)
    assert run.errors == []
    assert [(r.id, r.kind) for r in run.result.rescan_requests] == [("r1", "form"), ("r2", "page")]


def test_the_cli_writes_the_hash_of_the_site_map_file(tmp_path, site_map, example_result):
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    out = tmp_path / "out"
    code = main([str(path), "--model", "m", "--out", str(out)],
                llm_factory=factory([final({**example_result, "rescan_requests": [ASK]})]))
    assert code == 0
    doc = json.loads((out / "restful-booker-local" / "scan-result.json").read_text("utf-8"))
    assert doc["rescan_site_map_sha256"] == site_map_sha256(json.loads(path.read_text("utf-8")))
    assert doc["rescan_requests"][0]["id"] == "r1"
