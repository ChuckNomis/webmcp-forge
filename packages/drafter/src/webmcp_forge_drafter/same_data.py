"""#614: the merge step is told which read tools return the same data, from the saved answers.

On stagehall.co.il `get_show` (`/api/shows/TS/{id}`), `get_show_tier_price` (`/api/shows/tier-price/{id}`) and
`get_show_details` return the same show, and DOM reads such as `read_upcoming_show_details` read the same text off
the page. Each unit's model saw only its own unit, so nobody compared them. Code compares, the merge model decides:

- An api_call read (a GET): the values of the saved answers of every recorded request with its method and path
  (or its family's path), as the validator picks them; never a request its evidence cites for another reason.
  `get_show_tier_price`'s values are all in `get_show`'s answers.
- A DOM read (only `extract` and `wait_for` steps): the words of the texts the explorer read in the steps its
  evidence cites (`step_ids`), against the words of an api_call read's answers.
- `same_data_hints` gives, for each read, the api_call read that holds the most of its data, when that is at least
  `_SHARE` of it and at least `_MIN_SHARED` items, and only a read that can take its place: an api_call read with as
  many values or more and no more required inputs; for a DOM read, one with at most one (the id of the open page).
  `unit_flow._merge_table` puts it on the tool's line, and the merge prompt says to keep one tool for one piece of
  data, the api_call read before a DOM read.
"""
from __future__ import annotations

import json
import re
from typing import Any

from webmcp_forge_schema.units import request_families

from .validate.api import _answer_leaves, _cut_leaves, recorded_requests

_SHARE = 0.6
_MIN_SHARED = 3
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
    query values)."""
    return set().union(*(_values(r.get("response_sample") or "")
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
            theirs, what = {k: v for k, v in words.items() if _required(by_name[k]) <= 1}, "words it read are"
        else:
            continue
        if not mine:
            continue
        best = max(((len(mine & data), other) for other, data in theirs.items() if other != name),
                   default=(0, ""), key=lambda pair: pair[0])  # the first tool with the most, in draft order
        shared, other = best
        if shared >= _MIN_SHARED and shared >= _SHARE * len(mine):
            hints[name] = f"same data: {shared} of {len(mine)} {what} in {other}'s saved answer"
    return hints
