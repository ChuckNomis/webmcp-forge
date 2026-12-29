"""Select options are filled by code, not retyped by the model.

A job board's region values are long slugs (`%d7%92%d7%95%d7%a9-%d7%93%d7%9f` is "גוש דן"). A real
run retyped them and broke them (`%d7%92%d7%95%d7%aש-...`), and the repair round broke them again.
So before the draft is validated, code copies a select input's `enum` from the form field it fills:

- dom_simulation: an input used only as the whole value of select (or fill) steps that are linked,
  on the tool's routes, to one form field with fixed options (the same link as get_flow's
  `input_fields` and validate.steps._linked_select_errors). No enum: it gets every option. An enum of
  only options is the model's choice and is kept. An enum with values that are not options: when it
  has fewer values than the field has options, the model chose some and only the bad values go (none
  left: every option); else it gets every option.
- declarative_form: only an enum the model already wrote is cleaned the same way. No enum is
  added, since a form's list of names can be a catalog that should stay a plain string.

A first option `0` or `` whose label is a heading ("*Tickets*", "- choose -") is the empty choice, so it is no option
(#3); so is an empty first option with no label. An empty value with a real label ("All regions") is an option.

A click that takes one of several recorded options (`choices`, #3) with an input that has no enum gets their texts too, but
not when a text holds a date or a time (that list is old tomorrow).

A yes/no input of a DOM tool on a group selector with one box (a consent box, `[name="f"] [name="spam"]`) becomes the list
the loader needs: `["on"]` for yes, `[]` for no.

Left alone: a link that is missing or ambiguous, options the page loads after another field
(`loaded_by_page`), an input also used elsewhere in the action, a list given as `const` or
`oneOf`/`anyOf`, and an input whose other keywords refuse a value code would write (`type: integer`,
a `pattern`: checked with jsonschema, as validate._allowed_choices does). When code removed values, a review note says so. It starts with `code: `
(validate.CODE_NOTE), so the validator never counts it as the review note a rule asks for: it
names the tool, but nobody decided anything in it.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel
from webmcp_forge_schema.templating import path_template

from .site_index import checkbox_groups, link_field
from .validate.common import _norm_route, _routes_overlap
from .validate.steps import _squash
from .validate import CODE_NOTE, _OPS_FOR_KIND, _WHOLE_PLACEHOLDER, _allowed_choices, _SelectorIndex, _walk_recorded

# A label that asks for a choice ("*כמות כרטיסים*", "- choose -"), not one that names a value ("- None -", "$0 (free)").
_HEADING = re.compile(r"\s*\*\D+$|\W*(?:select|choose|בחרו?|בחר/י)\b\D*$", re.IGNORECASE)
_MONTH = (r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|"
          r"nov(?:ember)?|dec(?:ember)?)|"
          r"ב?(?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר))")
# options that change every day: 27/12, 27.12, 27-12, 27.12.2030, 21:00, Jan 4, 4th of January, 4 בינואר (4.50 is a price)
_DATE_OR_TIME = re.compile(rf"\d/\d|\b(?:\d{{1,2}}\.|\d\d-)(?:0[1-9]|1[0-2])\b|\d{{1,4}}[.-]\d{{1,2}}[.-]\d{{1,4}}|\d:\d\d|\b{_MONTH}\.? *\d|\d(?:st|nd|rd|th)?(?: of)? *{_MONTH}\b", re.IGNORECASE)
_ANY_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")

Answer = TypeVar("Answer", bound=BaseModel)


def _fixed_options(fields: list[dict[str, Any]]) -> tuple[list[str], list[str] | None] | None:
    """The options (and labels) all these fields share, when each is a select with a fixed list."""
    if not fields:
        return None
    lists = set()
    for fld in fields:
        if fld.get("type") != "select" or not fld.get("options"):
            return None
        if (fld.get("loaded_by_page") or {}).get("what") == "options":
            return None
        lists.add(tuple(fld["options"]))
    if len(lists) != 1:
        return None
    options = list(fields[0]["options"])
    labels = next((list(f["option_labels"]) for f in fields
                   if len(f.get("option_labels") or []) == len(options)), None)
    if _empty_choice(options, labels):
        return options[1:], labels and labels[1:]
    return options, labels


def _empty_choice(options: list[str], labels: list[str] | None) -> bool:
    if len(options) < 2 or options[0] not in ("0", ""):
        return False
    if not labels:
        return options[0] == ""
    return bool(_HEADING.match(labels[0])) or not (options[0] or labels[0].strip())


def _drop_empty_choice(tool: dict[str, Any], prop: str, schema: dict[str, Any], forms: list[dict[str, Any]]) -> None:
    """Take "" out of an enum when the recorded steps do not tell which form field it fills (the same form on many pages):
    then every form field with the selector of the step must have it as its empty choice."""
    given = schema.get("enum")
    if not isinstance(given, list) or "" not in given or len(given) < 2:
        return
    selectors = {st.get("selector") for st in tool["action"].get("steps") or []
                 if (m := _WHOLE_PLACEHOLDER.match(str(st.get("value") or ""))) and m.group(1) == prop}
    fields = [fld for f in forms for fld in f["fields"] if fld.get("type") == "select" and "" in (fld.get("options") or [])
              and {fld.get("selector"), fld.get("css_selector")} & selectors]
    if fields and all(_empty_choice(fld["options"], fld.get("option_labels")) for fld in fields):
        schema["enum"] = [v for v in given if v != ""]


def _dom_fields(tool: dict[str, Any], prop: str, steps_index: _SelectorIndex, page_routes: dict[str, str],
                forms: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The form fields `prop` fills, when it is used only as the whole value of fill/select steps and
    every recorded step there links to a field (with no recorded step: the scanned fields with that selector). None when it is used another way or a link fails."""
    uses = 0
    for st in tool["action"]["steps"]:
        uses += sum(m.group(1) == prop for s in st.values() if isinstance(s, str)
                    for m in _ANY_PLACEHOLDER.finditer(s))
    fields: list[dict[str, Any]] = []
    whole = 0
    for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes):
        match = _WHOLE_PLACEHOLDER.match(str(st.get("value") or "")) if st["op"] in ("fill", "select") else None
        if match is None or match.group(1) != prop:
            continue
        whole += 1
        candidates = [s for s in (here if routes is not None else recorded)
                      if st["op"] in _OPS_FOR_KIND.get(s["kind"], ())]
        if not candidates:  # nobody recorded this selector: the fields the scan saw with it, on the tool's pages
            seen = [fld for f in forms if routes is None or any(_routes_overlap(r, page_routes.get(f["page_id"], "")) for r in routes)
                    for fld in f["fields"] if fld.get("css_selector") == st.get("selector")]
            if not seen:
                return None
            fields += seen
        for s in candidates:
            link = link_field(s, forms)
            if link is None:
                return None
            fields.append(link["field"])
    if whole == 0 or uses != whole:
        return None
    return fields


def _form_fields(tool: dict[str, Any], prop: str, site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """The fields a declarative_form maps `prop` to, in every form its selector can mean."""
    action = tool["action"]
    selector = (action.get("fields") or {}).get(prop)
    if not selector:
        return []
    return [fld for f in site_map["forms"] if f.get("css_selector") == action.get("form_selector")
            for fld in f["fields"] if fld.get("css_selector") == selector]


def _mapping(values: list[Any], options: list[str], labels: list[str] | None) -> str | None:
    if labels is None or labels == options:
        return None
    by_value = dict(zip(options, labels))
    return "Values (what the page shows): " + "; ".join(f"{v} = {by_value[v]}" for v in values)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _fix_input(name: str, prop: str, schema: dict[str, Any], options: list[str], labels: list[str] | None,
               *, add: bool) -> str | None:
    """Set `schema`'s enum from the options; return a review note when invalid values were removed."""
    if any(k in schema for k in ("const", "oneOf", "anyOf")):
        return None
    given = schema.get("enum")
    if given is None:
        if not add:
            return None
        values, bad = list(options), []
    elif not isinstance(given, list):
        return None
    else:
        distinct: list[Any] = []
        for v in given:
            if v not in distinct:
                distinct.append(v)
        bad = [v for v in distinct if v not in options]
        good = [v for v in distinct if v in options]
        if not bad:
            return None  # only options: every one, or the model's own choice of them
        values = good if good and len(distinct) < len(options) else list(options)
    rest = {k: v for k, v in schema.items() if k != "enum"}
    rest.setdefault("type", "string")
    allowed = _allowed_choices(rest, values)
    if allowed is None or len(allowed) != len(values):
        # A value the rest of the input refuses ({type: integer}, a pattern): the model's input
        # stays as written, and the validator and the repair round deal with it.
        return None
    schema["enum"] = values
    schema.setdefault("type", "string")
    mapping = _mapping(values, options, labels)
    description = str(schema.get("description") or "").strip()
    if mapping is not None and labels is not None:
        named = [v for v, label in zip(options, labels) if v in values and v != label]
        if not description or bad:
            # A model that miscopied the values most likely miscopied them in its description too.
            schema["description"] = mapping
        elif not all(v in description for v in named):
            schema["description"] = f"{description.rstrip('.')}. {mapping}"
    if not bad:
        return None
    shown = ", ".join(repr(v) for v in bad[:3]) + (", ..." if len(bad) > 3 else "")
    if values == options:
        return (f"{CODE_NOTE}{name}: {prop} enum set from the form's options (the draft had "
                f"{_plural(len(bad), 'value that is not an option', 'values that are not options')})")
    return (f"{CODE_NOTE}{name}: {prop} enum kept the draft's own choice of options; "
            f"{_plural(len(bad), 'value that is not an option was', 'values that are not options were')} "
            f"removed: {shown}")


def _choice_options(tool: dict[str, Any], prop: str, steps_index: _SelectorIndex, page_routes: dict[str, str],
                    exact: set[str]) -> list[str]:
    """The texts of the options `prop` chooses with a click, that every recording on the tool's pages has; [] when it is no
    such input, is also used elsewhere (a navigate URL), or a text holds a date or a time."""
    found: list[list[str]] = []
    uses = sum(m.group(1) == prop for m in _ANY_PLACEHOLDER.finditer(json.dumps(tool["action"]["steps"])))
    for st, _, recorded, here in _walk_recorded(tool, steps_index, page_routes, exact):
        match = _WHOLE_PLACEHOLDER.match(str(st.get("value") or "")) if st["op"] == "click" else None
        if match and match.group(1) == prop:
            uses -= 1
            found += [s["choices"]["labels"] for s in here or recorded
                      if (s.get("choices") or {}).get("selector") == st["selector"]]
    known = [{_squash(t) for t in labels} for labels in found]
    labels = [t for t in found[0] if all(_squash(t) in other for other in known)] if found else []
    return [] if uses or any(_DATE_OR_TIME.search(t) for t in labels) else labels


_YES_NO = re.compile(r"\b(?:true|false)\b", re.IGNORECASE)


def _box_as_list(tool: dict[str, Any], prop: str, schema: dict[str, Any], groups: dict[str, Any]) -> None:
    """A boolean that only `select` steps on one-box groups use, made the list of values the loader needs."""
    steps = tool["action"]["steps"]
    if schema.get("type") != "boolean" or set(schema) - {"type", "title", "description"}:
        return
    own = [st for st in steps if (m := _WHOLE_PLACEHOLDER.match(str(st.get("value") or ""))) and m.group(1) == prop]
    if not own or len(own) != sum(m.group(1) == prop for m in _ANY_PLACEHOLDER.finditer(json.dumps(steps))):
        return
    found = [boxes for st in own for _, boxes in groups.get(st.get("selector") or "", ())]
    values = {o for boxes in found for b in boxes for o in b.get("options") or []}
    if len(values) != 1 or any(len(boxes) != 1 for boxes in found) or any(st["op"] != "select" or st.get("selector") not in groups for st in own):
        return
    value = values.pop()
    said = [p for p in re.split(r"(?<=[.;])\s+", schema.get("description") or "") if p and not _YES_NO.search(p)]
    schema.update(type="array", items={"type": "string", "enum": [value]},
                  description=" ".join([*(p.rstrip(";.") + "." for p in said), f"Give {json.dumps([value])} for yes, [] for no."]))


def fill_select_options(tools: list[dict[str, Any]], site_map: dict[str, Any]) -> list[str]:
    """Edit the tools' select inputs in place (see the module text); return the review notes to add."""
    steps_index = _SelectorIndex()
    for st in site_map.get("steps") or []:
        steps_index.add_step(st)
    page_routes = {p["id"]: p["route_template"] for p in site_map["pages"]}
    exact = {_norm_route(r) for p in site_map["pages"] for r in (p["route_template"], path_template(p["url"]))}  # as the validator
    groups = checkbox_groups(site_map)
    notes: list[str] = []
    for tool in tools:
        action = tool.get("action") or {}
        props = (tool.get("input_schema") or {}).get("properties")
        if not isinstance(props, dict) or action.get("type") not in ("dom_simulation", "declarative_form"):
            continue
        for prop, schema in props.items():
            if not isinstance(schema, dict):
                continue
            if action["type"] == "dom_simulation":
                _box_as_list(tool, prop, schema, groups)
            if action["type"] == "dom_simulation" and "enum" not in schema and (
                    texts := _choice_options(tool, prop, steps_index, page_routes, exact)):
                _fix_input(tool["name"], prop, schema, texts, None, add=True)
                continue
            if action["type"] == "dom_simulation":
                fields = _dom_fields(tool, prop, steps_index, page_routes, site_map["forms"])
            else:
                fields = _form_fields(tool, prop, site_map)
            found = _fixed_options(fields or [])
            if found is None:
                _drop_empty_choice(tool, prop, schema, site_map["forms"])
                continue
            note = _fix_input(tool["name"], prop, schema, *found, add=action["type"] == "dom_simulation")
            if note is not None:
                notes.append(note)
    return notes


def fix_select_options(doc: dict[str, Any], site_map: dict[str, Any]) -> list[str]:
    """fill_select_options on a draft (`manifest.tools`) or a unit's answer (`tools`); the notes are
    also added to its `review_notes`."""
    tools = doc["manifest"]["tools"] if "manifest" in doc else doc.get("tools") or []
    notes = fill_select_options(tools, site_map)
    if notes:
        doc.setdefault("review_notes", [])
        doc["review_notes"] += [n for n in notes if n not in doc["review_notes"]]
    return notes


def fix_answer(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """The same for the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    before = repr(doc)
    fix_select_options(doc, site_map)
    if repr(doc) == before:
        return answer
    return type(answer).model_validate(doc)
