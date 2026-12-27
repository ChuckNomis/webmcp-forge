"""What code fixes after the last repair round, instead of failing the draft (#242).

The demostore run (2026-11-04) ended with exit 3 and 11 errors. Six were "sort_sofas: duplicate of
sort_collection_products (same action); keep one tool" and two were filter forms with "no tool and no
skipped entry". The validator already says the fix for both, so code does it:

- An exact duplicate (the same `_action_signature`) is dropped. The stricter copy stays (consequential
  and requires_end_user_approval win, then the first one), and gets the dropped copy's evidence and
  routes (`join_duplicate`).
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

from webmcp_forge_schema.selectors import is_pure_css
from webmcp_forge_schema.units import build_units

from .validate import CODE_FORM_SKIP, CODE_NOTE, coverage_errors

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


def _strictness(tool: dict[str, Any]) -> tuple[bool, bool]:
    return tool.get("consequential") is True, tool.get("requires_end_user_approval") is True


def settle_leftovers(doc: dict[str, Any], site_map: dict[str, Any], keep_units: set[str] = frozenset()) -> list[str]:
    """Drop exact duplicates and skip uncovered form units in `doc` (ScanResult JSON, changed in place);
    return the `code: ` notes, which the caller adds to review_notes. `keep_units`: units left as they
    are (a unit whose model call failed: its error must stay visible).

    Two tools are duplicates only when they have exactly the same action (not only the validator's
    `_action_signature`, which ignores placeholder names: swapped check-in and check-out are two tools),
    the same input_schema but for its words (an enum of room 1 and one of room 2 are two tools), are both
    offered everywhere or both limited by available_on (a tool offered everywhere can not hand its reach
    to a limited one), and have names no other tool has. Anything else keeps its error."""
    from .choice_reads import drop_shadowed_reads  # noqa: PLC0415
    from .form_routes import _narrow_to_full_forms  # noqa: PLC0415

    # again on the whole draft: in the unit flow the plain read and the choice read can come from two units
    notes: list[str] = drop_shadowed_reads(doc, doc["manifest"]["tools"], site_map)
    tools, evidence = doc["manifest"]["tools"], doc["evidence"]
    counts = Counter(t["name"] for t in tools)
    groups: dict[str, list[dict[str, Any]]] = {}
    for tool in tools:
        if counts[tool["name"]] > 1:   # a repeated name is the validator's error, never settled here
            continue
        key = json.dumps([tool["action"], _shape(tool.get("input_schema")), bool(tool.get("available_on"))],
                         sort_keys=True, ensure_ascii=False)
        groups.setdefault(key, []).append(tool)
    gone: set[int] = set()
    renamed: dict[str, str] = {}
    for group in groups.values():
        kept = max(group, key=_strictness)  # the first of the strictest
        for other in group:
            if other is kept:
                continue
            # every id: the dropped tool's citations keep its units covered
            join_duplicate(kept, evidence.get(kept["name"]), other, evidence.get(other["name"]),
                           ("flow_ids", "step_ids", "page_ids", "request_ids", "form_ids", "action_ids"))
            evidence.pop(other["name"], None)
            gone.add(id(other))
            renamed[other["name"]] = kept["name"]
            notes.append(f"{CODE_NOTE}dropped {other['name']}, a duplicate of {kept['name']} (same action); "
                         f"its pages and evidence went to {kept['name']}")
    doc["manifest"]["tools"] = [t for t in tools if id(t) not in gone]
    # after the joins above (a join can bring routes back, Codex review): the merge joins a dropped duplicate's
    # routes into the kept form tool after fix_draft ran (chain-store run b38: the contact tool got the branch pages,
    # whose form has no subject field)
    doc.setdefault("review_notes", [])
    for tool in doc["manifest"]["tools"]:
        notes += _narrow_to_full_forms(tool, doc, site_map, doc["manifest"])
    for cover in doc.get("job_coverage") or []:
        if cover.get("tool") in renamed:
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
