"""What a chat may keep when it is saved (state["transcripts"], explorer-transcript.json).

Example:
    redact_messages([AIMessage("", tool_calls=[{"name": "fill", "id": "a",
                                                "args": {"uid": "1_4", "value": "Hunter2!"}}])],
                    identity)
    # -> [{"role": "assistant", "content": 'calls fill({"uid": "1_4", "value": "<redacted>"})'}]

Rules (pure functions, nothing else is touched):
- fill / fill_form arguments, and any argument named value, text, password, secret or key in any
  browser tool, keep a string only when it is a fake identity value; anything else becomes
  "<redacted>". The agent's own tools (note, give_up, ...) are model-written text: their
  arguments are kept, and only get the redaction of every text below.
  A `key` that is a named, non-printing key (Enter, Tab, ArrowDown...) is kept.
- A value hidden that way is also replaced by "<redacted>" wherever it shows up again in the chat
  (a tool answer or an error that repeats it), when it has 3 or more characters.
- The answers of get_network_request and list_network_requests are not stored at all (the
  recorder's log has the facts, already redacted): "<network data not stored: N chars>".
- In every text: Cookie, Set-Cookie and Authorization headers (a `Name: ...` line or a JSON
  `"Name": "..."` pair) become "<header redacted>", card numbers "<card>", and URLs lose
  user:password@, token-like path parts and secret query values.
"""
from __future__ import annotations

import json
import re

from langchain_core.messages import BaseMessage

from webmcp_forge_explorer.identity import is_identity_value
from webmcp_forge_explorer.redact import redact_cards, redact_url, typed_forms

REDACTED = "<redacted>"
HEADER = "<header redacted>"
TYPING_TOOLS = ("fill", "fill_form")
SECRET_ARGS = ("value", "text", "password", "secret", "key")
NAMED_KEYS = frozenset({
    "Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowUp", "ArrowDown", "ArrowLeft",
    "ArrowRight", "Space", "Home", "End", "PageUp", "PageDown", "Insert", "Shift", "Control",
    "Alt", "Meta"})
MIN_TYPED = 3   # shorter typed values ("2", "ab") are too common to replace everywhere
NETWORK_TOOLS = ("get_network_request", "list_network_requests")
# The agent's own tools: their arguments are written by the model, not typed into the page, so they
# are not "typed values" (a note's text would otherwise hide itself everywhere). They still get
# redact_text, so a typed value they repeat is hidden.
OWN_TOOLS = ("start_flow", "end_flow", "read_text", "choose", "propose_tool", "same_as", "add_task", "give_up",
             "clear_site_data", "note")
_ROLES = {"human": "user", "ai": "assistant", "system": "system", "tool": "tool"}
_HEADER_RE = re.compile(r"(?i)\b(?:set-cookie|cookie|authorization)\s*:[^\n]*")
_JSON_HEADER_RE = re.compile(r'(?i)"(set-cookie|cookie|authorization)"\s*:\s*"(?:[^"\\]|\\.)*"')
_URL_RE = re.compile(r"https?://[^\s\"'<>()\]]+")


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b if isinstance(b, str) else b.get("text", "")
                         for b in content if isinstance(b, (str, dict)))
    return "" if content is None else str(content)


def redact_text(text: str, typed=frozenset()) -> str:
    """Typed values (longest first; also their JSON-escaped, plus- and percent-encoded forms,
    redact.typed_forms), headers, URLs and card numbers."""
    forms = set()
    for value in typed:
        forms |= typed_forms(value) | {value}
    for value in sorted(forms, key=len, reverse=True):
        text = text.replace(value, REDACTED)
    text = _JSON_HEADER_RE.sub(lambda m: f'"{m.group(1)}": "{HEADER}"', text)
    text = _HEADER_RE.sub(HEADER, text)
    text = _URL_RE.sub(_safe_url, text)
    return redact_cards(text)


def _safe_url(m: re.Match) -> str:
    try:
        return redact_url(m.group(0))
    except ValueError:   # "http://[bad" cannot be parsed: do not keep what it may hide
        return "<unreadable url>"


def _args(tool: str, args, identity: dict, typed: set, key: str | None = None):
    """Arguments with typed values hidden; each hidden value is added to `typed`."""
    if isinstance(args, dict):
        return {k: _args(tool, v, identity, typed, k) for k, v in args.items()}
    if isinstance(args, list):
        return [_args(tool, v, identity, typed, key) for v in args]
    if isinstance(args, str):
        name = (key or "").lower()
        hide = (tool in TYPING_TOOLS and key != "uid") or (name in SECRET_ARGS
                                                             and tool not in OWN_TOOLS)
        if name == "key" and args in NAMED_KEYS:
            hide = False
        if hide and not is_identity_value(identity, args):
            if len(args.strip()) >= MIN_TYPED:
                typed.add(args)
            return REDACTED
    return args


def typed_values(messages: list[BaseMessage], identity: dict) -> set[str]:
    """The values the chat's tool calls typed that are not fake identity values."""
    typed: set[str] = set()
    for m in messages:
        for c in getattr(m, "tool_calls", None) or []:
            _args(c["name"], c.get("args", {}), identity, typed)
    return typed


def redact_messages(messages: list[BaseMessage], identity: dict) -> list[dict]:
    """Messages as JSON dicts {"role", "content"} with nothing secret left in them."""
    names: dict[str, str] = {}   # tool call id -> tool name
    typed = typed_values(messages, identity)   # first: every typed value of the whole chat
    out = []
    for m in messages:
        content = _text(m.content)
        calls = getattr(m, "tool_calls", None) or []
        for c in calls:
            names[c.get("id") or ""] = c["name"]
        if m.type == "tool":
            tool = getattr(m, "name", None) or names.get(getattr(m, "tool_call_id", ""), "")
            if tool in NETWORK_TOOLS:
                content = f"<network data not stored: {len(content)} chars>"
        if calls:
            lines = [f"calls {c['name']}("
                     + json.dumps(_args(c["name"], c.get("args", {}), identity, set()),
                                  ensure_ascii=False)
                     + ")" for c in calls]
            content = "\n".join(([content] if content else []) + lines)
        out.append({"role": _ROLES.get(m.type, m.type), "content": redact_text(content, typed)})
    return out
