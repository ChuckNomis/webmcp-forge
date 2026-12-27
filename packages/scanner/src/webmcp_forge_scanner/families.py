"""Sibling pages that differ only in a word handle: open 3, not all of them (#593).

On demostore.example.com the home page links 44 collections: /collections/garden-lamps, /collections/routers,
... `path_template` makes only ids into {id}, so each handle was a route of its own. Each one used a
page of the budget, and the 50-page scan reached no product page. Now, when FAMILY_SAME opened pages
that differ in one word segment have the same shape, the other siblings in the queue are not opened
(`duplicate_route`, "same route as /collections/{handle}").

The opened pages keep their own route_template (/collections/garden-lamps): the scanner decides only
what to open. Whether pages are one family for a tool is the drafter's decision (family_routes.py),
with its own proof (the same form and selectors on each page, nothing risky); this shape is weaker.

- Siblings: the same host and number of segments, and exactly one segment different. It is not the
  first segment, and it is a word in both route templates (an id is {id} already). The segments before
  it must hold a name, not only a language code: /en/about and /en/contact are not one family.
- The shape of a page: each form as (method, target) and each request as (method, host, path, query
  names), with the page's own handle written {handle} where it is a whole path segment. Field names are
  left out (each collection has its own filters), and so are query values, beacons and the /assets/
  JSON files the recorder keeps only once in a scan. Only the page load's requests count (#600): the
  scan clicks a header button or sends a header form once, so only the first sibling has their requests.
- The handle must be in the shape: a form or a request of each page goes to its own handle
  (/collections/garden-lamps?sort_by=...). Pages with only the site's own forms (a newsletter form on
  /lab/hash, /lab/archive, ...) look the same but are different pages; they stay routes of their own.
- Decided once for each family, on its first FAMILY_SAME pages: one shape makes the family; two shapes,
  or no handle in it, keep every sibling a route of its own, as before.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

from .guard import _origin
from .templating import path_template
from .traffic import is_static_json

FAMILY_SAME = 3      # opened siblings with one shape before the rest of the family is not opened
HANDLE = "{handle}"
_LANGUAGE_CODE = re.compile(r"[a-z]{2}(?:[-_][a-z]{2})?", re.IGNORECASE)


def _segments(url: str) -> list[str]:
    return urlsplit(url).path.split("/")


def _key(url: str, at: int) -> tuple:
    """The family of `url` when segment `at` varies: host, the segments before it and after it."""
    segs = _segments(url)
    return urlsplit(url).netloc.lower(), tuple(segs[:at]), tuple(segs[at + 1:])


def _target(url: str, handle: str) -> tuple:
    parts = urlsplit(url)
    path = "/".join(HANDLE if seg == handle else seg for seg in parts.path.split("/"))
    return parts.netloc.lower(), path, tuple(sorted(parse_qs(parts.query, keep_blank_values=True)))


def page_shape(page: dict, forms: dict[str, dict], requests: dict[str, dict], handle: str) -> tuple:
    """What a page has, with its own handle written {handle}: its forms' targets and its requests."""
    origin = _origin(page["url"])
    # A form with no action (a loose script form) has no target: the page's own URL there would fake the handle.
    sends = frozenset(((form.get("method") or "get").lower(),
                       *(_target(form["action"], handle) if form.get("action") else (None, "", ())))
                      for fid in page["form_ids"] if (form := forms.get(fid)))
    # Only the page load's requests (#600): a click or a submit is done once a scan, so only the first sibling has it.
    calls = frozenset((req["method"], *_target(req["url"], handle))
                      for rid in page["request_ids"]
                      if (req := requests.get(rid)) and req["triggered_by"].startswith("page_load:")
                      and not req.get("passive_ping") and not is_static_json(req, origin))
    return sends, calls


def _word_at(page: dict, at: int) -> str | None:
    """Segment `at` of the page's path when it is a word (the route template keeps it as written)."""
    segs, route = _segments(page["url"]), page["route_template"].split("/")
    if len(route) != len(segs) or at >= len(segs) or not segs[at] or route[at] != segs[at]:
        return None
    return segs[at]


class Families:
    """The families found so far in one scan, and their routes."""

    def __init__(self) -> None:
        self.routes: dict[tuple, str] = {}
        self._decided: set[tuple] = set()

    def route_of(self, url: str) -> str | None:
        """The family route `url` belongs to, if one was found: such a page is not opened."""
        segs = _segments(url)
        for at in range(2, len(segs)):
            route = self.routes.get(_key(url, at))
            if route is not None and _word_at({"url": url, "route_template": path_template(url)}, at) is not None:
                return route
        return None

    def add(self, page: dict, pages: list[dict], forms: dict[str, dict], requests: dict[str, dict]) -> list[dict]:
        """After `page` was opened: when it is the FAMILY_SAME-th sibling of a family and they all have one
        shape, record the family, so route_of finds its other siblings. Returns those pages (none most of
        the time); their records are not changed."""
        for at in range(2, len(_segments(page["url"]))):
            key = _key(page["url"], at)
            if key in self._decided or _word_at(page, at) is None:
                continue
            if all(not seg or _LANGUAGE_CODE.fullmatch(unquote(seg)) for seg in key[1][1:]):
                continue          # /en/{handle} (also written /%65n/) would cover every English page
            members: dict[str, tuple[str, dict]] = {}     # one handle, however it is encoded: j and %6a are one page
            for other in pages:
                word = _word_at(other, at)
                if word is not None and unquote(word) not in members and _key(other["url"], at) == key:
                    members[unquote(word)] = (word, other)
            if len(members) < FAMILY_SAME:
                continue
            self._decided.add(key)
            shapes = {page_shape(p, forms, requests, word) for word, p in members.values()}
            # One shape, and the handle is in it: a page of nothing but the site's own forms is a page of its own.
            if len(shapes) != 1 or not any(HANDLE in item[2] for part in next(iter(shapes)) for item in part):
                continue
            route = page["route_template"].split("/")
            route[at] = HANDLE
            self.routes[key] = "/".join(route)
            return [p for _, p in members.values()]
        return []
