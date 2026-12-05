"""A review note for a shop tool whose name is not the common one (#421).

Shopify's WebMCP tools (on every Shopify store) and OpenAI's plugin guide use one small set of names
for shop actions. An agent that learned them understands a site faster when ours match. Example: the
draft names the cart read `view_my_cart`, so code adds

    code: view_my_cart: a shop action (cart); if it does what get_cart or update_cart does, use that name; keep view_my_cart when it does something else (#421)

It does not touch the tool: only the model knows whether the action is the same, and a name must
never promise a behaviour the tool does not have. A name the site registers itself
(site_index.site_tool_names: a Shopify store has get_cart) is never suggested, because the validator
refuses a tool with that name. The note starts with `code: ` (validate.CODE_NOTE), so it counts for no
rule. Both flows make it last (run_agent, run_units_agent), after settle_leftovers dropped duplicates
and the merge renamed tools, so it names only tools of the final draft. Only notes in exactly this
format are removed first: a model's note that a merge moved (`code: kept (note about ...): ...`) stays.
"""

from __future__ import annotations

import re
from typing import Any

from .site_index import site_tool_names
from .validate import CODE_NOTE

COMMON_NAMES = ("search_catalog", "get_product", "get_cart", "update_cart", "get_checkout", "update_checkout")
# A word of a tool name -> the common names it may mean.
_WORDS = {"cart": ("get_cart", "update_cart"), "basket": ("get_cart", "update_cart"),
          "checkout": ("get_checkout", "update_checkout"),
          "product": ("get_product", "search_catalog"), "products": ("get_product", "search_catalog"),
          "catalog": ("search_catalog",)}
MARK = ": a shop action ("
_NAME = r"[a-z][a-z0-9_]*"
_OWN = re.compile(rf"{re.escape(CODE_NOTE)}({_NAME}){re.escape(MARK)}[a-z, ]+\); "
                  rf"if it does what {_NAME}(?: or {_NAME})* does, use that name; "
                  r"keep \1 when it does something else \(#421\)")


def shop_name_notes(tools: list[dict[str, Any]], site_map: dict[str, Any]) -> list[str]:
    taken = set(site_tool_names(site_map))
    notes = []
    for tool in tools:
        name = tool["name"]
        if name in COMMON_NAMES:
            continue
        words = list(dict.fromkeys(w for w in name.split("_") if w in _WORDS))
        names = list(dict.fromkeys(n for w in words for n in _WORDS[w] if n not in taken))
        if names:
            notes.append(f"{CODE_NOTE}{name}{MARK}{', '.join(words)}); if it does what {' or '.join(names)} "
                         f"does, use that name; keep {name} when it does something else (#421)")
    return notes


def refresh_shop_notes(doc: dict[str, Any], site_map: dict[str, Any]) -> None:
    """Make the shop-name notes of `doc` (ScanResult JSON, changed in place) again from its tools."""
    kept = [n for n in doc["review_notes"] if not _OWN.fullmatch(n)]
    doc["review_notes"] = kept + [n for n in shop_name_notes(doc["manifest"]["tools"], site_map) if n not in kept]
