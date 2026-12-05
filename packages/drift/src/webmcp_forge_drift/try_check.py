"""The plan check: before anything runs, does each plan entry fit the manifest?

A short story. The plan says: run `check_product_store_availability` on `/collections/dryers`. The manifest says that tool is
`available_on: ["/products/{id}"]`. The loader would never register it there (a form tool with a fixed page, since #467, only to
open its page), so the run would only say "not registered" (or "opened"). The
check says it first: "wrong page: the plan's page /collections/dryers does not fit /products/{id}", and that entry is not run
(status `skipped`). The same goes for a tool that is not in the manifest, and for an entry with no `page` for which no page can
be found.

The route rules are the loader's own (`try_routes.py`). A page with a query is matched on its path only, as the loader does (`location.pathname`).

An entry with no `page` gets one, in this order: the page of the entry before when the tool is available there; else the
drift file's `pages` entry for one of the tool's routes; else the tool's first `available_on` route that has no placeholder;
else the home page when the tool has no `available_on`. Otherwise it is a plan error.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

from webmcp_forge_drift.check import page_for
from webmcp_forge_drift.try_plan import Entry, run_order
from webmcp_forge_drift.try_routes import browser_path, route_matches


@dataclass(frozen=True)
class PlanIssue:
    number: int            # the entry's place in the plan file, from 1
    title: str
    text: str


def fits(routes: list[str] | None, page: str) -> bool:
    """Is the tool registered on `page`? No routes: every page."""
    if not routes:
        return True
    path = browser_path(urlsplit(page).path or "/")
    return any(route_matches(route, path) for route in routes)


def check_plan(entries: list[Entry], manifest: dict[str, Any], pages: dict[str, str] | None = None) -> tuple[list[Entry], list[PlanIssue]]:
    """The entries in run order, each with its page filled in and, where it cannot run, `skip` set; and the list of problems."""
    tools = {tool["name"]: tool for tool in manifest["tools"]}
    numbered = list(enumerate(entries, start=1))
    ordered = [x for x in numbered if not x[1].cleanup] + [x for x in numbered if x[1].cleanup]
    assert [e for _, e in ordered] == run_order(entries)
    out: list[Entry] = []
    issues: list[PlanIssue] = []
    last: str | None = None

    def refuse(number: int, entry: Entry, text: str, page: str | None) -> None:
        issues.append(PlanIssue(number, entry.title, text))
        out.append(replace(entry, page=page, skip=text))

    for number, entry in ordered:
        if entry.tool is None:
            page = entry.page or last or "/"
            out.append(replace(entry, page=page))
            last = entry.page or last
            continue
        tool = tools.get(entry.tool)
        if tool is None:
            refuse(number, entry, f"unknown tool: {entry.tool!r} is not in the manifest", entry.page or last)
            continue
        routes = tool.get("available_on")
        if entry.page is not None:
            if not fits(routes, entry.page):
                refuse(number, entry, f"wrong page: the plan's page {entry.page} does not fit the tool's available_on {routes}", entry.page)
                continue
            page = entry.page
        elif last is not None and fits(routes, last):
            page = last
        else:
            page, why = page_for(tool, pages or {})
            if page is None:
                refuse(number, entry, f"no page: the entry has none and {why}", None)
                continue
            if not fits(routes, page):
                refuse(number, entry, f"wrong page: the page found for it, {page}, does not fit the tool's available_on {routes}", page)
                continue
        out.append(replace(entry, page=page))
        last = page
    return out, issues
