"""The context of one validation: indexes of the site map and the values every rule reads, made once."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

from webmcp_forge_schema.approval import site_read_posts
from webmcp_forge_schema.permission import PATH_AS_SENT
from webmcp_forge_schema.templating import path_template
from webmcp_forge_schema.units import request_families, site_host
from ..limits import MessageLimit, form_limits, form_retry
from ..site_index import SiteIndex, control_selectors

from .common import _norm, _norm_route, _norm_with_query
from .css import _SelectorIndex
from .designs import _before_send_designs, _check_designs, _floor_flows, _read_designs


@dataclass
class Draft:
    """What the rules of one validation read, computed once from the site map and the draft."""
    site_map: Any
    index: Any
    forms: Any
    actions: Any
    requests: Any
    pages_by_id: Any
    steps_by_id: Any
    flows_by_id: Any
    step_selectors: Any
    steps_index: Any
    page_routes: Any
    editor: Any
    floors: Any
    check_designs: Any
    before_send: Any
    read_designs: Any
    controls: Any
    all_ids: Any
    known_routes: Any
    known_exact_routes: Any
    page_route_list: Any
    page_exact_routes: Any
    observed_with_query: Any
    bundle_paths: Any
    families: Any
    recorded_paths: Any
    form_selector_risk: Any
    form_submit_risk: Any
    action_selector_risk: Any
    limits_by_field: Any
    csrf_observed: Any
    review_notes: Any
    evidence: Any
    tools: Any
    expected_origin: Any
    site: Any


def draft_context(result: dict[str, Any], site_map: dict[str, Any]) -> Draft:
    """Indexes of the site map, the routes the scan saw, risks by selector, limits by field."""
    index = SiteIndex(site_map)
    forms = {f["id"]: f for f in site_map["forms"]}
    actions = {a["id"]: a for a in site_map["actions"]}
    requests = {r["id"]: r for r in site_map["requests"]}
    pages_by_id = {p["id"]: p for p in site_map["pages"]}
    steps_by_id = {s["id"]: s for s in site_map.get("steps") or []}
    flows_by_id = {f["id"]: f for f in site_map.get("flows") or []}
    step_selectors = index.step_css_selectors()
    steps_index = _SelectorIndex()  # recorded step selector (by selector_key) -> its steps
    for st in site_map.get("steps") or []:
        steps_index.add(st["css_selector"], st)
    page_routes = {p["id"]: p["route_template"] for p in site_map["pages"]}
    # The editor's rules run only on an explorer's map: a scanner's map is checked as it always was.
    editor = index.has_flows
    floors = _floor_flows(site_map, steps_by_id, requests, index.origin) if editor else []
    check_designs = _check_designs(site_map, steps_by_id, requests, index.origin) if editor else []
    before_send = _before_send_designs(site_map, steps_by_id, requests) if editor else []
    read_designs = _read_designs(site_map, steps_by_id) if editor else set()
    controls = control_selectors(site_map)
    all_ids = index.ids()
    route_templates = [p["route_template"] for p in site_map["pages"]]
    # Each page's URL templated today, too: a map from before a templating change keeps the old
    # template (/he/{id}), while a draft's literal URL is templated today (Hebrew stays literal).
    route_templates += [path_template(p["url"]) for p in site_map["pages"]]
    for a in site_map["actions"]:
        nav = (a.get("result") or {}).get("navigated_to")
        if nav:
            route_templates.append(path_template(nav))
    known_routes = {_norm(r) for r in route_templates}
    # available_on keeps the fixed text around a token (see _norm_route); navigate_to does not.
    known_exact_routes = {_norm_route(r) for r in route_templates}
    # Real pages only (not a navigated_to): what a family route such as /jobs/{slug}/ may cover.
    page_route_list = [p["route_template"] for p in site_map["pages"]]
    page_route_list += [path_template(p["url"]) for p in site_map["pages"]]
    page_exact_routes = {_norm_route(r) for r in page_route_list}
    observed_with_query: set[str] = set()
    for page in site_map["pages"]:
        parts = urlsplit(page["url"])
        observed_with_query.add(_norm_with_query(path_template(page["url"]) + ("?" + parts.query if parts.query else "")))
    # The explorer's steps too: it keeps one page per route, so a query it visited
    # (/login?next=/billing) may be only in a step's navigated_to.
    navs = [(a.get("result") or {}).get("navigated_to") for a in site_map["actions"]]
    navs += [s.get("navigated_to") for s in site_map.get("steps") or []]
    for nav in navs:
        if nav:
            parts = urlsplit(nav)
            observed_with_query.add(
                _norm_with_query(path_template(nav) + ("?" + parts.query if parts.query else "")))
    bundle_paths = {_norm(b["path"], False) for b in site_map["bundle_endpoints"]}
    # An endpoint family's route (#372) is recorded too: its requests are read with that route.
    families = {rid: family for rid, (family, _) in request_families(site_map).items()}
    recorded_paths = {_norm(r["path_template"], False) for r in site_map["requests"]}
    recorded_paths |= {_norm(family, False) for family in families.values()}
    # A recorded POST to a path the owner lists in read_posts is seen as sent, not only as its template:
    # /wp-content/themes/{id}/api/ was /wp-content/themes/<theme>/api/, and only that path is the listed read.
    listed = {quote(p, safe=PATH_AS_SENT) for e in site_read_posts(site_map)[0]
              if isinstance(p := e if isinstance(e, str) else e.get("path"), str)}  # as the browser sends it
    recorded_paths |= {_norm(p, False) for r in site_map["requests"]
                       if (p := urlsplit(r.get("url") or "").path) in listed}
    form_selector_risk: dict[str, list[str]] = {}
    for f in site_map["forms"]:
        for sel in (f["selector"], f.get("submit_selector"), f.get("css_selector"), f.get("submit_css_selector")):
            if sel:
                form_selector_risk.setdefault(sel, []).append(f["risk"])
    form_submit_risk: dict[str, list[tuple[str, str]]] = {}
    for f in site_map["forms"]:
        for sel in (f["selector"], f.get("submit_selector"), f.get("css_selector"), f.get("submit_css_selector")):
            if sel:
                form_submit_risk.setdefault(sel, []).append((f["page_id"], f["risk"]))
    action_selector_risk: dict[str, list[tuple[str, str]]] = {}
    for a in site_map["actions"]:
        for sel in (a["selector"], a.get("css_selector")):
            if sel:
                action_selector_risk.setdefault(sel, []).append((a["page_id"], a["risk"]))
    # Limits the pages' own messages gave, kept per field object (one list per field).
    limits_by_field: dict[int, list[MessageLimit]] = {}
    for f in site_map["forms"]:
        for limit in [*form_limits(f), *form_retry(f, requests)]:
            for fld in f["fields"]:
                if fld["name"] == limit.field:
                    limits_by_field.setdefault(id(fld), []).append(limit)
    csrf_observed = {(s["from"], s["name"]) for s in index.csrf_sources()}
    review_notes = result["review_notes"]
    evidence = result["evidence"]
    tools = result["manifest"]["tools"]

    expected_origin = index.origin
    site = site_host(expected_origin)
    return Draft(site_map=site_map, index=index, forms=forms, actions=actions, requests=requests,
                 pages_by_id=pages_by_id, steps_by_id=steps_by_id, flows_by_id=flows_by_id,
                 step_selectors=step_selectors, steps_index=steps_index, page_routes=page_routes, editor=editor,
                 floors=floors, check_designs=check_designs, before_send=before_send, read_designs=read_designs,
                 controls=controls, all_ids=all_ids, known_routes=known_routes, known_exact_routes=known_exact_routes,
                 page_route_list=page_route_list, page_exact_routes=page_exact_routes,
                 observed_with_query=observed_with_query, bundle_paths=bundle_paths, families=families,
                 recorded_paths=recorded_paths, form_selector_risk=form_selector_risk,
                 form_submit_risk=form_submit_risk, action_selector_risk=action_selector_risk,
                 limits_by_field=limits_by_field, csrf_observed=csrf_observed, review_notes=review_notes,
                 evidence=evidence, tools=tools, expected_origin=expected_origin, site=site)
