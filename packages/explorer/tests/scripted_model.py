"""Test helpers for the graph: a scripted chat model, fake browser tools and a fake recorder.

Not named fakes.py: drafter/tests has a fakes.py, and pytest imports test folders
without packages, so two modules called `fakes` would clash.
"""
from __future__ import annotations

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool

from webmcp_forge_explorer.mcp import ALLOWED_TOOLS, SAFE_ARGS
from webmcp_forge_explorer.recorder import FlowRecording


def run_async(coro, timeout: float = 120):
    """asyncio.run on a worker thread. In a full test run the shared sync Playwright of the
    browser suites holds an event loop on the main thread, and asyncio.run refuses to start there."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result(timeout=timeout)


class ScriptedChatModel(BaseChatModel):
    """Returns canned AIMessages in order and records every message list it was sent."""
    responses: list[AIMessage]
    calls: list[list[BaseMessage]] = []
    bound_tools: list[Any] = []      # the tools of the last bind_tools
    bind_count: int = 0
    cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedChatModel":
        self.bound_tools = list(tools)
        self.bind_count += 1
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None,
                  **kwargs: Any) -> ChatResult:
        self.calls.append(list(messages))
        if self.cursor >= len(self.responses):
            raise AssertionError("ScriptedChatModel ran out of responses")
        message = self.responses[self.cursor]
        self.cursor += 1
        return ChatResult(generations=[ChatGeneration(message=message)])


def call(name: str, args: dict[str, Any], tokens: int = 0) -> AIMessage:
    msg = AIMessage(content="", tool_calls=[{"name": name, "args": args,
                                             "id": f"call_{uuid.uuid4().hex[:8]}"}])
    if tokens:
        msg.usage_metadata = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return msg


def say(text: str, tokens: int = 0) -> AIMessage:
    msg = AIMessage(content=text)
    if tokens:
        msg.usage_metadata = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return msg


def fake_browser_tools(snapshot: str = "Home page. Links: Shop, Contact.",
                       log: list | None = None) -> list:
    """One async tool per allowlisted DevTools name; each answers a string and is logged.

    Like the real MCP tools, the arguments are a JSON schema (the keys of mcp.SAFE_ARGS), so any
    argument the model sends reaches the tool: the argument gate in explore must stop bad ones."""
    log = log if log is not None else []

    def make(name: str):
        async def run(**kwargs) -> str:
            log.append((name, dict(kwargs)))
            if name == "navigate_page":
                return f"navigated to {kwargs.get('url')}"
            return snapshot if name == "take_snapshot" else f"{name} ok"
        schema = {"type": "object", "properties": {k: {} for k in sorted(SAFE_ARGS[name])}}
        description = "Open a URL." if name == "navigate_page" else f"Fake {name}."
        return StructuredTool.from_function(coroutine=run, name=name, description=description,
                                            args_schema=schema, infer_schema=False)

    return [make(n) for n in ALLOWED_TOOLS]


def step(sid, kind="fill", page="p1", request_ids=(), sel="input#email"):
    return {"id": sid, "page_id": page, "kind": kind, "css_selector": sel, "label": "",
            "value": "", "request_ids": list(request_ids), "navigated_to": None}


def request(rid, method="POST", path="/api/order", trig="step:s1", role="write"):
    return {"id": rid, "method": method, "url": "http://shop.test" + path, "path_template": path,
            "query": {}, "request_headers": {}, "content_type": None, "request_body_sample": None,
            "status": 200, "response_sample": None,
            "inferred_schema": {"request": None, "response": None},
            "triggered_by": trig, "auth_required": False, "role": role}


class FakeRecorder:
    """Stands in for Recorder: canned pages/steps/requests and flow recordings."""

    def __init__(self, pages=None, steps=None, requests=None, recs=None, stop=None):
        self._pages = pages if pages is not None else [{"id": "p1", "url": "http://shop.test/"}]
        self._steps = steps or []
        self._requests = requests or []
        self.recs = list(recs or [])
        self.stop = stop
        self.card_field_seen = bool(stop and stop.startswith("card field"))
        self.started: list[str] = []

    def mark_flow_start(self, name):
        self.started.append(name)

    def mark_flow_end(self):
        if self.recs:
            return self.recs.pop(0)
        return FlowRecording(name=self.started[-1] if self.started else "flow",
                             steps=list(self._steps), requests=list(self._requests))

    def end_flow_unless(self, refuse):
        rec = self.recs[0] if self.recs else FlowRecording(
            name=self.started[-1] if self.started else "flow", steps=list(self._steps),
            requests=list(self._requests))
        why = refuse(rec)
        if why is None and self.recs:
            self.recs.pop(0)
        return rec, why

    def stop_reason(self):
        return self.stop

    def pages(self):
        return list(self._pages)

    def steps(self):
        return list(self._steps)

    def requests(self):
        return list(self._requests)
