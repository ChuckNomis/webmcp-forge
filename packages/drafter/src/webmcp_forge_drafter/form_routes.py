"""A form tool's `available_on` from the pages its form was seen on, by code (#442).

On golden the model wrote `reserve_table` (a `declarative_form` on `#reserve-form`) without
`available_on`, so the loader offered it on every page. An agent on the home page called it, got
"form not found on this page" and had to find `/reserve` by itself. The site map already says where
the form is:

    forms: [{"id": "f9", "page_id": "p6", "css_selector": "#reserve-form"}]   p6 = /reserve
    reserve_table: available_on (none)  ->  ["/reserve"]

The rule, for each `declarative_form` tool with no `available_on`. It is strict on purpose: a route
too few takes a working tool away, so code writes routes only when the site map is clear.

- Only a form selector that is one id (`#reserve-form`). The scanner names a form without an id by
  what is in it, and that name can differ from page to page (golden's footer newsletter form is
  `form:has([name="email"])` on `/` and `form:has(#newsletter-email)` elsewhere), so pages found by
  such a name are not all the pages of the form.
- Routes: the `route_template` of every page with a form whose `css_selector` (or `selector`) is that
  id, in site-map order, each once. A template route (`/menu/{slug}`) is never written: one page of
  it with the form does not say every page has it.
- Left as it is (offered on every page) when no such form was seen, when it is on more than half of
  the site map's pages (a shared form, such as one in the footer: pages the crawl never reached
  likely have it too), or when it is on more than MAX_ROUTES routes.
- It must add no error: the tool is checked alone by the validator (`validate_scan_result` on a
  one-tool draft, `whole_draft=False`) with and without the routes, as family_routes.py does.
- Each change gets a review note that starts with `code: ` (validate.CODE_NOTE).

It runs in `fix_draft` before the family routes, so two sibling pages with the same form
(`/jobs/a/`, `/jobs/b/`) then become one family route there.
"""

from __future__ import annotations

import copy
import re
from typing import Any, TypeVar

from pydantic import BaseModel

from webmcp_forge_schema import validate_doc

from .family_routes import _one_tool_draft
from .route_text import readable
from .site_index import SiteIndex
from .validate import CODE_NOTE, validate_scan_result

Answer = TypeVar("Answer", bound=BaseModel)

MAX_ROUTES = 10
ID_SELECTOR = re.compile(r"#[A-Za-z][\w-]*")


def _form_pages(site_map: dict[str, Any]) -> dict[str, list[str]]:
    """Each form selector of the site map, and the ids of the pages it was seen on (each once)."""
    index: dict[str, list[str]] = {}
    for form in site_map.get("forms") or []:
        for sel in {form.get("css_selector"), form.get("selector")} - {None}:
            pages = index.setdefault(sel, [])
            if form.get("page_id") not in pages:
                pages.append(form.get("page_id"))
    return index


def form_routes(tool: dict[str, Any], site_map: dict[str, Any],
                index: dict[str, list[str]] | None = None) -> list[str] | None:
    """The routes a form tool without `available_on` should get, or None to leave it as it is."""
    action = tool.get("action") or {}
    selector = action.get("form_selector")
    if (action.get("type") != "declarative_form" or "available_on" in tool or not isinstance(selector, str)
            or not ID_SELECTOR.fullmatch(selector)):
        return None
    pages = {p["id"]: p for p in site_map["pages"]}
    seen = [pid for pid in (index if index is not None else _form_pages(site_map)).get(selector, []) if pid in pages]
    routes = list(dict.fromkeys(pages[pid]["route_template"] for pid in seen))
    if (not routes or any("{" in r for r in routes) or len(seen) * 2 > len(pages)
            or len(routes) > MAX_ROUTES):
        return None
    return routes


def fix_form_routes(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Fill `available_on` of the form tools of a draft (`manifest.tools`) or a unit's answer (`tools`) in
    place; return the review notes (also added to its `review_notes`)."""
    manifest = doc.get("manifest") or {}
    tools = manifest["tools"] if "manifest" in doc else doc.get("tools") or []
    doc.setdefault("review_notes", [])
    origin: str | None = None
    notes: list[str] = []
    index = _form_pages(site_map)       # built once per call, not once per tool
    for tool in tools:
        routes = form_routes(tool, site_map, index)
        if routes is None:
            continue
        origin = origin or SiteIndex(site_map).origin
        draft = _one_tool_draft(copy.deepcopy(tool), doc.get("evidence") or {}, doc["review_notes"], site_map,
                                origin, manifest.get("auth"))
        if validate_doc("scan-result", draft):
            continue  # not a well-formed tool: the validator says why, code changes nothing
        errors = set(validate_scan_result(draft, site_map, whole_draft=False))
        candidate = copy.deepcopy(draft)
        candidate["manifest"]["tools"][0]["available_on"] = routes
        if not set(validate_scan_result(candidate, site_map, whole_draft=False)) <= errors:
            continue  # the routes would add an error: offered on every page, as the model wrote it
        tool["available_on"] = routes
        notes.append(f"{CODE_NOTE}{tool['name']}: available_on {', '.join(readable(r) or r for r in routes)}, the "
                     f"pages where its form {tool['action']['form_selector']} was seen (it had none, so it was "
                     "offered on pages without the form)")
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def fix_answer_form_routes(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_form_routes(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
