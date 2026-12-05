"""An `api_call` tool that needs no page state is offered on every page, by code (#325).

In WebMCP an agent sees only the tools of the page it is on. On golden the model wrote
`join_waitlist` (POST /api/waitlist) with `available_on: ["/reserve"]`, because the scan saw the
request there. The call works from any page, but an agent on `/` did not see the tool and had to
find `/reserve` first (the bench, #322: 22k tokens instead of 5k):

    join_waitlist: available_on ["/reserve"]  ->  (none: offered on every page)

The rule, for each `api_call` tool with `available_on`:

- It needs no page state: no `request.csrf` (the page token, read at call time from a cookie, a
  `<meta>` or a hidden input of the page) and no `request.auth` (the login pass, which can be read
  from the page too). Such a tool keeps its routes. Code writes both later (auth_draft's add_csrf and
  add_auth in agent._with_scan), so they are derived here first, on the one-tool draft.
- It must add no error: the tool is checked alone by the validator (`validate_scan_result` on a
  one-tool draft, `whole_draft=False`) with and without the routes, as form_routes.py does.
- Each change gets a review note that starts with `code: ` (validate.CODE_NOTE).

It runs in `fix_draft` after form_routes.py.
"""

from __future__ import annotations

import copy
from typing import Any, TypeVar

from pydantic import BaseModel

from webmcp_forge_schema import validate_doc

from .auth_draft import add_auth, add_csrf
from .family_routes import _one_tool_draft
from .route_text import readable
from .site_index import SiteIndex
from .validate import CODE_NOTE, validate_scan_result

Answer = TypeVar("Answer", bound=BaseModel)


def needs_no_page(tool: dict[str, Any]) -> bool:
    """True for an api_call tool with `available_on` that reads nothing from the page."""
    action = tool.get("action") or {}
    request = action.get("request") or {}
    return (action.get("type") == "api_call" and "available_on" in tool and isinstance(request, dict)
            and "csrf" not in request and not request.get("auth"))


def fix_api_routes(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Remove `available_on` from such tools of a draft (`manifest.tools`) or a unit's answer (`tools`) in
    place; return the review notes (also added to its `review_notes`)."""
    manifest = doc.get("manifest") or {}
    tools = manifest["tools"] if "manifest" in doc else doc.get("tools") or []
    doc.setdefault("review_notes", [])
    origin: str | None = None
    notes: list[str] = []
    for tool in tools:
        if not needs_no_page(tool):
            continue
        origin = origin or SiteIndex(site_map).origin
        draft = _one_tool_draft(copy.deepcopy(tool), doc.get("evidence") or {}, doc["review_notes"], site_map,
                                origin, manifest.get("auth"))
        if validate_doc("scan-result", draft):
            continue  # not a well-formed tool: the validator says why, code changes nothing
        # code writes csrf and auth after fix_draft (agent._with_scan): decide on the request the loader runs
        add_csrf(draft, site_map)
        add_auth(draft, site_map)
        if not needs_no_page(draft["manifest"]["tools"][0]):
            continue
        errors = set(validate_scan_result(draft, site_map, whole_draft=False))
        candidate = copy.deepcopy(draft)
        del candidate["manifest"]["tools"][0]["available_on"]
        if not set(validate_scan_result(candidate, site_map, whole_draft=False)) <= errors:
            continue  # offered everywhere it would add an error: the routes stay
        routes = tool.pop("available_on")
        shown = ", ".join(readable(r) or r if isinstance(r, str) else str(r) for r in routes or [])
        notes.append(f"{CODE_NOTE}{tool['name']}: available_on {shown or '(empty)'} removed, so it is offered on "
                     "every page: the request reads nothing from the page (no page token, no login pass)")
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def fix_answer_api_routes(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_api_routes(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
