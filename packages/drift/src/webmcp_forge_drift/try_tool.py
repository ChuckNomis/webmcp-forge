"""What a tool really is, and which of the page's requests belong to it. No browser.

`describe_tool` turns a manifest tool into the facts a card shows: its kind (`api_call`, `dom_simulation`, form, bridge),
whether it is consequential, where it is available, its steps or its request template, where each value of the
template came from, and a short input schema. `group_requests` sorts the requests of one call into three lists:

- **sent**: the request the loader itself made for this call (an `api_call`'s fetch, a form's submit, a plan `request`);
- **reaction**: same-site requests that followed the tool's click or fill (the site's own script reacting);
- **background**: other hosts (pixels, trackers, chat), shown as a count.

A request's `initiator` comes from the Chrome DevTools Protocol (`Network.requestWillBeSent`, see `try_run.py`):
`"loader"` when the top frame of the script stack that started it is the loader's script, `"loader-below"` when the loader is
somewhere lower in the stack (the loader clicked, and the site's handler sent it, or a site wrapper around `fetch` called
through from the loader), `"other"` for anything else.
"""
from __future__ import annotations

import json
import re
from typing import Any

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
MAX_SCHEMA_CHARS = 300


def _placeholders(*parts: Any) -> list[str]:
    found: list[str] = []
    for part in parts:
        text = part if isinstance(part, str) else json.dumps(part, ensure_ascii=False) if part is not None else ""
        for name in PLACEHOLDER_RE.findall(text):
            if name not in found:
                found.append(name)
    return found


def _schema_text(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    required = set(schema.get("required") or [])
    props = schema.get("properties") or {}
    if not props:
        return "no input"
    parts = []
    for name, prop in props.items():
        kind = prop.get("type", "any") if isinstance(prop, dict) else "any"
        if isinstance(prop, dict) and prop.get("enum"):
            kind += " " + "|".join(str(v) for v in prop["enum"][:6]) + ("|..." if len(prop["enum"]) > 6 else "")
        parts.append(f"{name}: {kind}" + (" (required)" if name in required else ""))
    text = ", ".join(parts)
    return text if len(text) <= MAX_SCHEMA_CHARS else text[: MAX_SCHEMA_CHARS - 3] + "..."


def request_template(request: dict[str, Any]) -> str:
    query = request.get("query")
    shown = request.get("path", "")
    if isinstance(query, dict) and query:
        shown += "?" + "&".join(f"{k}={v}" for k, v in query.items())
    text = f"{request.get('method', 'GET')} {shown}"
    if request.get("body") is not None:
        text += " body " + json.dumps(request["body"], ensure_ascii=False, separators=(",", ":"))
    return text


def describe_tool(tool: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    action = tool.get("action") or {}
    kind = action.get("type", "?")
    info: dict[str, Any] = {"kind": kind, "consequential": bool(tool.get("consequential")),
                            "available_on": tool.get("available_on"), "schema": _schema_text(tool.get("input_schema"))}
    if kind == "dom_simulation":
        info["steps"] = [" ".join(str(x) for x in (s.get("op"), s.get("selector"), ("= " + str(s["value"])) if "value" in s else None) if x)
                         for s in action.get("steps", []) if isinstance(s, dict)]
    elif kind == "api_call":
        request = action.get("request") or {}
        info["request"] = request_template(request)
        info["sources"] = {name: ("the input" if name in args else "not in the input (the loader or the page supplies it, or it stays empty)")
                           for name in _placeholders(request.get("path"), request.get("query"), request.get("body"))}
    elif kind == "declarative_form":
        info["steps"] = [f"form {action.get('form_selector')}"] + [f"field {name} = {sel}" for name, sel in (action.get("fields") or {}).items()]
    elif kind == "bridge_call":
        info["steps"] = [f"window.__toolBridge.{action.get('method')}(...)"]
    return info


def group_requests(requests: list[dict[str, Any]], kind: str, request_path: str | None = None) -> list[dict[str, Any]]:
    """The same requests, each with a `group`: `sent`, `reaction` or `background`.

    `kind` is the tool's action type, or `"request"` for a plan `request` entry (then `request_path` is its path)."""
    out = []
    first_done = False       # a plan request and a form submit are one request: the first one that fits; later ones are the site's
    for r in requests:
        if r.get("other_host"):
            group = "background"
        elif kind == "request":
            group = "sent" if not first_done and request_path and r.get("path", "").split("?")[0] == request_path.split("?")[0] else "reaction"
            first_done = first_done or group == "sent"
        elif r.get("initiator") == "loader":
            group = "sent"
        elif r.get("initiator") == "loader-below" and kind in ("api_call", "bridge_call") and r.get("type") in ("fetch", "xhr"):
            group = "sent"        # a site wrapper around fetch, called by the loader
        elif kind == "declarative_form" and r.get("type") == "document" and not first_done:
            group = "sent"        # the loader submitted the form
            first_done = True
        else:
            group = "reaction"
        out.append({**r, "group": group, "refused": "BLOCKED_BY_CLIENT" in str(r.get("failed", ""))})
    return out
