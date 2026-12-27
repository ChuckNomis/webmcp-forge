"""Sibling routes in a tool's `available_on` become one family route, by code.

A job board has five job pages, `/jobs/<slug-1>/` ... `/jobs/<slug-5>/`. The prompt asks the model
for one family route (`/jobs/{slug}/`) there, so the tool is also offered on a job published
tomorrow. A real run listed the five literal routes instead. Code does it now, before the check:

    available_on: ["/", "/jobs/a/", "/jobs/b/", "/jobs/c/"]  ->  ["/", "/jobs/{slug}/"]

- A `declarative_form` tool, or a `dom_simulation` tool whose steps the explorer recorded on a page
  of every sibling route (_recorded_on_siblings: same step classes and selectors in order, pure CSS,
  no navigate). An `api_call` tool keeps its literal routes: code cannot check its request page by
  page. The form checks below are for a `declarative_form` only.
- Which routes: 2 or more literal routes of real pages (a page's `route_template` or its URL
  templated) that differ in exactly one segment, not the first one, with the same other segments
  and the same trailing slash. The family takes the place of the first of them; other routes stay.
- A dom_simulation tool that lists only one of them also counts the sibling pages it does not
  list where the explorer recorded its steps (#325): `read_event_details` on one event page, read by
  the explorer on two events, gets `/events/{slug}`. At least one route of the set must be listed.
- The segments before the varying one must hold a name, not only a language code: /jobs/{slug}/
  and /en/jobs/{slug}/ are fine, /en/{slug}/ is not (it would cover every English page).
- Every observed page the family covers (listed or not) must have a native form with the tool's
  form_selector, and these forms and the form the tool cites must send the same thing with the
  same fields. Code runs these family checks itself (validate's _family_missing_form_errors and
  _family_form_errors), always: the validator skips them when the family normalises to a template
  the scan made (/jobs/{slug}/ is /jobs/{id}/ when a click went to /jobs/123/).
- These forms must also send to the same literal target (_literal_target: method, path and query
  as written, ids not templated, only the #fragment dropped; "its own page" counts as one, but only
  for exactly the page's own path: /jobs/c/ posting to /jobs/c is not) with the same submit control
  (submit_css_selector and submit_selector). POST /api/actions/101 and POST /api/actions/202 are one
  shape for the validator but two handlers.
- What all these forms touch together (validate's _merge_footprints) must pass the floors, the
  payment stop and the check designs (_floor_errors, _check_design_errors) with no error the
  literal routes do not have. Code runs this itself too, for the same reason: a sibling whose
  submit is the payment button #pay would pass the validator when /jobs/{id}/ is known.
- And it must add no error: the tool is checked alone by the validator (`validate_scan_result` on
  a one-tool draft, `whole_draft=False`) with its routes as written and with the family (the
  payment stop, the consequential floor and the rest).
- Each change gets a review note that starts with `code: ` (validate.CODE_NOTE), so it counts for
  no rule.
"""

from __future__ import annotations

import copy
import re
from urllib.parse import urlsplit
from typing import Any, TypeVar

from pydantic import BaseModel

from webmcp_forge_schema import validate_doc
from webmcp_forge_schema.sites import endpoint_allowlist_for
from webmcp_forge_schema.templating import path_template

from .route_text import readable
from .site_index import SiteIndex
from .validate import (CODE_NOTE, _check_design_errors, _check_designs, _click_is_a_covered_send, _family_form_errors,
                       _family_forms, _family_missing_form_errors, _floor_errors, _floor_flows, _footprint, _form_for,
                       _literal_target, _merge_footprints, _norm_route, _recorded_on_siblings, _scanned_on_family,
                       validate_scan_result)
from .validate.common import _routes_overlap

Answer = TypeVar("Answer", bound=BaseModel)

FAMILY_SEGMENT = "{slug}"
# A segment that is only a language code (en, he, pt-br): not a name for a family's parent.
_LANGUAGE_CODE = re.compile(r"[a-z]{2}(?:[-_][a-z]{2})?", re.IGNORECASE)


def _named_parent(segs: list[str], at: int) -> bool:
    """True when a segment before the varying one is a name, not only a language code."""
    return any(seg and not _LANGUAGE_CODE.fullmatch(seg) for seg in segs[1:at])


def _covered_forms(tool: dict[str, Any], family: str, evidence: dict[str, Any],
                   site_map: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The form the tool cites, then every form with its form_selector on an observed page `family`
    covers (validate's _family_forms), whatever templates the scan made. None when a page the family
    covers has no native form with that selector (_family_missing_form_errors), or no form is found."""
    selector = tool["action"]["form_selector"]
    probe = {**tool, "available_on": [family]}
    no_known: set[str] = set()  # so `family` counts as a family, also when it normalises to /jobs/{id}/
    if _family_missing_form_errors(tool["name"], selector, probe, site_map, no_known):
        return None
    cited = _form_for(selector, tool, site_map, list((evidence.get(tool["name"]) or {}).get("form_ids") or []))
    forms = _family_forms(selector, probe, site_map, no_known)
    if cited is None or not forms:
        return None
    return [cited, *[f for f in forms if f is not cited]]


def _family_errors(tool: dict[str, Any], forms: list[dict[str, Any]], evidence: dict[str, Any],
                   site_map: dict[str, Any], safety: tuple[list[Any], list[Any]]) -> list[str]:
    """The validator's checks for a declarative_form on a family route, on `forms` (_covered_forms).
    Run here because the validator skips them when the family normalises to a template the scan
    made: one shape for all the forms (_family_form_errors), and the floors, the payment stop and the
    check designs on what all of them touch together (_merge_footprints of each form's _footprint,
    as validate_scan_result does for a family). [] when they pass."""
    name, action = tool["name"], tool["action"]
    pages_by_id = {p["id"]: p for p in site_map["pages"]}
    errors = _family_form_errors(name, action["form_selector"], tool, forms, pages_by_id, set())
    floors, check_designs = safety
    ev = evidence.get(name) or {}
    footprint = _merge_footprints([_footprint(action, f, pages_by_id) for f in forms])
    errors += _floor_errors(name, tool, ev, footprint, floors)
    errors += _check_design_errors(name, ev, footprint, check_designs)
    return errors


def _safety(site_map: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    """The floors and the check designs of an explorer's map, built as validate_scan_result builds
    them (a scanner's map has none)."""
    index = SiteIndex(site_map)
    if not index.has_flows:
        return [], []
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    requests = {r["id"]: r for r in site_map["requests"]}
    return (_floor_flows(site_map, steps, requests, index.origin),
            _check_designs(site_map, steps, requests, index.origin))



def _sibling_groups(routes: list[str]) -> list[tuple[int, list[str]]]:
    """(the segment that varies, the routes) for each set of 2 or more routes that differ only there.
    Bigger sets first, then in the order the routes are listed."""
    groups: dict[tuple[int, tuple[str | None, ...]], list[str]] = {}
    for route in routes:
        segs = route.split("/")
        for at in range(2, len(segs)):  # segs[1] is the first segment: /{slug} matches almost every page
            if segs[at]:
                key = (at, tuple(None if i == at else s for i, s in enumerate(segs)))
                groups.setdefault(key, []).append(route)
    found = [(key[0], members) for key, members in groups.items() if len(members) >= 2]
    return sorted(found, key=lambda g: -len(g[1]))


def _one_tool_draft(tool: dict[str, Any], evidence: dict[str, Any], review_notes: list[str],
                    site_map: dict[str, Any], origin: str, auth: Any) -> dict[str, Any]:
    """A draft with only this tool, for the validator."""
    scan = site_map["scan"]
    manifest: dict[str, Any] = {"schema_version": "2", "site_id": scan["site_id"], "origins": [origin],
                                "endpoint_allowlist": endpoint_allowlist_for([tool]), "tools": [tool]}
    if auth is not None:
        manifest["auth"] = auth
    ev = evidence.get(tool.get("name"))
    return {
        "kind": "webmcp-forge.scan_result", "schema_version": "2", "status": "draft",
        "scan": {"site_id": scan["site_id"], "target_url": scan["target_url"], "started_at": scan["started_at"],
                 "finished_at": scan["finished_at"], "scanner_version": scan["scanner_version"],
                 "limits": scan["limits"], "model": "code", "token_usage": {"input_tokens": 0, "output_tokens": 0}},
        "manifest": manifest,
        "evidence": {tool["name"]: ev} if ev is not None else {},
        "review_notes": list(review_notes),
        "skipped": [],
    }


def _item_read_routes(tool: dict[str, Any], routes: list[Any], pages: set[str],
                      links: tuple[dict[str, set[str]], dict[str, set[str]]] | None = None) -> list[str]:
    """Scanned page routes a read-only item tool does not list yet: pages under the same first segment with the
    same depth under another parent (/models/laptop/road/x/ for a tool on /models/tablet/big-tablet/y/), where no
    family route fits; also a leaf page at another depth (no scanned page below it: /models/laptop/road/x/ for a
    tool the explorer read only on /models/750-slate/; never the list /models/laptop/).
    Only a tool of extract steps with no positional selector, not consequential: on a page without its blocks it
    reads nothing, it changes nothing.
    A page that links to 3 or more of the item pages, and to more of them than any page the tool lists does, is
    their list, not an item (`links`: each route's scanned page ids, and each page id's linked page ids; chain-store run
    b42, /models/all-models/ links to 22 model pages, a model page to 2), and is left out. Counts are per page.
    shortcut: the kind is the first segment and the depth, not the page's layout; compare page shapes when a site
    puts different items at one depth."""
    steps = (tool.get("action") or {}).get("steps") or []
    if (tool.get("consequential") is not False or (tool.get("action") or {}).get("type") != "dom_simulation"
            or not steps or any(st.get("op") != "extract" or ":nth-" in str(st.get("selector")) for st in steps)
            or not routes or not all(isinstance(r, str) and r in pages for r in routes)):
        return []

    def kind(r: str) -> tuple[str, int]:
        segs = [x for x in r.split("/") if x]
        return (segs[0] if segs else "", len(segs))
    kinds = {kind(r) for r in routes}
    if any(k[1] < 2 for k in kinds):
        return []  # a top page (/sales/) is no item page
    seen = {_norm_route(r) for r in routes}
    def sibling(r: str) -> bool:  # one segment apart: a family route fits, and its rules decide, with proof
        return any(len(a := r.rstrip("/").split("/")) == len(b := x.rstrip("/").split("/"))
                   and sum(i != j for i, j in zip(a, b)) == 1
                   for x in routes)
    firsts = {k[0] for k in kinds}
    hexes = lambda x: re.sub(r"%[0-9a-fA-F]{2}", lambda m: m[0].upper(), x)  # noqa: E731  %d7 is %D7
    norm = {hexes(_norm_route(x)) for x in pages}

    def leaf(r: str) -> bool:  # no scanned page below it (a pattern too: /models/laptop/{id}/ is /models/laptop/road/)
        mine = [x for x in hexes(_norm_route(r)).split("/") if x]
        for x in norm:
            segs = [y for y in x.split("/") if y]
            if len(segs) > len(mine) and _routes_overlap("/" + "/".join(segs[:len(mine)]) + "/", "/" + "/".join(mine) + "/"):
                return False
        return True
    def fits(r: str) -> bool:  # the same depth, or (the explorer read one short item route) a leaf at another depth
        k = kind(r)
        return k in kinds or (k[0] in firsts and k[1] >= 2 and leaf(r))
    out = []
    for r in sorted(pages):
        if fits(r) and _norm_route(r) not in seen and not sibling(r):
            seen.add(_norm_route(r))
            out.append(r)
    if links:
        route_pages, page_links = links
        items = {pid for r in [*routes, *out] for pid in route_pages.get(r) or ()}
        count = lambda r: max((len(page_links.get(pid, set()) & (items - {pid}))  # noqa: E731
                               for pid in route_pages.get(r) or ()), default=0)
        cap = max(count(r) for r in routes)
        out = [r for r in out if not (count(r) >= 3 and count(r) > cap)]
    return out


def collapse_family_routes(tools: list[dict[str, Any]], evidence: dict[str, Any], review_notes: list[str],
                           site_map: dict[str, Any], auth: Any = None) -> list[str]:
    """Edit the tools' `available_on` in place (see the module text); return the review notes to add."""
    pages = {p["route_template"] for p in site_map["pages"]} | {path_template(p["url"]) for p in site_map["pages"]}
    def key(u: str) -> str:  # a link and a page are one when their paths are (no query, #part or end slash)
        return re.sub(r"%[0-9a-fA-F]{2}", lambda m: m[0].upper(), urlsplit(u).path.rstrip("/"))
    by_path = {key(p["url"]): p["id"] for p in site_map["pages"]}
    route_pages: dict[str, set[str]] = {}
    for p in site_map["pages"]:
        for r in {p["route_template"], path_template(p["url"])}:
            route_pages.setdefault(r, set()).add(p["id"])
    page_links = {p["id"]: {by_path[k] for u in p.get("links") or [] if (k := key(u)) in by_path} for p in site_map["pages"]}
    links = (route_pages, page_links)
    origin: str | None = None
    safety: tuple[list[Any], list[Any]] | None = None  # built once, when a tool needs it
    pages_by_id = {p["id"]: p for p in site_map["pages"]}
    stepped = {r for s in site_map.get("steps") or [] if (p := pages_by_id.get(s.get("page_id")))
               for r in (p["route_template"], path_template(p["url"]))}  # routes the explorer recorded steps on
    notes: list[str] = []
    for tool in tools:
        routes = tool.get("available_on")
        kind = (tool.get("action") or {}).get("type")
        if (not isinstance(routes, list) or not isinstance(tool.get("name"), str)
                or kind not in ("declarative_form", "dom_simulation")):
            continue  # an api_call's request cannot be checked page by page
        wide = _item_read_routes(tool, routes, pages, links)
        if wide:
            origin = origin or SiteIndex(site_map).origin
            after = _one_tool_draft(copy.deepcopy(tool), evidence, review_notes, site_map, origin, auth)
            after["manifest"]["tools"][0]["available_on"] = routes + wide
            # only a tool with no error at all: a tool with an error (a secret attribute) is never spread wider
            if not validate_doc("scan-result", after) and not validate_scan_result(after, site_map, whole_draft=False):
                routes = tool["available_on"] = routes + wide
                notes.append(f"{CODE_NOTE}{tool['name']}: a read of item pages is also offered on the other pages of "
                             f"that kind the scan saw: {', '.join(readable(r) or r for r in wide)}")
        literal = [r for r in routes if isinstance(r, str) and "{" not in r and r in pages]
        # #325: a DOM tool listed on one page also joins the sibling pages the explorer recorded its steps on
        recorded = ([] if kind != "dom_simulation" else
                    [r for r in sorted(stepped & pages) if "{" not in r and r not in literal
                     and _recorded_on_siblings(tool, [r], site_map)])
        groups = [(at, members) for at, members in _sibling_groups(literal + recorded)
                  if any(m in literal for m in members)]
        if not groups:
            continue
        origin = origin or SiteIndex(site_map).origin
        draft = _one_tool_draft(copy.deepcopy(tool), evidence, review_notes, site_map, origin, auth)
        if validate_doc("scan-result", draft):
            continue  # not a well-formed tool: the validator says why, code changes nothing
        errors = set(validate_scan_result(draft, site_map, whole_draft=False))
        used: set[str] = set()
        for at, members in groups:
            members = [m for m in members if m not in used]
            if len(members) < 2 or not any(m in literal for m in members):
                continue  # too few routes left, or none the tool lists
            segs = members[0].split("/")
            if not _named_parent(segs, at):
                continue  # /en/{slug}/ would cover every English page
            family = "/".join(FAMILY_SEGMENT if i == at else s for i, s in enumerate(segs))
            if kind == "dom_simulation" and not (_recorded_on_siblings(tool, members, site_map)
                                                 or _scanned_on_family(tool, family, site_map)):
                continue  # neither recorded on every sibling page nor seen in one form on every covered page
            if kind == "dom_simulation" and _click_is_a_covered_send(tool, family, site_map):
                continue  # on a page the family covers, a click of the tool is a form's Send
            forms = None if kind == "dom_simulation" else _covered_forms(draft["manifest"]["tools"][0], family, evidence, site_map)
            if kind == "declarative_form":
                if forms is None:
                    continue  # a page the family covers has no such native form
                if len({_literal_target(f, pages_by_id) for f in forms}) > 1:
                    continue  # a sibling's form sends to another literal target, or has another submit control
                safety = safety or _safety(site_map)
                family_tool = {**draft["manifest"]["tools"][0], "available_on": [family]}
                if not set(_family_errors(family_tool, forms, evidence, site_map, safety)) <= errors:
                    continue  # another form shape, or a sibling's form reaches a floor, the payment stop or a check
            current = draft["manifest"]["tools"][0]["available_on"]
            new: list[str] = []
            for r in current:
                if r in members:
                    r = family
                if not (isinstance(r, str) and any(isinstance(n, str) and _norm_route(n) == _norm_route(r)
                                                   for n in new)):
                    new.append(r)
            candidate = copy.deepcopy(draft)
            candidate["manifest"]["tools"][0]["available_on"] = new
            candidate_errors = set(validate_scan_result(candidate, site_map, whole_draft=False))
            if not candidate_errors <= errors:
                continue  # the family would add an error: the literal routes stay
            draft, errors = candidate, candidate_errors
            used.update(members)
            tool["available_on"] = copy.deepcopy(new)
            listed = [m for m in members if m in literal]
            also = [m for m in members if m not in literal]
            notes.append(f"{CODE_NOTE}{tool['name']}: available_on {', '.join(readable(m) or m for m in listed)} "
                         f"became the family route {readable(family)}, which also covers pages published there "
                         "later (it passed every check the listed routes passed)"
                         + (f"; the explorer also recorded its steps on {', '.join(readable(m) or m for m in also)}"
                            if also else ""))
    return notes


def fix_family_routes(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """collapse_family_routes on a draft (`manifest.tools`) or a unit's answer (`tools`); the notes are
    also added to its `review_notes`."""
    manifest = doc.get("manifest") or {}
    tools = manifest["tools"] if "manifest" in doc else doc.get("tools") or []
    doc.setdefault("review_notes", [])
    notes = collapse_family_routes(tools, doc.get("evidence") or {}, doc["review_notes"], site_map,
                                   manifest.get("auth"))
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def fix_answer_families(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_family_routes(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
