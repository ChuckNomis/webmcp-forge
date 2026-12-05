"""Rules for a `dom_simulation` tool (5): CSS-only selectors the scan saw, filled fields, recorded steps."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.templating import path_template

from ..site_index import is_tool_design, opening_clicks
from .common import _SAFE_RELATIVE, _is_card_field, _norm, _origin
from .context import Draft
from .files import _file_step_errors
from .forms import _dom_field_errors, _hidden_submit_errors, _opener_errors, _scoped_fields, _unproved_group_forms
from .steps import (_walk_recorded, _instance_specific_errors, _item_page_errors, _link_click_errors, _linked_select_errors,
                    _recorded_step_errors, _unstable_step_errors)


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
    errors += _search_read_errors(name, tool)
    errors += _opener_errors(name, tool, site_map, ev)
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
    return errors


# The verb only: the first word of the name or the description; "the job search form" is not one.
_SEARCH_VERB = re.compile(r"(?:search|find|look[_ ]?up)(?![a-z])", re.I)


def _search_read_errors(name: str, tool: dict[str, Any]) -> list[str]:
    """#616: a search tool (its name or description starts with search, find or look up) that types and
    then neither reads (extract) nor sends the search (a click) gives the agent nothing (stagehall run1:
    search_performance_by_name only filled the box). A click alone is enough: a search form that opens
    a results page unloads the tool's page, so no extract can follow it (jobsboard's search_jobs)."""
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
        # the same button by its aria-label, which the step script took as the step's label (Springfield run 9)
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
