"""Duplicate tools: the same action twice, a tool whose steps repeat a longer tool, one toggle tool per option."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from webmcp_forge_schema.patterns import risky_patterns

from webmcp_forge_schema.sites import split_target
from webmcp_forge_schema.units import request_families, url_origin
from ..site_index import checkbox_groups, is_fixed_check, is_tool_design, suggested_steps

from .common import _ANY_BRACES, _NORMALISE, _norm, _norm_route, _routes_overlap
from .css import selector_key
from .forms import _WHOLE_PLACEHOLDER, _choice_values


def _action_signature(action: dict[str, Any]) -> str:
    """A string that is equal for two actions that do the same thing.

    Placeholder names are ignored ({{q}} and {{query}} are the same slot); pinned constants are not,
    so `status=open` and `status=closed` stay different tools.
    """
    kind = action["type"]
    if kind == "api_call":
        req = action["request"]
        body = {"method": req["method"], "origin": split_target(req["path"])[0], "path": _norm(req["path"]), "query": req.get("query"),
                "body": req.get("body"), "navigate_to": action.get("navigate_to")}
    elif kind == "declarative_form":
        body = {"form": action["form_selector"], "selectors": sorted(action["fields"].values())}
    elif kind == "dom_simulation":
        body = {"steps": action["steps"]}
    else:
        body = {"method": action["method"], "args": action["args"]}
    text = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return kind + ":" + _NORMALISE.sub("{}", text)


def _is_write(req: dict[str, Any]) -> bool:
    return req["method"] not in ("GET", "HEAD") or req.get("blocked_reason") in ("block_payment", "block_irreversible")


_STEP_CLASS = {"fill": "field", "select": "field", "click": "click", "extract": "read"}


# Schema words that describe an input but do not limit its values.
_NOT_LIMITS = frozenset({"description", "title", "examples", "default", "$comment"})


def _value_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True)


_FORMAT_CHECKER = Draft202012Validator.FORMAT_CHECKER


def _formats(schema: Any):
    """Every `format` value in a schema, nested ones too."""
    if isinstance(schema, dict):
        if isinstance(schema.get("format"), str):
            yield schema["format"]
        for v in schema.values():
            yield from _formats(v)
    elif isinstance(schema, list):
        for v in schema:
            yield from _formats(v)


def _allowed_choices(schema: dict[str, Any], choices: list[Any]) -> list[Any] | None:
    """The listed values that the WHOLE input schema accepts (jsonschema, formats checked too): an
    enum with maxLength 5 does not take "engineering". None when that cannot be told: a format the
    checker does not know, a broken schema or a $ref outside the property (the caller then takes
    the input as unknown, so it covers nothing and is covered by nothing)."""
    if risky_patterns(schema):  # #564: never run a pattern that can freeze; text.py reports it
        return None
    if any(f not in _FORMAT_CHECKER.checkers for f in _formats(schema)):
        return None
    try:
        validator = Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)
        return [v for v in choices if validator.is_valid(v)]
    except Exception:  # SchemaError, a bad pattern, an unresolvable $ref: not known, so not compared
        return None


def _step_values(step: dict[str, Any], props: dict[str, Any] | None) -> tuple[Any, ...]:
    """What values a fill or select step can put in its field:
    ("fixed", v) for a fixed value; ("choices", {...}) for one whole {{input}} that lists its values
    (enum, const, oneOf/anyOf of const), keeping only the values its whole schema accepts
    (_allowed_choices: a maxLength, pattern, format or any other keyword beside the list counts);
    ("free", {limits}) for one whole {{input}} that does not;
    ("input",) for a recorded design step's {{input}} (`props` is None: the design has no schema);
    ("unknown",) for anything else (text around a placeholder, an input missing from the schema)."""
    value = str(step.get("value") or "")
    match = _WHOLE_PLACEHOLDER.match(value)
    if match is None:
        return ("unknown",) if "{{" in value else ("fixed", value)
    if props is None:
        return ("input",)
    schema = props.get(match.group(1))
    if not isinstance(schema, dict):
        return ("unknown",)
    choices = _choice_values(schema)
    if choices is not None:
        allowed = _allowed_choices(schema, choices)
        return ("unknown",) if not allowed else ("choices", frozenset(_value_text(v) for v in allowed))
    return "free", frozenset((k, json.dumps(v, sort_keys=True)) for k, v in schema.items() if k not in _NOT_LIMITS)


def _takes_every_value(mine: tuple[Any, ...] | None, theirs: tuple[Any, ...] | None) -> bool:
    """True when the longer tool's step (`theirs`) can put every value in the field that the covered
    tool's step (`mine`) can: the same fixed value, an input whose list has it, a list that holds the
    whole list of mine, or a free string with no limit that mine lacks. A free string covers only a
    free string (it is never taken to hold a list, nor a list to hold it)."""
    if mine is None or theirs is None:  # a click with no value: nothing to put in
        return mine is None and theirs is None
    if "unknown" in (mine[0], theirs[0]):
        return False
    if mine[0] == "input":
        return theirs[0] in ("choices", "free")
    if mine[0] == "fixed":
        return (theirs[0] == "fixed" and theirs[1] == mine[1]) or (theirs[0] == "choices" and mine[1] in theirs[1])
    if mine[0] == "choices":
        return (theirs[0] == "choices" and mine[1] <= theirs[1]) or (
            theirs[0] == "fixed" and mine[1] == frozenset([theirs[1]]))
    return theirs[0] == "free" and theirs[1] <= mine[1]


def _step_keys(steps: list[dict[str, Any]], props: dict[str, Any] | None = None
               ) -> list[tuple[str, str, Any]] | None:
    """Steps as (kind, selector_key, values), fill and select being one kind (values: _step_values;
    None for a click with no value); None when a step has no selector or is not a fill, select or click (a
    navigate, a wait), so nothing is compared. `props` is the tool's input schema properties, None
    for a design's recorded steps."""
    keys = []
    for st in steps:
        kind = _STEP_CLASS.get(st.get("op", ""))
        if kind is None or not st.get("selector"):
            return None
        keys.append((kind, selector_key(st["selector"]), 
                     _step_values(st, props) if kind == "field" or st.get("value") is not None else None))
    return keys


def _in_order(small: list[Any], big: list[Any]) -> bool:
    """Every step of `small` matches a step of `big`, in order: the same kind and selector_key, and
    the big step takes every value the small one does (_takes_every_value)."""
    rest = iter(big)
    return all(any(x[:2] == y[:2] and _takes_every_value(x[2], y[2]) for y in rest) for x in small)


@dataclass
class Covered:
    """A tool whose design only repeats steps of a longer tool (see covered_tools)."""
    tool: str
    flow_id: str
    cover: str


def covered_tools(tools: list[dict[str, Any]], evidence: dict[str, Any], site_map: dict[str, Any]) -> list[Covered]:
    """Tools made from a design that a longer tool already does.

    Example: the job board's "Choose a region" (one select) next to "Search by category and region"
    (both selects and Find). A tool T is covered by another tool K when: T cites exactly one design
    (a completed dom_simulation design with no fixed check step), T and the design's steps (suggested_steps,
    by kind and selector_key) are all in K's steps, in order, and K has more steps; each matching K
    step takes every value T's step does (the same fixed value, or an input whose values hold T's:
    _takes_every_value; a K that fixes "admin" never covers a T that takes any category); T and the design
    end on a fill or select and no step of the design sent a write (a design that presses its own
    button, such as "add to cart" inside "add to cart and check out", is never covered); K is offered
    on every route T is (K with no available_on is offered everywhere); and when T or its design is
    consequential, K is consequential too. The longest such K is the cover (the first one on a tie),
    so a cover is never covered itself. Only on an explorer's map."""
    if not (site_map.get("flows") or site_map.get("steps")):
        return []
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    requests = {r["id"]: r for r in site_map["requests"]}
    designs = {f["id"]: f for f in site_map.get("flows") or [] if is_tool_design(f)}
    keyed = {t["name"]: _step_keys(t["action"]["steps"], t["input_schema"].get("properties") or {})
             for t in tools if t["action"]["type"] == "dom_simulation"}
    found = []
    for tool in tools:
        mine = keyed.get(tool["name"])
        cited = [designs[f] for f in (evidence.get(tool["name"]) or {}).get("flow_ids") or [] if f in designs]
        if not mine or len(cited) != 1 or mine[-1][0] != "field":
            continue
        flow = cited[0]
        design = flow["tool"]
        flow_steps = [steps[s] for s in flow["steps"] if s in steps]
        if (design["type"] != "dom_simulation" or flow["outcome"] != "completed"
                or any(is_fixed_check(flow, s) for s in flow_steps)
                or any(_is_write(requests[r]) for s in flow_steps for r in s["request_ids"] if r in requests)):
            continue
        recorded = _step_keys(suggested_steps(flow, steps, requests)["suggested_steps"])
        if not recorded or recorded[-1][0] != "field":
            continue
        strict = bool(tool["consequential"] or design.get("consequential"))
        routes = {_norm_route(r) for r in tool.get("available_on") or []}
        best = None
        for other in tools:
            theirs = keyed.get(other["name"])
            if other is tool or not theirs or len(theirs) <= max(len(mine), len(recorded)):
                continue
            if strict and not other["consequential"]:
                continue
            if other.get("available_on") and (not routes or not routes <= {_norm_route(r) for r in other["available_on"]}):
                continue
            if _in_order(mine, theirs) and _in_order(recorded, theirs) and (
                    best is None or len(theirs) > len(keyed[best["name"]])):
                best = other
        if best is not None:
            found.append(Covered(tool["name"], flow["id"], best["name"]))
    return found


def _covered_errors(result: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    return [f"{c.tool}: covered by {c.cover}: every step of flow {c.flow_id}'s design is in {c.cover}, in order and "
            f"on the same routes, and {c.tool} does not submit or write on its own; drop {c.tool} and add a "
            f"skipped entry that names {c.flow_id} and {c.cover}"
            for c in covered_tools(result["manifest"]["tools"], result["evidence"], site_map)]


def _option_tool_errors(tools: list[dict[str, Any]], site_map: dict[str, Any]) -> list[str]:
    """#305: tools that each click one box of the same checkbox group (one toggle tool per brand) should
    be one tool that sets the group with a `select` step from a list input. Only when 2 or more tools
    click 2 or more different boxes of the group; a tool that clicks several boxes is left alone."""
    pages = {p["id"]: p["route_template"] for p in site_map["pages"]}
    groups = checkbox_groups(site_map)
    picked: dict[str, dict[str, str]] = {}  # group -> {tool name: the one box it clicks}
    for tool in tools:
        if tool["action"]["type"] != "dom_simulation":
            continue
        routes = tool.get("available_on")
        # each spelling of a box on the tool's pages -> (group, the box's one name)
        box_of: dict[str, set[tuple[str, str]]] = {}
        for group, members in groups.items():
            for form, boxes in members:
                if routes and not any(_routes_overlap(r, pages.get(form["page_id"], "")) for r in routes):
                    continue
                for box in boxes:
                    for sel in {box.get("selector"), box.get("css_selector")} - {None}:
                        box_of.setdefault(sel, set()).add((group, box.get("css_selector") or box["selector"]))
        by_group: dict[str, set[str]] = {}
        for st in tool["action"]["steps"]:
            sel = st.get("selector") or ""
            if st["op"] not in ("click", "select", "fill"):
                continue
            if sel in groups:  # sets the whole group: more than one option
                by_group.setdefault(sel, set()).add("*")
            for group, box in box_of.get(sel, ()):
                by_group.setdefault(group, set()).add(box if st["op"] == "click" else "*")
        for group, boxes in by_group.items():
            if len(boxes) == 1 and "*" not in boxes:
                picked.setdefault(group, {})[tool["name"]] = next(iter(boxes))
    errors = []
    for group, by_tool in picked.items():
        if len(set(by_tool.values())) >= 2:
            names = ", ".join(by_tool)
            errors += [f"{name}: one tool per option of the checkbox group {group} ({names}); make one tool with a "
                       f"`select` step on {group} and a list input of the values" for name in by_tool]
    return errors


def duplicate_action_errors(tools: list[dict[str, Any]]) -> list[str]:
    """Two tools with the same action: keep one and give it the routes of both in available_on."""
    errors: list[str] = []
    first_by_signature: dict[str, str] = {}
    for tool in tools:
        signature = _action_signature(tool["action"])
        if signature in first_by_signature:
            errors.append(f"{tool['name']}: duplicate of {first_by_signature[signature]} (same action); keep one "
                          "tool and give it the routes of both in available_on")
        else:
            first_by_signature[signature] = tool["name"]
    return errors


_INPUT_ONLY = object()


def _fixed(value: Any) -> Any:
    """What no input changes in a query or body, as a key. A part that is one whole {{input}} leaves
    an object (other inputs, one request); fixed text around an input stays ("2026-01-{}"), and so do
    empty parts and the shape (an empty list, a nested key)."""
    if isinstance(value, dict):
        return ("{", tuple((k, f) for k, v in sorted(value.items()) if (f := _fixed(v)) is not _INPUT_ONLY))
    if isinstance(value, list):
        return ("[", tuple("{}" if (f := _fixed(v)) is _INPUT_ONLY else f for v in value))
    if isinstance(value, str):
        return _INPUT_ONLY if _WHOLE_PLACEHOLDER.fullmatch(value) else ("s", _ANY_BRACES.sub("{}", value))
    return ("v", json.dumps(value))


def same_request_errors(tools: list[dict[str, Any]], site_map: dict[str, Any], origin: str) -> list[str]:
    """#460, #461: two api_call tools that send one request (same method, host and route, the same fixed
    query and body values; the inputs may differ). The route of a member of an endpoint family
    (request_families) is the family's route, so a tool for one content page next to the text-page
    tool is one too many. The whole path counts: /api/lookup/he/short is another request than /api/lookup/he
    (#541: short suggestions, not the full results). Exact copies are left to duplicate_action_errors."""
    site = origin.lower()
    family_of: dict[tuple[str, str, str], str] = {}
    requests = {r["id"]: r for r in site_map["requests"]}
    for rid, (family, _) in request_families(site_map).items():
        r = requests[rid]
        host = url_origin(r.get("url") or "")
        family_of[(r["method"], "" if host == site else host, _norm(r["path_template"]))] = family
    errors: list[str] = []
    first: dict[tuple, tuple[str, str]] = {}
    for tool in tools:
        if tool["action"]["type"] != "api_call":
            continue
        req = tool["action"]["request"]
        host, path = split_target(req["path"])
        host = "" if host.lower() == site else host.lower()
        path = path.split("?", 1)[0]
        # A file ending is another endpoint (#160: /products/1.js is JSON, /products/1 the page); no query is {}.
        route = family_of.get((req["method"], host, _norm(path)), path)
        body = _fixed(req["body"]) if "body" in req else None
        key = (req["method"], host, _norm(route), _fixed(req.get("query") or {}),
               ("{", ()) if body is _INPUT_ONLY else body)  # a whole-body input: an object of inputs only
        if key not in first:
            first[key] = (tool["name"], _action_signature(tool["action"]))
        elif first[key][1] != _action_signature(tool["action"]):
            errors.append(f"{tool['name']}: sends the same request as {first[key][0]} ({req['method']} {route}); keep "
                          "one tool, with the part that changes as an input and the values seen in its examples")
    return errors
