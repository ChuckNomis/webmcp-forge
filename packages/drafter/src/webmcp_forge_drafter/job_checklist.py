"""A review note for each default job of the site's kind that no tool has (#428).

Example: the model says the site is a shop, and the draft has search_catalog and get_cart. Code adds

    code: site kinds: shop (the agent's guess; the owner can set site_kinds in the site record) (#428)
    code: checklist (shop): no tool get_product (read one product's details); make it when the site has this job, or give the tool that does the same action this name (#428)
    ...

The checklist is webmcp_forge_schema's job-checklist.json: the jobs of every site, plus the jobs of each
kind (shop, booking, content). The kinds are the owner's `site_kinds` from the site record (the
CLI's --permission puts them in scan.site_kinds, the explorer keeps them in its permission copy), or
else the model's guess. A tool counts only by its exact name (shortcut: a tool that does the job
under another name still gets a note; the note says so). A name the site registers itself
(site_index.site_tool_names: a Shopify store has get_cart) gets no note: the site's own tool does it.
The notes start with `code: ` (validate.CODE_NOTE), so they count for no rule. Both flows make them
last, from the final tools, next to the shop-name notes (shop_names.py).
"""

from __future__ import annotations

import re
from typing import Any

from webmcp_forge_schema.checklist import SITE_KINDS, job_checklist

from .site_index import site_tool_names
from .validate import CODE_NOTE

_END = "(#428)"
_KIND = "|".join(("all", *SITE_KINDS))
# Exactly the two formats below: a person's own note with the same start stays (Codex review).
_OWN = re.compile(rf"{re.escape(CODE_NOTE)}(?:site kinds: [a-z, ]+ \((?:from the site record|the agent's guess; "
                  rf"the owner can set site_kinds in the site record)\)|checklist \((?:{_KIND})\): no tool "
                  rf"[a-z0-9_]+ \(.+\); make it when the site has this job, or give the tool that does the same "
                  rf"action this name) \(#428\)")


def owner_kinds(site_map: dict[str, Any]) -> list[str]:
    """The owner's site_kinds: like prompts.main_jobs, from scan.site_kinds or the explorer's record. [] = none."""
    scan = site_map["scan"]
    record = (scan.get("explorer") or {}).get("permission") or {}
    raw = scan.get("site_kinds") or record.get("site_kinds") or []
    # The explorer's permission copy is a free object in the site-map schema: keep only known kinds.
    return [k for k in SITE_KINDS if k in raw] if isinstance(raw, list) else []


def checklist_notes(tools: list[dict[str, Any]], kinds: list[str], site_map: dict[str, Any]) -> list[str]:
    have = {t["name"] for t in tools} | set(site_tool_names(site_map))
    return [f"{CODE_NOTE}checklist ({j['kind']}): no tool {j['tool']} ({j['job']}); make it when the site has "
            f"this job, or give the tool that does the same action this name {_END}"
            for j in job_checklist(kinds) if j["tool"] not in have]


def refresh_checklist_notes(doc: dict[str, Any], site_map: dict[str, Any], guess: list[str] | None) -> None:
    """Set doc's site_kinds (the owner's, else `guess`) and make its checklist notes again (doc changed in place)."""
    owner = owner_kinds(site_map)
    kinds = [k for k in SITE_KINDS if k in (owner or guess or [])]
    doc["site_kinds"] = kinds
    source = "from the site record" if owner else "the agent's guess; the owner can set site_kinds in the site record"
    kept = [n for n in doc["review_notes"] if not _OWN.fullmatch(n)]
    doc["review_notes"] = kept + [f"{CODE_NOTE}site kinds: {', '.join(kinds) or 'none'} ({source}) {_END}",
                                  *checklist_notes(doc["manifest"]["tools"], kinds, site_map)]
