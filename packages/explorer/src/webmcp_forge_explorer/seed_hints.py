"""Hints from the seed for the plan call: the buttons the scanner tagged `mutating`, per page.
Each can become a small task and a tool. The tag is NOT a check: the scanner tags every button it
does not recognise as `mutating`, also ones it never clicked, so a button here can still book or
order (golden RISK-05). The plan input says so, and the prompt rules still apply.

Example:
    mutating_buttons(seed)
    # [("http://x.test/menu/1-margherita", ['[data-testid="favorite"]', "Report"]),
    #  ("http://x.test/order/checkout", ["Remove", "+"])]

Buttons are grouped per route; each label is listed with the first page where it was seen, so a
route can give several lines (a label only on /menu/2-b is not shown under /menu/1-a). A numbered series
("Details 1" .. "Details 300") keeps only its first label. A label found on more than
MAX_ROUTES_PER_LABEL routes (a cookie banner's "Accept all") is dropped. A button with no text is
named by its selector.
"""
from __future__ import annotations

import re

from webmcp_forge_schema.templating import path_template

MAX_ROUTES_PER_LABEL = 3
MAX_ROUTES = 30
MAX_LABELS = 8
MAX_LABEL_CHARS = 60
_NUMBERED = re.compile(r"^(.*\D)\s*\d+$")


def mutating_buttons(site_map: dict | None, *, max_routes: int = MAX_ROUTES,
                     max_labels: int = MAX_LABELS) -> list[tuple[str, list[str]]]:
    """[(page URL, [button labels])] in seed order, at most max_routes lines."""
    if not site_map:
        return []
    pages = {p.get("id"): p for p in site_map.get("pages") or []}
    rows = []   # (route, url, label, series key)
    for action in site_map.get("actions") or []:
        page = pages.get(action.get("page_id"))
        if action.get("risk") != "mutating" or page is None:
            continue
        label = (" ".join(str(action.get("text") or "").split())
                 or str(action.get("selector") or ""))[:MAX_LABEL_CHARS]
        if not label:
            continue
        url = str(page.get("url") or "")
        route = page.get("route_template") or path_template(url)
        numbered = _NUMBERED.match(label)
        rows.append((route, url, label, (numbered.group(1).strip() if numbered else label).lower()))

    routes_of: dict[str, set] = {}
    for route, _, _, key in rows:
        routes_of.setdefault(key, set()).add(route)
    seen: dict[str, set] = {}             # route -> series keys already listed
    lines: dict[str, list[str]] = {}      # page URL -> labels first seen there
    for route, url, label, key in rows:
        keys = seen.setdefault(route, set())
        if len(routes_of[key]) > MAX_ROUTES_PER_LABEL or key in keys:
            continue
        labels = lines.setdefault(url, [])
        if len(labels) < max_labels:
            keys.add(key)
            labels.append(label)
    return [(url, labels) for url, labels in lines.items() if labels][:max_routes]
