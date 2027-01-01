"""`--provider claude-code` (#2): one `claude -p` call per model step. No test starts the real program."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from langchain.agents import create_agent
from langchain_core.exceptions import ModelError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from webmcp_forge_drafter import claude_code, cli, unit_flow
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

    def run(self, args, chat, folder, env):
        blocks = json.loads(chat)["message"]["content"]
        seen.append({"args": args, "chat": [json.loads(line) for b in blocks for line in b["text"].split("\n")], "blocks": blocks, "raw": chat, "env": env, "files": [p.name for p in Path(folder).iterdir()],
                     "system": Path(args[args.index("--system-prompt-file") + 1]).read_text("utf-8")})
        out = answers.pop(0)
        code = out.pop("exit", 0) if isinstance(out, dict) else 0
        if isinstance(out, BaseException):
            raise out
        if not isinstance(out, bytes):   # the real program prints other events before its result
            out = b'{"type": "system"}\n' + json.dumps({"type": "result", **out}).encode() + b"\n"
        return subprocess.CompletedProcess(args, code, out, b"some stderr")

    monkeypatch.setattr(ClaudeCodeChat, "_run", run)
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


def test_each_step_starts_with_the_same_blocks_as_the_step_before(fake):
    """#16: the cache finds old messages only when each one is its own block and does not change."""
    answers, seen = fake
    answers += [ok("", ("click", {"uid": "1"})), ok("", ("click", {"uid": "2"})), ok("Done.")]
    create_agent(LLM, [click], system_prompt="You test.").invoke({"messages": [HumanMessage("go")]})
    first, second, third = (s["blocks"] for s in seen)
    assert (len(first), len(second), len(third)) == (1, 3, 5)
    assert second[:1] == first and third[:3] == second


def test_the_results_of_many_calls_are_one_block(fake):
    """The cache looks back about 20 blocks only."""
    answers, seen = fake
    answers += [ok("", *[("click", {"uid": str(n)}) for n in range(30)]) for _ in range(2)] + [ok("Done.")]
    create_agent(LLM, [click], system_prompt="You test.").invoke({"messages": [HumanMessage("go")]})
    assert len(seen[1]["blocks"]) == 3 and len(seen[2]["blocks"]) == 5
    assert seen[2]["blocks"][:3] == seen[1]["blocks"]
    assert [m["content"] for m in seen[1]["chat"][2:]] == [f"clicked {n}" for n in range(30)]


def test_the_input_is_one_line_for_any_text(fake):
    answers, seen = fake
    answers.append(ok("x"))
    LLM.invoke("a\nb\u2028c\ud800")   # Node also ends a line at U+2028; a half surrogate is not valid UTF-8
    assert seen[0]["raw"].isascii() and seen[0]["raw"].count(b"\n") == 1 and seen[0]["raw"].endswith(b"\n")
    assert seen[0]["chat"][0]["content"] == "a\nb\u2028c?"


def test_claude_code_gets_no_tools_no_settings_no_project_files_and_no_key(fake, monkeypatch):
    answers, seen = fake
    answers.append(ok("x"))
    for name in claude_code.KEY_VARS:
        monkeypatch.setenv(name, "secret")
    LLM.bind_tools([click]).invoke("hi")
    args = seen[0]["args"]
    assert args[args.index("--tools") + 1] == ""
    assert {"--strict-mcp-config", "--safe-mode", "--no-session-persistence", "--verbose"} <= set(args)
    assert args[args.index("--input-format") + 1] == args[args.index("--output-format") + 1] == "stream-json"
    assert json.loads(seen[0]["raw"])["type"] == json.loads(seen[0]["raw"])["message"]["role"] == "user"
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
    (b"", ModelError, "some stderr"),
    (ok("x", exit=9), ModelError, "exit 9.*some stderr"),
    ({"is_error": True, "api_error_status": 429, "result": "You've hit your limit", "exit": 1}, ClaudeCodeStop, "hit your limit"),
    ({"is_error": True, "subtype": "error_during_execution", "errors": ["bad start", "of a@example.com"]}, ModelError,
     "error_during_execution: bad start; of <email>"),
    (b'{"type": "system"}\n', ModelError, "some stderr"),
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


def test_an_error_text_hides_private_data_and_keeps_the_reason(fake):
    home = str(Path.home())
    fake[0].append({"is_error": True, "api_error_status": 429, "result":
                    f"You've hit your limit (dana.levi+x@example.com, org 0f1e2d3c-1234-4abc-8def-001122334455)\n"
                    f"key sk-ant-api03-Ab1 Bearer abc.d3f see HTTPS://u:pw@example.com/a?token=t1#x in {home}{os.sep}x.json "
                    "model claude-sonnet-4-5-20250929"})
    with pytest.raises(ClaudeCodeStop) as info:
        LLM.invoke("hi")
    assert str(info.value) == (
        "claude-code stopped: You've hit your limit (<email>, org <hidden>) key <hidden> <hidden> "
        f"see HTTPS://example.com/a in ~{os.sep}x.json model claude-sonnet-4-5-20250929")


def test_a_private_value_at_the_cut_is_hidden_before_the_cut():
    assert "dana" not in claude_code._error_text("x" * 7 + " " + "y " * 143 + "dana@example.com")


@pytest.mark.parametrize("text, shown", [
    ("id 12345678901234567890123456789012", "id <hidden>"),
    ("token abcdefghijklmnopqrstuvwxyzabcdef", "token <hidden>"),
    ("Bearer authentication is required", "Bearer authentication is required"),
])
def test_opaque_values_are_hidden_and_plain_words_stay(text, shown):
    assert claude_code._error_text(text) == shown


@pytest.fixture
def hangs(monkeypatch):
    """A real process that hangs, with a child that holds its pipes (as claude.cmd does): a new model and its started processes."""
    if os.name == "nt":
        code = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])"
    else:
        code = "import time; time.sleep(60)"
    started, popen = [], subprocess.Popen

    def start(args, **kw):
        if args[0] != "claude":
            return popen(args, **kw)   # taskkill
        started.append(popen([sys.executable, "-c", code], **kw))
        return started[-1]

    monkeypatch.setattr(claude_code.subprocess, "Popen", start)
    yield ClaudeCodeChat(model="sonnet", max_tokens=500, program="claude"), started
    assert started and all(p.poll() is not None for p in started)


def wait_for(started, seconds=20):
    end = time.monotonic() + seconds
    while not started and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(0.5)   # its child starts


def test_a_cancelled_async_call_ends_the_program(hangs):
    llm, started = hangs

    async def go():
        call = asyncio.create_task(llm.ainvoke("hi"))
        await asyncio.to_thread(wait_for, started)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

    begin = time.monotonic()
    asyncio.run(go())   # its end waits for the thread of the call
    assert time.monotonic() - begin < 30
    with pytest.raises(ModelError, match="was stopped"):
        llm.invoke("again")
    assert len(started) == 1


def test_the_time_limit_ends_the_program_and_its_child(hangs, monkeypatch):
    monkeypatch.setattr(claude_code, "TIMEOUT_S", 1)
    begin = time.monotonic()
    with pytest.raises(ModelError, match="no answer in 1 s"):
        hangs[0].invoke("hi")
    assert time.monotonic() - begin < 30


def test_ctrl_c_in_the_unit_flow_ends_the_running_unit_and_starts_no_other(hangs, monkeypatch, tmp_path, capsys):
    llm, started = hangs
    real, asked = unit_flow.run_to_answer, []

    def run_to_answer(agent, messages, limit, *, answer_tool, **kw):
        if answer_tool == "SiteSummary":
            return {"structured_response": unit_flow.SiteSummary.model_construct(summary="A site.", site_kinds=[])}, []
        asked.append(answer_tool)
        return real(agent, messages, limit, answer_tool=answer_tool, **kw)

    def ctrl_c(*args, **kw):
        wait_for(started)
        raise KeyboardInterrupt

    monkeypatch.setattr(unit_flow, "run_to_answer", run_to_answer)
    monkeypatch.setattr(unit_flow, "wait", ctrl_c)
    site_map = Path(__file__).parents[2] / "schema" / "examples" / "site-map.restful-booker.json"
    begin = time.monotonic()
    assert cli.main([str(site_map), "--provider", "claude-code", "--model", "sonnet", "--parallel", "1", "--out", str(tmp_path)],
                    llm_factory=lambda *a, **k: llm) == 1
    assert time.monotonic() - begin < 30 and len(asked) == len(started) == 1
    assert "stopped by Ctrl+C" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*.json"))
