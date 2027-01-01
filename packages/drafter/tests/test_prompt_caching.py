"""Prompt caching: cachePoint blocks reach the Bedrock request, and the savings are reported."""

import json

import pytest
from langchain_aws import ChatBedrockConverse

from fakes import ScriptedChatModel, final
from webmcp_forge_drafter import cli as cli_module
from webmcp_forge_drafter.agent import run_agent
from webmcp_forge_schema import validate_doc

MODEL = "anthropic.claude-sonnet-4-5-20250929-v1:0"


class BedrockStub:
    """Stands in for the boto3 bedrock-runtime client; records every Converse request."""

    meta = type("Meta", (), {"region_name": "eu-north-1"})()

    def __init__(self, result, usage=None):
        self.requests = []
        self._draft = {k: v for k, v in result.items() if k != "scan"}  # the model never writes `scan`
        self._usage = usage or {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}

    def converse(self, **request):
        self.requests.append(request)
        message = {"role": "assistant", "content": [
            {"toolUse": {"toolUseId": "t1", "name": "DraftResult", "input": self._draft}}]}
        return {"output": {"message": message}, "stopReason": "tool_use", "usage": self._usage,
                "metrics": {"latencyMs": 1}, "ResponseMetadata": {}}


def make_llm(stub):
    return ChatBedrockConverse(model=MODEL, region_name="eu-north-1", client=stub)


def has_cache_point(request):
    blocks = list(request.get("system", []))
    for message in request["messages"]:
        blocks += message["content"]
    blocks += request.get("toolConfig", {}).get("tools", [])
    return [b for b in blocks if isinstance(b, dict) and "cachePoint" in b]


def test_caching_is_on_by_default(site_map, example_result):
    stub = BedrockStub(example_result)
    run_agent(site_map, make_llm(stub), model_name=MODEL)
    assert stub.requests and has_cache_point(stub.requests[0])


def test_caching_can_be_turned_off(site_map, example_result):
    stub = BedrockStub(example_result)
    run_agent(site_map, make_llm(stub), model_name=MODEL, prompt_caching=False)
    assert stub.requests and not has_cache_point(stub.requests[0])


def test_one_hour_ttl_is_sent(site_map, example_result):
    stub = BedrockStub(example_result)
    run_agent(site_map, make_llm(stub), model_name=MODEL, cache_ttl="1h")
    points = has_cache_point(stub.requests[0])
    assert any(p["cachePoint"].get("ttl") == "1h" for p in points)


def test_cache_tokens_are_reported(site_map, example_result):
    usage = {"inputTokens": 40, "outputTokens": 20, "totalTokens": 160,
             "cacheReadInputTokens": 70, "cacheWriteInputTokens": 30}
    run = run_agent(site_map, make_llm(BedrockStub(example_result, usage)), model_name=MODEL)
    assert run.usage.input_tokens == 140
    assert run.usage.cache_read_tokens == 70 and run.usage.cache_write_tokens == 30
    doc = run.result.to_json()
    assert doc["scan"]["token_usage"]["cache_read_tokens"] == 70
    assert validate_doc("scan-result", doc) == []


def test_cache_tokens_are_omitted_when_caching_is_off(site_map, example_result):
    run = run_agent(site_map, make_llm(BedrockStub(example_result)), model_name=MODEL, prompt_caching=False)
    assert run.errors == [] and run.repairs == 0
    assert "cache_read_tokens" not in run.result.to_json()["scan"]["token_usage"]


def test_schema_accepts_optional_cache_fields(example_result):
    example_result["scan"]["token_usage"].update(cache_read_tokens=5, cache_write_tokens=0)
    assert validate_doc("scan-result", example_result) == []
    example_result["scan"]["token_usage"]["cache_read_tokens"] = -1
    assert validate_doc("scan-result", example_result) != []


@pytest.mark.parametrize("argv, expected", [
    ([], {"prompt_caching": True, "cache_ttl": "5m"}),
    (["--no-prompt-caching"], {"prompt_caching": False, "cache_ttl": "5m"}),
    (["--cache-ttl", "1h"], {"prompt_caching": True, "cache_ttl": "1h"}),
])
def test_cli_flags_reach_the_agent(argv, expected, tmp_path, site_map, example_result, monkeypatch):
    seen = {}
    real = cli_module.run_agent

    def spy(site_map_arg, llm, **kwargs):
        seen.update(kwargs)
        return real(site_map_arg, llm, **kwargs)

    monkeypatch.setattr(cli_module, "run_agent", spy)
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    code = cli_module.main(
        [str(path), "--model", "m", "--out", str(tmp_path / "o"), "--flow", "single", *argv],
        llm_factory=lambda model_id, profile, **settings: ScriptedChatModel(responses=[final(example_result)]),
    )
    assert code == 0
    assert {k: seen[k] for k in expected} == expected


def test_cli_flags_reach_the_unit_flow(tmp_path, site_map, monkeypatch):
    """units is the default flow; the caching flags and --parallel reach it."""
    seen = {}

    def spy(site_map_arg, llm, **kwargs):
        seen.update(kwargs)
        raise cli_module.AgentError("stop here")

    monkeypatch.setattr(cli_module, "run_units_agent", spy)
    path = tmp_path / "site-map.json"
    path.write_text(json.dumps(site_map), "utf-8")
    code = cli_module.main([str(path), "--model", "m", "--out", str(tmp_path / "o"), "--cache-ttl", "1h",
                            "--parallel", "3"],
                           llm_factory=lambda model_id, profile, **settings: ScriptedChatModel(responses=[]))
    assert code == 1
    assert seen.pop("progress").path.name == "draft-progress.jsonl"
    assert seen == {"model_name": "m", "parallel": 3, "prompt_caching": True, "cache_ttl": "1h"}


class TextStub(BedrockStub):
    """Answers every Converse request with plain text, so an agent with no tools ends after one call."""

    def __init__(self):
        super().__init__({})

    def converse(self, **request):
        self.requests.append(request)
        return {"output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}}, "stopReason": "end_turn",
                "usage": self._usage, "metrics": {"latencyMs": 1}, "ResponseMetadata": {}}


def system_blocks(prompt, ttl="5m"):
    """The `system` of the one Converse request an agent with the unit flow's caching sends for `prompt`."""
    from langchain.agents import create_agent
    from langchain_core.messages import HumanMessage
    from webmcp_forge_drafter.unit_flow import CoreCachePoint

    from langchain_core.tools import tool

    @tool
    def read_page(page_id: str) -> str:
        """Read one page."""
        return page_id

    stub = TextStub()
    agent = create_agent(make_llm(stub), [read_page], system_prompt=prompt,
                         middleware=[CoreCachePoint(ttl=ttl, unsupported_model_behavior="ignore")])
    agent.invoke({"messages": [HumanMessage(content="hi")]})
    [request] = stub.requests
    assert len(has_cache_point(request)) <= 4  # the Bedrock maximum, with the points on the tools and the last message
    return request["system"]


@pytest.mark.parametrize("ttl, point", [("5m", {"type": "default"}), ("1h", {"type": "default", "ttl": "1h"})])
def test_unit_prompt_gets_a_cache_point_after_the_core(site_map, ttl, point):
    """#661: every unit call shares the core rules in the cache, and its sections get their own point."""
    from webmcp_forge_drafter.prompts import CORE_RULES, unit_prompt

    prompt = unit_prompt(site_map, {"api"})
    assert system_blocks(prompt, ttl) == [{"text": CORE_RULES}, {"cachePoint": point},
                                          {"text": prompt[len(CORE_RULES):]}, {"cachePoint": point}]


def test_other_prompts_keep_one_cache_point_at_the_end():
    from webmcp_forge_drafter.prompts import UNDERSTAND_PROMPT

    assert system_blocks(UNDERSTAND_PROMPT) == [{"text": UNDERSTAND_PROMPT}, {"cachePoint": {"type": "default"}}]


def test_the_unit_flow_installs_the_core_cache_point(site_map, monkeypatch):
    from webmcp_forge_drafter import unit_flow

    class Installed(Exception):
        pass

    def spy(**kwargs):
        raise Installed

    monkeypatch.setattr(unit_flow, "CoreCachePoint", spy)
    with pytest.raises(Installed):
        unit_flow.run_units_agent(site_map, make_llm(TextStub()), model_name=MODEL)


def test_invoke_model_bedrock_keeps_the_plain_middleware():
    """ChatBedrock (InvokeModel) refuses cachePoint blocks in the system text: no core point there (Codex)."""
    from langchain_aws import ChatBedrock
    from langchain_core.messages import SystemMessage
    from webmcp_forge_drafter.prompts import CORE_RULES
    from webmcp_forge_drafter.unit_flow import CoreCachePoint

    seen = []

    class Request:
        model = ChatBedrock(model_id=MODEL, region_name="eu-north-1", client=object(), provider="anthropic")
        system_prompt = CORE_RULES + "## more"
        system_message = SystemMessage(content=system_prompt)
        messages, model_settings = [], {}

        def override(self, **changes):
            seen.append(changes)
            return self

    CoreCachePoint(unsupported_model_behavior="ignore").wrap_model_call(Request(), lambda request: request)
    assert all("system_message" not in change for change in seen)
