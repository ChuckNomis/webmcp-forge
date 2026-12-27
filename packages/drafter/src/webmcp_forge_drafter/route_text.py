"""Paths the model reads are readable; paths it writes are spelled the way the site map has them.

A Hebrew job board has pages such as `/%d7%aa%d7%95%d7%a6%d7%90%d7%95%d7%aa-%d7%97%d7%99%d7%a4%d7%95%d7%a9/`
("תוצאות-חיפוש", search results). A real run retyped that path and mixed bytes with letters
(`/%d7%aa%d7%95%d7%a6%d7%90%d7%95%d7ת-%d7ח...`), and the validator refused it. Two parts:

- `readable(text)`: what the model reads. Each %-escaped UTF-8 letter becomes the letter
  (`/תוצאות-חיפוש/`). Every ASCII escape stays as written (`%20`, `%2F`, `%3F`, `%23`, `%25`: these
  change what a path means), and so do invisible or space characters and a broken byte run.
- `fix_routes(tools, site_map)`: what the model wrote, before validation. Each `available_on`
  route, `navigate` step url and api_call `navigate_to` is spelled again the way the site map has
  it (lower- or upper-case hex, as observed), so the validator's literal comparison matches.
  A broken mixed value is repaired only when its readable part means exactly one observed route
  (dropping the stray bytes); else it is left for the validator to refuse.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel

from webmcp_forge_schema.templating import path_template

_PLACEHOLDER = re.compile(r"\{\{[^{}/]*\}\}|\{[^{}/]*\}")
_URL = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://[^/?#]*)?([^?#]*)(\?[^#]*)?(#.*)?$", re.DOTALL)
_HEX = "0123456789abcdefABCDEF"

Answer = TypeVar("Answer", bound=BaseModel)


def _pieces(text: str) -> list[tuple[str, bytes | None]]:
    """`text` as (raw, byte) pieces: a %XX escape of a byte >= 0x80, or a non-ASCII letter (its
    UTF-8 bytes), has bytes; everything else (also an ASCII escape such as %20) has None."""
    out: list[tuple[str, bytes | None]] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "%" and i + 2 < len(text) and text[i + 1] in _HEX and text[i + 2] in _HEX:
            value = int(text[i + 1:i + 3], 16)
            out.append((text[i:i + 3], bytes([value]) if value >= 0x80 else None))
            i += 3
        elif ord(ch) >= 0x80:
            out.append((ch, ch.encode("utf-8", "surrogatepass")))
            i += 1
        else:
            out.append((ch, None))
            i += 1
    return out


def _runs(text: str) -> list[tuple[str, bytes | None]]:
    """The pieces with each run of byte pieces joined into one (raw text, bytes)."""
    out: list[tuple[str, bytes | None]] = []
    for raw, data in _pieces(text):
        if data is not None and out and out[-1][1] is not None:
            out[-1] = (out[-1][0] + raw, out[-1][1] + data)
        else:
            out.append((raw, data))
    return out


def _escaped(data: bytes) -> str:
    return "".join(f"%{b:02X}" for b in data)


def _shown(ch: str) -> str:
    """A letter as the model reads it: itself, or %XX escapes when it is invisible or a space
    (a model could drop a right-to-left mark or a no-break space without noticing)."""
    return _escaped(ch.encode("utf-8")) if unicodedata.category(ch)[0] in "CZ" else ch


def readable(text: str | None) -> str | None:
    """`text` with its %-escaped UTF-8 letters decoded; reserved and ASCII escapes stay as written."""
    if not text or "%" not in text:
        return text
    out = []
    for raw, data in _runs(text):
        if data is None:
            out.append(raw)
            continue
        try:
            out.append("".join(_shown(c) for c in data.decode("utf-8")))
        except UnicodeDecodeError:
            out.append(raw)  # a broken byte run: shown as written, never guessed
    return "".join(out)


def _key(text: str, *, repair: bool = False) -> tuple[str, bool]:
    """One spelling for every way to write `text`: each non-ASCII byte as upper-case %XX, ASCII
    escapes upper-cased. Returns (key, broken): broken when a byte run is not valid UTF-8 or a `%`
    starts no escape. With `repair`, those bytes and stray `%` are dropped first (`%d7%ת` is ת
    with a stray lead byte and a stray `%`)."""
    out: list[str] = []
    broken = False
    for raw, data in _runs(text):
        if raw == "%":  # a % that starts no escape: never valid in a URL path (that is %25)
            broken = True
            if not repair:
                out.append(raw)
            continue
        if data is None:
            out.append(raw.upper() if raw.startswith("%") else raw)
            continue
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            broken = True
            if repair:
                data = data.decode("utf-8", "ignore").encode("utf-8")
        out.append(_escaped(data))
    return "".join(out), broken


def _needs_work(segment: str) -> bool:
    return "%" in segment or not segment.isascii()


def _route_shape(route: str) -> str:
    """A route for comparing: each placeholder is {}, one trailing slash is dropped."""
    return _PLACEHOLDER.sub("{}", route).rstrip("/") or "/"


class Spellings:
    """How the site map spells its paths: the routes the validator counts as observed (each page's
    route_template and URL, and where a recorded click went), and every segment and query seen."""

    def __init__(self, site_map: dict[str, Any]) -> None:
        pages = site_map.get("pages") or []
        routes = [p["route_template"] for p in pages] + [path_template(p["url"]) for p in pages]
        navs = [(a.get("result") or {}).get("navigated_to") for a in site_map.get("actions") or []]
        routes += [path_template(n) for n in navs if n]
        self.routes = list(dict.fromkeys(routes))
        step_navs = [s.get("navigated_to") for s in site_map.get("steps") or []]
        self.literal_segments: set[str] = set()
        self.segments: dict[str, str] = {}  # key -> the first spelling seen
        for route in self.routes + [urlsplit(n).path for n in step_navs if n]:
            for seg in route.split("/"):
                if _needs_work(seg):
                    self.literal_segments.add(seg)
                    self.segments.setdefault(_key(seg)[0], seg)
        self.route_by_key: dict[str, str] = {}
        for route in self.routes:
            self.route_by_key.setdefault(_key(_route_shape(route))[0], route)
        self.literal_routes = {_route_shape(r) for r in self.routes}
        self.queries: dict[str, str] = {}
        for url in [p["url"] for p in pages] + [n for n in navs + step_navs if n]:
            query = urlsplit(url).query
            if query:
                self.queries.setdefault(_key(query)[0], query)

    def path(self, path: str) -> str | None:
        """`path` spelled as observed, or None when nothing changes or it means no observed route."""
        if not any(_needs_work(s) for s in path.split("/")) or _route_shape(path) in self.literal_routes:
            return None
        key, broken = _key(_route_shape(path))
        found = self.route_by_key.get(key)
        if found is None and broken:
            found = self.route_by_key.get(_key(_route_shape(path), repair=True)[0])
        if found is not None:
            return self._respell(path, found)
        if broken:
            return None  # a broken value is repaired only into one whole observed route
        out = []
        for seg in path.split("/"):
            if _needs_work(seg) and seg not in self.literal_segments and not _PLACEHOLDER.search(seg):
                spelled = self.segments.get(_key(seg)[0])
                if spelled is None:
                    return None
                seg = spelled
            out.append(seg)
        new = "/".join(out)
        return new if new != path else None

    @staticmethod
    def _respell(path: str, route: str) -> str | None:
        """`path` with each fixed segment taken from the observed `route` (the same shape); the
        model's own placeholders and its trailing slash stay."""
        mine, theirs = path.rstrip("/").split("/"), route.rstrip("/").split("/")
        if len(mine) != len(theirs):
            return None
        out = [m if _PLACEHOLDER.search(m) else t for m, t in zip(mine, theirs)]
        new = "/".join(out) + ("/" if path.endswith("/") and len(path) > 1 else "")
        return new if new != path else None

    def url(self, url: str) -> str | None:
        """A navigate url or navigate_to: its path (and query, when seen) spelled as observed."""
        match = _URL.match(url)
        if match is None:
            return None
        origin, path, query, fragment = (g or "" for g in match.groups())
        path = self.path(path) or path
        if query and _needs_work(query[1:]):
            query = "?" + self.queries.get(_key(query[1:])[0], query[1:])
        new = origin + path + query + fragment
        return new if new != url else None


def fix_routes(tools: list[dict[str, Any]], site_map: dict[str, Any]) -> None:
    """Spell, in place, every available_on route, navigate step url and navigate_to the way the
    site map has it (see the module text)."""
    spell = Spellings(site_map)
    for tool in tools:
        routes = tool.get("available_on")
        if isinstance(routes, list):
            tool["available_on"] = list(dict.fromkeys(
                (spell.path(r) or r) if isinstance(r, str) else r for r in routes))
        action = tool.get("action") or {}
        if isinstance(action.get("navigate_to"), str):
            action["navigate_to"] = spell.url(action["navigate_to"]) or action["navigate_to"]
        for step in action.get("steps") or []:
            if isinstance(step, dict) and step.get("op") == "navigate" and isinstance(step.get("url"), str):
                step["url"] = spell.url(step["url"]) or step["url"]


def fix_answer_routes(answer: Answer, site_map: dict[str, Any]) -> Answer:
    """fix_routes on the model's answer (DraftResult or UnitResult): a new answer when code changed it."""
    doc = answer.model_dump(mode="json", exclude_none=True, by_alias=True)
    tools = doc["manifest"]["tools"] if "manifest" in doc else doc.get("tools") or []
    before = repr(tools)
    fix_routes(tools, site_map)
    if repr(tools) == before:
        return answer
    return type(answer).model_validate(doc)
