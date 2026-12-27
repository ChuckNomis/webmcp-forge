"""#614: the merge step is told which read tools return the same data, from the saved answers.

On tickets.example.com `get_show` (`/api/events/item/{id}`), `get_show_seat_price` (`/api/events/seat-price/{id}`) and
`get_show_details` return the same show, and DOM reads such as `read_upcoming_show_details` read the same text off
the page. Each unit's model saw only its own unit, so nobody compared them. Code compares, the merge model decides:

- An api_call read (a GET): the values of the saved answers of every recorded request with its method and path
  (or its family's path), as the validator picks them; never a request its evidence cites for another reason.
  `get_show_seat_price`'s values are all in `get_show`'s answers.
- A DOM read (only `extract` and `wait_for` steps): the words of the texts the explorer read in the steps its
  evidence cites (`step_ids`), against the words of an api_call read's answers.
- `same_data_hints` gives, for each read, the api_call read that holds the most of its data, when that is at least
  `_SHARE` of it (`_DOM_SHARE` for a DOM read) and at least `_MIN_SHARED` items, and only a read that can take its place: an api_call read with as
  many values or more and no more required inputs; for a DOM read, one with none, or one (the id of the open page) when each page it is offered on has an id.
  `unit_flow._merge_table` puts it on the tool's line, and the merge prompt says to keep one tool for one piece of
  data, the api_call read before a DOM read.

`same_form_tools` does the same for DOM tools that fill a form: the form's unit and the explorer's flow each gave a
waitlist tool, and the merge kept both.
"""
from __future__ import annotations

import json
import re
from typing import Any

from webmcp_forge_schema.units import request_families

from .output_fields import kept_sample
from .validate.api import _answer_leaves, _cut_leaves, recorded_requests
from .validate.common import _same_element
from .validate.forms import _WHOLE_PLACEHOLDER, _choice_values

_SHARE = 0.6
_DOM_SHARE = 0.5  # a page adds words of its own ("doors", "last tickets"), and a long answer is saved cut
_MIN_SHARED = 3
MORE = "; not in it: "  # the numbers (a time, a price) only the DOM read has: no request to drop it
_READ_OPS = {"extract", "wait_for"}
# _cut_leaves reads only strings from an answer cut at 2000 characters: every whole number outside them
# (an object value or a list item; the last one may be cut, so it must end before , } or ]).
_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_CUT_NUMBER = re.compile(r"(?<![\w.+-])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?=\s*[,}\]])")


def _decoded(text: str) -> str:
    """A string of a cut answer as JSON wrote it (\\u05de...), read back as letters."""
    try:
        return json.loads(f'"{text}"')
    except ValueError:
        return text


def _values(sample: str) -> set[str]:
    """The texts and numbers of a saved answer (also of one cut at 2000 characters); never true or false."""
    try:
        leaves = [v for _, v in _answer_leaves(json.loads(sample or "null"))]
    except ValueError:
        leaves = [_decoded(v) for _, v in _cut_leaves(sample) if isinstance(v, str)]
        leaves += _CUT_NUMBER.findall(_STRING.sub('""', sample))
    return {str(v) for v in leaves if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip()}


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{2,}", text.lower()))


def _is_api_read(tool: dict[str, Any]) -> bool:
    action = tool["action"]
    return action["type"] == "api_call" and action["request"]["method"] == "GET"


def _required(tool: dict[str, Any]) -> int:
    return len((tool.get("input_schema") or {}).get("required") or [])


def is_dom_read(tool: dict[str, Any]) -> bool:
    steps = tool["action"].get("steps") or []
    return tool["action"]["type"] == "dom_simulation" and bool(steps) and all(s["op"] in _READ_OPS for s in steps)


def _answers(tool: dict[str, Any], site_map: dict[str, Any], families: dict[str, str]) -> set[str]:
    """The values of the saved answers of the tool's own recorded requests (#662: recorded_requests, with its fixed
    query values), only the fields the tool returns (#4)."""
    return set().union(*(_values(kept_sample(r.get("response_sample") or "", tool["action"]))
                         for r in recorded_requests(tool["action"]["request"], site_map, families, exact_call=True)))


def same_data_hints(tools: list[dict[str, Any]], evidence: dict[str, Any], site_map: dict[str, Any]) -> dict[str, str]:
    """{read tool: "same data: ..."} for each read whose data is mostly in an api_call read's saved answers."""
    families = {rid: family for rid, (family, _) in request_families(site_map).items()}
    steps = {s["id"]: s for s in site_map.get("steps") or []}
    by_name = {t["name"]: t for t in tools}
    values = {t["name"]: _answers(t, site_map, families) for t in tools if _is_api_read(t)}
    words = {name: set().union(*map(_words, found)) if found else set() for name, found in values.items()}
    hints: dict[str, str] = {}
    for tool in tools:
        name = tool["name"]
        if name in values:
            mine, what = values[name], "values of its saved answer are"
            theirs = {k: v for k, v in values.items()
                      if len(v) >= len(mine) and _required(by_name[k]) <= _required(tool)}
        elif is_dom_read(tool) and not any(st.get("attributes") for st in tool["action"]["steps"]):
            # #735: attribute values (an id) are not in the saved step text, so the words can not show the data is the same
            ids = (evidence.get(name) or {}).get("step_ids") or []
            mine = set().union(*(_words(steps[i].get("value") or "") for i in ids if i in steps))
            routes = tool.get("available_on") or []
            on_items = bool(routes) and all("{" in r for r in routes)  # the home page has no id to give to get_show
            theirs, what = {k: v for k, v in words.items() if _required(by_name[k]) <= on_items}, "words it read are"
        else:
            continue
        if not mine:
            continue
        best = max(((len(mine & data), other) for other, data in theirs.items() if other != name),
                   default=(0, ""), key=lambda pair: pair[0])  # the first tool with the most, in draft order
        shared, other = best
        if shared >= _MIN_SHARED and shared >= (_SHARE if name in values else _DOM_SHARE) * len(mine):
            hints[name] = f"same data: {shared} of {len(mine)} {what} in {other}'s saved answer"
            more = sorted(w for w in mine - theirs[other] if w.isdigit()) if name not in values else []
            hints[name] += MORE + ", ".join(more) if more else ""
    return hints


def _one_element(a: str, b: str) -> bool:
    return a == b or _same_element(a, b) or _same_element(b, a)


def _same_step(a: tuple, b: tuple) -> bool:
    return (a[0], a[2]) == (b[0], b[2]) and _one_element(a[1], b[1])


def _form_steps(tool: dict[str, Any], known: dict[str, Any]) -> tuple[list[tuple], list[tuple], list[tuple]]:
    """A DOM tool's steps as (op, element, fixed value, input): the fields, what comes before the last field, what comes
    after. The element is the site map's selector of the field (`known`) when it is one of them. A select that sets a radio
    group to the value of its own button (`known[selector]`: the types and first options of that field) is a click on that button."""
    steps = []
    for s in tool["action"].get("steps") or []:
        sel, value = s.get("selector") or s.get("url") or "", s.get("attributes" if s["op"] == "extract" else "value")
        given = _WHOLE_PLACEHOLDER.match(str(value))
        if s["op"] != "wait_for":
            el = next((k for k in known if _one_element(sel, k)), sel)
            press = s["op"] == "select" and value is not None and known.get(el) == {("radio", value)}  # all the forms agree
            steps.append(("click", el, None, None) if press else (s["op"], el, None if given else value, given and given[1]))
    last = max((i for i, s in enumerate(steps) if s[0] in ("fill", "select")), default=-1)
    fields = [s for s in steps if s[0] in ("fill", "select")]
    return fields, [s for s in steps[:last + 1] if s not in fields], steps[last + 1:]


def _pairs(mine: list[tuple], theirs: list[tuple]) -> tuple[list[tuple], list[tuple], list[tuple]]:
    """The steps of two lists that do the same to one element (any spelling of it), then those left in each list."""
    pairs, left, rest = [], [], list(theirs)
    for s in mine:
        other = next((o for o in rest if _same_step(s, o)), None)
        rest.remove(other) if other else left.append(s)
        pairs += [(s, other)] if other else []
    return pairs, left, rest


def _takes(kept: dict[str, Any], k: str | None, gone: dict[str, Any], g: str | None) -> bool:
    """The kept tool's input takes each choice of the dropped tool's ("" is no choice), and is not required when that one
    is not. Other limits (a length, a pattern) are the model's words for one field, so they are not compared."""
    def choices(tool: dict[str, Any], name: str) -> list[Any] | None:
        prop = (tool["input_schema"].get("properties") or {}).get(name) or {}
        return _choice_values(prop.get("items") or prop)

    if k is None or g is None:
        return k == g
    takes, wants = choices(kept, k), choices(gone, g)
    return ((takes is None or wants is not None and all(v in takes for v in wants if v != ""))
            and (k not in (kept["input_schema"].get("required") or []) or g in (gone["input_schema"].get("required") or [])))


def _does_all(kept: dict[str, Any], gone: dict[str, Any], known: dict[str, Any]) -> bool:
    (mine, before, after), (theirs, more, end) = _form_steps(gone, known), _form_steps(kept, known)
    pairs, left, rest = _pairs(mine, theirs)
    if len(left) == len(rest) == 1:  # one field with a spelling that code can not compare: the input's name tells
        (a,), (b,) = left, rest
        names = [set(str(s[3]).split("_")) for s in (a, b)]  # quantity, ticket_quantity: the form's only list
        one = a[0] == "select" and sum(any(t == "select" for t, _ in k) for k in known.values()) == 1
        if (a[0], a[2]) == (b[0], b[2]) and a[3] and b[3] \
                and (a[3] == b[3] or one and (names[0] <= names[1] or names[1] <= names[0])) \
                and not (a[1] in known and b[1] in known):
            pairs, left, rest = [*pairs, (a, b)], [], []
    _, lost, extra = _pairs(before, more)
    needs, has = (set(t["input_schema"].get("required") or []) for t in (kept, gone))
    # a choice on the same page (the bundle) completes the order (#3); not an input that also opens another page
    uses = [s for s in kept["action"]["steps"] if s["op"] != "click"]
    has |= {s[3] for s in extra if s[0] == "click" and "{{%s}}" % s[3] not in json.dumps(uses)}
    return (not left and not rest and all(_takes(kept, b[3], gone, a[3]) for a, b in pairs) and not lost
            and needs - {b[3] for _, b in pairs} <= has  # its extra steps ask for nothing new (a show id to open)
            and not any(s[1] in known for s in extra)  # one more choice of the form is another job
            and len(after) == len(end) and all(_same_step(a, b) for a, b in zip(after, end)))


def same_form_tools(tools: list[dict[str, Any]], evidence: dict[str, Any], site_map: dict[str, Any]) -> dict[str, str]:
    """{tool: the tool that stays} for each DOM tool that fills the same fields of the same form as another one: both cite
    the same forms, not two different flows (the form's unit often cites none), the one that stays asks for approval when
    the other one does, and they do the same
    after the last field (a Send). The one with more steps stays (it also chose the bundle), then the one that cites more
    of the recorded steps. A tool that stays is never dropped into another one, and has the flows of each tool it took."""
    def ev(tool: dict[str, Any], key: str) -> set[str]:
        return set((evidence.get(tool["name"]) or {}).get(key) or [])

    forms = [t for t in tools if t["action"]["type"] == "dom_simulation" and ev(t, "form_ids") and len(_form_steps(t, {})[0]) >= 2]
    flows = {t["name"]: ev(t, "flow_ids") for t in forms}
    found: dict[str, str] = {}
    stay: list[dict[str, Any]] = []
    for tool in sorted(forms, key=lambda t: (len(t["action"]["steps"]), len(ev(t, "step_ids"))), reverse=True):
        known: dict[str, set[tuple]] = {}
        for f in site_map.get("forms") or []:
            for x in f["fields"] if f["id"] in ev(tool, "form_ids") else ():
                if x.get("css_selector"):
                    known.setdefault(x["css_selector"], set()).add((x.get("type"), (x.get("options") or [None])[0]))
        mine = flows[tool["name"]]
        kept = next((k for k in stay if ev(k, "form_ids") == ev(tool, "form_ids")
                     and (not mine or not flows[k["name"]] or mine & flows[k["name"]])
                     and all(bool(k.get(a)) >= bool(tool.get(a)) for a in ("consequential", "requires_end_user_approval"))
                     and _does_all(k, tool, known)), None)
        if kept:
            found[tool["name"]] = kept["name"]
            flows[kept["name"]] |= mine
        else:
            stay.append(tool)
    return found
