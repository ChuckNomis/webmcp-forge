"""A POST the owner lists in `read_posts` gets its fixed path and no Allow? box, by code.

On a real site the scan saw `/wp-content/themes/<theme>/api/` and the route template made the theme
name an id, so the model wrote the path with an input:

    search_site: POST /wp-content/themes/{{themesid}}/api/  (input themesid, enum ["<theme>"])
              -> POST /wp-content/themes/<theme>/api/      (no themesid, no Allow? box)

A path with a placeholder is never a listed read (`read_post_call`), so the tool asked "Allow?" for each
search. The rule, for each `api_call` POST tool with a `{{placeholder}}` in its path:

- Each placeholder of the path stands for one path segment. Exactly one listed path fits, and with it
  `read_post_call` says the request is a listed read (body entries included).
- A placeholder that only the path uses leaves the input schema.
- The tool becomes a read: `consequential` false, no `requires_end_user_approval`, no `approval`.
- It must add no error: the tool is checked alone, before and after, as api_routes.py does.
- Each change gets a review note that starts with `code: ` (validate.CODE_NOTE).

It runs in `fix_draft` before api_routes.py.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel

from webmcp_forge_schema.approval import read_post_call, site_read_posts
from webmcp_forge_schema.sites import split_target

from .family_routes import _one_tool_draft
from .site_index import SiteIndex
from .validate import CODE_NOTE, validate_scan_result

Answer = TypeVar("Answer", bound=BaseModel)

_SLOT = re.compile(r"\{\{(\w+)\}\}")


def _fixed_path(request: dict[str, Any], read_posts: tuple, site_url: str | None) -> str | None:
    """The one listed path the request's templated path fits, when the request is then a listed read."""
    origin, path = split_target(str(request.get("path") or ""))
    if str(request.get("method") or "").upper() != "POST" or not _SLOT.search(path) or "?" in path:
        return None
    pattern = _pattern(path)
    fits = {p for e in read_posts for p in [e if isinstance(e, str) else e.get("path")]
            if isinstance(p, str) and pattern.fullmatch(p)}
    if len(fits) != 1:
        return None
    fixed = (origin or "") + fits.pop()
    return fixed if read_post_call(request | {"path": fixed}, read_posts, site_url) else None


def _pattern(path: str) -> re.Pattern[str]:
    out, last = [], 0
    for m in _SLOT.finditer(path):
        out += [re.escape(path[last:m.start()]), "[^/?#]+"]
        last = m.end()
    return re.compile("".join(out) + re.escape(path[last:]))


def _as_read(tool: dict[str, Any], fixed: str) -> list[str]:
    """Change the tool in place; return the inputs it lost."""
    request = tool["action"]["request"]
    slots = set(_SLOT.findall(request["path"]))
    request["path"] = fixed
    tool["consequential"] = False
    tool.pop("requires_end_user_approval", None)
    tool.pop("approval", None)
    used = set(_SLOT.findall(json.dumps(tool["action"])))
    schema = tool.get("input_schema") or {}
    gone = sorted(s for s in slots - used if s in (schema.get("properties") or {}))
    for name in gone:
        del schema["properties"][name]
    if "required" in schema:
        schema["required"] = [r for r in schema["required"] if r not in gone]
    return gone


def fix_read_post_paths(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Fix such tools of a draft (`manifest.tools`) or a unit's answer (`tools`) in place; return the notes."""
    read_posts, site_url = site_read_posts(site_map)
    if not read_posts:
        return []
    manifest = doc.get("manifest") or {}
    tools = manifest["tools"] if "manifest" in doc else doc.get("tools") or []
    doc.setdefault("review_notes", [])
    origin: str | None = None
    notes: list[str] = []
    for tool in tools:
        action = tool.get("action") or {}
        if action.get("type") != "api_call" or not isinstance(action.get("request"), dict):
            continue
        fixed = _fixed_path(action["request"], read_posts, site_url)
        if not fixed:
            continue
        origin = origin or SiteIndex(site_map).origin
        draft = _one_tool_draft(copy.deepcopy(tool), doc.get("evidence") or {}, doc["review_notes"], site_map,
                                origin, manifest.get("auth"))
        errors = set(validate_scan_result(draft, site_map, whole_draft=False))
        candidate = copy.deepcopy(draft)
        old = action["request"]["path"]
        gone = _as_read(candidate["manifest"]["tools"][0], fixed)
        if not set(validate_scan_result(candidate, site_map, whole_draft=False)) <= errors:
            continue  # the read form would add an error: the model's tool stays
        _as_read(tool, fixed)
        lost = f"; input {', '.join(gone)} removed" if gone else ""
        notes.append(f"{CODE_NOTE}{tool['name']}: path {old} is {fixed}, a POST the owner lists in read_posts, "
                     f"so it needs no approval{lost}")
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def fix_answer_read_post_paths(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_read_post_paths(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
