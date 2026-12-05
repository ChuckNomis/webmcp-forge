"""#530: a review note for each DOM step that finds its element only by its position on the page.

The explorer records `div > div:nth-of-type(2) > ... > button` when nothing else names the element, and the
validator keeps a recorded selector as it is. On the next load the path can find nothing (Springfield run10-dry:
browse_city_articles failed at step 3 in every try). Code, never the model, writes one `code:` note for each
such step, so the person who reviews the draft sees it. When the site map has a stable selector with the same
label on the same page (a scanner action or another recorded step), the note names it as a hint only: nothing
is swapped, because a match by its text is no proof that it is the same element, and the validator finds
payment and send steps by their recorded selector.

#617: a fill or select step gets a note for any position in its selector, also after a class
(`div.gc-wrap > form > input:nth-of-type(3)`, stagehall's gift card): a new field in the form moves every later field,
so the step types into another field. A click with such a path gets no note (Springfield has many, #536).
"""
from __future__ import annotations

import re
from typing import Any

from webmcp_forge_schema.selectors import is_position_path, is_pure_css

from .validate import CODE_NOTE, _SelectorIndex, _walk_recorded

MARK = "finds its element only by its position on the page"
FIELD_MARK = "finds its field by its position in the form"
_HINT = "with the same label on that page: check that it is the same element and use it"
_NO_HINT = "check it with webmcp-forge-replay on a new page load"
# Only a note this module wrote: a model note that quotes the words, or one unit_flow moved to another tool, stays.
_OWN = re.compile(rf"{re.escape(CODE_NOTE)}\w+: step \d+ (?:{MARK} \(.*\), so a small change of the page can make it "
                  rf"find nothing \(#530\)|{FIELD_MARK} \(.*\), so a new field can make it type into another "
                  rf"field \(#617\)); (?:the site map has .* {_HINT}|{_NO_HINT})", re.DOTALL)


def _stable(selector: Any) -> bool:
    return isinstance(selector, str) and is_pure_css(selector) and not is_position_path(selector)


def _hints(recorded: list[dict[str, Any]], site_map: dict[str, Any]) -> list[str]:
    """Stable selectors with the label of one of `recorded` (the step's recordings), on the page of that recording."""
    wanted = {(s["page_id"], s["label"].strip()) for s in recorded if s["page_id"] and s["label"].strip()}
    found = [a.get("css_selector") for a in site_map.get("actions") or []
             if (a.get("page_id"), (a.get("text") or "").strip()) in wanted]
    found += [s["css_selector"] for s in site_map.get("steps") or []
              if (s["page_id"], (s.get("label") or "").strip()) in wanted]
    return [h for h in dict.fromkeys(found) if _stable(h)][:2]


def position_path_notes(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """Write the notes again, in place: the old ones go first, so a run after a repair leaves no stale note."""
    steps_index = _SelectorIndex()
    for st in site_map.get("steps") or []:
        steps_index.add(st["css_selector"], st)
    page_routes = {p["id"]: p["route_template"] for p in site_map.get("pages") or []}
    notes = [n for n in doc["review_notes"] if not _OWN.fullmatch(n)]
    for tool in doc["manifest"]["tools"]:
        if tool["action"]["type"] != "dom_simulation":
            continue
        number = {id(st): i for i, st in enumerate(tool["action"]["steps"], 1)}
        # the recordings on the routes where the step runs (every one when the tool has no available_on)
        for st, routes, recorded, here in _walk_recorded(tool, steps_index, page_routes):
            sel = st.get("selector")
            if not sel:
                continue
            if is_position_path(sel):
                why = f"{MARK} ({sel}), so a small change of the page can make it find nothing (#530)"
            elif st["op"] in ("fill", "select") and ":nth-" in sel.lower():
                why = f"{FIELD_MARK} ({sel}), so a new field can make it type into another field (#617)"
            else:
                continue
            hints = _hints(recorded if routes is None else here, site_map)
            check = f"the site map has {' or '.join(hints)} {_HINT}" if hints else _NO_HINT
            notes.append(f"{CODE_NOTE}{tool['name']}: step {number[id(st)]} {why}; {check}")
    doc["review_notes"] = notes
