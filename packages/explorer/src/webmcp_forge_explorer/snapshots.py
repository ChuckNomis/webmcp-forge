"""Only the newest page snapshot goes to the model (#356).

Every model call of a task sends the whole chat again, and a page snapshot of a big site is 12k
to 19k characters. On Springfield run 3 the parking task's chat grew from 3k to 106k characters
over 30 calls, mostly old copies of the page. Before each call, `OldSnapshotsMiddleware` replaces
every snapshot but the newest with one line:

    ## Latest page snapshot\nuid=1_0 RootWebArea "Parking" url="https://x/parking"\n...
    -> (old page snapshot of /parking removed; call take_snapshot to see the page again)

Only what the model is sent changes: the chat the explore node keeps (its transcript, its token
count) is the full one.
"""
import re
from urllib.parse import urlsplit

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import BaseMessage, ToolMessage

MARK = "## Latest page snapshot"   # how chrome-devtools-mcp 1.12.0 starts a snapshot in an answer
_URL = re.compile(r'url="([^"]*)"')


def _trim(text: str) -> str:
    """Every snapshot section of the text replaced by one line; a later other section stays."""
    start = text.find(MARK)
    while start >= 0:
        end = text.find("\n## ", start + len(MARK))
        end = len(text) if end < 0 else end
        found = _URL.search(text, start, end)
        try:
            where = (urlsplit(found.group(1)).path or "/") if found else "the page"
        except ValueError:
            where = "the page"
        line = f"(old page snapshot of {where} removed; call take_snapshot to see the page again)"
        text = text[:start] + line + text[end:]
        start = text.find(MARK, start + len(line))
    return text


def _has_snapshot(message: BaseMessage) -> bool:
    return isinstance(message, ToolMessage) and MARK in str(message.content)


def _trimmed(message: ToolMessage) -> ToolMessage:
    content = message.content
    if isinstance(content, str):
        content = _trim(content)
    else:
        content = [_trim(b) if isinstance(b, str)
                   else {**b, "text": _trim(b["text"])} if isinstance(b, dict) and isinstance(b.get("text"), str)
                   else b for b in content]
    return message.model_copy(update={"content": content})


def drop_old_snapshots(messages: list[BaseMessage]) -> list[BaseMessage]:
    """A new list: every tool answer with a page snapshot, except the newest, has it replaced by
    one line. Other messages, and the input list, are not changed. Pure."""
    with_snapshot = [i for i, m in enumerate(messages) if _has_snapshot(m)]
    old = set(with_snapshot[:-1])
    return [_trimmed(m) if i in old else m for i, m in enumerate(messages)]


class OldSnapshotsMiddleware(AgentMiddleware):
    """Sends the model the chat with only its newest page snapshot (create_agent middleware)."""

    def wrap_model_call(self, request, handler):
        return handler(request.override(messages=drop_old_snapshots(request.messages)))

    async def awrap_model_call(self, request, handler):
        return await handler(request.override(messages=drop_old_snapshots(request.messages)))
