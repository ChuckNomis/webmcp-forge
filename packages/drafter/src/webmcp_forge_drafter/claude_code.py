"""`--provider claude-code`: each model step is one `claude -p` call, on the person's own Claude Code sign-in (#2).

Claude Code is only the model here. Its tools, MCP servers, skills, CLAUDE.md files and the person's own hooks are off,
so a page text that tries to give orders has nothing to use: the answer is text and tool calls, and our own code runs those.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.exceptions import ModelError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

TIMEOUT_S = 900
# With one of these set, Claude Code bills that key instead of the person's plan. `--provider anthropic` is for keys.
KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
FLAGS = ("--tools", "", "--strict-mcp-config", "--safe-mode", "--no-session-persistence", "--output-format", "json")
TOOLS_PROMPT = """

The input is the conversation so far, as a JSON list of messages. Write the next assistant message: `text` (it may be
empty) and `tool_calls`. The program runs the calls and sends their results in the next input. Each call has the
`name` of a tool below and `arguments`, an object that fits its `parameters`. The tools:
"""


class ClaudeCodeStop(ModelError):
    """No later call can work now: not signed in, no such model, or the plan's limit is reached."""


def _message(m: BaseMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": {"human": "user", "ai": "assistant"}.get(m.type, m.type), "content": str(m.text)}
    if isinstance(m, AIMessage) and m.tool_calls:
        out["tool_calls"] = [{"id": c["id"], "name": c["name"], "arguments": c["args"]} for c in m.tool_calls]
    if isinstance(m, ToolMessage):
        out["tool_call_id"] = m.tool_call_id
    return out


def _answer_schema(names: list[str], required: bool) -> dict[str, Any]:
    call = {"type": "object", "required": ["name", "arguments"],
            "properties": {"name": {"type": "string", "enum": names}, "arguments": {"type": "object"}}}
    return {"type": "object", "required": ["text", "tool_calls"],
            "properties": {"text": {"type": "string"},
                           "tool_calls": {"type": "array", "items": call, "minItems": int(required)}}}


class ClaudeCodeChat(BaseChatModel):
    """shortcut: each call sends the whole chat again and only the system prompt is cached; use a stream-json session
    if long explorer runs use up the plan's limit too fast."""

    model: str
    max_tokens: int
    program: str

    @property
    def _llm_type(self) -> str:
        return "claude-code"

    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any) -> Any:
        return self.bind(tools=[convert_to_openai_tool(t)["function"] for t in tools], must_call=tool_choice in ("any", "required", True))

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, *,
                  tools: Sequence[dict[str, Any]] = (), must_call: bool = False, **kwargs: Any) -> ChatResult:
        system = "\n\n".join(str(m.text) for m in messages if isinstance(m, SystemMessage))
        chat = json.dumps([_message(m) for m in messages if not isinstance(m, SystemMessage)], ensure_ascii=False)
        args = [self.program, "-p", "--model", self.model, *FLAGS]
        if tools:
            system += TOOLS_PROMPT + json.dumps(list(tools), ensure_ascii=False)
            args += ["--json-schema", json.dumps(_answer_schema([t["name"] for t in tools], must_call))]
        env = {k: v for k, v in os.environ.items() if k not in KEY_VARS}
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(self.max_tokens)
        # An empty folder: no project files. The prompt goes in a file: a Windows command line holds 32,767 characters.
        with tempfile.TemporaryDirectory(prefix="webmcp-forge-", ignore_cleanup_errors=True) as folder:
            prompt = Path(folder) / "system.txt"
            prompt.write_text(system, "utf-8", errors="replace")
            try:
                done = subprocess.run([*args, "--system-prompt-file", str(prompt)], input=chat.encode("utf-8", "replace"),
                                      capture_output=True, cwd=folder, env=env, timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise ModelError(f"claude-code gave no answer in {TIMEOUT_S} s") from None
            except OSError as exc:
                raise ModelError(f"claude-code could not start: {exc.strerror}") from None
        answer = self._read(done)
        structured = answer.get("structured_output")
        if tools and not isinstance(structured, dict):
            raise ModelError("claude-code gave no structured answer")
        structured = structured or {"text": str(answer.get("result") or ""), "tool_calls": []}
        usage = answer.get("usage") or {}
        read, write = (usage.get(f"cache_{k}_input_tokens") or 0 for k in ("read", "creation"))
        tokens_in, tokens_out = (usage.get("input_tokens") or 0) + read + write, usage.get("output_tokens") or 0
        message = AIMessage(
            content=structured["text"],
            tool_calls=[{"name": c["name"], "args": c["arguments"], "id": f"call_{uuid4().hex}"}
                        for c in structured["tool_calls"]],
            usage_metadata={"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out,
                            "input_token_details": {"cache_read": read, "cache_creation": write}})
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _read(self, done: subprocess.CompletedProcess[bytes]) -> dict[str, Any]:
        """The JSON answer of `claude -p`, or an error with one line that says what to do."""
        try:
            answer = json.loads(done.stdout)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            why = " ".join(done.stderr.decode("utf-8", "replace").split())[:300]
            raise ModelError(f"claude-code gave no JSON answer (exit {done.returncode}): {why}")
        if not answer.get("is_error"):
            return answer
        why, status = " ".join(str(answer.get("result") or answer.get("subtype")).split())[:300], answer.get("api_error_status")
        if answer.get("api_error") == "max_output_tokens":
            raise ModelError(f"claude-code: the answer was longer than {self.max_tokens} tokens (webmcp-forge-draft: raise --max-tokens)")
        if answer.get("api_error") == "no_credential" or status == 401:
            raise ClaudeCodeStop(f"claude-code is not signed in: run `claude`, then /login ({why})")
        if status in (403, 404, 429):
            raise ClaudeCodeStop(f"claude-code stopped: {why}")
        raise ModelError(f"claude-code: {why}")


def make_claude_code(model_id: str, *, max_tokens: int, temperature: float | None) -> ClaudeCodeChat:
    if temperature is not None:
        raise ValueError("--temperature is not for --provider claude-code")
    program = shutil.which("claude")
    if not program:
        raise ValueError("the program `claude` is not installed or not on PATH (https://claude.com/claude-code)")
    return ClaudeCodeChat(model=model_id, max_tokens=max_tokens, program=program)
