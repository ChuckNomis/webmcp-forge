"""A read that clicks each radio of one choice group becomes a read with that choice as its input, by code.

A chain-store site lists its outlets with a region filter: radios North, Center, South in no form and with no
submit (the scanner's lone choice form). The explorer clicked each region and read the list after each, and
the design came out with no inputs:

    click input[data-cat="31"], extract li.branch-row, click input[data-cat="30"], extract ..., ...

So the tool always read every region, and an agent could not ask for one. Code now writes instead:

    input  branch_regions: enum ["צפון", "מרכז", "דרום"]   (the options the explorer clicked)
    steps  select [name="branch_regions"] = {{branch_regions}}, extract li.branch-row

- Only a `dom_simulation` tool that has no inputs (a consequential one too: it becomes a read, readOnlyHint
  true and no approval, only when _proven_choice_forms proves every choice only reads), and whose steps are only clicks and
  extracts, with two or more clicks. Each click must be a step the explorer recorded (same css selector, on a
  page of the group's form and, when the tool lists `available_on`, on one of its routes) whose label is an option of one radio field of one form that is not native and has
  no submit; every click of the tool on that same field, or on the same field (css selector and options) of
  another of the tool's pages (each page's own radio selectors: one select works on each).
- The enum holds every option of that field the explorer clicked on the field's page, in the field's order (the
  model may leave one out); when that enum has no positive proof (_proven_choice_forms) or gets an error, only the option values of the tool's clicks, in order,
  each once (a label two options share refuses the tool); the input's description names each value's label when it differs. The select step uses the field's css
  selector (the scanner's group selector, `[name="..."]`); the loader chooses a radio by value. Each distinct
  extract step stays once, in order.
- It must add no error: the tool is checked alone (`validate_scan_result` on a one-tool draft,
  `whole_draft=False`) and kept only with no error at all; the validator's choice rule (approval._choice_risks)
  still asks that each enum value was clicked and only read.
- A review note that starts with `code: ` says what changed.

A consequential tool that only selects in such choices, waits (wait_for) and extracts (the model made the region filter a write
because the scanner calls the loose choice form "mutating", so the loader asked "Allow?") becomes a read
(readOnlyHint true, not consequential, no approval) by code, kept only when the validator then finds no error:
its choice rule asks that each value the select can choose was clicked and only read.

A consequential read whose only clicks are jump links (`<a href="#sales">`, _without_jumps) loses those clicks and
becomes a read: a link to "models in 60 payments" only scrolls, but its words made the loader ask "Allow?".
"""

from __future__ import annotations

import copy
import re
from typing import Any, TypeVar

from pydantic import BaseModel
from webmcp_forge_schema import validate_doc

from .family_routes import _one_tool_draft
from .site_index import SiteIndex
from .validate import CODE_NOTE, validate_scan_result
from .validate.approval import _proven_choice_forms
from .validate.common import CODE_RULE_SKIP, _routes_overlap, _same_element

Answer = TypeVar("Answer", bound=BaseModel)


def _group(tool: dict[str, Any], site_map: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str], bool] | None:
    """The radio field every click of the tool chooses in, the option values clicked, in order, the options
    the explorer clicked on every page of that field (_clicked_options), and whether it is on several pages."""
    steps = tool["action"]["steps"]
    clicks = [st for st in steps if st.get("op") == "click"]
    if len(clicks) < 2 or any(st.get("op") not in ("click", "extract") for st in steps):
        return None
    found: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    values: list[str] = []
    used: set[int] = set()
    # only clicks on the tool's own pages: one selector (`input[data-cat="all"]`) may be on two filter pages
    routes = {p["id"]: p.get("route_template") for p in site_map.get("pages") or []}
    own = set(tool.get("available_on") or [])
    for st in clicks:
        hits = set()
        for rec in site_map.get("steps") or []:
            if (rec["kind"] != "click" or rec.get("css_selector") != st.get("selector")
                    or (own and not any(_routes_overlap(routes.get(rec["page_id"]) or "", r) for r in own))):
                continue
            label = str(rec.get("label") or "").strip()
            for form in site_map["forms"]:
                if form["native"] or form.get("submit_selector") or form["page_id"] != rec["page_id"]:
                    continue
                for field in form["fields"]:
                    options = [str(o) for o in field.get("options") or []]
                    labels = [str(o) for o in field.get("option_labels") or options]
                    if field["type"] == "radio" and field.get("css_selector"):
                        for k, text in enumerate(labels):
                            if text == label and k < len(options):  # every option of that label: two refuse it
                                found[id(field)] = (form, field)
                                hits.add((id(field), options[k]))
        if len({v for _, v in hits}) != 1:
            return None  # not one option: unknown or ambiguous
        values.append(next(iter(hits))[1])
        used |= {fid for fid, _ in hits}
    # one field, or the same field (selector and options) on several pages of the tool: the outlet and the
    # repair-point pages each have the region radios, North is data-cat 31 on one and 52 on the other
    kinds = {(found[f][1]["css_selector"], tuple(map(str, found[f][1].get("options") or []))) for f in used}
    if len(kinds) != 1 or len({found[f][0]["page_id"] for f in used}) != len(used):
        return None  # clicks in two fields
    pairs = [found[f] for f in used]
    form, field = pairs[0]
    seen = [o for o in _clicked_options(tool, form, field, site_map)
            if all(o in _clicked_options(tool, f2, fld2, site_map) for f2, fld2 in pairs[1:])]
    return field, list(dict.fromkeys(values)), seen, len(pairs) > 1


def _field_routes(tool: dict[str, Any], field: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """The routes of the tool's pages that have the same loose radio field (css selector and options), in page
    order: a write made a read is offered only where its one select works, never on a page it did not list."""
    routes = {p["id"]: p.get("route_template") for p in site_map.get("pages") or []}
    want = (field["css_selector"], [str(o) for o in field.get("options") or []])
    found = [routes.get(form["page_id"]) for form in site_map["forms"]
             if not form["native"] and not form.get("submit_selector")
             and any(f["type"] == "radio" and (f.get("css_selector"), [str(o) for o in f.get("options") or []]) == want
                     for f in form["fields"])]
    own = tool.get("available_on") or []
    if not own:  # a global write: only where the field is
        return list(dict.fromkeys(r for r in found if r))
    # a field route takes the place of an own route only when it is literal: never widen /a/north to /a/{slug}
    return list(dict.fromkeys(r if "{" not in r else o for r in found if r for o in own if _routes_overlap(r, o)))


def _same_fields(tool: dict[str, Any], field: dict[str, Any], site_map: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(form, field) of the same loose radio field (css selector) on each page of the tool."""
    routes = {p["id"]: p.get("route_template") or "" for p in site_map.get("pages") or []}
    own = tool.get("available_on") or []
    return [(form, f) for form in site_map["forms"] if not form["native"] and not form.get("submit_selector")
            and (not own or any(_routes_overlap(routes.get(form["page_id"], ""), r) for r in own))
            for f in form["fields"] if f["type"] == "radio" and f.get("css_selector") == field["css_selector"]]


def _only_read(tool: dict[str, Any], field: dict[str, Any], value: str, site_map: dict[str, Any]) -> bool:
    """Each recorded click on this choice only read, on the tool's pages where the explorer clicked it."""
    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}
    routes = [pages[f["page_id"]] for f, fld in _same_fields(tool, field, site_map)
              if value in _clicked_options(tool, f, fld, site_map)]
    one = {"input_schema": {}, "available_on": routes, "action": {"type": "dom_simulation", "steps": [
        {"op": "select", "selector": field["css_selector"], "value": value}, {"op": "extract", "selector": "body"}]}}
    return bool(routes and _proven_choice_forms(one, {}, site_map, {r["id"]: r for r in site_map.get("requests") or []}))


def _clicked_options(tool: dict[str, Any], form: dict[str, Any], field: dict[str, Any],
                     site_map: dict[str, Any]) -> list[str]:
    """Every option of the field the explorer clicked on the field's page (the tool clicked Center, South and
    all; the explorer also clicked North there), in the field's order; a label two options share is left out."""
    options = [str(o) for o in field.get("options") or []]
    labels = [str(o) for o in field.get("option_labels") or options]
    clicked = {str(rec.get("label") or "").strip() for rec in site_map.get("steps") or []
               if rec["kind"] == "click" and rec["page_id"] == form["page_id"]}
    return [o for o, text in zip(options, labels) if text in clicked and labels.count(text) == 1]


def _choice_only(tool: dict[str, Any], site_map: dict[str, Any]) -> bool:
    """Steps are selects on loose "mutating" radios (no form, no submit) and end with an extract after the last
    select; the validator (approval._proven_choice_forms) decides whether each choice is proven a read."""
    loose = {f["css_selector"] for form in site_map["forms"] if not form["native"] and not form.get("submit_selector")
             and form["risk"] == "mutating" for f in form["fields"] if f["type"] == "radio" and f.get("css_selector")}
    steps = tool["action"]["steps"]
    return (bool(steps) and steps[-1].get("op") == "extract" and all(st.get("op") in ("select", "extract", "wait_for") for st in steps)
            and any(st.get("op") == "select" for st in steps)
            and all(st.get("selector") in loose for st in steps if st.get("op") == "select"))


def _keep_proven_values(tool: dict[str, Any], ev: dict[str, Any], site_map: dict[str, Any],
                        requests: dict[str, Any]) -> list[str]:
    """Narrow the one input enum of a one-select tool to the values proven alone (the explorer clicked North,
    Center and South on the repair-point page, not "all"); edit the tool in place, return the values left out.
    Nothing changes when no value, or every value, is proven."""
    selects = [st for st in tool["action"]["steps"] if st.get("op") == "select"]
    slot = re.fullmatch(r"\{\{(\w+)\}\}", selects[0].get("value") or "") if len(selects) == 1 else None
    prop = ((tool.get("input_schema") or {}).get("properties") or {}).get(slot[1]) if slot else None
    enum = prop.get("enum") if isinstance(prop, dict) else None
    if not isinstance(enum, list) or len(enum) < 2:
        return []

    def proven(v: Any) -> bool:
        one = copy.deepcopy(tool)
        one["input_schema"]["properties"][slot[1]]["enum"] = [v]
        return bool(_proven_choice_forms(one, ev, site_map, requests))
    keep = [v for v in enum if proven(v)]
    if not keep or len(keep) == len(enum):
        return []
    prop["enum"] = keep
    return [str(v) for v in enum if v not in keep]


_JUMP = re.compile(r"""a\[href=(["'])#[^"']+\1\]""")


def _without_jumps(tool: dict[str, Any], site_map: dict[str, Any]) -> dict[str, Any] | None:
    """The tool as a read without its clicks on jump links, or None when it does anything else than click them, wait and
    extract. A jump link: a control the scanner rates safe on each of the tool's pages, its address is a place on the same
    page, and no recorded click on it sent a request or left the page. A click can also open a hidden part, so the words
    of each extract, as the explorer read them after the click, must be on the page when it loads (its text or controls)."""
    steps = tool["action"].get("steps") or []
    clicks = {st.get("selector") or "" for st in steps if st.get("op") == "click"}
    if (not clicks or tool.get("consequential") is not True or not any(st.get("op") == "extract" for st in steps)
            or any(st.get("op") not in ("click", "wait_for", "extract") for st in steps)):
        return None
    routes = {p["id"]: p.get("route_template") or "" for p in site_map.get("pages") or []}
    own = tool.get("available_on") or []

    def found(items: str, sel: str) -> list[dict[str, Any]]:
        return [x for x in site_map.get(items) or [] if x.get("css_selector") and _same_element(sel, x["css_selector"])
                and any(_routes_overlap(routes.get(x["page_id"], ""), r) for r in own)]
    for sel in clicks:
        links = found("actions", sel)
        effects = [a.get("result") or {} for a in links] + found("steps", sel)
        if (not links or any(e.get("request_ids") or e.get("navigated_to") for e in effects)
                or not all(a.get("role") == "link" and a["risk"] == "safe" and any(
                    _JUMP.fullmatch(s) for s in (a["css_selector"], *(a.get("fallback_css_selectors") or ()))) for a in links)):
            return None
    def at_load(page_id: str) -> str:
        page = next(p for p in site_map["pages"] if p["id"] == page_id)
        return " ".join(" ".join([page.get("text_excerpt") or "", *(
            a.get("text") or "" for a in site_map["actions"] if a["page_id"] == page_id)]).split())
    for st in steps:
        if st["op"] == "extract":
            reads = [r for r in found("steps", st.get("selector") or "") if r["kind"] == "extract"]
            if not reads or not all(r.get("value", "").strip() and " ".join(r["value"].split(" | ")[0].split()) in at_load(r["page_id"])
                                    for r in reads):
                return None
    new = copy.deepcopy(tool)
    new["action"]["steps"] = [st for st in new["action"]["steps"] if st["op"] != "click"]
    new.update(consequential=False, requires_end_user_approval=False)
    new.pop("approval", None)
    new["annotations"] = {**(new.get("annotations") or {}), "readOnlyHint": True}
    return new


def fix_choice_reads(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """Edit the tools of a draft (`manifest.tools`) or a unit's answer (`tools`) in place; return the notes."""
    manifest = doc.get("manifest") or {}
    tools = manifest["tools"] if "manifest" in doc else doc.get("tools") or []
    notes: list[str] = []
    origin: str | None = None
    for i, tool in enumerate(tools):
        action = tool.get("action") or {}
        props = (tool.get("input_schema") or {}).get("properties")
        if action.get("type") == "dom_simulation" and not props and (new := _without_jumps(tool, site_map)):
            origin = origin or SiteIndex(site_map).origin
            one = _one_tool_draft(new, doc.get("evidence") or {}, doc.get("review_notes") or [], site_map, origin,
                                  manifest.get("auth"))
            if not (validate_doc("scan-result", one) or validate_scan_result(one, site_map, whole_draft=False)):
                tools[i] = new
                notes.append(f"{CODE_NOTE}{tool['name']}: its clicks only jump to a place on the same page, so they were "
                             "left out and it is a read (no approval asked)")
                continue
        if action.get("type") == "dom_simulation" and tool.get("consequential") is True and _choice_only(tool, site_map):
            new = copy.deepcopy(tool)
            new["consequential"] = False
            new["requires_end_user_approval"] = False
            new.pop("approval", None)
            new["annotations"] = {**(new.get("annotations") or {}), "readOnlyHint": True}
            requests = {r["id"]: r for r in site_map.get("requests") or []}
            ev = (doc.get("evidence") or {}).get(tool["name"]) or {}
            dropped = _keep_proven_values(new, ev, site_map, requests)
            origin = origin or SiteIndex(site_map).origin
            one = _one_tool_draft(new, doc.get("evidence") or {}, doc.get("review_notes") or [], site_map, origin,
                                  manifest.get("auth"))
            if (_proven_choice_forms(new, ev, site_map, requests)  # a positive proof, not only no error
                    and not (validate_doc("scan-result", one) or validate_scan_result(one, site_map, whole_draft=False))):
                tools[i] = new
                notes.append(f"{CODE_NOTE}{tool['name']}: it only picks a choice the scan proved only reads and "
                             "reads the page back, so it is a read (no approval asked)"
                             + (f"; the choices {', '.join(dropped)} had no proof and were left out" if dropped else ""))
            continue
        # a write the model made of the clicks (b41) becomes a read only with a positive proof, as above; its
        # clicks must be on inputs, as the proof's recorded clicks are (Codex review: a POST button labelled North)
        write = tool.get("consequential") is True
        if action.get("type") != "dom_simulation" or tool.get("consequential") not in (False, True) or props:
            continue
        if write and not all(re.match(r"input(?![\w-])", st.get("selector") or "")
                             for st in action.get("steps") or [] if st.get("op") == "click"):
            continue
        dropped: list[str] = []
        got = _group(tool, site_map)
        if got is None:
            continue
        field, own_values, seen, pages = got
        name = field["name"] if str(field.get("name") or "").isidentifier() else "choice"
        extracts = list({repr(sorted(st.items())): st for st in action["steps"] if st["op"] == "extract"}.values())
        options = [str(o) for o in field.get("options") or []]
        labels = [str(o) for o in field.get("option_labels") or options]
        origin = origin or SiteIndex(site_map).origin
        # every option the explorer clicked there first (the model may leave one out), then only the tool's clicks
        tries = [seen] if seen and seen != own_values else []
        # last, for a read: without a choice nobody clicked on one of the tool's pages ("all", clicked on one page only,
        # took the regions of both pages with it); a choice that was clicked and wrote stays in, so the proof fails
        everywhere = [v for v in own_values if all(v in _clicked_options(tool, f, fld, site_map)
                                                   for f, fld in _same_fields(tool, field, site_map))]
        left_out = [v for v in own_values if v not in everywhere]
        fewer = [everywhere] if not write and len(everywhere) > 1 and left_out and all(
            _only_read(tool, field, v, site_map) for v in left_out) else []
        for values in tries + [own_values] + fewer:
            if values is everywhere:
                dropped = left_out
            said = [v if labels[options.index(v)] == v else f"{v} ({labels[options.index(v)]})" for v in values]
            new = copy.deepcopy(tool)
            new["input_schema"] = {"type": "object", "required": [name], "additionalProperties": False,
                                   "properties": {name: {"type": "string", "title": "Choice",
                                                         "description": "One of: " + ", ".join(said),
                                                         "enum": values}}}
            new["action"] = {**action, "steps": [{"op": "select", "selector": field["css_selector"],
                                                  "value": "{{" + name + "}}"}] + copy.deepcopy(extracts)}
            if write:
                new.update(consequential=False, requires_end_user_approval=False)
                new.pop("approval", None)
                new["annotations"] = {**(new.get("annotations") or {}), "readOnlyHint": True}
                new["available_on"] = _field_routes(new, field, site_map)
                dropped = _keep_proven_values(new, (doc.get("evidence") or {}).get(tool["name"]) or {}, site_map,
                                    {r["id"]: r for r in site_map.get("requests") or []})
                values = new["input_schema"]["properties"][name]["enum"]
                said = [v if labels[options.index(v)] == v else f"{v} ({labels[options.index(v)]})" for v in values]
                new["input_schema"]["properties"][name]["description"] = "One of: " + ", ".join(said)
            one = _one_tool_draft(new, doc.get("evidence") or {}, doc.get("review_notes") or [], site_map, origin,
                                  manifest.get("auth"))
            # a value the tool did not click, or a choice on several pages, needs a positive proof on every form of
            # the tool's pages, not only the cited one (Codex review: East read on one page and wrote on the other)
            if (values is not own_values or pages or write) and not _proven_choice_forms(
                    new, (doc.get("evidence") or {}).get(tool["name"]) or {}, site_map,
                    {r["id"]: r for r in site_map.get("requests") or []}):
                continue
            if not (validate_doc("scan-result", one) or validate_scan_result(one, site_map, whole_draft=False)):
                break
        else:
            continue  # the choice tool would have an error: the model's tool stays
        tools[i] = new
        how = "its clicks on the choices" if values is own_values else "the choices the explorer clicked,"
        notes.append(f"{CODE_NOTE}{tool['name']}: {how} {', '.join(said)} became the input "
                     f"{name} (one select step on {field['css_selector']}), so an agent asks for one choice"
                     + ("; the scan proved each choice only reads, so it is a read (no approval asked)" if write else "")
                     + (f"; the choices {', '.join(dropped)} had no proof and were left out" if dropped else ""))
    notes += drop_shadowed_reads(doc, tools, site_map)
    doc.setdefault("review_notes", [])
    doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


# shortcut: the words of an "all" option in English and Hebrew; a site in another language keeps its plain read
_ALL_WORDS = {"all", "any", "everything", "הכל", "הכול", "כל האזורים"}


def _full_choice(tool: dict[str, Any], routes: list[str], site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The extract steps of a read that picks a choice whose enum holds every option of its field on each of
    `routes`, one of them an "all" option (the list as the page first shows it: Codex review, a page can show
    every branch with no radio checked); empty when it is no such read."""
    steps = (tool.get("action") or {}).get("steps") or []
    selects = [st for st in steps if st.get("op") == "select"]
    if (tool.get("consequential") is not False or (tool.get("action") or {}).get("type") != "dom_simulation"
            or len(selects) != 1 or any(st.get("op") not in ("select", "extract", "wait_for") for st in steps)):
        return []
    slot = re.fullmatch(r"\{\{(\w+)\}\}", selects[0].get("value") or "")
    enum = (((tool.get("input_schema") or {}).get("properties") or {}).get(slot[1]) or {}).get("enum") if slot else None
    if not isinstance(enum, list):
        return []
    pages = {p["id"]: p.get("route_template") or "" for p in site_map["pages"]}
    for route in routes:  # each route on its own: a route where the field was not seen keeps the plain read
        fields = [fld for f in site_map["forms"] if _routes_overlap(route, pages.get(f["page_id"], ""))
                  for fld in f["fields"] if fld.get("css_selector") == selects[0].get("selector")]
        if not fields or any(not set(map(str, fld.get("options") or [])) <= set(map(str, enum)) for fld in fields):
            return []
        if not all(any(str(lab).strip().lower() in _ALL_WORDS and str(o) in map(str, enum)
                       for o, lab in zip(fld.get("options") or [], fld.get("option_labels") or fld.get("options") or []))
                   for fld in fields):
            return []
    return [st for st in steps if st.get("op") == "extract"]


def drop_shadowed_reads(doc: dict[str, Any], tools: list[dict[str, Any]], site_map: dict[str, Any]) -> list[str]:
    """Drop a no-input read that only extracts what another read on all its routes extracts after picking any
    option of a choice (chain-store run b37: find_outlets_by_region read the list as the page showed it and said
    "North"; filter_branch_locations picks any region, "all" too, and reads the same list). Its pages and job
    coverage go to the read that stays (leftovers.join_duplicate)."""
    from .leftovers import join_duplicate  # noqa: PLC0415

    evidence = doc.get("evidence") or {}
    notes: list[str] = []
    gone: set[int] = set()
    for tool in tools:
        steps = (tool.get("action") or {}).get("steps") or []
        routes = tool.get("available_on") or []
        if ((tool.get("action") or {}).get("type") != "dom_simulation" or tool.get("consequential") is not False
                or ((tool.get("input_schema") or {}).get("properties")) or not routes or not steps
                or any(st.get("op") != "extract" for st in steps)):
            continue
        kept = next((o for o in tools if o is not tool and id(o) not in gone and o.get("available_on")
                     and all(r in o["available_on"] for r in routes)
                     and all(st in _full_choice(o, routes, site_map) for st in steps)),  # attributes too
                    None)
        if kept is None:
            continue
        # its pages only: a read-only flow it cited would make the choice read's select an error
        join_duplicate(kept, evidence.get(kept["name"]), tool, evidence.get(tool["name"]), ("page_ids",))
        for flow in (evidence.get(tool["name"]) or {}).get("flow_ids") or []:
            if not any(flow in ((evidence.get(o["name"]) or {}).get("flow_ids") or []) for o in tools
                       if o is not tool and id(o) not in gone):
                doc.setdefault("skipped", []).append({
                    "target": flow, "reason": f"{kept['name']} reads this list after picking any choice; this flow "
                                              f"read one state of it with no input to pick it {CODE_RULE_SKIP}"})
        evidence.pop(tool["name"], None)
        gone.add(id(tool))
        for cover in doc.get("job_coverage") or []:
            if cover.get("tool") == tool["name"]:
                cover["tool"] = kept["name"]
        notes.append(f"{CODE_NOTE}dropped {tool['name']}: it only read what {kept['name']} reads after picking any "
                     "choice, and it had no input to pick one")
    tools[:] = [t for t in tools if id(t) not in gone]
    return notes


def fix_answer_choice_reads(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    if not fix_choice_reads(doc, site_map):
        return answer
    return type(answer).model_validate(doc)
