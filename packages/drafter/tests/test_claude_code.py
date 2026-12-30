"""`--provider claude-code` (#2): one `claude -p` call per model step. No test starts the real program."""
import json
import subprocess
from pathlib import Path

import pytest
from langchain.agents import create_agent
from langchain_core.exceptions import ModelError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from webmcp_forge_drafter import claude_code
from webmcp_forge_drafter.claude_code import ClaudeCodeChat, ClaudeCodeStop
from webmcp_forge_drafter.cli import make_llm


@tool
def click(uid: str) -> str:
    """Click one element."""
    return f"clicked {uid}"


def ok(text="", *calls, **more):
    return {"is_error": False, "structured_output": {"text": text, "tool_calls": [{"name": n, "arguments": a} for n, a in calls]},
            "usage": {"input_tokens": 2, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 100, "output_tokens": 7}, **more}


@pytest.fixture
def fake(monkeypatch):
    """The answers of the fake program, and what each call got."""
    answers, seen = [], []

    def run(args, *, input, cwd, env, **kw):
        seen.append({"args": args, "chat": json.loads(input), "env": env, "files": [p.name for p in Path(cwd).iterdir()],
                     "system": Path(args[args.index("--system-prompt-file") + 1]).read_text("utf-8")})
        out = answers.pop(0)
        if isinstance(out, BaseException):
            raise out
        return subprocess.CompletedProcess(args, 0, out if isinstance(out, bytes) else json.dumps(out).encode(), b"some stderr")

    monkeypatch.setattr(claude_code.subprocess, "run", run)
    return answers, seen


LLM = ClaudeCodeChat(model="sonnet", max_tokens=500, program="claude")


def test_a_tool_loop_runs_our_tools_and_sends_the_results_back(fake):
    answers, seen = fake
    answers += [ok("I click.", ("click", {"uid": "1_4"})), ok("Done.")]
    out = create_agent(LLM, [click], system_prompt="You test.").invoke({"messages": [HumanMessage("שלום, click it")]})["messages"]
    assert [m.text for m in out] == ["שלום, click it", "I click.", "clicked 1_4", "Done."]
    assert seen[0]["chat"] == [{"role": "user", "content": "שלום, click it"}]
    call, result = seen[1]["chat"][1:]
    assert call["tool_calls"][0]["arguments"] == {"uid": "1_4"}
    assert result == {"role": "tool", "content": "clicked 1_4", "tool_call_id": call["tool_calls"][0]["id"]}
    assert seen[0]["system"].startswith("You test.") and "Click one element." in seen[0]["system"]
    assert out[1].usage_metadata["input_tokens"] == 132 and out[1].usage_metadata["total_tokens"] == 139
    assert out[1].usage_metadata["input_token_details"] == {"cache_read": 30, "cache_creation": 100}


def test_claude_code_gets_no_tools_no_settings_no_project_files_and_no_key(fake, monkeypatch):
    answers, seen = fake
    answers.append(ok("x"))
    for name in claude_code.KEY_VARS:
        monkeypatch.setenv(name, "secret")
    LLM.bind_tools([click]).invoke("hi")
    args = seen[0]["args"]
    assert args[args.index("--tools") + 1] == ""
    assert {"--strict-mcp-config", "--safe-mode", "--no-session-persistence"} <= set(args)
    assert seen[0]["files"] == ["system.txt"]
    assert not set(claude_code.KEY_VARS) & set(seen[0]["env"])
    assert seen[0]["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "500"


@pytest.mark.parametrize("choice, least", [(None, 0), ("auto", 0), ("any", 1)])
def test_a_needed_tool_call_is_in_the_answer_schema(fake, choice, least):
    answers, seen = fake
    answers.append(ok("x"))
    LLM.bind_tools([click], tool_choice=choice).invoke("hi")
    calls = json.loads(seen[0]["args"][seen[0]["args"].index("--json-schema") + 1])["properties"]["tool_calls"]
    assert calls["minItems"] == least and calls["items"]["properties"]["name"]["enum"] == ["click"]


def test_without_tools_the_answer_is_plain_text(fake):
    answers, seen = fake
    answers.append({"is_error": False, "result": '{"tasks": []}', "usage": {}})
    assert LLM.invoke([SystemMessage("Plan."), HumanMessage("page")]).text == '{"tasks": []}'
    assert "--json-schema" not in seen[0]["args"] and seen[0]["system"] == "Plan."


@pytest.mark.parametrize("answer, kind, text", [
    ({"is_error": True, "api_error": "no_credential", "result": "Not logged in"}, ClaudeCodeStop, "/login"),
    ({"is_error": True, "api_error_status": 429, "result": "You've hit your limit"}, ClaudeCodeStop, "hit your limit"),
    ({"is_error": True, "api_error_status": 404, "result": "no model x"}, ClaudeCodeStop, "no model x"),
    ({"is_error": True, "api_error": "max_output_tokens", "result": "..."}, ModelError, "raise --max-tokens"),
    ({"is_error": True, "api_error_status": 500, "result": "server error"}, ModelError, "server error"),
    ({"is_error": False, "result": "no object", "usage": {}}, ModelError, "no structured answer"),
    (b"not json", ModelError, "some stderr"),
    (subprocess.TimeoutExpired("claude", 1), ModelError, "no answer in"),
    (FileNotFoundError(2, "No such file"), ModelError, "could not start"),
])
def test_each_failure_is_one_clear_error(fake, answer, kind, text):
    fake[0].append(answer)
    with pytest.raises(ModelError, match=text) as info:
        LLM.bind_tools([click]).invoke("hi")
    assert type(info.value) is kind


def test_make_llm_needs_the_program_and_no_temperature(monkeypatch):
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="not installed"):
        make_llm("sonnet", None, max_tokens=10, temperature=None, provider="claude-code")
    with pytest.raises(ValueError, match="--temperature"):
        make_llm("sonnet", None, max_tokens=10, temperature=0.5, provider="claude-code")
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: "C:/x/claude.exe")
    llm = make_llm("sonnet", None, max_tokens=10, temperature=None, provider="claude-code")
    assert (llm.model, llm.max_tokens, llm.program) == ("sonnet", 10, "C:/x/claude.exe")
