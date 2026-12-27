"""#617: code joins repeated extract steps of a DOM tool.

The explorer may read a list one item at a time with the same selector (ticketshop's terms page: 13 reads of
`div.rules-body strong`), and the model copies each read. One extract returns the text of every match, so the
repeats only give the same text again. Code, never the model, drops an extract whose selector an earlier extract
read with no other step between them (a click, fill, select, open or navigate can change what the page shows).
"""
from __future__ import annotations

from typing import Any

from .validate import CODE_NOTE

_READS = {"extract", "wait_for"}


def join_repeated_reads(doc: dict[str, Any], only: set[str] | None = None) -> None:
    """Drop the repeated extract steps of each dom_simulation tool (or of the tools named in `only`), in place,
    with one review note per changed tool."""
    for tool in doc["manifest"]["tools"]:
        if tool["action"]["type"] != "dom_simulation" or (only is not None and tool["name"] not in only):
            continue
        kept: list[dict[str, Any]] = []
        read: set[tuple] = set()   # the extract selectors (and attributes, #735) since the last step that is not a read
        for st in tool["action"]["steps"]:
            if st["op"] not in _READS:
                read.clear()
            elif st["op"] == "extract":
                key = (st.get("selector"), tuple(st.get("attributes") or ()))
                if key in read:
                    continue
                read.add(key)
            kept.append(st)
        dropped = len(tool["action"]["steps"]) - len(kept)
        if dropped:
            tool["action"]["steps"] = kept
            doc["review_notes"].append(f"{CODE_NOTE}{tool['name']}: {dropped} repeated extract step{'s' if dropped > 1 else ''} joined: one "
                                       f"extract returns every match of its selector (#617)")
