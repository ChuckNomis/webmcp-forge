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

A form tool that lists `available_on` and that the validator refuses because the form of another page it lists
has no field the tool fills (validate/declarative._other_page_field_errors: the chain-store site's contact form has a
subject list on the contact page only, and the loader refused the call on the branch pages) keeps only the routes
it listed that cover only native forms of that selector with every field (`full_form_routes`; a hidden field does
not count, the loader never fills one). Code only takes routes away, never adds one. It is kept only when that error goes and no
new error comes (the one-tool check), with a `code: ` review note.

A `dom_simulation` tool whose first step was recorded, but on none of the pages it lists, gets the pages where the
flows it cites recorded it (#6). The explorer gives a design the page where its flow started: a flow that starts on `/`, opens a show
and picks a quantity there gave `available_on: ["/"]` to a tool that starts with the quantity on `/show/{id}`. A page
counts as wrong only when the explorer worked there and nobody saw the element (validate/dom.unseen_routes); a
listed route that is a template, or one good route, leaves the tool as it is.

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
from .validate.dom import first_step, unseen_routes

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


def recorded_routes(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> list[str] | None:
    """#6: the pages where the flows a DOM tool cites recorded its first step, when it is on no page the tool lists,
    or None. Only the cited flows: another flow can use the same selector for something else."""
    listed = tool.get("available_on")
    if (tool.get("action") or {}).get("type") != "dom_simulation" or not listed:
        return None
    step = first_step(tool)
    if step.get("op") not in ("click", "fill", "select"):
        return None
    unseen, recorded = unseen_routes(step["selector"], tool, site_map, positional=True)
    if unseen != listed:
        return None
    cited = {sid for f in site_map.get("flows") or [] if f["id"] in (ev.get("flow_ids") or []) for sid in f["steps"]}
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    return list(dict.fromkeys(pages[s["page_id"]] for s in recorded if s["id"] in cited and s.get("page_id") in pages)) or None


NO_FIELD = "has no field"


def full_form_routes(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any]) -> list[str] | None:
    """The routes a form tool keeps when the form of some page it lists lacks a field it fills, or None."""
    from .validate.common import _routes_overlap, _same_element  # noqa: PLC0415
    from .validate.files import _forms_sent  # noqa: PLC0415
    from .validate.forms import _form_for  # noqa: PLC0415

    action = tool.get("action") or {}
    listed = tool.get("available_on") or []
    if action.get("type") != "declarative_form" or not listed or not isinstance(action.get("form_selector"), str):
        return None
    form = _form_for(action["form_selector"], tool, site_map, list(ev.get("form_ids") or []))
    if form is None:
        return None
    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}

    def full(f: dict[str, Any]) -> bool:  # a hidden field is never filled by the loader: it does not count
        have = [x for fld in f["fields"] if fld.get("type") != "hidden"
                for x in (fld.get("css_selector"), fld.get("selector")) if x]
        return f["native"] and all(any(sel == x or _same_element(sel, x) or _same_element(x, sel) for x in have)
                                   for sel in action["fields"].values())
    sent = [f for f in _forms_sent(action["form_selector"], form, tool, site_map) if f["page_id"] in pages]
    # only routes the tool listed, never a new one: drop each route that covers a form lacking a field (Codex review)
    routes = [r for r in listed if all(full(f) for f in sent if _routes_overlap(r, pages[f["page_id"]]))]
    return routes if routes and routes != listed else None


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
        routes = moved = recorded_routes(tool, (doc.get("evidence") or {}).get(tool.get("name")) or {}, site_map)
        if routes is None:
            routes = form_routes(tool, site_map, index)
        if routes is None:
            notes += _narrow_to_full_forms(tool, doc, site_map, manifest)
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
        listed = tool.get("available_on") or []
        tool["available_on"] = routes
        if moved:
            notes.append(f"{CODE_NOTE}{tool['name']}: available_on {', '.join(readable(r) or r for r in routes)}, the "
                         f"pages where its first step {first_step(tool)['selector']} was recorded (it had "
                         f"{', '.join(readable(r) or r for r in listed)}, where nobody saw it)")
            continue
        notes.append(f"{CODE_NOTE}{tool['name']}: available_on {', '.join(readable(r) or r for r in routes)}, the "
                     f"pages where its form {tool['action']['form_selector']} was seen (it had none, so it was "
                     "offered on pages without the form)")
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def _narrow_to_full_forms(tool: dict[str, Any], doc: dict[str, Any], site_map: dict[str, Any],
                          manifest: dict[str, Any]) -> list[str]:
    """Narrow `available_on` in place to full_form_routes when that clears the no-field error; the notes."""
    ev = (doc.get("evidence") or {}).get(tool.get("name")) or {}
    routes = full_form_routes(tool, ev, site_map)
    if routes is None:
        return []
    draft = _one_tool_draft(copy.deepcopy(tool), doc.get("evidence") or {}, doc["review_notes"], site_map,
                            SiteIndex(site_map).origin, manifest.get("auth"))
    if validate_doc("scan-result", draft):
        return []
    errors = set(validate_scan_result(draft, site_map, whole_draft=False))
    if not any(NO_FIELD in e for e in errors):
        return []
    candidate = copy.deepcopy(draft)
    candidate["manifest"]["tools"][0]["available_on"] = routes
    after = set(validate_scan_result(candidate, site_map, whole_draft=False))
    if any(NO_FIELD in e for e in after) or not after <= errors:
        return []  # narrower routes do not clear it, or they add an error: the model's routes stay
    tool["available_on"] = routes
    return [f"{CODE_NOTE}{tool['name']}: available_on {', '.join(readable(r) or r for r in routes)} only, the pages "
            f"whose form {tool['action']['form_selector']} has every field the tool fills (on its other pages "
            "the form lacks one, and the loader would refuse the call)"]


def fix_answer_form_routes(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_form_routes(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
