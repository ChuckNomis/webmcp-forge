"""The plan file of `webmcp-forge-try`: which tools to run, in which order, on which page.

Example (a short one; the full example plan is `examples/golden-fork-local.try-plan.json`):

    [
      {"tool": "get_faq_tab", "page": "/faq", "args": {"tab": "Ordering"}, "note": "a plain read"},
      {"tool": "join_waitlist", "page": "/reserve", "args": {"name": "Sample Name", "phone": "0500000000", "party_size": 2}},
      {"request": {"method": "POST", "path": "/api/reset"}, "cleanup": true}
    ]

Each entry:

- `tool` (a tool name) or `request` (see below), one of the two. Only the tools named here ever run.
- `page`: where to run it, a path (`/menu`) or a full address on the same site. Left out: see try_check.py (the page of the entry before if the tool is available there, else a page found from the tool's `available_on`).
- `args`: the input object for the tool (default `{}`).
- `note`: a sentence shown in the report.
- `reload`: `true` opens the page again first (a fresh page, like a visitor who comes back). The same page is otherwise kept
  between entries that name it, so a cart that was filled is still filled.
- `cleanup`: `true` marks a clean-up step. Clean-up steps do not run in their place: all of them run at the end, in
  the order of the file, always, even when a tool before them failed. Use them to put things back (empty the cart).

A `request` is a plain fetch the page makes itself: `{"method": "GET" or "POST" ..., "path": "/cart.js", "body": {...}}`
(a path on the site, an optional JSON body; with `"encoding": "form"` a flat object sent urlencoded, as the manifest's
api_call does, #748). It is for the checks and the clean-up that no tool does ("is the cart empty?",
"clear it"). It goes through the same guard as everything else: a write needs `--allow-writes`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

from webmcp_forge_drift.permission import InputError

KNOWN_KEYS = {"tool", "request", "page", "args", "note", "reload", "cleanup"}
MAX_ENTRIES = 200
MAX_BYTES = 500_000
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
REQUEST_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


@dataclass(frozen=True)
class Entry:
    tool: str | None                     # a tool name, or None for a `request` entry
    page: str | None                     # path (+ query) on the site, None: the page of the entry before
    args: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    reload: bool = False
    cleanup: bool = False
    request: dict[str, Any] | None = None
    skip: str | None = None              # set by the plan check (try_check.py): why this entry is not run

    @property
    def title(self) -> str:
        return self.tool if self.tool is not None else f"{self.request['method']} {self.request['path']}"


def page_path(value: Any, what: str, site_url: str | None) -> str:
    """`/menu?x=1` from a path or a full address. A full address must be on `site_url` (when it is known)."""
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{what} must be a path like /menu or a full address on the site, got {value!r}")
    if "://" in value:
        try:
            parts = urlsplit(value)
            origin = f"{parts.scheme}://{parts.netloc}"
        except ValueError:
            raise InputError(f"{what} {value!r} is not a valid address") from None
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise InputError(f"{what} {value!r} must be a plain http(s) address")
        if site_url is not None and origin.lower() != site_url.lower():
            raise InputError(f"{what} {value!r} is not on the site {site_url}: a plan only touches one site")
        return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    if not re.fullmatch(r"/(?![/\\])\S*", value):
        raise InputError(f"{what} must be a path that starts with one /, got {value!r}")
    return value


def plan_origin(text: str | bytes) -> str | None:
    """The `scheme://host` of the first full address in the plan (the site when `--site` is not given), else None."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    for item in data if isinstance(data, list) else ():
        page = item.get("page") if isinstance(item, dict) else None
        if isinstance(page, str) and "://" in page:
            try:
                parts = urlsplit(page)
            except ValueError:
                return None
            return f"{parts.scheme}://{parts.netloc}"
    return None


def parse_plan(text: str | bytes, *, site_url: str | None = None) -> list[Entry]:
    """Read and check a plan. Raises `InputError` with one sentence about what is wrong. Entries are in file order."""
    if len(text) > MAX_BYTES:
        raise InputError(f"the plan is bigger than {MAX_BYTES} bytes")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise InputError(f"the plan is not valid JSON: {error}") from None
    if not isinstance(data, list) or not data:
        raise InputError("the plan must be a JSON list with at least one entry: [{\"tool\": ..., \"page\": ..., \"args\": {...}}]")
    if len(data) > MAX_ENTRIES:
        raise InputError(f"the plan has {len(data)} entries; the most is {MAX_ENTRIES}")
    entries: list[Entry] = []
    for number, item in enumerate(data, start=1):
        what = f"plan entry {number}"
        if not isinstance(item, dict):
            raise InputError(f"{what} must be an object")
        unknown = sorted(set(item) - KNOWN_KEYS)
        if unknown:
            raise InputError(f"{what} has unknown keys {unknown} (known: {sorted(KNOWN_KEYS)}): a typo would silently change the run")
        tool, request = item.get("tool"), item.get("request")
        if (tool is None) == (request is None):
            raise InputError(f"{what} needs exactly one of `tool` and `request`")
        if tool is not None and not (isinstance(tool, str) and TOOL_NAME_RE.fullmatch(tool)):
            raise InputError(f"{what}: `tool` must be a tool name, got {tool!r}")
        if request is not None:
            request = _request(request, what)
        args = item.get("args", {})
        if not isinstance(args, dict):
            raise InputError(f"{what}: `args` must be an object")
        note = item.get("note", "")
        if not isinstance(note, str):
            raise InputError(f"{what}: `note` must be text")
        for flag in ("reload", "cleanup"):
            if not isinstance(item.get(flag, False), bool):
                raise InputError(f"{what}: `{flag}` must be true or false")
        page = item.get("page")
        entries.append(Entry(tool=tool, page=None if page is None else page_path(page, f"{what}: `page`", site_url),
                             args=args, note=note, reload=bool(item.get("reload")), cleanup=bool(item.get("cleanup")), request=request))
    return entries


FORM_TYPE = "application/x-www-form-urlencoded;charset=UTF-8"   # what fetch sends with a URLSearchParams body


def form_text(body: dict[str, Any]) -> str:
    """A form body as the page's URLSearchParams writes it: 7.0 as 7, true, null (#748)."""
    return urlencode({k: v if isinstance(v, str) else json.dumps(int(v) if isinstance(v, float) and v.is_integer() else v)
                      for k, v in body.items()})


def _request(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {"method", "path", "body", "encoding"}:
        raise InputError(f"{what}: `request` must be an object with `method`, `path`, an optional `body` and `encoding`")
    method = str(value.get("method", "GET")).upper()
    if method not in REQUEST_METHODS:
        raise InputError(f"{what}: the request method must be one of {', '.join(REQUEST_METHODS)}")
    path = page_path(value.get("path"), f"{what}: the request `path`", None)
    if "://" in str(value.get("path")):
        raise InputError(f"{what}: the request `path` must be a path on the site, not a full address")
    body = value.get("body")
    if body is not None and not isinstance(body, (dict, list)):
        raise InputError(f"{what}: the request `body` must be a JSON object or list")
    encoding = value.get("encoding", "json")
    if encoding not in ("json", "form"):
        raise InputError(f"{what}: the request `encoding` must be json or form")
    if encoding == "form" and not (isinstance(body, dict) and all(not isinstance(v, (dict, list)) for v in body.values())):
        raise InputError(f"{what}: a request with encoding form needs a flat object `body`")
    return {"method": method, "path": path, **({"body": body} if body is not None else {}),
            **({"encoding": "form"} if encoding == "form" else {})}


def run_order(entries: list[Entry]) -> list[Entry]:
    """The order they run in: every normal entry in file order, then every clean-up entry in file order."""
    return [e for e in entries if not e.cleanup] + [e for e in entries if e.cleanup]
