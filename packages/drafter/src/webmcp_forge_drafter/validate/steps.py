"""Rules for recorded DOM steps: route, kind, instance-specific controls, item pages, links, linked selects."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_schema.selectors import is_pure_css
from ..site_index import instance_specific, link_field, link_is_ambiguous

from .common import _PLACEHOLDER, _is_family_route, _names, _norm_route, _routes_overlap, _template_literal_ids
from .css import _SelectorIndex
from .forms import (_WHOLE_PLACEHOLDER, _choice_values, _field_input_errors, _lost_zeros_errors, _scoped_fields,
                    _selector_fields)


def _squash(text: str) -> str:
    return "".join(text.split()).lower()   # as the loader compares an option's text


def choice_click_errors(name: str, tool: dict[str, Any], props: dict[str, Any], steps_index: _SelectorIndex,
                        page_routes: dict[str, str], review_notes: list[str],
                        known_exact_routes: set[str] | None = None) -> list[str]:
    """#3: a page sells two ticket bundles, and the explorer clicked one. A click with a `value` takes the option from an
    input: the selector is the recorded group, the value one whole {{input}}, and an enum holds only options that every
    recording on the tool's pages has.
    A tool with inputs that always clicks the same option is refused, unless a review note names the tool and the
    option."""
    errors: list[str] = []
    for st, _, recorded, here in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        if st["op"] != "click":
            continue
        sel = st.get("selector")
        steps = [s for s in here or recorded if s.get("choices")]
        groups = [s["choices"] for s in steps if s["choices"]["selector"] == sel]
        if (value := st.get("value")) is None:
            if groups:
                errors.append(f"{name}: click {sel} finds several options; add the value {{{{input}}}} that chooses one")
            for s in steps if props and not groups else []:
                if any(_names(name, note) and s["label"] in note for note in review_notes):
                    continue
                errors.append(f"{name}: click {sel} always chooses {s['label']!r}, one of: {' | '.join(s['choices']['labels'][:12])}. "
                              f"The visitor chooses: write a click step with the selector {s['choices']['selector']} and the value "
                              "{{input}} instead, and drop another fixed click on the same options; or add a review note naming "
                              "the tool and this option that says why it is fixed")
            continue
        if not groups:
            errors.append(f"{name}: click {sel} has a value, but the explorer recorded no options there: use the "
                          "as_input step of get_flow's choices, or remove the value")
            continue
        match = _PLACEHOLDER.fullmatch(value)
        schema = props.get(match.group(1)) if match else None
        if not isinstance(schema, dict) or schema.get("type") != "string":
            errors.append(f"{name}: the value of click {sel} must be one whole {{{{input}}}} of type string")
            continue
        known = set.intersection(*({_squash(t) for t in g["labels"]} for g in groups))
        wrong = [v for v in _choice_values(schema) or [] if not isinstance(v, str) or _squash(v) not in known]
        if wrong:
            errors.append(f"{name}: input {match.group(1)} has {wrong[0]!r}, which is not an option of {sel} on each page the explorer saw; "
                          "copy the texts from get_flow's choices, or use no enum when the options change")
    return list(dict.fromkeys(errors))


def _instance_specific_errors(name: str, tool: dict[str, Any], steps_index: _SelectorIndex,
                              controls: set[str], review_notes: list[str]) -> list[str]:
    """A reusable tool (it takes inputs) must not end on a click that opens one example result: the
    explorer's search for "Admin in Gush Dan" ended on job 1000001's details, but the tool is for any
    search. A click after a fill or select step with a {{placeholder}} that looks instance-specific
    (site_index.instance_specific) is an error, unless a review note names the tool and the number
    (or the selector). A tool with no input before the click (a detail tool) may click it."""
    errors: list[str] = []
    seen_input = False
    for st in tool["action"]["steps"]:
        sel = st.get("selector")
        if st["op"] in ("fill", "select") and _PLACEHOLDER.search(str(st.get("value") or "")):
            seen_input = True
            continue
        if st["op"] != "click" or not seen_input or not sel or st.get("value") is not None:
            continue
        labels = [s.get("label") or "" for s in steps_index.same(sel)]
        why = instance_specific(sel, labels, controls)
        if why is None:
            continue
        key = why.rsplit(": ", 1)[1] if ": " in why else sel
        if any(_names(name, note) and key in note for note in review_notes):
            continue
        errors.append(f"{name}: step {sel} opens one example result ({why}) after the tool's inputs; end the tool "
                      "at the search and make the detail its own tool or a skip, or add a review note naming the "
                      f"tool and {key}")
    return list(dict.fromkeys(errors))


def _item_page_errors(name: str, tool: dict[str, Any], steps_index: _SelectorIndex, page_routes: dict[str, str],
                      known_exact_routes: set[str], review_notes: list[str],
                      family_routes: set[str]) -> list[str]:
    """A tool with no input before a click that the explorer saw open an item page (a route with a
    placeholder, such as /products/{id}) and that reads after it always reads that one item (#244):
    demostore's read_furniture_product clicked the 96th card on /collections/furniture and read the WALNUT
    table. The loader can not open another page or take the item as a selector, so the fix is a read on the
    item page (available_on that route, the extract steps only), unless a review note names the tool and
    that whole route. Only click recordings count, and only those on the routes where the step runs
    (_walk_recorded; every one when the tool has no available_on); a click that stays on its page's route
    (a tab: /reservation/1?tab=details) opens no other item. Each destination is judged on its own. A
    click after an input is _instance_specific_errors' job. `family_routes` (the pages' templates, #307)
    decides what is a family while walking; `known_exact_routes` (also followed links) what a click opened."""
    steps = tool["action"]["steps"]
    before_read = {id(st) for i, st in enumerate(steps) if any(s["op"] == "extract" for s in steps[i + 1:])}
    errors: list[str] = []
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes, family_routes):
        if st["op"] in ("fill", "select") and _PLACEHOLDER.search(str(st.get("value") or "")):
            break
        if st["op"] != "click" or id(st) not in before_read:
            continue
        for rec in (here if routes is not None else recorded):
            nav = rec.get("navigated_to")
            route = _template_literal_ids(urlsplit(nav).path or "/") if rec["kind"] == "click" and nav else ""
            if ("{" not in route or _norm_route(route) not in known_exact_routes
                    or _norm_route(route) == _norm_route(page_routes.get(rec["page_id"] or "", ""))):
                continue
            # a full stop may end the sentence; `.json` goes on to another route
            whole = re.compile(rf"(?<![\w/{{}}.-]){re.escape(route)}(?![\w/{{}}-]|\.[\w/{{}}-])")
            if not any(_names(name, note) and whole.search(note) for note in review_notes):
                errors.append(f"{name}: step {st['selector']} opens one item page ({route}) and the tool reads it, so it "
                              "always reads that one item; make it a read on that page instead: available_on "
                              f"[\"{route}\"] and only the extract steps, or add a review note naming the tool and {route}")
    return list(dict.fromkeys(errors))


def _link_click_errors(name: str, tool: dict[str, Any], steps_index: _SelectorIndex, page_routes: dict[str, str],
                       family_routes: set[str]) -> list[str]:
    """A click that every recording on its route saw load another page, with steps after it (#332): the
    loader's run dies with the old page ("Execution context was destroyed"), so those steps never run.
    Lakeside's browse_events_list clicked the "all events" link first and its other 5 steps were lost.
    Fix: start the tool on the page the link opens (available_on) without the click, or end with it.
    A click as the last step is fine (a `navigate` after it does not save the tool: the run is gone); a read after a click to a {placeholder}
    route is _item_page_errors' job."""
    steps = tool["action"]["steps"]
    errors: list[str] = []
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes, family_routes):
        if st["op"] != "click":
            continue
        # click recordings only (an extract of the same selector says nothing); every one when no available_on
        seen = [s for s in (here if routes is not None else recorded) if s["kind"] == "click"]
        def leaves(s: dict[str, Any]) -> bool:  # each recording against its own page's route
            nav = urlsplit(s["navigated_to"]).path or "/" if s.get("navigated_to") else None
            return nav is not None and not _routes_overlap(nav, page_routes.get(s["page_id"] or "", ""))
        # every recording must leave (one that stayed may be a tab)
        if not seen or not all(leaves(s) for s in seen):
            continue
        away = sorted({urlsplit(s["navigated_to"]).path or "/" for s in seen})
        i = next(i for i, x in enumerate(steps) if x is st)
        # a {placeholder} route is _item_page_errors' for a read after it (it allows a review note)
        if "{" in _template_literal_ids(away[0]) and all(x["op"] == "extract" for x in steps[i + 1:]):
            continue
        if i < len(steps) - 1:  # not the last step: the steps after it never run
            dest = _template_literal_ids(away[0]).rstrip("/") or "/"
            errors.append(f"{name}: step {st['selector']} goes to another page ({dest}) and the tool has steps after "
                          "it, which never run on the new page; start the tool on that page instead: available_on "
                          f"[\"{dest}\"] without this click, or make the click the last step")
    return list(dict.fromkeys(errors))


# Which manifest ops may use a positional selector recorded by a step of each kind.
_OPS_FOR_KIND = {"select": ("select", "fill"), "fill": ("fill", "select"), "click": ("click",), "check": ("select", "click"),
                 "extract": ("extract",)}


def _unstable_step_errors(name: str, tool: dict[str, Any], steps_index: _SelectorIndex,
                          page_routes: dict[str, str], known_exact_routes: set[str] | None = None) -> list[str]:
    """#487: a step on the selector of a recorded step marked `unstable` (its page, loaded again, no
    longer had it) is refused on the routes where the step may run (everywhere for a tool with no
    available_on). `maybe`, not `same`: `.book` may be the unstable `button.book`."""
    errors = []
    for st, routes, _, _ in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        shaky = [s for s in steps_index.maybe(st.get("selector")) if s.get("unstable") and (
            routes is None or any(_routes_overlap(r, page_routes.get(s["page_id"] or "", "")) for r in routes))]
        if shaky:
            errors.append(f"{name}: selector {st['selector']} is the explorer's step {shaky[0]['id']}, which changed "
                          "on a new load of its page (unstable); no tool may use it: leave the step or the tool out")
    return errors


def _disabled_field_errors(name: str, tool: dict[str, Any], site_map: dict[str, Any], ev: dict[str, Any], steps_index: _SelectorIndex,
                           page_routes: dict[str, str], known_exact_routes: set[str] | None = None) -> list[str]:
    """A fill, select or click on a field the page keeps off (`disabled`, also after the scan filled the form): the
    loader refuses it. One route where the step may run is enough (one copy of the form may be on, another off).
    Not when the explorer set the field itself on that route: something the scan does not press can turn it on."""
    errors = []
    for st, routes, _, _ in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        sel = st.get("selector")
        if not sel or st["op"] not in ("fill", "select", "click"):
            continue
        scoped = {id(x) for x in _scoped_fields(sel, tool, site_map, ev)}
        set_on = {page_routes.get(s["page_id"] or "") for s in steps_index.maybe(sel) if s["kind"] in ("fill", "select", "check", "click")}
        for form, fld in _selector_fields(sel, site_map):
            route = page_routes.get(form["page_id"], "")
            if fld.get("disabled") and route not in set_on and (
                    id(fld) in scoped if routes is None else any(_routes_overlap(r, route) for r in routes)):
                errors.append(f"{name}: step {st['op']} {sel} sets {fld['name'] or sel}, which the page keeps disabled "
                              f"on {route} (also after the scan filled the form); the loader refuses it: leave the step and "
                              "its input out, and add a review note that the person sets it on the page")
                break
    return errors


def _walk_recorded(tool: dict[str, Any], steps_index: _SelectorIndex, page_routes: dict[str, str],
                   known_exact_routes: set[str] | None = None):
    """Each step of a dom_simulation (but a navigate) with where it runs: (step, routes, recorded, here).

    `routes` are the routes the page may be on: the tool's available_on at the start, the route of a
    `navigate` after one; None when the tool has no available_on (it runs on every page). A click
    moves each route on its own: a route the click was recorded on, where the recordings there went
    somewhere (`navigated_to`), becomes the routes they went to; a route where it was not recorded,
    or where a recording there stayed on its page, stays as well. `recorded` are the explorer's steps
    with the same selector (by selector_key), `here` those recorded on a page of one of `routes`.
    A family route (_is_family_route; checked when `known_exact_routes` is given) always stays after
    a click as well: a job page nobody saw may go somewhere else, so only a navigate step fixes it.
    """
    routes: list[str] | None = list(tool.get("available_on") or []) or None
    for st in tool["action"]["steps"]:
        if st["op"] == "navigate":
            if st.get("url"):
                routes = [urlsplit(st["url"]).path or "/"]
            continue
        recorded = steps_index.same(st.get("selector"))
        here = [s for s in recorded if routes is not None
                and any(_routes_overlap(r, page_routes.get(s["page_id"] or "", "")) for r in routes)]
        yield st, routes, recorded, here
        if st["op"] == "click" and routes is not None:
            moved: list[str] = []
            for r in routes:
                on_r = [s for s in here if _routes_overlap(r, page_routes.get(s["page_id"] or "", ""))]
                went = [s["navigated_to"] for s in on_r if s.get("navigated_to")]
                moved += [urlsplit(n).path or "/" for n in went]
                family = known_exact_routes is not None and _is_family_route(r, known_exact_routes)
                if not went or len(went) < len(on_r) or family:
                    moved.append(r)  # not recorded here, a recording here stayed on its page, or a family
            routes = list(dict.fromkeys(moved))


def _linked_select_errors(name: str, tool: dict[str, Any], props: dict[str, Any], steps_index: _SelectorIndex,
                          page_routes: dict[str, str], forms: list[dict[str, Any]],
                          review_notes: list[str], known_exact_routes: set[str] | None = None) -> list[str]:
    """A dom_simulation fill or select step on a recorded step selector, whose value is one whole
    {{input}}, fills the form field the step was linked to (site_index.link_field). Only recorded
    steps of a fitting kind on the route where the tool's step runs count (every recording when the
    tool has no available_on; a family route such as /jobs/{slug}/ stays after a click, see
    _walk_recorded). When a linked field is a select with a fixed list of options, the
    input must list them as its enum (or const branches), and only those values: the job board's
    region values are slugs such as `%d7%92%d7%95%d7%a9-%d7%93%d7%9f`, which no caller would guess.
    When the step runs on routes where it fills different fields, each value must be an option of
    every one of them. Options the page loads after another field (`loaded_by_page`) are an example,
    so there an enum is refused instead. A recorded select step that links to no field, or to
    fields that differ, leaves nothing to check: then the input needs an enum, or a review note that
    names the tool and the input."""
    errors: list[str] = []
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        match = _WHOLE_PLACEHOLDER.match(str(st.get("value") or "")) if st["op"] in ("fill", "select") else None
        if match is None:
            continue
        candidates = [s for s in (here if routes is not None else recorded)
                      if st["op"] in _OPS_FOR_KIND.get(s["kind"], ())]
        if not candidates:
            continue
        prop = match.group(1)
        schema = props.get(prop) if isinstance(props.get(prop), dict) else {}
        values = _choice_values(schema)
        links: list[dict[str, Any]] = []
        unlinked = False
        for s in candidates:
            link = link_field(s, forms)
            if link is None:
                unlinked = unlinked or (s["kind"] == "select" and link_is_ambiguous(s, forms))
            elif all(link["field"] is not other["field"] for other in links):
                links.append(link)
        fixed = []
        for link in links:
            fld = link["field"]
            errors += _lost_zeros_errors(name, prop, fld, props)
            if fld.get("type") != "select" or not fld.get("options"):
                continue
            if (fld.get("loaded_by_page") or {}).get("what") == "options":
                errors += _field_input_errors(name, prop, {**fld, "hidden": False}, props)
            else:
                fixed.append(link)
        if fixed and values is None:
            errors.append(f"{name}: input {prop} fills select {fixed[0]['field']['name']}, whose options are fixed; "
                          "give it an enum of the option values (get_flow's input_fields, or get_form "
                          f"{fixed[0]['form']['id']})")
        elif values is not None:
            errors += [f"{name}: input {prop} enum value {v!r} is not an option of {link['field']['name']}"
                       for link in fixed for v in values if v not in link["field"]["options"]]
        if (unlinked and values is None and not fixed
                and not any(_names(name, note) and _names(prop, note) for note in review_notes)):
            errors.append(f"{name}: input {prop} fills a select that could not be linked to one form field; give it "
                          f"an enum of the values the site takes, or add a review note naming the tool and {prop}")
    return list(dict.fromkeys(errors))


def _recorded_step_errors(name: str, tool: dict[str, Any], steps_index: _SelectorIndex,
                          page_routes: dict[str, str], known_exact_routes: set[str] | None = None) -> list[str]:
    """Rules for a dom_simulation step on a selector the explorer recorded in `steps`.

    A family route (/jobs/{slug}/ over literal job pages, _is_family_route; checked when
    `known_exact_routes` is given) also covers pages nobody saw, so a positional selector is refused
    there even when it was recorded on one of the covered pages, and also after a click from it
    (_walk_recorded keeps the family until a navigate step).

    A positional selector (not pure CSS, such as `div:nth-of-type(2) > form > select`) found one
    element on the page where it was recorded, and may mean another element, or nothing, on another
    page. So it is accepted only when, for EACH route where this step may run, a step of a matching
    kind (fill/select -> fill or select, click/check -> click) recorded it on a page of that route.
    Where the step runs: see _walk_recorded. A tool with no available_on runs on every page, so it
    gets none. A click on a selector recorded only by `check` steps is refused: a click toggles the box.
    That is judged page route by page route: the recordings on the routes where the step may run (all
    of them when the tool has no available_on, or none was made there) are grouped by the route of
    the page each was recorded on, and a page route with only check recordings is refused, even when
    another page has a click recording of the same selector (/jobs/a/ inside /jobs/{slug}/ does not
    hide /jobs/b/). A `select` step on a selector recorded only by `check` steps (judged page route by
    page route, the same way) sets that one box, so its value must be one whole `{{input}}` of type
    boolean (#264), also when no scanned field shows the box (the loader: `needs true or false`)."""
    errors: list[str] = []
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes, known_exact_routes):
        op, sel = st["op"], st.get("selector")
        if not recorded:
            continue
        if not is_pure_css(sel):
            family = [r for r in routes or [] if known_exact_routes is not None
                      and _is_family_route(r, known_exact_routes)]
            errors += [f"{name}: positional selector {sel} runs on {r}, a route that also covers pages the explorer "
                       "did not see; it is accepted only on the routes where it was recorded: use a pure CSS "
                       "selector, or list those routes" for r in family]
            missing = None if routes is None else [
                r for r in routes if r not in family and not any(op in _OPS_FOR_KIND.get(s["kind"], ())
                                             and _routes_overlap(r, page_routes.get(s["page_id"] or "", ""))
                                             for s in recorded)]
            if missing is None or missing:
                seen = ", ".join(f"{s['kind']} {s['id']} on {page_routes.get(s['page_id'] or '', '?')}"
                                 for s in recorded[:3])
                ops = " or ".join(dict.fromkeys(o for s in recorded for o in _OPS_FOR_KIND.get(s["kind"], ())))
                where = ", ".join(missing) if missing is not None else "every page: set available_on"
                errors.append(f"{name}: positional selector {sel} was recorded as {seen}; it is accepted only for a "
                              f"{ops or 'matching'} step on that route (this step runs on {where})")
        if op not in ("click", "select"):
            continue
        # Page route by page route, never pooled: after a click from a family route the step may
        # run on /apply/ (only a check there) or on a job page (a click there), and /jobs/{slug}/
        # covers /jobs/a/ (a click) and /jobs/b/ (only a check); /apply/ and /jobs/b/ still count.
        groups: dict[str, list[dict[str, Any]]] = {}
        for s in here or recorded:
            groups.setdefault(page_routes.get(s["page_id"] or "", ""), []).append(s)
        matched = next((g for g in groups.values() if {s["kind"] for s in g} == {"check"}), None)
        if not matched:
            continue
        ids = ", ".join(s["id"] for s in matched[:3])
        if op == "click":
            errors.append(f"{name}: step {sel} was recorded as a check ({ids}); a click toggles the box and "
                          "can turn a wanted value off; leave it out")
            continue
        # one box (#264): the loader sets it only from true or false, also with no scanned field
        match = _WHOLE_PLACEHOLDER.match(str(st.get("value") or ""))
        prop = (tool["input_schema"].get("properties") or {}).get(match.group(1)) if match else None
        if not isinstance(prop, dict) or prop.get("type") != "boolean":
            errors.append(f"{name}: step {sel} was recorded as a check ({ids}); a select step sets the box only "
                          f"from one boolean {{{{input}}}} (the loader needs true or false), not {st.get('value')}")
    return errors
