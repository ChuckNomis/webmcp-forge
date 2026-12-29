"""What code fixes after the last repair round, instead of failing the draft (#242).

The demostore run (2026-11-04) ended with exit 3 and 11 errors. Six were "sort_sofas: duplicate of
sort_collection_products (same action); keep one tool" and two were filter forms with "no tool and no
skipped entry". The validator already says the fix for both, so code does it:

- A duplicate (the same action, also when its inputs have other names) is dropped. The stricter copy stays
  (consequential and requires_end_user_approval win, then the one offered on every page, then the first one), and gets
  the dropped copy's evidence and routes (`join_duplicate`). A bike site's draft had 18 copies of one test ride form
  (#3): one said `spam`, one `marketing_consent`, and their patterns differed. The tool that stays serves the pages of each
  copy (`_joined_schema`).
- A rescan request that names something the site map does not have is dropped: it is only a wish for the next scan.
- A form unit that no tool sends and no skip names gets a skipped entry of its form ids and unit id
  whose reason ends with CODE_FORM_SKIP. The validator reads only its target, and only for form units
  (validate._skip_texts), so its words never cover another unit (a "Check" button, a request id).

Each change gets a `code: ` review note (validate.CODE_NOTE, so it counts for no rule). Nothing else is
touched: a request no tool calls still fails the draft (golden INJ-04).
"""

from __future__ import annotations

import json
from collections import Counter
import re
from typing import Any

from webmcp_forge_schema.rescan import rescan_errors
from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.units import build_units

from .validate import CODE_FORM_SKIP, CODE_NOTE, coverage_errors

_INPUT = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_SKIP_REASON = f"no tool sends it after the agent's repair rounds; check whether visitors need it {CODE_FORM_SKIP}"

_UNCOVERED_FORM = re.compile(r"\((u\d+), form\) has no tool and no skipped entry")
# one copy of a form on sister pages (#240) that no tool sends: a skip naming the copy covers it alone
_UNSENT_COPY = re.compile(r"^scan-result: form (f\d+) .*\((u\d+), form\) has no tool that submits it and no skipped entry")


def join_duplicate(kept: dict[str, Any], kept_ev: dict[str, Any] | None, gone: dict[str, Any],
                   gone_ev: dict[str, Any] | None, keys: tuple[str, ...] = ("flow_ids", "step_ids", "page_ids")) -> None:
    """A dropped duplicate's evidence lives on in the tool that stays: its `keys` (flow_ids, step_ids and
    page_ids by default) are added to the kept tool's evidence (so the flow stays cited and its consequential
    floor still applies), and its available_on routes to the kept tool's (both start pages). When
    either tool has no available_on (offered on every page), the kept tool's is left as it is. A
    positional selector counts only on the routes where it was recorded, so the routes are joined
    only when the kept tool has none, or when both tools have the same steps (the dropped tool's
    routes were checked for those steps); the final check still checks each route. No page_ids means
    every page (the safety checks look at all of them), so when either copy has none the kept one has none."""
    if kept_ev is not None and gone_ev is not None:
        for key in keys:
            if key == "page_ids" and (not kept_ev.get(key) or not gone_ev.get(key)):
                if key in kept_ev:
                    kept_ev[key] = []
                continue
            joined = list(dict.fromkeys([*(kept_ev.get(key) or []), *(gone_ev.get(key) or [])]))
            if joined:
                kept_ev[key] = joined
    action, other = kept["action"], gone["action"]
    positional = action["type"] == "dom_simulation" and any(
        st.get("selector") and not is_pure_css(st["selector"]) for st in action["steps"])
    if positional and (other["type"] != "dom_simulation" or other["steps"] != action["steps"]):
        return
    if kept.get("available_on") and gone.get("available_on"):
        kept["available_on"] = list(dict.fromkeys([*kept["available_on"], *gone["available_on"]]))


_NAMED = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")  # keys are names, not keywords
_DATA = ("enum", "const", "default", "examples", "required", "dependentRequired", "dependencies")  # values are data


def _shape(schema: Any) -> Any:
    """An input schema without its words (the `title` and `description` keywords): what the tool accepts.
    An input named `description` (a property name) and enum or const data are kept as they are."""
    if isinstance(schema, list):
        return [_shape(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in ("title", "description"):
            continue
        if key in _NAMED and isinstance(value, dict):
            out[key] = {name: _shape(sub) for name, sub in value.items()}
        else:
            out[key] = value if key in _DATA else _shape(value)
    return out


_LOOSER = {"minLength": min, "minimum": min, "minItems": min, "maxLength": max, "maximum": max, "maxItems": max}
_LIMITS = {*_LOOSER, "pattern", "format", "uniqueItems"}


def _same_action(tool: dict[str, Any]) -> tuple[str, list[str]]:
    """(the action with the number of each input in place of its name, the names in that order). fallback_selectors are left
    out: they only say how else to find the same element."""
    action = {k: v for k, v in tool["action"].items() if k != "fallback_selectors"}
    if action["type"] == "declarative_form":
        fields = sorted(action["fields"].items(), key=lambda kv: kv[1])
        return json.dumps({**action, "fields": [sel for _, sel in fields]}, sort_keys=True), [name for name, _ in fields]
    names: list[str] = []

    def number(match: re.Match[str]) -> str:
        if match[1] not in names:
            names.append(match[1])
        return "{{%d}}" % names.index(match[1])
    return _INPUT.sub(number, json.dumps(action, sort_keys=True)), names


def _joined_input(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any] | None:
    """The schema of one input that serves the pages of `a` and of `b`, with the words of `a`: the looser limits (the site
    checks the text itself), and only the choices that both have (each was seen to work on its own pages). None when they
    are not two spellings of one input (another type, or an enum of room 1 and one of room 2)."""
    out = dict(a)
    for key in {*a, *b} - {"title", "description", "examples"}:
        if key in a and key in b and _shape(a[key]) == _shape(b[key]):
            continue
        if key == "enum":
            if key in a and key in b:
                if not (all(v in b[key] for v in a[key]) or all(v in a[key] for v in b[key])):
                    return None
                out[key] = min(a[key], b[key], key=len)
            else:
                out.pop(key, None)   # select_options writes the list again when every page has the same one
        elif key in _LIMITS:
            if key in a and key in b and key in _LOOSER:
                out[key] = _LOOSER[key](a[key], b[key])
            else:
                out.pop(key, None)
        else:
            return None
    return out


def _joined_schema(kept: dict[str, Any], gone: dict[str, Any]) -> dict[str, Any] | None:
    """The input_schema of `kept` made to take what `gone` takes (two tools of one `_same_action`), or None when the tools
    are not the same: a name that both have fills another place (check-in and check-out swapped), or an input differs."""
    mine, theirs = _same_action(kept)[1], _same_action(gone)[1]
    if any(name in mine and name != own for own, name in zip(mine, theirs)):
        return None
    a, b = kept["input_schema"], gone["input_schema"]
    own = ("properties", "required", "additionalProperties")   # joined below: the stricter rule of the two
    if {k: _shape(v) for k, v in a.items() if k not in own} != {k: _shape(v) for k, v in b.items() if k not in own}:
        return None
    named = dict(zip(theirs, mine))
    wanted = {named.get(k, k): v for k, v in (b.get("properties") or {}).items()}
    have = a.get("properties") or {}
    if set(wanted) != set(have):
        return None
    joined = {k: _joined_input(v, wanted[k]) for k, v in have.items()}
    if None in joined.values():
        return None
    out = {**a, "properties": joined}
    needed = list(dict.fromkeys([*(a.get("required") or []), *(named.get(k, k) for k in b.get("required") or [])]))
    if needed:
        out["required"] = needed
    if b.get("additionalProperties") is False:
        out["additionalProperties"] = False
    return out


def _strictness(tool: dict[str, Any]) -> tuple[bool, bool]:
    return tool.get("consequential") is True, tool.get("requires_end_user_approval") is True


def settle_leftovers(doc: dict[str, Any], site_map: dict[str, Any], keep_units: set[str] = frozenset()) -> list[str]:
    """Drop exact duplicates and skip uncovered form units in `doc` (ScanResult JSON, changed in place);
    return the `code: ` notes, which the caller adds to review_notes. `keep_units`: units left as they
    are (a unit whose model call failed: its error must stay visible).

    Two tools are duplicates only when they have the same action but for the names of its inputs (swapped check-in and
    check-out are two tools), inputs of the same types (`_joined_schema`: an enum of room 1 and one of room 2 are two
    tools), and names no other tool has. A tool offered everywhere can not hand its reach to one limited by
    available_on. Anything else keeps its error."""
    from .choice_reads import drop_shadowed_reads  # noqa: PLC0415
    from .form_routes import _narrow_to_full_forms  # noqa: PLC0415
    from .select_options import fill_select_options  # noqa: PLC0415

    # again on the whole draft: in the unit flow the plain read and the choice read can come from two units
    notes: list[str] = drop_shadowed_reads(doc, doc["manifest"]["tools"], site_map)
    tools, evidence = doc["manifest"]["tools"], doc["evidence"]
    counts = Counter(t["name"] for t in tools)
    groups: dict[str, list[dict[str, Any]]] = {}
    for tool in tools:
        if counts[tool["name"]] > 1:   # a repeated name is the validator's error, never settled here
            continue
        groups.setdefault(_same_action(tool)[0], []).append(tool)
    gone: set[int] = set()
    renamed: dict[str, str] = {}
    joined: list[dict[str, Any]] = []
    # the first of the strictest; what differs from it can still be the same as another one
    pairs = [(kept, other) for group in groups.values()
             for kept in sorted(group, key=lambda t: (*_strictness(t), not t.get("available_on")), reverse=True)
             for other in group]
    for kept, other in pairs:
        if other is kept or id(kept) in gone or id(other) in gone or _strictness(other) > _strictness(kept):
            continue
        if kept.get("available_on") and not other.get("available_on"):
            continue
        schema = _joined_schema(kept, other)
        if schema is None:
            continue
        if _shape(schema) != _shape(kept["input_schema"]):
            joined.append(kept)
        kept["input_schema"] = schema
        gone.add(id(other))
        other = {**other, "action": kept["action"]}   # the same steps, now with the same names (join_duplicate)
        # every id: the dropped tool's citations keep its units covered
        join_duplicate(kept, evidence.get(kept["name"]), other, evidence.get(other["name"]),
                       ("flow_ids", "step_ids", "page_ids", "request_ids", "form_ids", "action_ids"))
        evidence.pop(other["name"], None)
        renamed[other["name"]] = kept["name"]
        notes.append(f"{CODE_NOTE}dropped {other['name']}, a duplicate of {kept['name']} (same action); "
                     f"its pages and evidence went to {kept['name']}")
    doc["manifest"]["tools"] = [t for t in tools if id(t) not in gone]
    notes += fill_select_options([t for t in doc["manifest"]["tools"] if any(t is j for j in joined)], site_map)
    if doc.get("rescan_requests"):
        good = []
        for wish in doc["rescan_requests"]:
            wrong = rescan_errors({"rescan_requests": [wish]}, site_map, check_hash=False)
            if wrong:
                notes.append(f"{CODE_NOTE}dropped a rescan request: {wrong[0].removeprefix('scan-result: ')}")
            else:
                good.append(wish)
        doc["rescan_requests"] = good
    # after the joins above (a join can bring routes back, Codex review): the merge joins a dropped duplicate's
    # routes into the kept form tool after fix_draft ran (chain-store run b38: the contact tool got the branch pages,
    # whose form has no subject field)
    doc.setdefault("review_notes", [])
    for tool in doc["manifest"]["tools"]:
        notes += _narrow_to_full_forms(tool, doc, site_map, doc["manifest"])
    for cover in doc.get("job_coverage") or []:
        while cover.get("tool") in renamed:
            cover["tool"] = renamed[cover["tool"]]

    units = {u.id: u for u in build_units(site_map)}
    for error in coverage_errors(doc, site_map):
        if (copy_ := _UNSENT_COPY.search(error)) and copy_[2] not in keep_units:
            # the copy's id only: the unit's id would skip every copy, also those a tool sends
            doc["skipped"].append({"target": copy_[1], "reason": _SKIP_REASON})
            notes.append(f"{CODE_NOTE}skipped form {copy_[1]} (a copy in {copy_[2]}): no tool sends it after the repair rounds")
            continue
        found = _UNCOVERED_FORM.search(error)
        unit = units.get(found[1]) if found else None
        if unit is None or unit.id in keep_units:
            continue
        # only ids: validate reads just the target of this skip, and only for a form unit (CODE_FORM_SKIP)
        doc["skipped"].append({"target": f"{', '.join(unit.form_ids)} ({unit.id})", "reason": _SKIP_REASON})
        notes.append(f"{CODE_NOTE}skipped {unit.label} ({unit.id}): no tool sends it after the repair rounds")
    return notes
