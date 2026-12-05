"""A call that almost every page sends when it loads is page furniture, not a tool (#373).

Springfield run 5: each of 51 pages loaded GET /api/shared/language, /api/Users/authenticated, the
chat bot's config... and the draft had a tool for each. Now the unit flow skips such a unit before
the model sees it (no tokens, no tool):

- furniture (`furniture_units`): a request unit, not an endpoint family (its route reaches members
  seen on fewer pages), every request of it `triggered_by: page_load` (a form, a click or an
  explorer step that also sends it keeps the unit), sent on MIN_PERCENT or more of the site map's
  pages and on MIN_PAGES pages or more.
- skipped (`furniture_skips`): one `skipped` entry per unit, its target the unit's request ids (never
  its route: that would also name a POST or a sibling route), its reason `code: ...` (validate.CODE_NOTE)
  ending with validate.CODE_RULE_SKIP, so it covers the unit (validate._skip_texts reads its target).
- shortcut: only the unit's own call is left out; another unit's call may still write a tool for it
  (no check refuses one). Add a final guard in _join if a draft shows that.

#352 (account_skips.py) is the rule by name for account and session paths; this one is by count.
"""

from __future__ import annotations

from typing import Any

from webmcp_forge_schema.units import Unit, build_units

from .validate import CODE_NOTE, CODE_RULE_SKIP

MIN_PERCENT = 80  # of the site map's pages
MIN_PAGES = 5


def furniture_units(units: list[Unit], site_map: dict[str, Any]) -> list[Unit]:
    """The units of `units` that are page furniture; see the module doc."""
    pages = {p["id"] for p in site_map.get("pages") or []}
    triggers = {r["id"]: r.get("triggered_by") or "" for r in site_map.get("requests") or []}
    # Only page loads sent it, so its page_ids are those pages (build_units); a page the map lacks is not one.
    return [u for u in units if u.kind == "request" and not u.path_values
            and all(triggers.get(i, "").startswith("page_load:") for i in u.request_ids)
            and (seen := len(pages.intersection(u.page_ids))) >= MIN_PAGES
            and seen * 100 >= MIN_PERCENT * len(pages)]  # integers: 0.8 * 15 is not 12


def furniture_skips(site_map: dict[str, Any]) -> list[dict[str, Any]]:
    """One code skip per furniture unit of the site map; [] when there is none."""
    pages = {p["id"] for p in site_map.get("pages") or []}
    skips = []
    for unit in furniture_units(build_units(site_map), site_map):
        # Request ids only in the target: a route there would also cover a POST or a sibling on it
        # (validate.coverage._skip_names), and a code rule skip covers by its target alone.
        skips.append({"target": f"{', '.join(unit.request_ids[:3])} ({unit.id}, page furniture)", "reason": (
            f"{CODE_NOTE}page furniture (#373): {unit.label} is sent when a page loads "
            f"({len(pages.intersection(unit.page_ids))} of {len(pages)} pages) and by no form, click or "
            f"explorer step; a tool would only repeat what each page loads by itself {CODE_RULE_SKIP}")})
    return skips
