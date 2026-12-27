"""Rules for a `dom_simulation` tool (5): CSS-only selectors the scan saw, filled fields, recorded steps."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from webmcp_forge_schema.approval import site_read_posts

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.templating import path_template

from ..site_index import is_tool_design, opening_clicks
from .common import (_PLACEHOLDER, _SAFE_RELATIVE, _is_card_field, _names, _norm, _norm_route, _origin,
                     _same_element)
from .context import Draft
from .files import _file_step_errors
from .forms import _dom_field_errors, _hidden_submit_errors, _opener_errors, _scoped_fields, _unproved_group_forms
from .steps import (choice_click_errors, _disabled_field_errors, _walk_recorded, _instance_specific_errors, _item_page_errors, _link_click_errors, _linked_select_errors,
                    _recorded_step_errors, _unstable_step_errors)


def _filter_without_read_errors(name: str, tool: dict[str, Any], ev: dict[str, Any],
                                site_map: dict[str, Any]) -> list[str]:
    """A tool that only chooses in a filter and reads nothing back gives the agent nothing: a chain-store site's
    filter_branches_by_region chose the region, returned no branch, and asked the visitor first. A filter here: every
    step is a `select` on radios of a lone choice form (not native, no submit) on the tool's pages (any spelling of
    the selector), and the choice is proven to only read on one of those pages (`_choice_risks` finds no risk there). Not a prepare-a-form tool
    (a form with a submit), a text box, nor a choice that may save a setting (Dark/Light, asked first)."""
    from .approval import _choice_risks  # approval imports this package's helpers
    from .common import _routes_overlap, _same_element

    steps = tool["action"]["steps"]
    if not steps or any(st["op"] != "select" or not st.get("selector") for st in steps):
        return []
    routes = tool.get("available_on") or []
    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}
    requests = {r["id"]: r for r in site_map["requests"]}
    for st in steps:
        sel = st["selector"]
        pairs = [(f, fld) for f in site_map["forms"] for fld in f["fields"]
                 if (sel in (fld.get("selector"), fld.get("css_selector")) or _same_element(sel, fld.get("css_selector")))
                 and (not routes or any(_routes_overlap(r, pages.get(f["page_id"], "")) for r in routes))]
        if not pairs or any(fld["type"] != "radio" or f["native"] or f.get("submit_selector") or not fld.get("css_selector")
                            for f, fld in pairs):
            return []
        # proven to only read on one of its pages (checked page by page): a filter. This rule only refuses, so one
        # page is enough; a choice that saves a setting is proven nowhere, and an approved tool may do just that
        if all(_choice_risks({**st, "selector": fld["css_selector"]}, {**tool, "available_on": [pages.get(f["page_id"], "")]},
                             {"form_ids": [f["id"]]}, site_map, requests) for f, fld in pairs):
            return []
    return [f"{name}: it only chooses in a filter and reads nothing back; add an extract of what the choice "
            "shows (the list it filters), or leave the tool out when another tool already does that"]


def dom_simulation_errors(c: Draft, tool: dict[str, Any], ev: dict[str, Any], props: dict[str, Any]) -> list[str]:
    """5. A dom_simulation: CSS-only selectors the scan saw, filled fields, same-origin urls, recorded steps."""
    name = tool["name"]
    action = tool["action"]
    site_map = c.site_map
    index = c.index
    step_selectors = c.step_selectors
    steps_index = c.steps_index
    page_routes = c.page_routes
    editor = c.editor
    controls = c.controls
    known_routes = c.known_routes
    known_exact_routes = c.known_exact_routes
    page_exact_routes = c.page_exact_routes
    limits_by_field = c.limits_by_field
    review_notes = c.review_notes
    expected_origin = c.expected_origin
    errors: list[str] = []
    selectors = index.all_css_selectors()
    errors += _filter_without_read_errors(name, tool, ev, site_map)
    if props:  # a tool with inputs that replays the explorer's tries on one field (chain-store site b28)
        sets: list[tuple[int, str, Any]] = []
        for i, step in enumerate(action["steps"], 1):
            sel = step.get("selector")
            if step["op"] in ("fill", "select") and sel:
                for j, earlier, value in sets:
                    if not (_same_element(sel, earlier) or _same_element(earlier, sel)):
                        continue
                    read_between = any(st["op"] == "extract" for st in action["steps"][j:i - 1])
                    fixed = not (isinstance(value, str) and _PLACEHOLDER.search(value))
                    if fixed or read_between:  # a tag box that takes one input, clears, then the next stays fine
                        errors.append(f"{name}: steps {j} and {i} both set {sel}; set each field once, from its "
                                      "input, and read the result after the last one (the explorer's earlier tries "
                                      "with fixed values are not part of the tool)")
                        break
                else:
                    sets.append((i, sel, step.get("value")))
                    continue
                break
    for step in action["steps"]:
        sel = step.get("selector")
        scoped = _scoped_fields(sel, tool, site_map, ev) if sel and step["op"] in ("fill", "select") else []
        fld = next((x for x in scoped if _is_card_field(x)), None)
        if fld:
            errors.append(f"{name}: raw card field {fld['name']} not allowed; take a payment_method_id")
        if sel and step["op"] in ("fill", "select"):
            errors += _dom_field_errors(name, step, _scoped_fields(sel, tool, site_map, ev), props,
                                        limits_by_field, site_map["forms"])
        if sel and sel in step_selectors:
            # Recorded by the explorer's step script on the live page, where it matched one
            # element; a positional :nth-of-type path is its last resort, kept as recorded
            # and checked by _recorded_step_errors (only on its route, for its kind of step).
            pass
        elif sel and not is_pure_css(sel):
            errors.append(f"{name}: selector {sel} is not CSS-only")
        elif sel and sel not in selectors:
            errors.append(f"{name}: selector {sel} not in site-map")
        elif sel and (bad := _unproved_group_forms(sel, tool, site_map, ev)):
            errors.append(f"{name}: selector {sel} sets a group of checkboxes the scan could not prove on "
                          f"form {bad[0]['id']} (its checkbox_groups do not list it); leave that form out of "
                          f"the tool (its page out of available_on and the form out of the evidence), or "
                          f"set its boxes by their own selectors")
        url = step.get("url")
        if step["op"] == "navigate" and url:
            # Browsers drop tabs/newlines and treat "\\" like "/", so "/\t/evil.example" and
            # "/\\evil.example" would leave the origin: accept only a clean "/path" or the exact origin.
            clean = not re.search(r"[\x00-\x20\\]", url)
            relative_ok = bool(_SAFE_RELATIVE.match(url))
            absolute_ok = clean and not url.startswith("/") and _origin(url) == expected_origin
            if not (relative_ok or absolute_ok):
                errors.append(f"{name}: navigate url {url} not same-origin")
            # B10: like navigate_to, only a route the scanner saw ("/reservation/1" is
            # templated the scanner's way first, so it matches /reservation/{id}).
            elif _norm(path_template(urlsplit(url).path or "/")) not in known_routes:
                errors.append(f"{name}: navigate url {url} not observed")
    errors += choice_click_errors(name, tool, props, steps_index, page_routes, review_notes, page_exact_routes)
    errors += _search_read_errors(name, tool)
    errors += _first_click_page_errors(name, tool, site_map)
    errors += _opener_errors(name, tool, site_map, ev)
    errors += _disabled_field_errors(name, tool, site_map, ev, steps_index, page_routes, page_exact_routes)
    errors += _hidden_submit_errors(name, tool, site_map)
    # A family is a {placeholder} route that is no page's template; a followed link's does not count (#307).
    errors += _file_step_errors(name, tool, ev, site_map, steps_index, page_routes, review_notes,
                                page_exact_routes)
    if editor:
        errors += _recorded_step_errors(name, tool, steps_index, page_routes, page_exact_routes)
        errors += _unstable_step_errors(name, tool, steps_index, page_routes, page_exact_routes)
        errors += _instance_specific_errors(name, tool, steps_index, controls, review_notes)
        errors += _item_page_errors(name, tool, steps_index, page_routes, known_exact_routes, review_notes,
                                     page_exact_routes)
        errors += _link_click_errors(name, tool, steps_index, page_routes, page_exact_routes)
        errors += _open_only_errors(name, tool, props, steps_index, page_routes, c.steps_by_id, c.flows_by_id.values())
        errors += _opener_order_errors(name, tool, ev, c.steps_by_id, c.flows_by_id)
        errors += _linked_select_errors(name, tool, props, steps_index, page_routes, site_map["forms"],
                                        review_notes, page_exact_routes)
        errors += _fixed_read_post_errors(name, tool, props, steps_index, page_routes, site_map, review_notes)
    return errors


SAMPLE_CUT = 1990   # a request_body_sample this long may be cut (the recorders keep 2000 characters)


def _fixed_read_post_errors(name: str, tool: dict[str, Any], props: dict[str, Any], steps_index: Any,
                            page_routes: dict[str, str], site_map: dict[str, Any], review_notes: list[str]) -> list[str]:
    """A tool with no inputs whose recorded clicks send a POST the owner lists as a read (read_posts), which the
    scan also saw with other bodies, reads only the items it clicks: a chain-store site's compare tool clicked "add to
    compare" on two fixed models, so an agent could compare nothing else. An api_call on that request takes the
    values that change as inputs. A review note naming the tool keeps it (a "load more" click reads more of one
    list each time)."""
    from .approval import _listed_read  # approval imports the form rules this module also uses
    if props or any(_names(name, note) for note in review_notes):
        return []
    requests = {r["id"]: r for r in site_map["requests"]}
    grants = [g for g in site_read_posts(site_map)[0] if isinstance(g, dict) and isinstance(g.get("body"), dict)]

    def grant(r: dict[str, Any]) -> str | None:
        """The owner's read_posts entry the request's body sample fits (`action=shop_compare`), as a key. A sample cut
        at its limit loses its last form field (it may be cut inside it) and a cut JSON body does not parse."""
        sample = r.get("request_body_sample") or ""
        try:
            if sample.lstrip().startswith("{"):
                body = json.loads(sample)
            else:
                pairs = parse_qsl(sample)
                body = dict(pairs[:-1] if len(sample) >= SAMPLE_CUT else pairs)
        except ValueError:
            return None
        paths = {r["path_template"], urlsplit(r.get("url") or "").path}   # an owner path may hold a literal id
        for g in grants:
            if (g.get("path") in paths and isinstance(body, dict)
                    and all(str(body.get(k)) == str(v) for k, v in g["body"].items())):
                return json.dumps(g, sort_keys=True, ensure_ascii=False)
        return None
    errors, seen = [], set()
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes):
        if st["op"] != "click" or not st.get("selector"):
            continue
        for rec in (recorded if routes is None else here):   # only where the tool runs
            for rid in rec["request_ids"]:
                req = requests.get(rid)
                if not req or req.get("role") != "read" or not _listed_read(req, site_map):
                    continue
                key = grant(req)
                bodies = {r.get("request_body_sample") for r in site_map["requests"]
                          if key and r.get("role") == "read" and grant(r) == key}
                if key is None or key in seen or len(bodies) < 2:
                    continue
                seen.add(key)
                errors.append(f"{name}: its clicks send the read {req['method']} {req['path_template']} for the "
                              f"items they click only, but the scan saw it with {len(bodies)} different bodies; build "
                              "an api_call on that request with the values that change as inputs (any item), or add "
                              "a review note naming the tool if each click reads more of one list")
    return errors


# The verb only: the first word of the name or the description; "the job search form" is not one.
_SEARCH_VERB = re.compile(r"(?:search|find|look[_ ]?up)(?![a-z])", re.I)


def _search_read_errors(name: str, tool: dict[str, Any]) -> list[str]:
    """#616: a search tool (its name or description starts with search, find or look up) that types and
    then neither reads (extract) nor sends the search (a click) gives the agent nothing (ticketshop run1:
    search_performance_by_name only filled the box). A click alone is enough: a search form that opens
    a results page unloads the tool's page, so no extract can follow it (the job board's search_jobs)."""
    steps = tool["action"]["steps"]
    typed = [i for i, st in enumerate(steps) if st["op"] in ("fill", "select")]
    verbs = (name, (tool.get("description") or "").strip())
    if (not typed or not any(_SEARCH_VERB.match(v) for v in verbs)
            or any(st["op"] in ("extract", "click", "open") for st in steps[typed[-1]:])):
        return []
    return [f"{name}: is a search but neither sends the search nor reads anything after it types, so the agent "
            f"gets no results; after the last fill or select, click the search button if the page has one, and "
            f"when the results show on the same page, wait_for the result list and read it with extract steps "
            f"(only selectors the scan saw); or leave the tool out and put the job in skipped when a list tool "
            f"already returns every item or the scan saw no search button and no result list"]


def _open_only_errors(name: str, tool: dict[str, Any], props: dict[str, Any], steps_index: Any,
                      page_routes: dict[str, str], steps: dict[str, Any], flows: Any) -> list[str]:
    """#490: a tool with no input whose every step is an opening click of a flow (opening_clicks: made
    just before it, outside any flow, with no request and no page change) only opens part of the page
    (a search box, a drawer); the flow's tool starts with that click instead. Only the recordings on
    the routes where the tool runs count."""
    action = tool["action"]["steps"]
    if props or not action or any(st["op"] not in ("click", "open") for st in action):
        return []
    flows = list(flows)
    openers = {sid for f in flows for sid in opening_clicks(f, steps, flows)}
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes):
        seen = recorded if routes is None else here
        if seen:
            if not all(r["id"] in openers for r in seen):
                return []
        # the same button by its aria-label, which the step script took as the step's label (Lakeside run 9)
        elif not any(st.get("selector") == f'[aria-label="{steps[sid]["label"]}"]'
                     and (routes is None or page_routes.get(steps[sid]["page_id"]) in routes) for sid in openers):
            return []
    return [f"{name}: only opens part of the page (a click made just before a flow, with no request and no page "
            f"change, such as a fake search box or a drawer); put the click at the start of the tool that uses "
            f"what it opens (get_flow's suggested_steps already has it), or put it in skipped as a page control"]


def _opener_order_errors(name: str, tool: dict[str, Any], ev: dict[str, Any], steps: dict[str, Any],
                         flows_by_id: dict[str, Any]) -> list[str]:
    """#490: a tool that cites a design and does its first step does the design's opening clicks first,
    in order: without them that step's element is not on the page."""
    sels = [st.get("selector") for st in tool["action"]["steps"]]
    flows = list(flows_by_id.values())
    errors = []
    for fid in ev.get("flow_ids") or []:
        flow = flows_by_id.get(fid)
        openers = opening_clicks(flow, steps, flows) if flow and is_tool_design(flow) else []
        first = next((steps[sid]["css_selector"] for sid in flow["steps"] if sid in steps), None) if openers else None
        if first not in sels:
            continue
        want = [steps[sid]["css_selector"] for sid in openers]
        # the openers as clicks, in order, and then the first step (the same selector may come twice)
        todo = [(("click", "open"), w) for w in want] + [(None, first)]
        for st in tool["action"]["steps"]:
            ops, sel = todo[0]
            if st.get("selector") == sel and (ops is None or st["op"] in ops):
                todo.pop(0)
                if not todo:
                    break
        if todo:
            errors.append(f"{name}: the element of step {first} of {fid} appears only after the click the explorer "
                          f"made first ({', '.join(want)}); start the tool with that click, as get_flow's "
                          f"suggested_steps do")
    return errors


def _first_click_page_errors(name: str, tool: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """The first step of a dom_simulation when it is a click (later steps may run on another page, or show the
    element) on a selector the explorer recorded (one spelling or another of it, _same_element),
    on a literal route of available_on (compared after _norm_route) whose page the explorer worked on (it recorded steps there) without this
    selector, and where the scanner saw no control, form or field with it either: the element is not on that page.
    Chain-store site b30: input[data-cat="31"] (North on the outlet page) was offered on the repair-point page,
    whose North is input[data-cat="52"]."""
    # only a click that runs on the page as it loads: an open, fill or select before it may make its element
    if (step := first_step(tool)).get("op") != "click":
        return []
    sel = step["selector"]
    return [f"{name}: step click {sel} was never seen on {route} (the explorer worked on that page and "
            "recorded other steps there); take that route out of available_on, or choose with a "
            "select step on the field's own selector so one tool works on each page"
            for route in unseen_routes(sel, tool, site_map)[0]]


def first_step(tool: dict[str, Any]) -> dict[str, Any]:
    """The first step of a dom_simulation that is not a read, or {}."""
    return next((st for st in tool["action"].get("steps") or [] if st.get("op") != "extract"), {})


def unseen_routes(sel: str, tool: dict[str, Any], site_map: dict[str, Any],
                  positional: bool = False) -> tuple[list[str], list[dict[str, Any]]]:
    """(the literal routes of available_on where the explorer worked and nobody saw `sel`, the steps that recorded it).
    `positional`: also judge a positional selector, by its exact text (_recorded_step_errors refuses a wrong one)."""
    def same(other: str | None) -> bool:
        return bool(other) and (positional and sel == other or _same_element(sel, other) or _same_element(other, sel))
    recorded = [s for s in site_map.get("steps") or []
                if same(s.get("css_selector")) or same((s.get("choices") or {}).get("selector"))]
    if not recorded:
        return [], []
    unseen = []
    for route in tool.get("available_on") or []:
        if "{" in route:
            continue
        ids = {p["id"] for p in site_map["pages"] if _norm_route(p.get("route_template") or "") == _norm_route(route)}
        worked = any(s.get("page_id") in ids for s in site_map.get("steps") or [])
        scanned = [a.get("css_selector") for a in site_map.get("actions") or [] if a.get("page_id") in ids]
        for f in site_map["forms"]:
            if f.get("page_id") in ids:  # the selectors SiteIndex.all_css_selectors takes from a form
                scanned += [f.get("css_selector"), f.get("submit_css_selector"), f.get("opener_css_selector"),
                            *f.get("outer_opener_selectors", ())]
                for x in f["fields"]:
                    scanned += [x.get("css_selector"), x.get("opener_css_selector"), *x.get("outer_opener_selectors", ())]
        seen = any(s.get("page_id") in ids for s in recorded) or any(same(x) for x in scanned)
        if ids and worked and not seen:
            unseen.append(route)
    return unseen, recorded
