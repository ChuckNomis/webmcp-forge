"""`--provider claude-code`: each model step is one `claude -p` call, on the person's own Claude Code sign-in (#2).

Claude Code is only the model here. Its tools, MCP servers, skills, CLAUDE.md files and the person's own hooks are off,
so a page text that tries to give orders has nothing to use: the answer is text and tool calls, and our own code runs those.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from langchain_core.exceptions import ModelError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import PrivateAttr

TIMEOUT_S = 900
# With one of these set, Claude Code bills that key instead of the person's plan. `--provider anthropic` is for keys.
KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
FLAGS = ("--tools", "", "--strict-mcp-config", "--safe-mode", "--no-session-persistence",
         "--input-format", "stream-json", "--output-format", "stream-json", "--verbose")
TOOLS_PROMPT = """

The input is the conversation so far: each line is one message, as JSON. Write the next assistant message:
`text` (it may be empty) and `tool_calls`. The program runs the calls and sends their results in the next input. Each call has the
`name` of a tool below and `arguments`, an object that fits its `parameters`. The tools:
"""


class ClaudeCodeStop(ModelError):
    """No later call can work now: not signed in, no such model, or the plan's limit is reached."""


_URL_USER = re.compile(r"(https?://)[^\s/@]+@", re.I)
_URL_REST = re.compile(r"(https?://[^\s?#\"']+)[?#][^\s\"']*", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_KEY = re.compile(r"\bsk-[\w-]+|\bBearer\s+(?=\S*\d)\S+", re.I)
_LONG = re.compile(r"[A-Za-z0-9_-]{20,}")


def _hide_long(m: re.Match[str]) -> str:
    """A token or an id has a part of 20+ characters, or of 8+ with letters and digits; "claude-sonnet-4-5-20250929" has none."""
    opaque = any(len(p) >= 20 or (len(p) >= 8 and re.search(r"\d", p) and re.search(r"[A-Za-z]", p))
                 for p in re.split(r"[-_]", m.group()))
    return "<hidden>" if opaque else m.group()


def _error_text(text: str) -> str:
    """One line of the program's own error text, without the private data it can hold (it goes to the terminal and to logs)."""
    home = r"[\\/]+".join(re.escape(p) for p in re.split(r"[\\/]+", str(Path.home())))
    text = re.sub(home + r"(?![\w.-])", "~", " ".join(text.split()), flags=re.I)
    text = _URL_REST.sub(r"\1", _URL_USER.sub(r"\1", text))
    return _LONG.sub(_hide_long, _KEY.sub("<hidden>", _EMAIL.sub("<email>", text)))[:300]


def _kill(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt" and proc.poll() is None:   # an npm install is a claude.cmd: the real program is its child
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    proc.kill()


def _message(m: BaseMessage) -> dict[str, Any]:
    out: dict[str, Any] = {"role": {"human": "user", "ai": "assistant"}.get(m.type, m.type), "content": str(m.text)}
    if isinstance(m, AIMessage) and m.tool_calls:
        out["tool_calls"] = [{"id": c["id"], "name": c["name"], "arguments": c["args"]} for c in m.tool_calls]
    if isinstance(m, ToolMessage):
        out["tool_call_id"] = m.tool_call_id
    return out


def _blocks(messages: list[BaseMessage]) -> list[dict[str, str]]:
    """One block for each message; tool results in a row share one, because the cache looks back about 20 blocks only."""
    out: list[dict[str, str]] = []
    before = None
    for m in messages:
        line = json.dumps(_message(m), ensure_ascii=False).encode("utf-8", "replace").decode()
        if m.type == before == "tool":
            out[-1]["text"] += "\n" + line
        else:
            out.append({"type": "text", "text": line})
        before = m.type
    return out


def _answer_schema(names: list[str], required: bool) -> dict[str, Any]:
    call = {"type": "object", "required": ["name", "arguments"],
            "properties": {"name": {"type": "string", "enum": names}, "arguments": {"type": "object"}}}
    return {"type": "object", "required": ["text", "tool_calls"],
            "properties": {"text": {"type": "string"},
                           "tool_calls": {"type": "array", "items": call, "minItems": int(required)}}}


class ClaudeCodeChat(BaseChatModel):
    """Each call sends the whole chat, in content blocks that stay the same, so the blocks of the call before come from the
    cache (#16). A changed message (the explorer's old page snapshots) is new text from that block on."""

    model: str
    max_tokens: int
    program: str
    _lock: Any = PrivateAttr(default_factory=threading.Lock)
    _running: set[Any] = PrivateAttr(default_factory=set)
    _stopped: bool = PrivateAttr(default=False)

    @property
    def _llm_type(self) -> str:
        return "claude-code"

    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any) -> Any:
        return self.bind(tools=[convert_to_openai_tool(t)["function"] for t in tools], must_call=tool_choice in ("any", "required", True))

    def stop_calls(self) -> None:
        """End every call that runs now and refuse later ones. A thread that waits for `claude` never sees a Ctrl+C."""
        with self._lock:
            self._stopped = True
            running = list(self._running)
        for proc in running:
            _kill(proc)

    def _run(self, args: list[str], chat: bytes, folder: str, env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
        with self._lock:
            if self._stopped:
                raise ModelError("claude-code was stopped")
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder, env=env)
            self._running.add(proc)
        with proc:
            try:
                out, err = proc.communicate(chat, timeout=TIMEOUT_S)
            except BaseException:   # the time limit, or a Ctrl+C in the main thread
                _kill(proc)
                raise
            finally:
                with self._lock:
                    self._running.discard(proc)
        return subprocess.CompletedProcess(args, proc.returncode, out, err)

    async def _agenerate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None,
                         **kwargs: Any) -> ChatResult:
        try:
            return await super()._agenerate(messages, stop, run_manager, **kwargs)
        except asyncio.CancelledError:   # Ctrl+C in the explorer: asyncio waits for the thread of the call
            self.stop_calls()
            raise

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None, *,
                  tools: Sequence[dict[str, Any]] = (), must_call: bool = False, **kwargs: Any) -> ChatResult:
        system = "\n\n".join(str(m.text) for m in messages if isinstance(m, SystemMessage))
        blocks = _blocks([m for m in messages if not isinstance(m, SystemMessage)])
        # ASCII only: `claude` reads lines, and Node also ends a line at U+2028.
        chat = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}).encode() + b"\n"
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
                done = self._run([*args, "--system-prompt-file", str(prompt)], chat, folder, env)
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
        """The last line of `claude -p`, its result, or an error with one line that says what to do."""
        try:
            answer = json.loads(done.stdout.splitlines()[-1])
        except (ValueError, IndexError):
            answer = None
        if not isinstance(answer, dict) or answer.get("type") != "result":
            why = _error_text(done.stderr.decode("utf-8", "replace"))
            raise ModelError(f"claude-code gave no JSON answer (exit {done.returncode}): {why}")
        if not answer.get("is_error"):
            if done.returncode:
                why = _error_text(done.stderr.decode("utf-8", "replace"))
                raise ModelError(f"claude-code failed after its answer (exit {done.returncode}): {why}")
            return answer
        errors = "; ".join(map(str, answer.get("errors") or []))
        reason = answer.get("result") or ": ".join(filter(None, [answer.get("subtype"), errors]))
        why, status = _error_text(str(reason)), answer.get("api_error_status")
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
