"""Record a form repeated on every product card once (#246).

A shop's listing page has an "add to cart" form in every card: the same form, only its `>> nth=N`
selector differs. 50 pages of demostore.example.com gave 1,383 copies (96 on one page). On each page
they become one form with `repeated: {count, examples}`; the other copies, their `not_explored`
lines and their ids in the page's `form_ids` go. Each page keeps its own copy: the agent's checks
look for a form on every page of a route (and its `list_forms` already groups the same form across
pages).
"""
from __future__ import annotations

import json
import re

MIN_COPIES_ON_A_PAGE = 3   # fewer: not a card grid (a header form is once per page and never merged)
MAX_EXAMPLES = 3
_NTH = re.compile(r" >> nth=\d+$")
_PER_COPY = ("id", "page_id", "repeated", "selector", "css_selector", "submit_selector", "submit_css_selector")


def _key(form: dict) -> str:
    # shortcut: copies whose selectors differ by more than ">> nth=N" (a product id in them) are not merged.
    # #608: each card's heading is its own (the product name); the merged form keeps the first one.
    rest = {k: v for k, v in form.items() if k not in _PER_COPY and k != "heading"}
    sels = [_NTH.sub("", form.get(k) or "") for k in _PER_COPY[3:]]
    return json.dumps([rest, sels], sort_keys=True, ensure_ascii=False)


def collapse_repeated_forms(doc: dict) -> int:
    """Merge card copies in `doc` (pages, forms, requests, not_explored) in place; return how many went.

    A copy that was submitted or that any request points at is never merged: its evidence stays. A
    form a rescan names joins its group but is never dropped (it is kept as the merged form). A page
    rescan's fresh copies join the page's merged form (`repeated` is not part of the sameness), so
    its count is counted again from the new copies."""
    pointed = {r.get("triggered_by", "")[len("form:"):] for r in doc.get("requests", [])
               if r.get("triggered_by", "").startswith("form:")}
    named = {r["target"] for r in doc.get("rescans", []) if r.get("kind") == "form"}
    groups: dict[str, list[dict]] = {}
    for form in doc["forms"]:
        if not form.get("submitted") and "submit_request_ids" not in form and form["id"] not in pointed:
            groups.setdefault(form["page_id"] + _key(form), []).append(form)

    kept_for: dict[str, str] = {}   # dropped id -> kept id
    for copies in groups.values():
        if len(copies) < MIN_COPIES_ON_A_PAGE:
            continue
        first = next((f for f in copies if f["id"] in named), copies[0])
        dropped = [f for f in copies if f is not first and f["id"] not in named]
        if not dropped:
            continue
        first["repeated"] = {"count": len(dropped) + 1, "examples": [f["selector"] for f in dropped[:MAX_EXAMPLES]]}
        kept_for.update((f["id"], first["id"]) for f in dropped)
    if not kept_for:
        return 0

    doc["forms"] = [f for f in doc["forms"] if f["id"] not in kept_for]
    doc["not_explored"] = [n for n in doc["not_explored"] if n.get("target") not in kept_for]
    for page in doc["pages"]:
        page["form_ids"] = list(dict.fromkeys(kept_for.get(i, i) for i in page["form_ids"]))
    return len(kept_for)


def repeat_summary(forms: list[dict]) -> str | None:
    """One line for the CLI, like the "merged N URLs" line: `merged 1340 copies of repeated forms on 43 pages (top: ...)`."""
    merged = [f for f in forms if "repeated" in f]
    if not merged:
        return None
    by_target: dict[str, int] = {}
    for f in merged:
        target = f"{(f['method'] or 'js').upper()} {f['action'] or f['selector']}"
        by_target[target] = by_target.get(target, 0) + f["repeated"]["count"] - 1
    top = sorted(by_target.items(), key=lambda kv: -kv[1])[:3]
    pages = len({f["page_id"] for f in merged})
    return (f"merged {sum(by_target.values())} copies of repeated forms on {pages} page{'s' if pages > 1 else ''} (top: "
            + ", ".join(f"{t} x{n}" for t, n in top) + ")")
